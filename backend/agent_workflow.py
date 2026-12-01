"""User-confirmed requirements, actual edit previews and resumable batch manifests."""
import copy
import difflib
import json
import uuid
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat()


def requirements(value):
    if not isinstance(value, list) or len(value) > 50:
        raise ValueError('最多保存50条已确认要求')
    result=[]
    for text in value:
        if not isinstance(text,str) or not text.strip() or len(text)>500:
            raise ValueError('每条要求需填写1–500字')
        if text.strip() not in result:result.append(text.strip())
    if sum(map(len,result))>12000:raise ValueError('项目要求总计不能超过12000字')
    return result


def memory(state):
    return requirements((state.get('agentMemory') or {}).get('requirements',[]))


def save_memory(store,payload):
    with store.workspace_lock,store.lock:
        state=store.load();store._check_revision(state,payload.get('revision'))
        state['agentMemory']={'requirements':requirements(payload.get('requirements')),'updatedAt':now(),'source':'user'}
        return {'state':store.save(state)}


def apply_memory(state,action):
    rows=memory(state)
    if action['type']=='memory.add':
        text=action.get('text')
        rows=requirements(rows+[text])
    else:
        text=action.get('text')
        if not isinstance(text,str) or text not in rows:raise ValueError('要移除的已确认要求不存在')
        rows.remove(text)
    state['agentMemory']={'requirements':rows,'updatedAt':now(),'source':'user-confirmed-plan'}


def _text(value):
    return value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,indent=2)


def field(key,before,after):
    before,after=_text(before),_text(after)
    delta='\n'.join(difflib.unified_diff(before.splitlines(),after.splitlines(),fromfile='修改前',tofile='修改后',n=2))
    return {'key':key,'before':before[:4000],'after':after[:4000],'diff':delta[:12000],
            'beforeCharacters':len(before),'afterCharacters':len(after),
            'truncated':len(before)>4000 or len(after)>4000 or len(delta)>12000}


def _card(state,id):
    return next((c for g in ('characters','scenes','props','videos') for c in state['catalog'][g] if c['id']==id),{})


def _values(state,a):
    kind=a['type'];id=a.get('id')
    if kind=='project.update':return state['catalog']['project']
    if kind=='story.update':return {**state.get('storySections',{}),'body':state.get('script','')}
    if kind in ('script.set','script.append'):return {'body':state.get('script','')}
    if kind.startswith('memory.'):return {'requirements':memory(state)}
    if kind=='settings.update':return state.get('settings',{})
    if kind=='episode.update':return next((ep for ep in (state.get('production') or {}).get('episodes',[]) if ep['id']==id),{})
    card=_card(state,id);item=state.get('items',{}).get(id,{})
    if kind.startswith('card.'):return {**card,**{k:item[k] for k in ('prompt','negativePrompt') if k in item}}
    if kind=='refs.set':return {'refs':item.get('refs',[{'assetId':id} for id in card.get('defaultRefs',[])]),'chainPrevious':item.get('autoUsePrevLastFrame',card.get('defaultChainPrev',False))}
    if kind=='version.select':return {'activeIndex':item.get('activeIndex',len(item.get('versions',[]))-1)}
    if kind=='review.set':
        versions=item.get('versions',[]);index=a.get('index',item.get('activeIndex',len(versions)-1))
        if index==-1 and versions:index=len(versions)-1
        return {'review':versions[index].get('review',{'status':'legacy'})} if type(index) is int and 0<=index<len(versions) else {}
    return {}


