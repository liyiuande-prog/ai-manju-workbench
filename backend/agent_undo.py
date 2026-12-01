"""Conflict-checked inverse edits: preserve unrelated work and generated media."""
import copy
from datetime import datetime, timezone

from . import agent_workflow, production, task_store
from .project_store import StateConflict

SUPPORTED = {'project.update', 'story.update', 'script.set', 'script.append', 'card.update',
             'refs.set', 'settings.update', 'episode.update', 'memory.add', 'memory.remove', 'navigate'}


def slot(state, path):
    value = state
    for key in path:
        if isinstance(key, str) and key.startswith('@'):
            if not isinstance(value, list):return {'exists': False}
            value = next((v for v in value if v.get('id') == key[1:]), None)
            if value is None:return {'exists': False}
        else:
            if not isinstance(value, dict) or key not in value:return {'exists': False}
            value = value[key]
    return {'exists': True, 'value': copy.deepcopy(value)}


def assign(state, path, value):
    parent = state
    for key in path[:-1]:
        if key.startswith('@'):
            parent = next(v for v in parent if v.get('id') == key[1:])
        else:
            parent = parent.setdefault(key, {})
    if value['exists']:parent[path[-1]] = copy.deepcopy(value['value'])
    else:parent.pop(path[-1], None)


def record(store, plan_id, before, after, actions):
    if any(a['type'] not in SUPPORTED for a in actions):return False
    paths = []
    for action in actions:
        kind = action['type'];fields = action.get('fields', {})
        if kind == 'project.update':
            paths += [['catalog', 'project', k] for k in fields]
            if 'styleName' in fields:paths.append(['catalog','project','stylePresetId'])
        elif kind == 'story.update':paths += [['script'] if k == 'body' else ['storySections', k] for k in fields]
        elif kind in ('script.set', 'script.append'):paths.append(['script'])
        elif kind.startswith('memory.'):paths.append(['agentMemory', 'requirements'])
        elif kind == 'settings.update':paths += [['settings', k] for k in fields]
        elif kind == 'episode.update':paths += [['production', 'episodes', '@'+action['id'], k] for k in fields]
        elif kind == 'refs.set':
            paths += [['items', action['id'], k] for k in ('refs', 'autoUsePrevLastFrame')]
            paths += [['catalog','videos','@'+action['id'],k] for k in ('defaultRefs','defaultChainPrev')]
            video=next(c for c in before['catalog']['videos'] if c['id']==action['id'])
            if video.get('episodeId'):paths.append(['production','episodes','@'+video['episodeId'],'assetIds'])
        elif kind == 'card.update':
            group = next(g for g in ('characters', 'scenes', 'props', 'videos') if any(c['id'] == action['id'] for c in before['catalog'][g]))
            keys=set(fields)
            if 'name' in fields:keys.add('title')
            if 'summary' in fields and group=='videos':keys.add('storyQuote')
            paths += [['catalog', group, '@'+action['id'], k] for k in keys]
            paths += [['items', action['id'], k] for k in fields if k in ('prompt', 'negativePrompt')]
    patches = []
    for path in dict.fromkeys(tuple(p) for p in paths):
        old, new = slot(before, path), slot(after, path)
        if old != new:patches.append({'path': list(path), 'before': old, 'after': new})
    if not patches:return False
    task_store.write(store, 'checkpoint_undo_'+plan_id, {'status': 'ready', 'planId': plan_id, 'patches': patches})
    return True


