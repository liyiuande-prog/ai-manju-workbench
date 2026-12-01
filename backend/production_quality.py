"""Review gates, dependency fingerprints, pacing checks and asset variants."""
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import re
import uuid
from collections import deque
from . import director

from .project_store import StateConflict

GROUPS = ("characters", "scenes", "props", "videos")


def now():
    return datetime.now(timezone.utc).isoformat()


def catalog(state):
    return {c["id"]:(g,c) for g in GROUPS for c in state.get("catalog", {}).get(g, [])}


def active(item):
    versions = (item or {}).get("versions", [])
    if not versions:
        return None
    index = item.get("activeIndex", len(versions)-1)
    return versions[index] if type(index) is int and 0 <= index < len(versions) else versions[-1]


def review_status(version):
    if not version:
        return "missing"
    return (version.get("review") or {}).get("status", "legacy")


def usable(item):
    v = active(item)
    return bool(v and v.get("localUrl") and review_status(v) in ("approved", "legacy") and not item.get("needsReview"))


def dependencies(state, id, *, _cards=None, _previous=None):
    cards = catalog(state) if _cards is None else _cards
    if id not in cards:
        return []
    group, card = cards[id]
    item = state.get("items", {}).get(id, {})
    refs = item.get("refs")
    if refs is None:
        refs = [{"type":"asset", "assetId":aid} for aid in card.get("defaultRefs", [])]
    result = [r["assetId"] for r in refs if r and r.get("type") == "asset" and r.get("assetId")]
    if group == "videos" and item.get("autoUsePrevLastFrame", card.get("defaultChainPrev", False)):
        if _previous is None:
            siblings = [c for c in state["catalog"]["videos"] if c.get("episodeId") == card.get("episodeId")]
            index = next(i for i,c in enumerate(siblings) if c["id"] == id)
            previous = siblings[index-1]['id'] if index else None
        else:
            previous = _previous.get(id)
        if previous:result.append(previous)
    return list(dict.fromkeys(result))


def _dependency_map(state, cards):
    previous,last={},{}
    for card in state.get('catalog',{}).get('videos',[]):
        episode=card.get('episodeId');previous[card['id']]=last.get(episode);last[episode]=card['id']
    return {id:dependencies(state,id,_cards=cards,_previous=previous) for id in cards}


def source_signature(state, id):
    item = state.get("items", {}).get(id, {})
    v = active(item) or {}
    return {"url":v.get("localUrl"), "tail":v.get("lastFrameUrl"), "trim":v.get("trim"),
            "released":review_status(v) in ('legacy','approved'), "reviewed":not item.get("needsReview", False)}