def preview(state,actions,edit):
    simulated=copy.deepcopy(state);result=[];deferred=False
    for index,a in enumerate(actions):
        before=copy.deepcopy(_values(simulated,a));target=_card(simulated,a.get('id'))
        title=target.get('name') or target.get('title') or a.get('id') or '当前项目'
        entry={'actionIndex':index,'type':a['type'],'target':title,'fields':[],'deferred':deferred}
        try:
            changed=edit(simulated,a)
        except (ValueError,KeyError,IndexError):
            changed=False;entry['deferred']=True
        if changed:
            after=_values(simulated,a)
            if a['type']=='card.remove':after={}
            keys=set((a.get('fields') or {}).keys()) if a.get('fields') else before.keys()|after.keys()
            entry['fields']=[field(k,before.get(k,''),after.get(k,'')) for k in sorted(keys) if before.get(k)!=after.get(k)]
        else:
            entry['instruction']=dict(a)
        if a['type'].startswith(('production.','render.')) or a['type']=='delivery.start':deferred=True
        if a.get('id'):
            from .production_quality import dependencies
            entry['affected']=[{'id':c['id'],'title':c.get('title') or c['id']} for c in state['catalog']['videos'] if a['id'] in dependencies(state,c['id'])][:100]
        result.append(entry)
    return result


def batch(state,value,actions,previous=None):
    if value is None:return None
    if not isinstance(value,dict) or set(value)-{'title','cardIds','episodeIds','nextInstruction'}:
        raise ValueError('批量任务范围格式无效')
    title=value.get('title');instruction=value.get('nextInstruction','继续处理剩余项目，不重复已完成修改')
    if not isinstance(title,str) or not 1<=len(title.strip())<=200 or not isinstance(instruction,str) or len(instruction)>2000:
        raise ValueError('请提供有效的批量任务名称与续作说明')
    targets=[]
    for key,kind,limit in (('cardIds','card',500),('episodeIds','episode',60)):
        ids=value.get(key,[])
        if not isinstance(ids,list) or len(ids)>limit or any(not isinstance(id,str) for id in ids):raise ValueError('批量任务范围无效')
        for id in dict.fromkeys(ids):
            target=_card(state,id) if kind=='card' else next((ep for ep in (state.get('production') or {}).get('episodes',[]) if ep['id']==id),None)
            if not target and previous and kind+':'+id in previous['completed']:
                target=next((t for t in previous['targets'] if t['kind']==kind and t['id']==id),None)
            if not target:raise ValueError('批量任务只能引用本项目已有的素材或分集')
            targets.append({'kind':kind,'id':id,'title':target.get('name') or target.get('title') or id})
    if not targets:raise ValueError('批量任务需要明确素材或分集范围')
    if previous and {(t['kind'],t['id']) for t in targets}!={(t['kind'],t['id']) for t in previous['targets']}:
        raise ValueError('续作不能更换原任务范围，请单独提出新的批量任务')
    work=copy.deepcopy(previous) if previous else {'id':'work_'+uuid.uuid4().hex,'targets':targets,'completed':[],'version':0}
    work.update(title=title.strip(),nextInstruction=instruction)
    if previous:
        completed=set(previous['completed'])
        scope={t['kind']+':'+t['id'] for t in previous['targets']}
        for a in actions:
            key=target_key(a)
            if key and key in completed:raise ValueError('续作计划重复修改了已完成项目，请只处理剩余项')
            if key and key not in scope:raise ValueError('续作修改超出原批量任务范围')
    return work


def target_key(action):
    kind=action['type']
    if kind in ('card.update','card.remove','refs.set','version.select'):return 'card:'+str(action.get('id'))
    if kind=='episode.update':return 'episode:'+str(action.get('id'))
    return None


def advance(state,work,actions,plan_id,status):
    work=copy.deepcopy(work)
    targets={t['kind']+':'+t['id'] for t in work['targets']}
    done=set(work.get('completed',[]))
    done.update(key for a in actions if (key:=target_key(a)) in targets)
    work['completed']=sorted(done)
    work.update(version=work.get('version',0)+1,lastPlanId=plan_id,updatedAt=now())
    work['status']='complete' if done>=targets else 'ready' if status=='complete' else status
    state['agentWork']=work
    return work
