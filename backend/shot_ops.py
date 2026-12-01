"""Non-destructive shot edits: ordering, local rewrites, and recoverable removal."""
from datetime import datetime,timezone
import copy
import re
import uuid

from . import ai_service
from . import media_store
from . import media_runtime
from . import production
from . import style_presets
from . import creative_context
from .project_store import StateConflict


def check(store,payload):
    state=store.load()
    if payload.get('revision')!=state.get('_revision',0) and payload.get('editRevision')!=state.get('_editRevision',0):raise StateConflict('其他页面修改了项目，请刷新后重试')
    production.ensure_idle(state,allow_blocked=True)
    return state


def update(store,payload):
    with store.workspace_lock:
        state=check(store,payload);videos=state['catalog']['videos'];action=payload.get('action');id=payload.get('cardId')
        previous={v['id']:(videos[i-1]['id'] if i>0 and videos[i-1].get('episodeId')==v.get('episodeId') else None) for i,v in enumerate(videos)}
        if action=='add':
            values=payload.get('values') or {};name=str(values.get('name','')).strip();prompt=str(values.get('prompt','')).strip()
            if not name or not prompt or len(name)>100 or len(prompt)>30000:raise ValueError('请填写有效的镜头名称与提示词')
            episode_id=payload.get('episodeId');ep=production.episode(state,episode_id) if state.get('production') else None
            if ep and not ep.get('prepared'):raise ValueError('请先生成本集分镜计划')
            id='vid_'+uuid.uuid4().hex[:16];refs=(ep.get('assetIds',[])[:9] if ep else [])
            card={'id':id,'code':'SHOT-'+uuid.uuid4().hex[:6].upper(),'title':name,'name':name,'prompt':prompt,'storyQuote':str(values.get('summary','')),'act':values.get('act') or '新增镜头','duration':5,'speaker':'待设定','defaultRefs':refs,'defaultChainPrev':False,'episodeId':episode_id}
            videos.append(card)
            state['items'][id]={'prompt':prompt,'versions':[],'activeIndex':-1,'refs':[{'type':'asset','assetId':aid} for aid in refs],'ratioOverride':'global','durationOverride':5,'seed':-1,'autoUsePrevLastFrame':False}
        elif action=='restore':
            archived=state.setdefault('archivedShots',[]);record=next((r for r in archived if r['card']['id']==id),None)
            if not record:raise ValueError('已移除镜头不存在')
            videos.insert(min(record['index'],len(videos)),record['card']);archived.remove(record)
        else:
            card=next((v for v in videos if v['id']==id),None)
            if not card:raise ValueError('镜头不存在')
            index=videos.index(card)
            if action=='archive':state.setdefault('archivedShots',[]).append({'card':copy.deepcopy(card),'index':index,'at':datetime.now(timezone.utc).isoformat()});videos.remove(card)
            elif action in ('up','down'):
                sibling=[v for v in videos if v.get('episodeId')==card.get('episodeId')];position=sibling.index(card);destination=position+(-1 if action=='up' else 1)
                if not 0<=destination<len(sibling):raise ValueError('已到达本集镜头边界')
                other=videos.index(sibling[destination]);videos[index],videos[other]=videos[other],videos[index]
            elif action=='prompt':
                prompt=str(payload.get('prompt','')).strip();item=state['items'][id]
                if not prompt or len(prompt)>30000:raise ValueError('提示词为空或过长')
                numbers=[int(n) for n in re.findall(r'<Picture\s+(\d+)>',prompt,re.I)]
                if any(n<1 or n>len(item.get('refs',[])) for n in numbers):raise ValueError('提示词引用超出当前参考图槽位')
                item.setdefault('promptHistory',[]).append({'prompt':item.get('prompt',''),'at':datetime.now(timezone.utc).isoformat()});item['prompt']=prompt
            else:raise ValueError('未知镜头编辑操作')
        for ep in (state.get('production') or {}).get('episodes',[]):ep['videoIds']=[v['id'] for v in videos if v.get('episodeId')==ep['id']]
        affected=[]
        for i,v in enumerate(videos):
            prev=videos[i-1]['id'] if i>0 and videos[i-1].get('episodeId')==v.get('episodeId') else None
            if prev!=previous.get(v['id']):
                state['items'].setdefault(v['id'],{})['autoUsePrevLastFrame']=False;v['defaultChainPrev']=False;affected.append(v['id'])
        state['timelineRevision']=state.get('timelineRevision',0)+1
        store.save(state)
        return {'cardId':id,'affected':affected}


