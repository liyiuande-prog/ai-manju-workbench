"""Bounded, page-scoped AI indexes with explicit project-wide retrieval."""
import json

from . import agent_workflow, director, production_quality, story_sections, style_presets

GROUPS = ('characters', 'scenes', 'props', 'videos')


def version_entry(version):
    result={k:str(version[k])[:400] for k in ('localUrl','lastFrameUrl','createdAt') if k in version}
    review=version.get('review') or {}
    result['review']={k:str(review[k])[:300] for k in ('status','method','note') if k in review}
    if version.get('trim'):result['trim']=version['trim']
    result['media']={k:v for k,v in (version.get('media') or {}).items() if k in ('duration','width','height','fps','hasAudio','bytes') and isinstance(v,(int,float,bool))}
    return result


def rows(state):
    return [(group, card) for group in GROUPS for card in state['catalog'][group]]


def entry(group, card, detail=False):
    keys = ('id', 'code', 'name', 'title', 'episodeId')
    result = {k: str(card[k])[:200] for k in keys if k in card}
    result['group'] = group
    if detail:
        for key in ('summary', 'storyQuote', 'dialogue', 'speaker', 'act', 'directorNote', 'performance', 'shotSize', 'transition'):
            if key in card:result[key] = str(card[key])[:500]
        for key in ('duration', 'editSeconds', 'defaultRefs', 'defaultChainPrev', 'isEnding'):
            if key in card:result[key] = card[key]
    return result


def index(state, action):
    group, episode = action.get('group'), action.get('episodeId')
    query, start, limit = action.get('query', ''), action.get('start', 0), action.get('limit', 40)
    if group not in (None, *GROUPS) or not isinstance(query, str) or len(query) > 200:
        raise ValueError('索引检索条件无效')
    if type(start) is not int or start < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('索引分页范围无效')
    if episode and not any(e['id'] == episode for e in (state.get('production') or {}).get('episodes', [])):
        raise ValueError('检索集数不属于当前项目')
    matches = [(g, c) for g, c in rows(state) if (not group or g == group) and
               (not episode or c.get('episodeId') == episode) and
               (not query or query.casefold() in ' '.join(str(c.get(k, '')) for k in ('id', 'code', 'name', 'title', 'summary', 'storyQuote')).casefold())]
    end = min(len(matches), start + limit)
    return {'type': 'project_index', 'total': len(matches), 'start': start, 'nextStart': end if end < len(matches) else None,
            'cards': [entry(g, c) for g, c in matches[start:end]]}


def versions(state, id, start=0, limit=20):
    if not any(c['id'] == id for _, c in rows(state)):raise ValueError('素材不属于当前项目')
    if type(start) is not int or start < 0 or type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('版本分页范围无效')
    item = state.get('items', {}).get(id, {});values = item.get('versions', [])
    keys = ('localUrl', 'lastFrameUrl', 'createdAt', 'review', 'trim', 'media')
    return {'type': 'versions', 'id': id, 'total': len(values), 'activeIndex': item.get('activeIndex', -1),
            'nextStart': start + limit if start + limit < len(values) else None,
            'versions': [{'index': i, **{k: v[k] for k in keys if k in v}} for i, v in enumerate(values[start:start+limit], start)]}