def fingerprint(state, id, *, _cards=None, _dependencies=None):
    cards = catalog(state) if _cards is None else _cards
    if id not in cards:
        return ""
    item = state.get("items", {}).get(id, {})
    source = {"prompt":item.get("prompt", cards[id][1].get("prompt", "")),
              "negativePrompt":item.get('negativePrompt',cards[id][1].get('negativePrompt','')),
              "ratio":item.get('ratioOverride') if item.get('ratioOverride') not in (None,'global') else state.get('settings',{}).get('globalRatio'),
              "duration":item.get('durationOverride') or cards[id][1].get('duration'),
              "refs":item.get("refs", cards[id][1].get("defaultRefs", [])),
              "dependencies":{aid:source_signature(state, aid) for aid in (_dependencies[id] if _dependencies is not None else dependencies(state,id,_cards=cards))}}
    return hashlib.sha256(json.dumps(source, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def mark_impacts(before, after):
    """Called by every state save, so edits from Agent, UI and HTTP share a policy."""
    if not before.get("initialized") or not after.get("catalog"):
        return
    old_cards, cards = catalog(before), catalog(after)
    old_deps, deps = _dependency_map(before,old_cards), _dependency_map(after,cards)
    def current_fingerprint(id):return fingerprint(after,id,_cards=cards,_dependencies=deps)
    changed = set()
    for id in old_cards.keys() | cards.keys():
        old = before.get("items", {}).get(id, {})
        new = after.get("items", {}).get(id, {})
        old_prompt = old.get("prompt", old_cards.get(id, (None,{}))[1].get("prompt"))
        new_prompt = new.get("prompt", cards.get(id, (None,{}))[1].get("prompt"))
        if source_signature(before,id) != source_signature(after,id) or old_prompt != new_prompt:
            changed.add(id)
        if id in cards and id in old_cards and active(old) and active(new) and active(old).get('localUrl')==active(new).get('localUrl') and fingerprint(before,id,_cards=old_cards,_dependencies=old_deps)!=current_fingerprint(id):
            if (active(new).get('review') or {}).get('inputFingerprint')!=current_fingerprint(id):
                new['needsReview']=True;new['impactReasons']=list(dict.fromkeys(new.get('impactReasons',[])+['提示词、参数或参考绑定已变更，请复核当前生成版本']))
                changed.add(id)
        if id in cards and active(new) and old_prompt != new_prompt and active(old) and active(old).get("localUrl") == active(new).get("localUrl"):
            new["needsReview"] = True
            new["impactReasons"] = ["提示词已修改，当前生成版本需要复核"]
    dependents={}
    for id, inputs in deps.items():
        for source in inputs:dependents.setdefault(source,[]).append(id)
    pending=deque(sorted(changed))
    while pending:
        source=pending.popleft()
        for id in dependents.get(source,[]):
            item = after.get("items", {}).get(id, {})
            v = active(item)
            if not v:
                continue
            reasons = [f"依赖 {cards.get(aid,(None,{}))[1].get('name') or cards.get(aid,(None,{}))[1].get('title') or aid} 已变更" for aid in deps[id] if aid in changed]
            if not reasons:
                continue
            # A newly generated version or an explicit review acknowledges its current inputs.
            oldv = active(before.get("items", {}).get(id, {})) or {}
            if v.get("localUrl") != oldv.get("localUrl") or (v.get("review") or {}).get("inputFingerprint") == current_fingerprint(id):
                continue
            item["needsReview"] = True
            item["impactReasons"] = list(dict.fromkeys(item.get("impactReasons", [])+reasons))[:20]
            if id not in changed:
                changed.add(id);pending.append(id)


def pacing(card, item=None):
    item = item or {}
    duration = float(item.get("durationOverride") or card.get("duration") or 5)
    text = director.spoken_text(card.get("dialogue"))
    chinese = len(re.findall(r"[\u3400-\u9fff]",text))
    words = len(re.findall(r"[A-Za-z0-9]+",text))
    estimate = round(chinese/4.5 + words/2.5 + len(re.findall(r"[，。！？；,.!?;]",text))*0.13,2)
    warnings = []
    if estimate > max(0,duration-0.7):
        warnings.append("对白预计超出自然发声时间，请缩短对白或拆镜")
    description = str(card.get("storyQuote") or card.get("summary") or "")
    if len(re.findall(r"然后|接着|随后|同时|紧接着|再(?:次|把|将)|then|after that",description,re.I)) >= 2:
        warnings.append("动作描述可能过密，建议每镜保留一个主要动作")
    v = active(item) or {}
    analysis = v.get("analysis", {})
    if analysis.get("trailingSilence",0) > 1.2:
        warnings.append(f"片尾检测到约 {analysis['trailingSilence']:.1f} 秒静音，可试听后裁切；静音不等于无效画面")
    return {"duration":duration,"dialogueCharacters":chinese,"estimatedSpeechSeconds":estimate,"warnings":warnings,
            "method":"文本估算与静音检测，动作密度为启发式提示"}


def report(state):
    cards=catalog(state);deps=_dependency_map(state,cards)
    rows=[]
    for id,(group,c) in cards.items():
        item=state.get("items",{}).get(id,{})
        v=active(item)
        rows.append({"id":id,"group":group,"title":c.get("name") or c.get("title") or id,
                     "reviewStatus":review_status(v),"needsReview":bool(item.get("needsReview")),
                     "impactReasons":item.get("impactReasons",[]),"dependencies":deps[id],
                     "pacing":pacing(c,item) if group=="videos" else None})
    return {"items":rows,"direction":director.report(state),"reviewMode":state.get("settings",{}).get("reviewMode","manual"),
            "pending":sum(r["reviewStatus"]=="pending" for r in rows),
            "affected":sum(r["needsReview"] for r in rows)}


def update(store,payload):
    with store.workspace_lock,store.lock:
        state=store.load()
        store._check_revision(state,payload.get("revision"))
        action=payload.get("action")
        cards=catalog(state)
        if action=="mode":
            if payload.get("mode") not in ("manual","auto"):
                raise ValueError("审核模式无效")
            state.setdefault("settings",{})["reviewMode"]=payload["mode"]
        elif action in ("review","trim","variant","subtitles"):
            id=payload.get("cardId")
            if id not in cards:
                raise ValueError("素材不属于当前项目")
            group,c=cards[id]
            item=state.setdefault("items",{}).setdefault(id,{"versions":[],"refs":[]})
            if action=="variant":
                if group=="videos":raise ValueError("镜头不能建立角色造型")
                name=payload.get("name");prompt=payload.get("prompt") or item.get("prompt") or c.get("prompt")
                if not isinstance(name,str) or not name.strip() or len(name)>100 or not isinstance(prompt,str) or not prompt.strip() or len(prompt)>30000:
                    raise ValueError("请填写造型/状态名称和有效提示词")
                variant=copy.deepcopy(c);variant.update(id=group+"_"+uuid.uuid4().hex[:16],name=name.strip(),title=name.strip(),
                    code="VAR-"+uuid.uuid4().hex[:6].upper(),baseAssetId=c.get("baseAssetId") or id,variantName=name.strip(),prompt=prompt)
                state["catalog"][group].append(variant)
                state["items"][variant["id"]]={"prompt":prompt,"versions":[],"refs":[],"activeIndex":-1,"seed":-1}
                for ep in (state.get("production") or {}).get("episodes",[]):
                    if payload.get("episodeId")==ep["id"]:ep.setdefault("assetIds",[]).append(variant["id"])
            else:
                versions=item.get("versions",[]);index=payload.get("index",item.get("activeIndex",len(versions)-1))
                if index==-1 and versions:index=len(versions)-1
                if type(index) is not int or not 0<=index<len(versions):raise ValueError("请选择有效生成版本")
                v=versions[index]
                if payload.get("versionUrl") and payload["versionUrl"]!=v.get("localUrl"):
                    raise StateConflict("生成版本已变更，请重新打开审核")
                if action=="review":
                    status=payload.get("status")
                    if status not in ("approved","pending","needs_redo"):raise ValueError("审核状态无效")
                    if status=="approved" and not v.get("localUrl"):raise ValueError("此版本没有可用媒体")
                    note=payload.get("note","")
                    if not isinstance(note,str) or len(note)>2000:raise ValueError("审核备注过长")
                    if v is active(item):
                        item.pop("needsReview",None);item.pop("impactReasons",None)
                    v["review"]={"status":status,"method":"manual","note":note,"at":now(),"inputFingerprint":fingerprint(state,id)}
                elif action=="subtitles":
                    if group!="videos":raise ValueError('仅视频可以校准字幕')
                    from . import subtitle_timing
                    duration=float((v.get('media') or {}).get('duration') or item.get('durationOverride') or c.get('duration') or 5)
                    v['subtitleCues']=subtitle_timing.parse_srt(payload.get('srt'),duration)
                    v['subtitleTiming']={'method':'manual-or-imported-srt','at':now()}
                else:
                    if group!="videos":raise ValueError("仅视频可以裁切")
                    start,end=payload.get("in"),payload.get("out")
                    duration=float((v.get("media") or {}).get("duration") or item.get("durationOverride") or c.get("duration") or 5)
                    if type(start) not in (int,float) or type(end) not in (int,float) or not math.isfinite(start+end) or not 0<=start<end<=duration+0.05:
                        raise ValueError("裁切区间必须位于实际视频时长内")
                    v["trim"]={"in":round(start,3),"out":round(end,3)}
                    v["review"]={"status":"pending","method":"trim","at":now()}
        elif action=="review-batch":
            ids=payload.get("cardIds")
            if not isinstance(ids,list) or not 1<=len(ids)<=300 or any(not isinstance(i,str) for i in ids):
                raise ValueError("请选择要批量通过的素材")
            approved,skipped=[],[]
            for id in ids:
                if id not in cards:
                    raise ValueError("素材不属于当前项目")
                item=state.setdefault("items",{}).setdefault(id,{"versions":[],"refs":[]})
                v=active(item)
                if not v or not v.get("localUrl"):
                    skipped.append({"id":id,"reason":"尚未生成"});continue
                if review_status(v)!="pending":
                    if review_status(v) in ("approved","legacy"):continue
                    skipped.append({"id":id,"reason":"已标记需重做，请单独处理"});continue
                if item.get("needsReview"):
                    skipped.append({"id":id,"reason":"修改后需要单独复核"});continue
                v["review"]={"status":"approved","method":"manual-batch","note":str(payload.get("note",""))[:2000],"at":now(),"inputFingerprint":fingerprint(state,id)}
                approved.append(id)
            batch_result={"approved":approved,"skipped":skipped}
        else:raise ValueError("未知制作审核操作")
        saved=store.save(state)
        result={"state":saved,"quality":report(saved)}
        if action=="review-batch":result.update(batch_result)
        return result