def _active_version(item):
    versions = (item or {}).get("versions", [])
    if not versions:
        return None
    idx = item.get("activeIndex", len(versions) - 1)
    return versions[idx] if 0 <= idx < len(versions) else versions[-1]


def rewrite(root,store,payload):
    state=store.load();card=next((v for v in state['catalog']['videos'] if v['id']==payload.get('cardId')),None)
    if not card:raise ValueError('镜头不存在')
    item=state['items'].get(card['id'], {'prompt':card.get('prompt',''), 'refs':[{'type':'asset','assetId':aid} for aid in card.get('defaultRefs',[])]})
    project_meta=state['catalog']['project']
    ratio=state.get('settings',{}).get('globalRatio') or project_meta.get('defaultRatio') or '16:9'
    shooting_mode=(state.get('production') or {}).get('shootingMode') or 'standard'
    system=style_presets.build_shot_rewrite_system_prompt(project_meta.get('styleName'),ratio=ratio,custom_note=project_meta.get('customStyleNote',''),shooting_mode=shooting_mode)
    siblings=[v for v in state['catalog']['videos'] if v.get('episodeId')==card.get('episodeId')]
    index=next(i for i,v in enumerate(siblings) if v['id']==card['id'])
    ep=next((e for e in (state.get('production') or {}).get('episodes',[]) if e['id']==card.get('episodeId')),None)
    context={'shot':card,'prompt':item.get('prompt'),'refs':item.get('refs',[]),'style':project_meta.get('styleName'),
             'adjacentShots':siblings[max(0,index-1):index+2],
             'episodeDirection':{k:ep.get(k) for k in ('synopsis','cliffhanger','directorAssessment')} if ep else None,
             'request':str(payload.get('instruction','改善人物一致性、动作节奏与衔接，不改变剧情。'))[:5000]}
    import json
    result=ai_service.parse_json(ai_service.complete(root,creative_context.system(system,state),json.dumps(context,ensure_ascii=False),max_tokens=16384))
    prompt=result.get('prompt')
    if not isinstance(prompt,str) or not prompt.strip():raise ValueError('未收到有效提示词')
    return {'prompt':prompt,'cardId':card['id']}


