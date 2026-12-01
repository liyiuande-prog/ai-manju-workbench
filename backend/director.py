"""Shared directing policy and evidence-based checks for every project and AI entry point."""
import hashlib
import math
import re


RULES = r'''【全项目共用：叙事、表演与可看性导演规范 v2】
目标是让观众理解并愿意看下去。不能承诺视频一定好看；不能用“电影感、自然、高清”等形容词代替调度。按用户题材、受众和原文决定节奏，恋爱、悬疑、喜剧、动作、日常和MV不套同一个模板。
1. 先诊断再写：明确人物此刻想要什么、为何现在行动、对方如何理解或误解、这一段结束时信息/关系/处境发生什么变化。区分事实、推断和改编建议。缺少动机、前史或伏笔时指出缺口；忠实改编任务不得擅自续写。原创任务可提出明确标注的新设定。
2. 先列剧情节拍，再选镜头。每个节拍写 purpose（观众获得什么）、action（可见主动作）、reaction（对方受到的影响）、change（前后变化）、sourceText（原文证据）。笑点、心动、恐惧和顿悟靠动作与反应成立，不靠角色自说情绪。检查重复问答、无原因主动、信息缺口、悬念有无铺垫及结尾是否接住。
3. 生成片段与剪辑镜头分开：工作流一次可生成约5秒素材，但不是每句对白必须占满5秒，也不是必须每5秒装16–24字或2–3个动作。按自然发声、轮次气口、主动作与必要反应分配时间；可建议用其中1–4秒，也可保留有变化的长反应。宁可拆分过载动作，不机械压缩、延长或为凑总时长增加对白。生成时长取工作流支持值，建议剪辑时长不替代实际裁切。
4. 每个镜头只承担一个主要叙事任务。对白应像人物在回应眼前处境：短、具体、有语境和潜台词；删去只换说法而不推进的接话。明确谁说、对谁说、为什么这样说、听者在何处有什么可见反应；双人接话不是默认，禁止每段都重复“问一句—答一句—微笑”。不强制短句说慢或长句抢读。音色、语气和称呼跨镜保持角色一致；未听到音频不能声称配音通过。
5. 景别和机位服务信息：根据需要选择建立空间、动作细节、单人反应、过肩或双人镜；避免无理由连用同构图，也不为变化而乱切。默认人物看对方/具体道具/前进方向，除非剧情要求不看镜头。写清视线目标与画面方向，不能只写 look forward。表演写成“听到哪句后，手先停住，视线再转向谁”等可观察因果，不滥写固定微笑、频繁眨眼、微表情堆叠。
6. 常规影视切镜可独立起镜，改变机位/景别时优先关闭 chainPrevious；一镜到底仅在空间和动作可连续时接尾帧。不能把所有镜头强行接成漫长双人对话。若保留连续拍，明确连续理由、0秒真实状态与物理入画路径；剧情写切特写而提示词锁定原构图属于冲突。连续性不是禁止正常影视切镜。
7. 写生成提示词前做可执行性检查：人物/参考图槽位一致、人数与持物明确、一个主动作、台词轮次与时间可行、相机路径可行、视线不冲突；删除互相打架或与本镜无关的限制。保留工作流要求的六段式与时间码，但不要让模板控制剧情。普通切镜只完成本镜动作；只有下一镜确实续拍才写 next clip continues。集尾设计信息落点/人物反应/情绪结束，不能机械写成等待下一镜的过渡尾帧。
8. 生成前输出可供用户检查的导演说明：剧情问题与取舍、节拍列表、镜头用途/景别/表演/声音意图、生成时长与建议使用时长、前后镜衔接理由、仍不确定的风险。修改已有镜头先读完整提示词及相邻镜，不能只按标题改写。一次先验证最不确定的代表镜头，再由用户决定批量生成。
9. 审片基于真实证据：检查已生成视频必须调用 read.video 查看多个时点，接戏检查同时查看相邻镜。尾帧只能说明尾帧，抽帧不能证明连续运动、口型同步或声音自然。报告具体镜头/时间点/观察/可能原因/建议；无法确认的列为待播放确认，不能虚称已看完整视频。技术解码成功不等于表演、剧情通过。
10. 不为修正方案覆盖已生成视频。向用户提供可预览的修改计划，明确哪些改剧本、哪些改分镜/提示词、哪些仅剪辑；需要改参考绑定或关闭尾帧续拍时在同一计划中提出对应 refs.set。遵守用户“只分析/只改提示词/不改工作流”等范围。
'''

