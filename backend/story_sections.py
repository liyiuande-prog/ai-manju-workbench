"""Editable story documents; references are optional and never copied into new projects."""
import hashlib
from pathlib import Path
import re

LIMITS={'settings':50000,'outline':200000,'body':1000000}
LABELS={'settings':'故事设定','outline':'分集大纲','body':'剧本正文'}
from .paths import RESOURCES_DIR
from .agent_workflow import memory

TEMPLATE_PATH=RESOURCES_DIR/'templates'/'default-script.txt'


def split(text):
    matches=list(re.finditer(r'(?m)^[ \t]*(?:#{1,6}[ \t]+)?(故事设定|分集大纲|剧本正文)[ \t]*[：:][ \t]*\r?$',text))
    selected=[];cursor=-1
    for label in LABELS.values():
        match=next((m for m in matches if m[1]==label and m.start()>cursor),None)
        if match is None:return None
        selected.append(match);cursor=match.start()
    matches=selected
    return {key:text[m.end():matches[i+1].start() if i+1<len(matches) else len(text)].strip()
            for i,(key,m) in enumerate(zip(LABELS,matches))}


def values(state):
    sections=state.get('storySections') or {}
    return {'settings':sections.get('settings',''),'outline':sections.get('outline',''),'body':state.get('script','')}


def template(store=None):
    # Keep explicit reads of legacy project references working. A deleted
    # reference stays deleted; never substitute the bundled example story.
    text='故事设定：\n题材、人物目标、关系、核心冲突与世界规则。\n\n分集大纲：\n每集的事件推进、转折与收尾。\n\n剧本正文：\n按场景记录时间地点、人物、可见动作与自然对白。\n'
    kind='screenplay-structure-v1'
    filename='创作结构说明.txt'
    if store is not None:
        candidate=store.root/'source'/'剧本.txt'
        if candidate.exists():
            from .workspace_store import safe_path
            safe_path(candidate,store.root)
            if candidate.stat().st_size>100000:raise ValueError('参考剧本超过允许大小')
            text=candidate.read_text(encoding='utf-8-sig')
            kind='default-screenplay-v1'
            filename='剧本.txt'
    sections=split(text)
    if not sections:raise ValueError('内置剧本模板结构无效')
    return {'id':kind,'filename':filename,'sha256':hashlib.sha256(text.encode()).hexdigest(),
            'text':text,'sections':sections,'usage':'参考资料可选，不是创作前提；不默认照搬示例人物、剧情、题材或集数。缺少参考时根据用户要求原创，不恢复已删除的示例。'}


def validate(value):
    if not isinstance(value,dict) or set(value)-{'settings','outline'}:raise ValueError('故事文档格式无效')
    for key,text in value.items():
        if not isinstance(text,str) or len(text)>LIMITS[key]:raise ValueError(LABELS[key]+'过长或格式无效')


def update(state, fields):
    if not isinstance(fields,dict) or not fields or set(fields)-set(LIMITS):raise ValueError('故事修改字段无效')
    for key,text in fields.items():
        if not isinstance(text,str) or len(text)>LIMITS[key]:raise ValueError(LABELS[key]+'过长或格式无效')
    prepared=any(e.get('prepared') for e in (state.get('production') or {}).get('episodes',[]))
    if 'body' in fields and fields['body']!=state.get('script','') and prepared:raise ValueError('已有分集完成准备，不能整篇替换正文；请新建项目采用另一版故事')
    before=values(state)
    for key,text in fields.items():
        if key=='body':state['script']=text
        else:state.setdefault('storySections',{})[key]=text
    if any(before[k]!=v for k,v in fields.items()):invalidate(state,prepared)


def invalidate(state, prepared=None):
    p=state.get('production')
    if not p:return
    if prepared is None:prepared=any(e.get('prepared') for e in p.get('episodes',[]))
    if prepared:
        p['storyContextNeedsReview']=True
    else:
        p.update(episodes=[],confirmed=False,stage='source')
    if p.get('source'):
        p['source'].update(characters=len(state.get('script','')),workingSha256=hashlib.sha256(state.get('script','').encode()).hexdigest())


def synchronize(before, after):
    """Preserve documents from older clients and invalidate outdated unprepared plans."""
    if 'storySections' not in after and 'storySections' in before:after['storySections']=before['storySections']
    if 'storyTemplate' not in after and 'storyTemplate' in before:after['storyTemplate']=before['storyTemplate']
    if not before.get('initialized'):return
    if values(before)!=values(after):invalidate(after)


def import_text(state,text,preserve=False):
    sections=split(text)
    if sections is None:
        sections=values(state) if preserve else {'settings':'','outline':'','body':''}
        sections['body']=text
    if not sections['body'].strip():raise ValueError('剧本正文为空，请补充正文后再分集')
    state['storySections']={k:sections[k] for k in ('settings','outline')}
    state['script']=sections['body']
    return state['script']


def context(state):
    v=values(state)
    return {'settings':v['settings'],'outline':v['outline'],'confirmedRequirements':memory(state),
            'instruction':'故事设定与分集大纲作为人物、世界观与剧情结构约束；原文段落只来自剧本正文，不把设定和大纲重复拍摄。'}