def align_with_prev_frame(root, store, payload, extract_frame=None):
    """Inspect the ACTUAL extracted last frame PNG of the previous shot and align the current shot prompt."""
    import json
    state = store.load()
    videos = state["catalog"]["videos"]
    card = next((v for v in videos if v["id"] == payload.get("cardId")), None)
    if not card:
        raise ValueError("镜头不存在")
    sibling = [v for v in videos if v.get("episodeId") == card.get("episodeId")]
    pos = sibling.index(card)
    if pos == 0:
        raise ValueError("当前是本集第 1 镜，没有上一镜尾帧可供对齐")
    prev_card = sibling[pos - 1]
    next_card = sibling[pos + 1] if pos + 1 < len(sibling) else None
    prev_item = state.get("items", {}).get(prev_card["id"], {})
    prev_ver = _active_version(prev_item)
    if not prev_ver or not prev_ver.get("localUrl"):
        raise ValueError(f"请先生成上一镜（{prev_card.get('code') or prev_card.get('title')}）视频，提取尾帧后再对齐本镜提示词")

    last_frame_url = prev_ver.get("lastFrameUrl")
    if prev_ver.get('trim'):last_frame_url=media_runtime.selected_tail(root,state['projectId'],prev_card['id'],prev_ver,extract_frame)
    if not last_frame_url and extract_frame:
        video_path = media_store.resolve(root, prev_ver["localUrl"])
        if video_path.is_file():
            lf_name = f"lastframe_{video_path.stem}.png"
            project_id = state.get("projectId") or state["catalog"]["project"]["id"]
            folder = media_store.owner_dir(root, project_id)
            extract_frame(video_path, folder / lf_name)
            last_frame_url = media_store.url_for(project_id, lf_name)
            prev_ver["lastFrameUrl"] = last_frame_url
            try:
                store.save(state, background=True)
            except StateConflict:
                pass
    if not last_frame_url:
        raise ValueError("上一镜尚未提取尾帧，请先提取上一镜尾帧后再试")

    frame_path = media_store.resolve(root, last_frame_url)
    if not frame_path.is_file():
        raise ValueError("上一镜尾帧文件缺失，请重新提取尾帧后再试")

    assets_by_id = {
        c["id"]: {**c, "group": g}
        for g in ("characters", "scenes", "props")
        for c in state["catalog"][g]
    }
    item = state.get("items", {}).get(card["id"], {})
    raw_refs = item.get("refs")
    if raw_refs is None:
        raw_refs = [{"type": "asset", "assetId": aid} for aid in card.get("defaultRefs", [])]
    ordered_refs = []
    for idx, ref in enumerate(raw_refs, start=1):
        asset = assets_by_id.get((ref or {}).get("assetId")) if (ref or {}).get("type", "asset") == "asset" else None
        ordered_refs.append({
            "picture": f"<Picture {idx}>",
            "subject": f"<Subject {idx}>",
            "group": asset["group"] if asset else "custom",
            "name": asset.get("name", f"参考图{idx}") if asset else f"自定义参考图{idx}",
            "summary": str(asset.get("summary", ""))[:500] if asset else "",
            "identityEn": str(asset.get("identityEn") or asset.get("summary") or (asset.get("name") if asset else f"reference {idx}"))[:600],
        })

    project_meta = state["catalog"]["project"]
    ratio = state.get("settings", {}).get("globalRatio") or project_meta.get("defaultRatio") or "16:9"
    shooting_mode = (state.get("production") or {}).get("shootingMode") or "standard"
    settings = ai_service.connection_settings(root, profile_id=payload.get("profileId"))
    system = style_presets.build_lastframe_align_system_prompt(
        project_meta.get("styleName"),
        ratio=ratio,
        custom_note=project_meta.get("customStyleNote", ""),
        shooting_mode=shooting_mode,
    )
    instruction = str(payload.get("instruction") or "").strip()[:3000] or (
        "请仔细观察附带的上一镜真实尾帧图片，严格按真实画面对齐 0.00s 开场；"
        "若本镜出现上一镜尾帧中尚不在场的新人物/道具，必须写清自然物理入画路径，绝不凭空刷出；"
        "保持真实开场状态；按本镜主动作、自然对白与必要反应对齐，不强制双人接话或填满时长。"
    )
    request_payload = {
        "shootingMode": shooting_mode,
        "previousShot": {
            "code": prev_card.get("code", ""),
            "title": prev_card.get("title", ""),
            "storyQuote": prev_card.get("storyQuote", ""),
            "dialogue": prev_card.get("dialogue", ""),
        },
        "currentShot": {
            "code": card.get("code", ""),
            "title": card.get("title", ""),
            "storyQuote": card.get("storyQuote", ""),
            "dialogue": card.get("dialogue", ""),
            "speaker": card.get("speaker", ""),
            "durationSeconds": item.get("durationOverride") or card.get("duration") or 5,
            "currentChainPrevious": bool(item.get("autoUsePrevLastFrame", card.get("defaultChainPrev", True))),
            "orderedRefs": ordered_refs,
            "currentPrompt": item.get("prompt") or card.get("prompt") or "",
        },
        "nextShot": {
            "code": next_card.get("code", ""),
            "title": next_card.get("title", ""),
            "storyQuote": next_card.get("storyQuote", ""),
            "dialogue": next_card.get("dialogue", ""),
        } if next_card else None,
        "userInstruction": instruction,
    }
    images = [{
        "label": f"【上一镜 {prev_card.get('code') or prev_card['id']}（{prev_card.get('title', '')}）真实提取的最后一帧图片 — 即本镜 0.00s 第 0 帧实际画面】",
        "path": frame_path,
    }]
    result = ai_service.parse_json(
        ai_service.complete(
            root,
            creative_context.system(system, state),
            json.dumps(request_payload, ensure_ascii=False),
            settings=settings,
            max_tokens=24576,
            images=images,
        )
    )
    prompt = str(result.get("prompt") or "").strip()
    if not prompt or len(prompt) > 30000:
        raise ValueError("AI 未返回有效的视频提示词，请重试")
    numbers = [int(n) for n in re.findall(r"<Picture\s+(\d+)>", prompt, re.I)]
    if ordered_refs and any(n < 1 or n > len(ordered_refs) for n in numbers):
        raise ValueError(f"AI 返回的提示词引用了超出当前参考图数量（1–{len(ordered_refs)}）的 Picture 槽位，请重试")
    return {
        "cardId": card["id"],
        "prevCardId": prev_card["id"],
        "prevCode": prev_card.get("code", ""),
        "prevLastFrameUrl": last_frame_url,
        "observedPrevLastFrame": str(result.get("observedPrevLastFrame") or "").strip(),
        "continuityIssuesFixed": str(result.get("continuityIssuesFixed") or "").strip(),
        "recommendedChainPrevious": bool(result.get("recommendedChainPrevious", True)),
        "chainReason": str(result.get("chainReason") or "").strip(),
        "prompt": prompt,
        "model": settings["model"],
    }