PLAN_FIELDS = '''为每镜同时提供 directorNote（本镜叙事用途、主动作和反应）、shotSize（景别）、performance（人物的具体视线目标与可见反应）、editSeconds（建议成片使用秒数，0.3至5；不是实际裁切）、beatId（对应节拍ID）、transition（continuous/cut/occlusion/wipe）、isEnding（是否集尾）。顶层给出 directorAssessment={"intent":"本集观看动机与变化","relationships":"人物关系与主动行为依据；不足处明确指出","issues":["具体剧作风险及原文依据"],"beats":[{"id":"b1","sourceText":"原文短引","purpose":"观众获得的信息","action":"主动作","reaction":"回应","change":"前后变化"}],"ending":"如何接住结尾","soundIntent":"整集声音意图、逐角色稳定音色与说话习惯，各批次保持一致；无声音证据时不声称配音已通过"}。只依据本集原文，不编造证据。'''


def validate_assessment(value):
    if value is None:return {}
    if not isinstance(value,dict):raise ValueError('导演说明必须为对象')
    if any(k in value and (not isinstance(value[k],str) or len(value[k])>6000) for k in ('intent','relationships','ending','soundIntent','strategy')):raise ValueError('导演说明字段无效或过长')
    for key in ('issues','problems','uncertainties'):
        if key in value and (not isinstance(value[key],list) or len(value[key])>60 or any(not isinstance(x,str) or len(x)>2000 for x in value[key])):raise ValueError('导演问题列表格式无效')
    if 'beats' in value:
        if not isinstance(value['beats'],list) or len(value['beats'])>240:raise ValueError('剧情节拍格式无效')
        for beat in value['beats']:
            if not isinstance(beat,dict) or any(not isinstance(v,str) or len(v)>3000 for v in beat.values()):raise ValueError('剧情节拍字段格式无效')
    return value


def spoken_text(text):
    """Strip speaker labels, not dialogue punctuation, before duration estimates."""
    parts = re.split(r'\s*(?:/|／|\n)\s*', str(text or ''))
    return '\n'.join(re.sub(r'^\s*(?:\([^)]{1,30}\)|（[^）]{1,30}）)?[^:：\n]{1,30}[:：]\s*', '', p).strip() for p in parts if p.strip())


def shot_check(card, item=None, previous=None, last=False):
    item = item or {}
    prompt = str(item.get('prompt', card.get('prompt', '')))
    story = str(card.get('storyQuote') or card.get('summary') or '')
    chain = item.get('autoUsePrevLastFrame', card.get('defaultChainPrev', card.get('chainPrevious', False)))
    findings = []
    def add(code, text, severity='warning'):
        findings.append({'code':code, 'severity':severity, 'message':text})
    if chain and card.get('transition') == 'cut':
        add('cut_chain_conflict', '本镜标记独立切镜，却开启上一镜尾帧续拍；需要统一镜头意图与参考绑定。', 'error')
    if chain and re.search(r'切至|切到|切为|切换.{0,5}(特写|近景|机位)|cut\s+to', story, re.I):
        add('cut_intent_locked', '剧情描述要求切换画面，却使用尾帧续拍；请检查是否应独立起镜。')
    if previous is not None and not chain and re.search(r'The opening composition is anchored to the preceding clip', prompt, re.I):
        add('anchor_without_chain', '提示词锁定上一镜尾帧，但参考绑定没有开启尾帧续拍。', 'error')
    if last and re.search(r'the next clip continues|供下一镜|下一镜.{0,8}衔接', prompt, re.I):
        add('ending_as_handoff', '集尾仍使用“下一镜继续”的交接模板，应检查结尾反应与收束。')
    turns = len(re.findall(r'[^\n/:：]{1,30}[:：]', str(card.get('dialogue') or '')))
    if turns >= 3:
        add('many_turns', '同一段素材有三次以上说话轮次，请为气口和听者反应留时间。')
    if re.search(r'look(?:s|ing)? (?:straight )?forward', prompt, re.I) and not re.search(r'(?:look|gaze|eyes).{0,60}(?:toward|towards|at |past |ahead along)', prompt, re.I):
        add('vague_eyeline', '视线只写了朝前，需明确看对方、道具或行进方向，避免看向观众。')
    if previous and card.get('shotSize') and previous.get('shotSize') == card['shotSize'] and chain:
        add('repeated_framing', '相邻镜头同景别且连续续拍，请确认是否有新的信息或表演变化。')
    if not (card.get('directorNote') or card.get('purpose')):
        add('purpose_unspecified', '尚未记录本镜叙事用途，可让 Agent 结合原文补充导演说明。', 'info')
    return findings