def prepare(store, plan_id):
    state = store.load()
    journal = task_store.read(store, 'checkpoint_undo_'+str(plan_id))
    if not journal or journal.get('planId') != plan_id:raise ValueError('此计划没有可撤销的内容记录')
    record = next((h for h in state.get('agentHistory', []) if h.get('planId') == plan_id), None)
    if not record:raise ValueError('原计划已退出近期历史，请使用项目备份核对恢复')
    if journal.get('status') == 'undone' or record.get('status') == 'undone':return state, journal, record, []
    production.ensure_idle(state)
    conflicts = [p for p in journal['patches'] if slot(state, p['path']) != p['after']]
    if conflicts:raise StateConflict('这些内容在执行后又被修改，不能直接撤销覆盖；请保留当前编辑并重新规划：' + '、'.join('/'.join(p['path']) for p in conflicts[:4]))
    if any(p['path'] == ['script'] for p in journal['patches']) and any(e.get('prepared') for e in (state.get('production') or {}).get('episodes', [])):
        raise StateConflict('正文已用于分镜制作，请先核对已有分集，不能直接撤销正文')
    fields = []
    labels={'script':'剧本正文','settings':'故事设定','outline':'分集大纲','requirements':'已确认要求','title':'标题','name':'名称','summary':'简介','storyQuote':'剧情说明','prompt':'提示词','negativePrompt':'反向提示词','refs':'参考图绑定','defaultRefs':'默认参考图','autoUsePrevLastFrame':'前镜衔接','defaultChainPrev':'默认前镜衔接','assetIds':'本集素材范围','globalRatio':'画幅','styleName':'视觉风格','stylePresetId':'风格模板','era':'时代背景','customStyleNote':'自定义风格要求','synopsis':'本集梗概','hook':'收尾悬念','dialogue':'对白','speaker':'说话人','directorNote':'镜头用途','performance':'表演','shotSize':'景别','transition':'转场','act':'幕次','beatId':'剧情节拍'}
    for patch in journal['patches']:
        field=agent_workflow.field('/'.join(patch['path']),patch['after'].get('value',''),patch['before'].get('value',''))
        field['label']=labels.get(patch['path'][-1],'内容')
        id=patch['path'][2].lstrip('@') if len(patch['path'])>2 else None
        if patch['path'][0]=='items':id=patch['path'][1]
        target=next((c for g in ('characters','scenes','props','videos') for c in state['catalog'][g] if c['id']==id),None)
        if target:field['label']=(target.get('name') or target.get('title') or id)+' · '+field['label']
        fields.append(field)
    return state, journal, record, fields


def preview(store, payload):
    with store.workspace_lock, store.lock:
        state, journal, record, fields = prepare(store, payload.get('planId'))
        return {'revision': state['_revision'], 'planId': payload.get('planId'), 'alreadyUndone': not fields,
                'preview': {'target': '撤销本次内容修改', 'fields': fields},
                'note': '仅还原这些字段，保留其他编辑及生成媒体；相关分集或镜头可能需要重新检查。'}


def undo(store, payload):
    with store.workspace_lock, store.lock:
        state, journal, record, fields = prepare(store, payload.get('planId'))
        if not fields:return {'state': state, 'message': '本次内容修改已撤销'}
        store._check_revision(state, payload.get('revision'))
        for patch in journal['patches']:assign(state, patch['path'], patch['before'])
        if any(p['path'][:1] == ['agentMemory'] for p in journal['patches']):
            state['agentMemory'].update(updatedAt=datetime.now(timezone.utc).isoformat(), source='undo')
        record.update(status='undone', undoAvailable=False, execution={'message': '本次内容修改已撤销，其他编辑和媒体保留'})
        work=state.get('agentWork');batch=record.get('batch')
        if work and batch and work.get('id')==batch.get('id'):
            targets=set()
            for patch in journal['patches']:
                path=patch['path']
                if len(path)>2 and path[0]=='catalog' and path[2].startswith('@'):targets.add('card:'+path[2][1:])
                if len(path)>2 and path[:2]==['production','episodes']:targets.add('episode:'+path[2][1:])
            work['completed']=[key for key in work.get('completed',[]) if key not in targets]
            work.update(version=work.get('version',0)+1,status='ready',lastUndoPlanId=payload['planId'])
        saved = store.save(state, manage_work=True)
        journal['status'] = 'undone';task_store.write(store, 'checkpoint_undo_'+payload['planId'], journal)
        return {'state': saved, 'message': '本次内容修改已撤销；请检查受影响的分集或镜头'}