def build(state, current_page=None):
    if not state.get('catalog'):raise ValueError('请先打开并保存一个项目')
    page = dict(current_page or {});page['selectedCardIds']=page.get('selectedCardIds',[])[:40]
    if 'selectedCards' in page:page['selectedCards']=[{k:str(v)[:200] for k,v in c.items() if k in ('id','name','title','code','group')} for c in page['selectedCards'][:40]]
    all_rows = rows(state);by_id = {c['id']: (g, c) for g, c in all_rows}
    selected = page.get('selectedObject') or {};episode = page.get('episodeId');group = page.get('page')
    priority = [selected.get('id'), *page.get('selectedCardIds', [])[:40]]
    if episode:priority += [c['id'] for g, c in all_rows if g == 'videos' and c.get('episodeId') == episode]
    elif group in GROUPS:priority += [c['id'] for g, c in all_rows if g == group]
    if not any(priority):priority = [c['id'] for _, c in all_rows]
    # Reference assets are loaded with the current shots; any omitted rows remain retrievable.
    for id in list(priority[:60]):
        if id in by_id:priority += production_quality.dependencies(state, id)
    chosen = [];budget = 0;indexed = {g: [] for g in GROUPS};items = {}
    for id in dict.fromkeys(priority):
        if id not in by_id or len(chosen) >= 80:continue
        g, card = by_id[id];row = entry(g, card, True);item = state.get('items', {}).get(id, {})
        prompt = item.get('prompt', card.get('prompt', ''));row.update(promptPreview=prompt[:350], promptCharacters=len(prompt))
        size = len(json.dumps(row, ensure_ascii=False))
        if budget + size > 38000:continue
        budget += size;chosen.append(id);indexed[g].append(row)
        values = item.get('versions', []);active = item.get('activeIndex', len(values)-1)
        if active == -1 and values:active = len(values)-1
        wanted = {active}
        if selected.get('id') == id:wanted.add(selected.get('versionIndex', -1))
        keys = ('localUrl', 'lastFrameUrl', 'createdAt', 'review', 'trim', 'media')
        items[id] = {'activeIndex': active, 'versionCount': len(values), 'needsReview': item.get('needsReview', False),
                     'lastError':str(item.get('lastError',''))[:600], 'impactReasons':[str(r)[:200] for r in item.get('impactReasons',[])[:4]],
                     'autoUsePrevLastFrame':item.get('autoUsePrevLastFrame',card.get('defaultChainPrev',False)),
                     'refs': item.get('refs', card.get('defaultRefs', [])),
                     'versions': [{'index': i, **version_entry(values[i])} for i in sorted(wanted) if 0 <= i < len(values)]}
    project = state['catalog']['project'];indexed['project'] = {k: str(project[k])[:2000] for k in ('id', 'title', 'summary', 'styleName', 'era', 'customStyleNote') if k in project}
    prod = state.get('production') or {};eps = prod.get('episodes', [])
    compact_eps = [{k: (v[:500] if isinstance(v, str) else v) for k, v in e.items() if k in ('id', 'number', 'title', 'synopsis', 'prepared', 'durationSeconds', 'startSegment', 'endSegment', 'startChar', 'endChar')} for e in eps[:60]]
    ratio = state.get('settings', {}).get('globalRatio') or project.get('defaultRatio', '16:9')
    preset = style_presets.resolve_preset(project.get('styleName'), ratio=ratio, custom_note=project.get('customStyleNote', ''))
    scoped = {**state, 'catalog': {**state['catalog'], **{g: [c for c in state['catalog'][g] if c['id'] in chosen] for g in GROUPS}}}
    value = {'project': indexed, 'items': items, 'currentPage': page,
             'indexSummary': {'counts': {g: len(state['catalog'][g]) for g in GROUPS}, 'loaded': len(chosen), 'total': len(all_rows), 'omitted': len(all_rows)-len(chosen)},
             'contextCoverage': '仅加载当前范围内的部分索引；未加载不等于不存在。使用 read.index 分页或按名称/集数检索全项目，read.cards 读取全文，read.versions 获取历史版本。版本列表的 index 为真实版本索引。',
             'scriptPreview': state.get('script', '')[:4000], 'scriptCharacters': len(state.get('script', '')),
             'storyDocuments': {k: {'preview': v[:3000] if k != 'body' else '', 'characters': len(v)} for k, v in story_sections.values(state).items()},
             'production': {'confirmed': prod.get('confirmed'), 'stage': prod.get('stage'), 'episodes': compact_eps, 'episodeCount': len(eps)},
             'confirmedRequirements': agent_workflow.memory(state), 'activeBatch': state.get('agentWork'),
             'activeStylePreset': {'id': preset['id'], 'name': preset['name']}, 'settings': {'globalRatio': ratio},
             'queue': [{'cardId': q.get('cardId'), 'status': q.get('status')} for q in state.get('batchQueue', [])[:40]],
             'runningJobs': {k: {'status': v.get('status')} for k, v in list(state.get('runningJobs', {}).items())[:40]},
             'directionChecks': {},
             'history': [{'input': str(h.get('input', ''))[:1200], 'reply': str(h.get('content', ''))[:2500], 'status': h.get('status')} for h in state.get('agentHistory', [])[:4]][::-1]}
    checks=director.report(scoped)
    value['directionChecks']={k:checks[k] for k in ('version','errors','warnings')}
    value['directionChecks']['scope']='仅当前已加载的镜头；使用read.direction读取指定分集的完整检查。'
    value['directionChecks']['shots']=[{'id':r['id'],'findings':[{k:str(v)[:250] for k,v in f.items()} for f in r['findings'][:4]]} for r in checks['shots'][:12]]
    # A very large work manifest is indexed explicitly rather than repeated in every model call.
    if value['activeBatch']:
        work = value['activeBatch'];done = set(work.get('completed', []))
        value['activeBatch'] = {k: work.get(k) for k in ('id', 'title', 'status', 'version', 'nextInstruction')}
        remaining = [t for t in work.get('targets', []) if t['kind']+':'+t['id'] not in done]
        value['activeBatch'].update(remaining=[{k:str(v)[:200] for k,v in t.items()} for t in remaining[:40]], remainingCount=len(remaining), completedCount=len(done), scopeIsSaved=True)
    return json.dumps(value, ensure_ascii=False)