def report(state, episode_id=None):
    videos = [c for c in state.get('catalog', {}).get('videos', []) if not episode_id or c.get('episodeId') == episode_id]
    rows=[]
    for i,c in enumerate(videos):
        prev=videos[i-1] if i and videos[i-1].get('episodeId')==c.get('episodeId') else None
        last=i==len(videos)-1 or videos[i+1].get('episodeId')!=c.get('episodeId')
        findings=shot_check(c,state.get('items',{}).get(c['id']),prev,last)
        rows.append({'id':c['id'],'code':c.get('code'),'title':c.get('title'),'episodeId':c.get('episodeId'),
                     'directorNote':c.get('directorNote',''),'shotSize':c.get('shotSize',''),
                     'performance':c.get('performance',''),'editSeconds':c.get('editSeconds'), 'findings':findings})
    chains=[];run=[]
    for c in videos:
        chained=state.get('items',{}).get(c['id'],{}).get('autoUsePrevLastFrame',c.get('defaultChainPrev',False))
        if run and (not chained or c.get('episodeId')!=run[-1].get('episodeId')):
            if len(run)>=4:chains.append([x['id'] for x in run])
            run=[]
        run.append(c)
    if len(run)>=4:chains.append([x['id'] for x in run])
    return {'version':2,'shots':rows,'longContinuousRuns':chains,
            'errors':sum(f['severity']=='error' for r in rows for f in r['findings']),
            'warnings':sum(f['severity']=='warning' for r in rows for f in r['findings']),
            'method':'规则检查只提示结构矛盾；剧情、表演及运动质量仍需 Agent 结合原文和真实画面判断。'}


def previous_shot(catalog, card):
    videos=[v for v in catalog.get('videos',[]) if v.get('episodeId')==card.get('episodeId')]
    index=next((i for i,v in enumerate(videos) if v['id']==card['id']),0)
    return videos[index-1] if index else None


def ensure_compatible(card, item=None, previous=None):
    errors=[f['message'] for f in shot_check(card,item,previous) if f['severity']=='error']
    if errors:raise ValueError(f"镜头 {card.get('code',card.get('id',''))} 导演检查冲突："+'；'.join(errors))


def video_evidence(root, state, card_id):
    """Create one bounded contact sheet with timestamps from the selected version/trim."""
    import io
    from . import media_runtime
    from . import media_store
    from PIL import Image, ImageDraw
    from .production_quality import active
    c=next((c for c in state.get('catalog',{}).get('videos',[]) if c['id']==card_id),None)
    if not c:raise ValueError('视频不属于当前项目')
    v=active(state.get('items',{}).get(card_id,{}))
    if not v or not v.get('localUrl'):return {'id':card_id,'available':False,'reason':'镜头尚未生成'},None
    src=media_store.resolve(root,v['localUrl'])
    media=v.get('media') or media_runtime.inspect(src,'video')
    trim=v.get('trim') or {'in':0,'out':media['duration']}
    start,end=float(trim['in']),float(trim['out'])
    if not all(math.isfinite(x) for x in (start,end)) or not 0<=start<end<=float(media['duration'])+.05:raise ValueError('视频裁切区间无效')
    span=end-start
    times=[round(start+span*f,3) for f in (.02,.22,.42,.62,.82,.98)]
    key=hashlib.sha256(repr((v['localUrl'],src.stat().st_mtime_ns,src.stat().st_size,times)).encode()).hexdigest()[:24]
    folder=media_store.owner_dir(root,state['projectId']);target=folder/('review_'+key+'.jpg')
    if not target.is_file():
        sheet=Image.new('RGB',(1152,480),'#171717');draw=ImageDraw.Draw(sheet)
        for i,t in enumerate(times):
            result=media_runtime.run(['-ss',str(t),'-i',src,'-frames:v','1','-vf','scale=384:212:force_original_aspect_ratio=decrease','-f','image2pipe','-vcodec','png','pipe:1'],timeout=45)
            with Image.open(io.BytesIO(result.stdout)) as frame:
                x=(i%3)*384;y=(i//3)*240
                sheet.paste(frame,(x+(384-frame.width)//2,y+25));draw.text((x+8,y+6),f'{i+1} / {t:.3f}s',fill='white')
        buf=io.BytesIO();sheet.save(buf,format='JPEG',quality=86)
        media_store.write(root,state['projectId'],target.name,buf.getvalue())
    evidence={'id':card_id,'available':True,'versionUrl':v['localUrl'],'trim':trim,'timestamps':times,
              'sheetUrl':media_store.url_for(state['projectId'],target.name),
              'coverage':'仅六个时点抽帧；不提供音频，不能据此确认连续动作、口型同步或声音表演。'}
    return evidence,{'path':target,'label':f"{c.get('code',card_id)} 六个时点，按从左到右、从上到下排列；时间为源视频秒数。"}
