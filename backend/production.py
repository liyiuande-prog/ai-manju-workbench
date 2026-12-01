"""Episode planning and preparation with revision-safe, recoverable background tasks."""
import base64
import copy
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import threading
import uuid
import zipfile
from xml.etree import ElementTree

from . import ai_service
from . import style_presets
from . import task_store
from . import director
from . import story_sections
from . import creative_context
from . import execution_trace
from .agent_workflow import memory
from .project_store import StateConflict

JOBS = {}
LOCK = threading.RLock()
TASK_CONTEXT=threading.local()


class TaskPaused(Exception):
    pass


def _cached_complete(root,system,text,**kwargs):
    system=creative_context.system(system)
    store=getattr(TASK_CONTEXT,'store',None)
    id=getattr(TASK_CONTEXT,'id',None)
    if not store or not id:return ai_service.complete(root,system,text,**kwargs)
    key=hashlib.sha256(json.dumps([system,text,kwargs],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    cache=task_store.read(store,'checkpoint_'+id) or {'responses':{}}
    if key in cache['responses']:
        execution_trace.emit('checkpoint.hit', '复用已完成的模型请求检查点')
        return cache['responses'][key]
    if (task_store.read(store,id) or {}).get('pauseRequested'):raise TaskPaused()
    answer=ai_service.complete(root,system,text,**kwargs)
    if 'JSON' in system.upper():ai_service.parse_json(answer)
    cache['responses'][key]=answer
    task_store.write(store,'checkpoint_'+id,cache)
    execution_trace.emit('checkpoint.saved', '模型结果已校验并保存检查点')
    if (task_store.read(store,id) or {}).get('pauseRequested'):raise TaskPaused()
    return answer
GROUPS = ("characters", "scenes", "props")


def status(store, job_id):
    with LOCK:
        record = JOBS.get(job_id)
        if record:record=dict(record)
    if not record:
        record=task_store.read(store,job_id)
        if not record:raise ValueError("任务不存在")
        if record.get('status')=='running':
            record={**record,'status':'interrupted','message':'服务重启中断了任务，可从已完成的模型请求检查点继续'}
            try:
                task_store.write(store,job_id,record)
            except Exception:
                pass
            try:
                with store.workspace_lock,store.lock:
                    current=store.load()
                    if (current.get('productionTask') or {}).get('id')==job_id:
                        current['productionTask']=None
                        store.save(current,background=True)
            except Exception:
                pass
        result = {k:v for k,v in record.items() if k not in ('payload','root')}
        if record.get('traceId'):result['activity']=execution_trace.get(store,record['traceId'])
        return result
    if record["root"] != str(store.root):raise ValueError("任务不属于当前项目")
    result = {k: v for k, v in record.items() if k != "root"}
    if record.get('traceId'):result['activity']=execution_trace.get(store,record['traceId'])
    return result


def ensure_idle(state,allow_blocked=False):
    pending=state.get('batchQueue') or []
    if state.get("runningJobs") or (pending and not (allow_blocked and all(q.get('status')=='blocked' for q in pending))):
        raise StateConflict("请先完成生成任务并清空队列")
    task = state.get("productionTask") or {}
    with LOCK:
        if JOBS.get(task.get("id"), {}).get("status") == "running":
            raise StateConflict("已有分析任务正在运行，请等待完成")


def _text(value, name, max_len=60000):
    if not isinstance(value, str) or not value.strip() or len(value) > max_len:
        raise ValueError(f"{name}为空或过长")
    return value.strip()


def _decode_source_payload(payload, default_name="粘贴剧本.txt"):
    filename = str(payload.get("filename") or default_name)[:200]
    raw = None
    if payload.get("base64"):
        try:
            raw = base64.b64decode(payload["base64"], validate=True)
        except ValueError:
            raise ValueError("上传文件编码无效") from None
        if len(raw) > 12 * 1024 * 1024:
            raise ValueError("文件超过12MB，请拆分后导入")
        suffix = filename.lower().rsplit(".", 1)[-1]
        if suffix in ("txt", "md"):
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("gb18030")
        elif suffix == "docx":
            with zipfile.ZipFile(io.BytesIO(raw)) as document:
                info = document.getinfo("word/document.xml")
                if info.file_size > 20 * 1024 * 1024:
                    raise ValueError("文档解压后过大")
                tree = ElementTree.fromstring(document.read(info))
                ns = {"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                text = "\n".join("".join(p.itertext()) for p in tree.findall(".//w:p", ns))
        else:
            raise ValueError("支持 TXT、Markdown 和 DOCX 文档，请转换后导入")
    else:
        text = payload.get("text", "")
    return _text(text, "小说或剧本", 1000000), filename, raw


def _episode_source(state, ep):
    script = state.get("script", "")
    if ep.get("startChar") is not None and ep.get("endChar") is not None:
        return script[int(ep["startChar"]):int(ep["endChar"])]
    segments = [script[i:i + 3000] for i in range(0, len(script), 3000)]
    return "".join(segments[ep["startSegment"] - 1:ep["endSegment"]])


def _freeze_existing_episode_bounds(state):
    script = state.get("script", "")
    total = len(script)
    for ep in (state.get("production") or {}).get("episodes", []):
        if ep.get("startChar") is None or ep.get("endChar") is None:
            start = max(0, (int(ep.get("startSegment", 1)) - 1) * 3000)
            end = min(total, int(ep.get("endSegment", 1)) * 3000)
            ep["startChar"] = min(start, total)
            ep["endChar"] = max(ep["startChar"], end)


def _existing_assets_summary(state):
    catalog = state.get("catalog") or {}
    result = {}
    for group in GROUPS:
        rows = []
        for card in catalog.get(group, []):
            rows.append({
                "name": card.get("name", ""),
                "variantName": card.get("variantName", ""),
                "summary": str(card.get("summary", ""))[:200],
            })
        if rows:
            result[group] = rows
    return result


def import_source(store, payload):
    state = store.load()
    store._check_revision(state, payload.get("revision"))
    ensure_idle(state)
    if any(ep.get("prepared") for ep in (state.get("production") or {}).get("episodes", [])):
        raise ValueError("已有分集完成素材准备，请新建项目导入其他原文，避免覆盖已制作内容")
    text, filename, raw = _decode_source_payload(payload, "粘贴剧本.txt")
    production = {"version": 1, "stage":"source", "confirmed":False, "episodes":[],
                  "source":{"filename":filename, "characters":len(text), "sha256":hashlib.sha256(text.encode()).hexdigest()}}
    if raw is not None:
        folder = store.root / "source"
        folder.mkdir(parents=True, exist_ok=True)
        original_name = uuid.uuid4().hex + "." + filename.lower().rsplit(".", 1)[-1]
        (folder / original_name).write_bytes(raw)
        production["source"]["originalFile"] = original_name
    body=story_sections.import_text(state,text,preserve=payload.get('preserveStoryContext') is True)
    production['source']['characters']=len(body)
    state.update(production=production, productionTask=None)
    return store.save(state)


def append_manual_episode(store, payload):
    """Append one user-authored episode to the end of the project without touching earlier episodes."""
    state = store.load()
    store._check_revision(state, payload.get("revision"))
    ensure_idle(state)
    prod = state.get("production")
    if not prod or not prod.get("episodes"):
        raise ValueError("请先完成初始原文导入与分集，再向后追加新集数")
    if len(prod["episodes"]) >= 60:
        raise ValueError("单个项目最多支持 60 集")
    title = _text(payload.get("title"), "集名", 200)
    text, filename, _ = _decode_source_payload(payload, "追加剧本.txt")
    synopsis = str(payload.get("synopsis") or "").strip()[:3000] or text[:100].replace("\n", " ")
    cliffhanger = str(payload.get("cliffhanger") or "").strip()[:2000]
    raw_seconds = payload.get("durationSeconds")
    seconds = 90 if raw_seconds in (None, "", 0, "0") else _snap_duration(raw_seconds, fallback=90)
    _freeze_existing_episode_bounds(state)
    existing_script = state.get("script", "")
    prefix = "\n\n" if existing_script else ""
    start_char = len(existing_script) + len(prefix)
    new_script = existing_script + prefix + text
    end_char = len(new_script)
    start_seg = max(1, (start_char // 3000) + 1)
    end_seg = max(start_seg, ((max(end_char - 1, start_char)) // 3000) + 1)
    new_ep = {
        "id": "ep_" + uuid.uuid4().hex[:16],
        "number": len(prod["episodes"]) + 1,
        "title": title,
        "synopsis": synopsis,
        "cliffhanger": cliffhanger,
        "startSegment": start_seg,
        "endSegment": end_seg,
        "startChar": start_char,
        "endChar": end_char,
        "durationSeconds": seconds,
        "prepared": False,
        "assetIds": [],
        "videoIds": [],
    }
    state["script"] = new_script
    prod["episodes"].append(new_ep)
    prod["coveredCharacters"] = len(new_script)
    if prod.get("source"):
        prod["source"]["characters"] = len(new_script)
        prod["source"]["workingSha256"] = hashlib.sha256(new_script.encode()).hexdigest()
    state["_preserveProductionOnAppend"] = True
    saved = store.save(state)
    return {"episode": new_ep, "revision": saved["_revision"], "state": saved}


@creative_context.for_state
def append_analyze(root, state, payload, progress):
    """Analyze newly appended continuation text into additional episodes without modifying earlier episodes."""
    prod = state.get("production")
    if not prod or not prod.get("episodes"):
        raise ValueError("请先完成初始分集，再追加后续剧情")
    existing_eps = prod["episodes"]
    remaining_slots = 60 - len(existing_eps)
    if remaining_slots <= 0:
        raise ValueError("单个项目最多支持 60 集")
    text, _, _ = _decode_source_payload(payload, "追加续篇.txt")
    raw_seconds = payload.get("durationSeconds")
    seconds = 0 if raw_seconds in (None, "", 0, "0") else int(raw_seconds)
    wanted = int(payload.get("episodeCount") or 0)
    shooting_mode = payload.get("shootingMode") or prod.get("shootingMode") or "standard"
    if shooting_mode not in ("onetake", "standard"):
        shooting_mode = "standard"
    if (seconds != 0 and not 30 <= seconds <= 300) or not 0 <= wanted <= remaining_slots:
        raise ValueError(f"单集时长需选择由 AI 推荐或在 30–300 秒内；本次最多可新增 {remaining_slots} 集")

    segments = [text[i:i + 3000] for i in range(0, len(text), 3000)]
    if len(text) <= 45000:
        source = "\n".join(f"[新增原文段{i + 1}]\n{s}" for i, s in enumerate(segments))
    else:
        summaries = []
        batches = math.ceil(len(segments) / 8)
        for batch in range(batches):
            progress(f"正在通读新增续篇 {batch + 1}/{batches}（共{len(text)}字）")
            subset = segments[batch * 8:(batch + 1) * 8]
            input_text = "\n".join(f"[新增原文段{batch * 8 + i + 1}]\n{s}" for i, s in enumerate(subset))
            summaries.append(_cached_complete(root, "按新增原文段号总结所有剧情事件、人物与转折，保留段号，不续写，不丢掉结局。控制1500字内。", input_text, max_tokens=3500))
        source = "\n".join(summaries)

    progress("正在分析新增剧情并规划后续集数")
    auto_duration = seconds == 0
    prior_summary = "\n".join(f"第{e['number']}集《{e['title']}》：{e.get('synopsis', '')}" for e in existing_eps[-12:])
    if auto_duration:
        system = (f'你是漫剧总编剧。当前项目已有前 {len(existing_eps)} 集，现在需要把用户新追加的后续正文完整划分为新的续集（从第 {len(existing_eps) + 1} 集起），'
                  '推荐合理单集成片时长（30–300秒且为5的倍数），严禁重复改编前情提要里的旧集，也不续写未提供的剧情。'
                  '只输出JSON：{"reasoning":"新增集数与时长推荐理由","recommendedDurationSeconds":90,"episodes":[{"title":"集名","synopsis":"本集剧情，包含结尾落点",'
                  '"startSegment":1,"endSegment":1,"durationSeconds":90,"cliffhanger":"收尾钩子"}]}。'
                  f'startSegment/endSegment 仅针对本次【新增原文段】从 1 开始编号，按顺序连续覆盖全部新增段落，最多新增 {remaining_slots} 集，每集梗概100字内。')
        duration_label = "按本集人物目标、剧情节拍、自然发声和必要反应自动推荐成片时长（30–300秒）"
    else:
        system = (f'你是漫剧总编剧。当前项目已有前 {len(existing_eps)} 集，现在需要把用户新追加的后续正文完整划分为新的续集（从第 {len(existing_eps) + 1} 集起），'
                  '严禁重复改编前情提要里的旧集，也不续写未提供的剧情。'
                  '只输出JSON：{"reasoning":"新增集数划分理由","episodes":[{"title":"集名","synopsis":"本集剧情，包含结尾落点",'
                  '"startSegment":1,"endSegment":1,"cliffhanger":"收尾钩子"}]}。'
                  f'startSegment/endSegment 仅针对本次【新增原文段】从 1 开始编号，按顺序连续覆盖全部新增段落，最多新增 {remaining_slots} 集，每集梗概100字内。')
        duration_label = f"{seconds}秒"
    system += '\n' + director.RULES
    user_text = (
        f"单集目标时长：{duration_label}；拍摄方式：{'一镜到底连续拍' if shooting_mode == 'onetake' else '常规影视切镜'}；"
        f"指定新增集数：{wanted or '由你评估'}；本次新增原文共{len(segments)}段、{len(text)}字。\n"
        f"前情提要（仅供衔接，不要重新拆成新集）：\n{prior_summary}\n\n"
        f"本次新追加的后续正文：\n{source}"
    )
    result = ai_service.parse_json(_cached_complete(root, system, user_text, max_tokens=24576))
    episodes = result.get("episodes")
    if not isinstance(episodes, list) or not 1 <= len(episodes) <= remaining_slots or (wanted and len(episodes) != wanted):
        raise ValueError("AI 新增分集数量与要求不符，请重试")

    _freeze_existing_episode_bounds(state)
    existing_script = state.get("script", "")
    prefix = "\n\n" if existing_script else ""
    base_offset = len(existing_script) + len(prefix)
    new_script = existing_script + prefix + text

    covered = set()
    appended = []
    previous_start = 1
    default_rec = _snap_duration(result.get("recommendedDurationSeconds"), fallback=90) if auto_duration else seconds
    for idx, ep in enumerate(episodes):
        if not isinstance(ep, dict):
            raise ValueError("AI 新增分集结构无效")
        start, end = ep.get("startSegment"), ep.get("endSegment")
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(segments) or start < previous_start:
            raise ValueError("AI 返回的新增原文范围无效，请重试")
        previous_start = start
        covered.update(range(start, end + 1))
        ep_start_char = base_offset + (start - 1) * 3000
        ep_end_char = min(len(new_script), base_offset + end * 3000)
        ep_seconds = _snap_duration(ep.get("durationSeconds"), fallback=default_rec) if auto_duration else seconds
        appended.append({
            "id": "ep_" + uuid.uuid4().hex[:16],
            "number": len(existing_eps) + idx + 1,
            "title": _text(ep.get("title"), "集名", 200),
            "synopsis": _text(ep.get("synopsis"), "分集简介", 3000),
            "cliffhanger": str(ep.get("cliffhanger", ""))[:2000],
            "startSegment": max(1, (ep_start_char // 3000) + 1),
            "endSegment": max(1, ((max(ep_end_char - 1, ep_start_char)) // 3000) + 1),
            "startChar": ep_start_char,
            "endChar": ep_end_char,
            "durationSeconds": ep_seconds,
            "prepared": False,
            "assetIds": [],
            "videoIds": [],
        })
    if covered != set(range(1, len(segments) + 1)):
        raise ValueError("AI 新增分集遗漏部分新增原文，请重试；未采用不完整方案")

    state["script"] = new_script
    prod["episodes"].extend(appended)
    prod["coveredCharacters"] = len(new_script)
    if prod.get("source"):
        prod["source"]["characters"] = len(new_script)
        prod["source"]["workingSha256"] = hashlib.sha256(new_script.encode()).hexdigest()
    reason = str(result.get("reasoning", "")).strip()
    if reason:
        prev_reason = str(prod.get("reasoning", "")).strip()
        prod["reasoning"] = (prev_reason + "\n【追加续集】" + reason) if prev_reason else reason
    state["_preserveProductionOnAppend"] = True


def _snap_duration(value, fallback=90):
    try:
        num = int(round(float(value)))
    except (TypeError, ValueError):
        num = fallback
    num = max(30, min(300, num))
    return max(30, min(300, int(round(num / 5.0) * 5)))


@creative_context.for_state
def analyze(root, state, payload, progress):
    text = _text(state.get("script", ""), "小说或剧本", 1000000)
    raw_seconds = payload.get("durationSeconds")
    seconds = 0 if raw_seconds in (None, "", 0, "0") else int(raw_seconds)
    wanted = int(payload.get("episodeCount") or 0)
    shooting_mode = "onetake" if payload.get("shootingMode") == "onetake" else "standard"
    if (seconds != 0 and not 30 <= seconds <= 300) or not 0 <= wanted <= 60:
        raise ValueError("单集时长需选择由 AI 推荐，或在 30–300 秒内；指定集数最多60集")
    segments = [text[i:i + 3000] for i in range(0, len(text), 3000)]
    if len(text) <= 45000:
        source = "\n".join(f"[原文段{i + 1}]\n{s}" for i, s in enumerate(segments))
        batches = 1
    else:
        summaries = []
        batches = math.ceil(len(segments) / 8)
        for batch in range(batches):
            progress(f"正在通读原文 {batch + 1}/{batches}（共{len(text)}字）")
            subset = segments[batch * 8:(batch + 1) * 8]
            input_text = "\n".join(f"[原文段{batch * 8 + i + 1}]\n{s}" for i, s in enumerate(subset))
            summaries.append(_cached_complete(root, "按原文段号总结所有剧情事件、人物与转折，保留段号，不续写，不丢掉结局。控制1500字内。", input_text, max_tokens=3500))
        source = "\n".join(summaries)
    progress("正在评估改编节奏并生成分集方案")
    auto_duration = seconds == 0
    if auto_duration:
        system = ('你是漫剧总编剧。完整覆盖给定故事，按人物目标、因果与情绪转折划分集数，推荐合理单集成片时长（30–300秒且为5的倍数），不续写未提供的剧情。'
                  '按自然对白、动作和必要反应估时；没有固定字数密度，不把生成5秒素材当成成片每镜必须5秒，不机械追求最短或最长。'
                  '只输出JSON：{"reasoning":"分集与快节奏时长推荐理由及改编取舍","recommendedDurationSeconds":50,"episodes":[{"title":"集名","synopsis":"本集剧情，包含结尾落点",'
                  '"startSegment":1,"endSegment":2,"durationSeconds":50,"cliffhanger":"收尾钩子"}]}。原文段号从1开始，按原文顺序连续覆盖全部段落，允许边界段重复。'
                  '每集梗概100字内。最多60集。用户未指定集数时推荐合理集数，短故事可为1集。')
        duration_label = "按本集人物目标、剧情节拍、自然发声和必要反应自动推荐成片时长（30–300秒）"
    else:
        system = ('你是漫剧总编剧。完整覆盖给定故事，按自然冲突与悬念划分集数，不续写未提供的剧情。'
                  '只输出JSON：{"reasoning":"分集理由及改编取舍","episodes":[{"title":"集名","synopsis":"本集剧情，包含结尾落点",'
                  '"startSegment":1,"endSegment":2,"cliffhanger":"收尾钩子"}]}。原文段号从1开始，按原文顺序连续覆盖全部段落，允许边界段重复。'
                  '每集梗概100字内。最多60集。用户未指定集数时推荐合理集数，短故事可为1集。')
        duration_label = f"{seconds}秒"
    system += '\n' + director.RULES + '\n用户已有分集大纲时，优先保留集序、核心事件和人物关系变化。用户明确指定不同集数或时长时说明取舍，不把多集剧情机械压缩成一场戏。'
    source='故事设定与分集大纲（创作约束，不作为正文段落）：\n'+json.dumps(story_sections.context(state),ensure_ascii=False)+'\n剧本正文：\n'+source
    result = ai_service.parse_json(_cached_complete(root, system, f"单集目标时长：{duration_label}；拍摄方式：{'一镜到底连续拍' if shooting_mode == 'onetake' else '常规影视切镜'}；指定集数{wanted or '由你评估'}；原文共{len(segments)}段、{len(text)}字。\n" + source, max_tokens=24576))
    episodes = result.get("episodes")
    if not isinstance(episodes, list) or not 1 <= len(episodes) <= 60 or (wanted and len(episodes) != wanted):
        raise ValueError("AI 分集数量与要求不符，请重试")
    covered = set()
    prepared = []
    previous_start = 1
    default_rec = _snap_duration(result.get("recommendedDurationSeconds"), fallback=60) if auto_duration else seconds
    for index, ep in enumerate(episodes):
        if not isinstance(ep, dict):
            raise ValueError("AI 分集结构无效")
        start, end = ep.get("startSegment"), ep.get("endSegment")
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(segments) or start < previous_start:
            raise ValueError("AI 返回的原文范围无效，请重试")
        previous_start = start
        covered.update(range(start, end + 1))
        ep_seconds = _snap_duration(ep.get("durationSeconds"), fallback=default_rec) if auto_duration else seconds
        prepared.append({"id":"ep_" + uuid.uuid4().hex[:16], "number":index + 1,
                         "title":_text(ep.get("title"), "集名", 200), "synopsis":_text(ep.get("synopsis"), "分集简介", 3000),
                         "cliffhanger":str(ep.get("cliffhanger", ""))[:2000], "startSegment":start, "endSegment":end,
                         "durationSeconds":ep_seconds, "prepared":False, "assetIds":[], "videoIds":[]})
    if covered != set(range(1, len(segments) + 1)):
        raise ValueError("AI 分集遗漏部分原文，请重试；未采用不完整方案")
    state["production"].update(stage="review", confirmed=False, episodes=prepared,
                               durationMode="auto" if auto_duration else "fixed",
                               shootingMode=shooting_mode,
                               reasoning=str(result.get("reasoning", "")), coveredCharacters=len(text), summaryBatches=batches)


def episode(state, episode_id):
    ep = next((e for e in (state.get("production") or {}).get("episodes", []) if e["id"] == episode_id), None)
    if ep is None:
        raise ValueError("未找到此集，请返回分集列表")
    return ep


def _is_length_limit_error(exc: Exception) -> bool:
    return "输出超出上限" in str(exc)


def _validate_assets_and_refs(result, shots_key, count=None):
    rows = result.get(shots_key)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 120 or (count is not None and len(rows) != count):
        raise ValueError("镜头数量无效或与已确认方案不符；未写入不完整分镜")
    asset_lookup = {}
    for group in GROUPS:
        assets = result.get(group)
        if not isinstance(assets, list) or len(assets) > 60:
            raise ValueError("AI 素材列表格式无效")
        seen = set()
        for row in assets:
            if not isinstance(row, dict):
                raise ValueError("素材条目格式无效")
            name = _text(row.get("name"), "素材名称", 100)
            _text(row.get("prompt"), "素材提示词", 20000)
            if name in seen:
                raise ValueError("AI 素材名称重复，请重试")
            seen.add(name)
            asset_lookup[(group, name)] = row
    for row in rows:
        refs = row.get("refs") if isinstance(row, dict) else None
        if not isinstance(refs, list) or not 1 <= len(refs) <= 9:
            raise ValueError("每个镜头需要1–9张有效参考图")
        for ref in refs:
            if not isinstance(ref, dict) or (ref.get("group"), ref.get("name")) not in asset_lookup:
                raise ValueError("AI 镜头引用了未定义的素材，请重试")
    return rows, asset_lookup


def _expand_shot_batch(root, batch_system, style_name, ratio, ep, batch_entries, progress, total_count):
    first_idx = batch_entries[0]["index"]
    last_idx = batch_entries[-1]["index"]
    progress(f"正在编写第{ep['number']}集视频提示词（第 {first_idx}–{last_idx}/{total_count} 镜）")
    payload = {
        "episode": {"number": ep["number"], "title": ep["title"], "synopsis": ep["synopsis"]},
        "style": style_name,
        "ratio": ratio,
        "batch": batch_entries,
    }
    try:
        parsed = ai_service.parse_json(
            _cached_complete(root, batch_system, json.dumps(payload, ensure_ascii=False), max_tokens=24576)
        )
    except ValueError as exc:
        if _is_length_limit_error(exc) and len(batch_entries) > 1:
            mid = len(batch_entries) // 2
            left = _expand_shot_batch(root, batch_system, style_name, ratio, ep, batch_entries[:mid], progress, total_count)
            right = _expand_shot_batch(root, batch_system, style_name, ratio, ep, batch_entries[mid:], progress, total_count)
            return {**left, **right}
        raise
    shots = parsed.get("shots")
    if not isinstance(shots, list) or len(shots) != len(batch_entries):
        raise ValueError(f"第 {first_idx}–{last_idx} 镜视频提示词数量与要求不符，请重试")
    prompts_by_index = {}
    expected_indices = [entry["index"] for entry in batch_entries]
    for pos, row in enumerate(shots):
        if not isinstance(row, dict):
            raise ValueError("视频提示词批次格式无效")
        idx = row.get("index", expected_indices[pos])
        if idx not in expected_indices:
            idx = expected_indices[pos]
        prompts_by_index[idx] = _text(row.get("prompt"), "视频提示词", 20000)
    if len(prompts_by_index) != len(batch_entries):
        raise ValueError(f"第 {first_idx}–{last_idx} 镜视频提示词编号缺失，请重试")
    return prompts_by_index


def _prepare_batched(root, ep, count, style_name, custom_note, ratio, shooting_mode, source, progress, draft=None, plan_only=False, existing_assets=None):
    progress(f"正在为第{ep['number']}集规划剧情节拍、表演和镜头用途")
    plan_system = style_presets.build_production_plan_system_prompt(style_name, ratio=ratio, custom_note=custom_note, shooting_mode=shooting_mode)
    plan_system += ' 角色不同服装/造型、场景不同时段天气必须列为独立参考素材，name包含造型或状态，同时提供baseName（基础身份/场景名）与variantName（服装/状态）。refs.name必须精确匹配对应造型的name。若输入提供了 existingAssets（项目已有角色/场景/道具），同一人物/场景/道具在未换装或未变时段时请优先沿用完全一致的 name，方便直接复用已生成的参考图。'
    plan_payload = {
        "episode": {k:v for k,v in ep.items() if k not in ('directionDraft','directorAssessment')},
        "shotCount": count,
        "style": style_name,
        "customStyleNote": custom_note,
        "ratio": ratio,
        "shootingMode": shooting_mode,
        "instruction": "仅改编本集范围。先明确剧情节拍与关系依据，再自主决定素材数量。每段生成5秒，但editSeconds为建议成片使用时长，不强制每段填满。不要将目标成片时长除5作为镜头数。" + director.PLAN_FIELDS,
        "source": source,
    }
    if existing_assets:
        plan_payload["existingAssets"] = existing_assets
    plan_request = json.dumps(plan_payload, ensure_ascii=False)
    result = copy.deepcopy(draft) if draft else ai_service.parse_json(_cached_complete(root, plan_system, plan_request, max_tokens=65536))
    shots_key = "shotPlan" if isinstance(result.get("shotPlan"), list) else "shots"
    planned_shots, asset_lookup = _validate_assets_and_refs(result, shots_key, count)
    result['directorAssessment']=director.validate_assessment(result.get('directorAssessment'))
    for i,row in enumerate(planned_shots):
        row['isEnding']=i==len(planned_shots)-1
        if row.get('transition') not in (None,'continuous','cut','occlusion','wipe'):raise ValueError('镜头转场类型无效')
        if 'chainPrevious' in row and type(row['chainPrevious']) is not bool:raise ValueError('尾帧续拍必须为布尔值')
        if i==0:row['chainPrevious']=False
        if row.get('editSeconds') is not None:
            try:value=float(row['editSeconds'])
            except (ValueError,TypeError):raise ValueError('建议使用时长无效') from None
            if not math.isfinite(value) or not .3<=value<=5:raise ValueError('建议使用时长需为0.3至5秒')
    count = len(planned_shots)
    if plan_only:
        return result

    # If the model already returned full prompts inside `shots`, keep them directly; otherwise expand in batches of 5.
    if shots_key == "shots" and all(isinstance(s.get("prompt"), str) and s["prompt"].strip() for s in planned_shots):
        return result

    batch_system = style_presets.build_production_shots_batch_system_prompt(style_name, ratio=ratio, custom_note=custom_note, shooting_mode=shooting_mode)
    batch_size = 5
    expanded_prompts = {}
    previous_exit = ""
    all_entries = []
    for i, row in enumerate(planned_shots):
        ordered_refs = []
        for slot, ref in enumerate(row["refs"], start=1):
            asset_row = asset_lookup[(ref["group"], ref["name"])]
            ordered_refs.append({
                "picture": f"<Picture {slot}>",
                "subject": f"<Subject {slot}>",
                "group": ref["group"],
                "name": ref["name"],
                "identityEn": str(asset_row.get("identityEn") or asset_row.get("summary") or ref["name"])[:600],
            })
        chained = i > 0 and row.get("chainPrevious") is True
        entry_state = str(row.get("entryState") or (previous_exit if chained else ""))[:600]
        exit_state = str(row.get("exitState") or "")[:600]
        all_entries.append({
            "index": i + 1,
            "title": str(row.get("title") or f"镜头{i + 1}")[:200],
            "summary": str(row.get("summary") or "")[:1000],
            "dialogue": str(row.get("dialogue") or "")[:500],
            "speaker": str(row.get("speaker") or "")[:100],
            "vocalMode": str(row.get("vocalMode") or ("dialogue" if str(row.get("dialogue") or "").strip() else "none"))[:40],
            "transition": str(row.get("transition") or ("continuous" if chained else "cut"))[:40],
            "chainPrevious": chained,
            "entryState": entry_state,
            "exitState": exit_state,
            "orderedRefs": ordered_refs,
            "directorNote": row.get("directorNote", ""), "performance": row.get("performance", ""),
            "shotSize": row.get("shotSize", ""), "editSeconds": row.get("editSeconds"),
            "isEnding": i == count - 1, "nextChainPrevious": i + 1 < count and planned_shots[i+1].get("chainPrevious") is True,
            "episodeDirection": result.get("directorAssessment", {}),
        })
        previous_exit = exit_state or str(row.get("summary") or "")[:300]

    for start in range(0, len(all_entries), batch_size):
        chunk = all_entries[start:start + batch_size]
        expanded_prompts.update(
            _expand_shot_batch(root, batch_system, style_name, ratio, ep, chunk, progress, count)
        )

    shots_out = []
    for i, row in enumerate(planned_shots):
        merged = dict(row)
        merged["prompt"] = expanded_prompts[i + 1]
        shots_out.append(merged)
    return {
        "characters": result["characters"],
        "scenes": result["scenes"],
        "props": result["props"],
        "shots": shots_out,
        "directorAssessment": result.get("directorAssessment", {}),
    }


def direction_signature(state, ep):
    """Fingerprint only what this episode is built from, so appending later episodes never invalidates earlier plans."""
    meta=state['catalog']['project']
    return hashlib.sha256(json.dumps([_episode_source(state, ep),state.get('storySections'),ep.get('synopsis'),ep.get('durationSeconds'),meta.get('styleName'),meta.get('customStyleNote'),state.get('settings',{}).get('globalRatio'),state.get('production',{}).get('shootingMode')]+([memory(state)] if memory(state) else []),ensure_ascii=False).encode()).hexdigest()


def _legacy_direction_signature(state, ep):
    """Signature format used before episodes could be appended; keeps already-saved drafts usable."""
    meta=state['catalog']['project']
    return hashlib.sha256(json.dumps([state.get('script'),state.get('storySections'),ep.get('synopsis'),ep.get('durationSeconds'),ep.get('startSegment'),ep.get('endSegment'),meta.get('styleName'),meta.get('customStyleNote'),state.get('settings',{}).get('globalRatio'),state.get('production',{}).get('shootingMode')],ensure_ascii=False).encode()).hexdigest()


@creative_context.for_state
def plan_direction(root, state, payload, progress):
    if not (state.get('production') or {}).get('confirmed'):raise ValueError('请先确认分集方案')
    ep=episode(state,payload.get('episodeId'))
    source=_episode_source(state, ep)
    if len(source)>60000:raise ValueError('本集原文过长，请缩小分集范围后规划导演方案')
    meta=state['catalog']['project'];ratio=state.get('settings',{}).get('globalRatio') or meta.get('defaultRatio','16:9')
    source='创作约束：'+json.dumps(story_sections.context(state),ensure_ascii=False)+'\n正文原文：'+source
    draft=_prepare_batched(root,ep,None,meta.get('styleName'),meta.get('customStyleNote',''),ratio,state['production'].get('shootingMode','standard'),source,progress,plan_only=True,existing_assets=_existing_assets_summary(state))
    ep['directionDraft']={'signature':direction_signature(state,ep),'plan':draft,'createdAt':datetime.now(timezone.utc).isoformat()}


@creative_context.for_state
def prepare(root, state, payload, progress):
    if not (state.get("production") or {}).get("confirmed"):
        raise ValueError("请先确认分集方案")
    ep = episode(state, payload.get("episodeId"))
    if ep.get("prepared"):
        raise ValueError("本集已完成分镜准备；现有素材保留，请直接进入素材准备页")
    progress(f"正在为第{ep['number']}集拆解镜头与素材需求")
    source = _episode_source(state, ep)
    if len(source) > 60000:
        progress("本集原文较长，正在整理全部剧情细节")
        chunks = [source[i:i + 20000] for i in range(0, len(source), 20000)]
        source = "\n".join(_cached_complete(root, "按本集梗概整理原文中相关动作、对白、人物、场景和道具，保留关键细节，不续写。", f"本集梗概：{ep['synopsis']}\n原文：{chunk}", max_tokens=4000) for chunk in chunks)
    draft=ep.get('directionDraft')
    if draft and draft.get('signature') not in (direction_signature(state,ep), *([_legacy_direction_signature(state,ep)] if not memory(state) else [])):raise ValueError('导演方案依据的原文、风格或分集已改变，请重新规划')
    project_meta = state["catalog"]["project"]
    style_name = project_meta.get("styleName") or "3D 半写实国漫"
    custom_note = project_meta.get("customStyleNote", "")
    ratio = state.get("settings", {}).get("globalRatio") or project_meta.get("defaultRatio") or "16:9"
    shooting_mode = (state.get("production") or {}).get("shootingMode") or "standard"
    source='创作约束：'+json.dumps(story_sections.context(state),ensure_ascii=False)+'\n正文原文：'+source
    result = _prepare_batched(root, ep, None, style_name, custom_note, ratio, shooting_mode, source, progress, draft=draft.get('plan') if draft else None, existing_assets=_existing_assets_summary(state))
    shots, _ = _validate_assets_and_refs(result, "shots")
    mapping = {}
    catalog = state["catalog"]
    asset_ids = []
    for group in GROUPS:
        assets = result.get(group)
        for row in assets:
            name = _text(row.get("name"), "素材名称", 100)
            prompt = _text(row.get("prompt"), "素材提示词", 20000)
            variant_name=str(row.get('variantName') or '')[:100]
            identity_name=str(row.get('baseName') or name)[:100]
            existing = next((c for c in catalog[group] if c.get("name") == name and str(c.get('variantName') or '')==variant_name), None)
            if existing is None:
                prefix = {"characters":"char", "scenes":"scene", "props":"prop"}[group]
                neg = str(row.get("negativePrompt") or style_presets.default_negative_prompt(style_name, group, custom_note))[:5000]
                existing = {"id":prefix + "_" + uuid.uuid4().hex[:16], "code":prefix.upper() + f"-{len(catalog[group]) + 1:02d}",
                            "name":name, "prompt":prompt, "negativePrompt":neg, "summary":str(row.get("summary", ""))[:5000],
                            "roleTag":"AI 分镜素材", "defaultRatio":"16:9" if group == "characters" else ratio}
                if row.get("identityEn"):
                    existing["identityEn"] = str(row["identityEn"])[:1000]
                existing.update(identityName=identity_name,variantName=variant_name)
                base=next((c for c in catalog[group] if c.get('identityName',c.get('name'))==identity_name),None)
                if base:existing['baseAssetId']=base.get('baseAssetId') or base['id']
                catalog[group].append(existing)
            mapping[(group, name)] = existing["id"]
            asset_ids.append(existing["id"])
    video_ids = []
    for index, row in enumerate(shots):
        ids = [mapping[(ref["group"], ref["name"])] for ref in row["refs"]]
        vid = {"id":"vid_" + uuid.uuid4().hex[:16], "code":f"E{ep['number']:02d}-S{index + 1:03d}", "episodeId":ep["id"],
               "title":_text(row.get("title"), "镜头名称", 200), "prompt":_text(row.get("prompt"), "视频提示词", 20000),
               "storyQuote":str(row.get("summary", ""))[:5000], "dialogue":str(row.get("dialogue", ""))[:3000],
               "speaker":str(row.get("speaker") or "无对白")[:100], "act":f"第{ep['number']}集", "duration":5,
               "defaultRefs":ids, "defaultChainPrev":index > 0 and row.get("chainPrevious") is True}
        for key in ('directorNote','performance','shotSize','beatId','transition'):
            if row.get(key):vid[key]=str(row[key])[:3000]
        if row.get('editSeconds') is not None:
            try:
                value=float(row['editSeconds'])
                if not math.isfinite(value) or not .3<=value<=5:raise ValueError('建议使用时长需为0.3至5秒')
                vid['editSeconds']=value
            except (TypeError,ValueError):raise ValueError('建议使用时长需为0.3至5秒') from None
        vid['isEnding']=index==len(shots)-1
        catalog["videos"].append(vid)
        video_ids.append(vid["id"])
    ep.update(prepared=True, assetIds=list(dict.fromkeys(asset_ids)), videoIds=video_ids, preparedAt=datetime.now(timezone.utc).isoformat())
    ep['directorAssessment']=result.get('directorAssessment',{})


def readiness(state, episode_id):
    if not state.get("production"):
        return {"ready":True, "legacy":True, "missing":[]}
    ep = episode(state, episode_id)
    items = state.get("items", {})
    from .production_quality import usable
    missing = [id for id in ep.get("assetIds", []) if not usable(items.get(id, {}))]
    return {"ready":bool(state["production"].get("confirmed") and ep.get("prepared") and ep.get("videoIds") and not missing), "missing":missing}


def confirm(store, payload):
    state = store.load()
    store._check_revision(state, payload.get("revision"))
    ensure_idle(state)
    if not (state.get("production") or {}).get("episodes"):
        raise ValueError("请先生成分集方案")
    state["production"].update(confirmed=True, stage="episodes")
    return store.save(state)


def start(root, store, payload):
    state = store.load()
    store._check_revision(state, payload.get("revision"))
    ensure_idle(state)
    action = payload.get("action")
    if action not in ("analyze", "prepare", "direction", "append"):
        raise ValueError("未知制作任务")
    if action == "analyze" and any(e.get("prepared") for e in (state.get("production") or {}).get("episodes", [])):
        raise ValueError("已有分集完成准备，不能覆盖分集方案；如需向后新增集数请使用「追加后续 / 新增集数」")
    if action == "append":
        if not (state.get("production") or {}).get("episodes"):
            raise ValueError("请先完成初始分集，再向后追加新集数")
        _decode_source_payload(payload, "追加续篇.txt")
    ai_service.connection_settings(root)  # Validate connection before creating a job.
    if not state.get("production"):
        state["production"] = {"version":1, "stage":"source", "episodes":[], "confirmed":False}
    resume_id=payload.get('resumeTaskId')
    if resume_id:
        previous=task_store.read(store,resume_id)
        if not previous or not resume_id.startswith('job_') or previous.get('status')=='complete':raise ValueError('此任务不能恢复')
        job_id=resume_id
    else:job_id = "job_" + uuid.uuid4().hex
    state["productionTask"] = {"id":job_id, "action":action, "episodeId":payload.get("episodeId")}
    if payload.get("agentPlanId"):state["productionTask"]["agentPlanId"]=payload["agentPlanId"];state["_automationActor"]=payload["agentPlanId"]
    state.pop("productionError", None)
    state = store.save(state)
    with LOCK:
        JOBS[job_id] = {"id":job_id, "root":str(store.root), "status":"running", "message":"任务已开始", "action":action}
    task_store.write(store,job_id,{'status':'running','message':'任务已开始','action':action,'payload':{k:v for k,v in payload.items() if k not in ('revision','resumeTaskId')},'pauseRequested':False})
    def progress(message):
        execution_trace.emit('phase', message)
        record=task_store.read(store,job_id)
        if record.get('pauseRequested'):raise TaskPaused()
        record['message']=message;task_store.write(store,job_id,record)
        with LOCK:
            JOBS[job_id]["message"] = message
    def run_work():
        TASK_CONTEXT.store=store;TASK_CONTEXT.id=job_id
        try:
            result = copy.deepcopy(state)
            {'analyze':analyze,'prepare':prepare,'direction':plan_direction,'append':append_analyze}[action](root, result, payload, progress)
            result["productionTask"] = None
            with store.workspace_lock, store.lock:
                current = store.load()
                if current.get("_editRevision", 0) != state.get("_editRevision", 0):
                    raise StateConflict("项目内容已变更，请基于最新内容重新分析")
                # Agent status conversations and generated outputs may advance the
                # revision while the model works; preserve those current records.
                result["agentHistory"] = current.get("agentHistory", [])
                result["_revision"] = current["_revision"]
                if payload.get("agentPlanId"):result["_automationActor"]=payload["agentPlanId"]
                store.save(result)
            record=task_store.read(store,job_id);record.update(status='complete',message='制作内容已保存');task_store.write(store,job_id,record)
            with LOCK:
                JOBS[job_id].update(status="complete", message="制作内容已保存")
        except TaskPaused:
            record=task_store.read(store,job_id);record.update(status='paused',message='已在安全检查点暂停，可继续');task_store.write(store,job_id,record)
            with store.workspace_lock,store.lock:
                current=store.load()
                if (current.get('productionTask') or {}).get('id')==job_id:current['productionTask']=None;store.save(current,background=True)
            with LOCK:JOBS[job_id].update(status='paused',message='已在安全检查点暂停，可继续')
            execution_trace.emit('task.paused', '已在安全检查点暂停，可继续')
        except Exception as exc:
            # A conflicting tab wins; never replace newer state with the old snapshot.
            error_message=str(exc) if isinstance(exc,(ValueError,StateConflict)) else '分析失败，请检查模型服务后重试'
            execution_trace.fail(error_message)
            try:
                record=task_store.read(store,job_id) or {'id':job_id,'action':action,'payload':{k:v for k,v in payload.items() if k not in ('revision','resumeTaskId')}}
                record.update(status='error',message=error_message);task_store.write(store,job_id,record)
            except Exception:
                pass
            with store.workspace_lock, store.lock:
                current = store.load()
                if (current.get("productionTask") or {}).get("id") == job_id:
                    current["productionTask"] = None
                    current["productionError"] = error_message
                    store.save(current)
            with LOCK:JOBS[job_id].update(status='error',message=error_message)
        finally:
            TASK_CONTEXT.store=None;TASK_CONTEXT.id=None
    def work():
        title={'analyze':'分析原文与分集','prepare':'生成本集分镜与素材需求','direction':'规划剧情节拍与导演方案','append':'分析追加剧情'}[action]
        with execution_trace.scope(store,title,job_id=job_id) as trace:
            record=task_store.read(store,job_id)
            record['traceId']=trace['id'];task_store.write(store,job_id,record)
            with LOCK:JOBS[job_id]['traceId']=trace['id']
            run_work()
    threading.Thread(target=work, daemon=True).start()
    return {"jobId":job_id, "revision":state["_revision"]}


def task_command(root,store,payload):
    id=payload.get('taskId');record=task_store.read(store,id)
    if not record or not id.startswith('job_'):raise ValueError('制作任务不存在')
    action=payload.get('action')
    if action=='pause':
        record['pauseRequested']=True;task_store.write(store,id,record)
        return {'message':'已请求暂停；当前模型请求返回后保留检查点'}
    if action=='resume':
        return start(root,store,{**record['payload'],'revision':store.load()['_revision'],'resumeTaskId':id})
    raise ValueError('未知任务命令')
