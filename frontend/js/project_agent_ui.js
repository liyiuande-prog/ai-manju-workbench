(function () {
  "use strict";
  let E,U,config=null,busy=false,executing=false,error="",input="",selected="",open=false,focusReturn;
  let lockedContent=[],undoPreviews={},draftSaved=false;
  const draftOwner=Date.now().toString(36)+Math.random().toString(36).slice(2);
  let focusedCard=null,focusedVersion=null,pendingContinue=null,memoryDraft=null,memoryDirty=false,memoryOpen=false;
  const names={"project.update":"更新项目设定","story.update":"更新故事设定 / 大纲 / 正文","script.set":"替换剧本","script.append":"补写剧本","memory.add":"记住一条项目要求","memory.remove":"移除一条项目要求","card.add":"添加素材 / 镜头","card.update":"修改素材 / 镜头","card.remove":"移出素材目录","refs.set":"绑定镜头参考图","version.select":"切换素材版本","settings.update":"调整项目画幅","episode.update":"修改分集内容","production.analyze":"分析原文并规划分集","production.append":"追加后续剧情并新增集数","production.confirm":"确认分集方案","production.direction":"规划剧情节拍与导演方案","production.prepare":"生成本集分镜与素材需求","render.enqueue":"加入 ComfyUI 生成队列","render.command":"管理生成队列","export":"导出项目资料","navigate":"打开项目页面","review.set":"审核生成版本","delivery.start":"导出成片 / 项目包"};
  const esc=v=>U.e(v??"");
  let currentActivity=null;
  const activityStatus={running:'进行中',complete:'已完成',error:'失败',interrupted:'已中断',paused:'已暂停'};
  function activityMarkup(a,{live=false}={}){
    if(!a)return '';
    return `<details class="ai-execution-details" ${live?'open':''}><summary>本次执行过程 · ${esc(activityStatus[a.status]||a.status)}${a.elapsedSeconds!==undefined?` · ${Number(a.elapsedSeconds).toFixed(1)} 秒`:''}</summary>${a.progressUnavailable?`<p class="form-hint">${esc(a.progressUnavailable)}</p>`:''}<ol>${(a.events||[]).map(event=>`<li><time>${esc(new Date(event.time).toLocaleTimeString())}</time> ${esc(event.message)}${event.tool?` <code>${esc(event.tool)}</code>`:''}${event.model?`<small>模型 ${esc(event.model)} · 第 ${Number(event.attempt||1)} 次请求${event.apiType?` · ${esc(event.apiType==='responses'?'Responses':'Chat Completions')}`:''}</small>`:''}${event.outputCharacters!==undefined?`<small>已接收 ${Number(event.outputCharacters).toLocaleString()} 字符</small>`:''}${event.httpStatus!==undefined?`<small>HTTP ${Number(event.httpStatus)}</small>`:''}</li>`).join('')}</ol></details>`;
  }
  async function requestWithActivity(endpoint,payload,onProgress){
    const requestId='req_'+Date.now().toString(36)+'_'+Math.random().toString(36).slice(2);
    const target=new URL(endpoint,window.location.href);target.searchParams.set('requestId',requestId);
    let stopped=false,timer=null,last=null;
    const update=value=>{last=value;onProgress?.(value);};
    update({requestId,status:'running',message:'请求已提交，正在读取项目',events:[]});
    const poll=async()=>{
      if(stopped)return;
      try{const result=await U.api(url('/api/agent/activity')+'&requestId='+encodeURIComponent(requestId));const activity=(result.activities||[]).find(a=>a.requestId===requestId);if(!stopped&&activity)update(activity);}
      catch(err){if(!stopped)update({...last,progressUnavailable:err.status===404||err.message==='Not found'?'当前服务尚未加载实时进度接口，请重启工作台服务；任务结果仍在此处显示。':'实时进度暂时无法刷新，正在等待本次请求结果。'});}
      if(!stopped)timer=window.setTimeout(poll,1500);
    };
    try{
      const pending=U.post(target.pathname+target.search,payload);
      if(window.setTimeout)poll();
      const result=await pending;if(result.activity)update(result.activity);return result;
    }catch(err){if(err.activity)update(err.activity);throw err;}
    finally{stopped=true;if(timer!==null)window.clearTimeout(timer);}
  }
  const url=path=>`${path}?projectId=${encodeURIComponent(E.data.project.id)}`;
  const pageLabels={project:'项目概览',import:'故事创作',script:'故事创作',episodes:'分集规划',episode:'本集准备',characters:'角色设定',scenes:'场景设计',props:'道具资产',storyboard:'视频创作',library:'成片与素材',exports:'导出交付'};
  function pageContext(){
    const raw=document.body.dataset.page,page=pageLabels[raw]?raw:'project';
    const episodes=E.state.production?.episodes||[];
    let episodeId=['episode','storyboard','exports'].includes(page)?new URL(window.location.href).searchParams.get('episode'):null;
    if(!episodeId&&['episode','storyboard'].includes(page)&&episodes.length===1)episodeId=episodes[0].id;
    const groups=['characters','scenes','props','videos'];
    const catalog=groups.flatMap(group=>(E.data[group]||[]).map(c=>({...c,group})));
    const group={characters:'characters',scenes:'scenes',props:'props',storyboard:'videos'}[page];
    const allowed=c=>(!group||c.group===group)&&(!episodeId||c.group!=='videos'||c.episodeId===episodeId);
    const selectedCardIds=group?catalog.filter(c=>allowed(c)&&E.state.selectedCards?.[c.id]).map(c=>c.id):[];
    const id=page==='storyboard'?(window.MANJU_PRODUCTION?.selectedCardId||focusedCard):focusedCard;
    const target=catalog.find(c=>c.id===id&&allowed(c));
    const result={page,episodeId,selectedCardIds};
    if(target){
      const item=E.state.items[target.id]||{},versions=item.versions||[];
      let index=focusedVersion!==null&&focusedCard===target.id?focusedVersion:(item.activeIndex??versions.length-1);
      if(index===-1&&versions.length)index=versions.length-1;
      if(!versions.length||versions[index])Object.assign(result,{cardId:target.id,versionIndex:index,versionUrl:versions[index]?.localUrl||null});
    }
    return result;
  }
  function selectionLabel(){const ctx=pageContext();const c=['characters','scenes','props','videos'].flatMap(g=>E.data[g]||[]).find(c=>c.id===ctx.cardId);return c?`${c.code||''} ${c.name||c.title}${ctx.versionIndex>=0?' · v'+(ctx.versionIndex+1):' · 尚未生成'}`:ctx.selectedCardIds.length?`已勾选 ${ctx.selectedCardIds.length} 项`:'未选中具体素材，可直接说明范围';}
  function draftKey(){return `manju.agentDraft.v1:${E.data.project.id}`;}
  function draftStorage(){return window.localStorage||window.sessionStorage;}
  function saveDraft(ifOwned=false){
    if(!E.hasActiveProject)return;
    try{const saved=JSON.parse(draftStorage()?.getItem(draftKey())||'null');if(ifOwned&&saved?.owner&&saved.owner!==draftOwner)return;draftStorage()?.setItem(draftKey(),JSON.stringify({owner:draftOwner,input,selected,continuationId:pendingContinue,memoryDraft:memoryDirty?memoryDraft:null}));draftSaved=Boolean(draftStorage());}
    catch{draftSaved=false;}
    const hint=document.getElementById('agent-draft-status');if(hint)hint.textContent=draftSaved?'草稿已保存到本机':'草稿暂未保存';
  }
  function restoreDraft(){
    if(!E.hasActiveProject)return;
    try{const draft=JSON.parse(draftStorage()?.getItem(draftKey())||'null');if(!draft)return;
      if(typeof draft.input==='string'&&draft.input.length<=20000)input=draft.input;
      if(typeof draft.selected==='string')selected=draft.selected;
      if(typeof draft.continuationId==='string')pendingContinue=draft.continuationId;
      if(typeof draft.memoryDraft==='string'&&draft.memoryDraft.length<=13000){memoryDraft=draft.memoryDraft;memoryDirty=true;}
      draftSaved=true;
    }catch{}
  }
  function undoControls(h){
    if(!h.undoAvailable||h.status!=='complete')return '';
    const value=undoPreviews[h.planId];
    return value?`<section class="agent-undo-preview">${changePreview(value.preview)}<p>${esc(value.note)}</p><div class="form-actions"><button type="button" class="btn-secondary" data-agent-undo="${esc(h.planId)}" ${busy?'disabled':''}>确认撤销这些修改</button><button type="button" class="btn-ghost-sm" data-agent-undo-dismiss="${esc(h.planId)}">保留当前内容</button></div></section>`:`<button type="button" class="btn-ghost-sm" data-agent-undo-preview="${esc(h.planId)}" ${busy?'disabled':''}>预览撤销本次内容修改</button>`;
  }
  async function undoPlan(planId,confirm=false){
    if(busy)return;busy=true;error='';lockWorkspace(true);refresh();
    try{if(E.dirty)await E.persistStateNow();
      if(!confirm){const value=await U.post(url('/api/agent/undo-preview'),{planId});if(value.alreadyUndone)E.showToast('本次修改已撤销','info');else undoPreviews[planId]=value;}
      else{const value=undoPreviews[planId];if(!value)throw new Error('请先预览撤销范围');const result=await U.post(url('/api/agent/undo'),{planId,revision:value.revision});E.acceptServerState(result.state);delete undoPreviews[planId];E.showToast(result.message,'success');}
    }catch(err){error=err.message;delete undoPreviews[planId];}finally{busy=false;lockWorkspace(false);refresh();}
  }
  function memoryPanel(){
    const rows=E.state.agentMemory?.requirements||[];
    if(!memoryDirty)memoryDraft=rows.join('\n');
    return `<details id="agent-memory-panel" class="agent-page-guide" ${memoryOpen?'open':''}><summary>已确认要求 · ${rows.length} 条</summary><p>每行一条，保存后在本项目持续生效。只记录你确认的创作要求，可随时编辑或删除。</p><form id="agent-memory-form"><label class="sr-only" for="agent-memory-input">项目长期要求</label><textarea id="agent-memory-input" rows="4" maxlength="13000" placeholder="例如：人物服装保持一致；对白简洁自然。">${esc(memoryDraft||'')}</textarea><button type="submit" class="btn-secondary" ${busy?'disabled':''}>保存要求</button></form></details>`;
  }
  function batchPanel(){
    const work=E.state.agentWork;if(!work?.targets?.length)return '';
    const done=new Set(work.completed||[]),remaining=work.targets.filter(t=>!done.has(t.kind+':'+t.id));
    const pending=E.state.agentHistory?.some(h=>h.status==='proposed'&&h.batch?.id===work.id&&h.batch.version===work.version);
    return `<details class="agent-page-guide agent-batch"><summary>${esc(work.title)} · 已执行 ${done.size}/${work.targets.length} 项</summary><p>${work.status==='complete'?'本批量任务的修改已执行。':pending?'本批修改计划待确认，尚未计为完成。':work.status==='ready'?'本批修改已执行，可以继续剩余项。':'当前阶段尚未完成，请先查看任务状态。'}生成结果仍按原审核流程检查。</p><ul>${work.targets.map(t=>`<li>${done.has(t.kind+':'+t.id)?'已执行':'待处理'} · ${esc(t.title)}</li>`).join('')}</ul>${work.status==='ready'&&!pending?`<button type="button" class="btn-secondary" data-agent-continue="${esc(work.id)}" ${busy?'disabled':''}>规划下一批 · 剩余 ${remaining.length} 项</button>`:''}</details>`;
  }
  function batchProposal(h){const work=h.batch;if(!work?.targets?.length||h.status!=='proposed')return '';return `<p class="agent-batch-proposal">批量任务：${esc(work.title)} · 共 ${work.targets.length} 项，之前已执行 ${work.completed?.length||0} 项。本轮只是修改预览，确认执行后更新进度。</p>`;}
  function changePreview(row){
    if(!row)return '';
    const labels={prompt:'提示词',negativePrompt:'反向提示词',body:'剧本正文',settings:'故事设定',outline:'分集大纲',summary:'梗概',name:'名称',title:'标题',dialogue:'对白',requirements:'已确认要求',refs:'参考素材',chainPrevious:'前镜衔接',activeIndex:'选用版本',review:'审核状态'};
    const format=(f,value)=>f.key==='activeIndex'&&Number(value)>=0?'v'+(Number(value)+1):value||'（空）';
    return `<div class="agent-change-preview"><p><strong>${esc(row.target)}</strong>${row.deferred?' · 后续阶段，届时重新核对':''}</p>${(row.fields||[]).map(f=>`<details open><summary>${esc(f.label||labels[f.key]||f.key)}</summary><div class="agent-change-columns"><section><small>修改前</small><pre>${esc(format(f,f.before))}</pre></section><section><small>修改后</small><pre>${esc(format(f,f.after))}</pre></section></div>${f.truncated?'<p>长文本仅显示摘要，请在完整操作内容中查看拟写入全文。</p>':''}${f.diff?`<details><summary>查看文本差异</summary><pre>${esc(f.diff)}</pre></details>`:''}</details>`).join('')}${row.affected?.length?`<p>直接影响：${row.affected.map(c=>esc(c.title)).join('、')}；生成结果需要复核。</p>`:''}</div>`;
  }
  async function saveMemory(){
    if(busy)return;
    const text=document.getElementById('agent-memory-input').value;
    busy=true;error='';
    try{if(E.dirty)await E.persistStateNow();const result=await U.post(url('/api/agent/memory'),{revision:E.revision,requirements:text.split(/\r?\n/).map(s=>s.trim()).filter(Boolean)});E.acceptServerState(result.state);memoryDirty=false;memoryDraft=null;saveDraft(true);E.showToast('项目要求已保存','success');}
    catch(err){error=err.message;}finally{busy=false;refresh();}
  }
  function counts(group,ids=null){
    const cards=(E.data[group]||[]).filter(c=>!ids||ids.includes(c.id));
    const result={total:cards.length,missing:0,waiting:0,ready:0};
    for(const c of cards){
      const item=E.state.items[c.id]||{},versions=item.versions||[];
      const v=E.getActiveVersion?E.getActiveVersion(item):versions[item.activeIndex??versions.length-1];
      if(!v?.localUrl)result.missing++;
      else if(item.needsReview||!['approved','legacy'].includes(v.review?.status||'legacy'))result.waiting++;
      else result.ready++;
    }
    return result;
  }
  function guidance(){
    const context=pageContext(),p=E.state.production,episodes=p?.episodes||[];
    const ep=episodes.find(ep=>ep.id===context.episodeId),hasBody=Boolean(E.state.script?.trim());
    const label=pageLabels[context.page],result=(title,text,suggestions,placeholder)=>({label,title,text,suggestions,placeholder:placeholder||`告诉我你想在「${label}」完成什么…`});
    const chooseEpisode=()=>result('先选择要处理的一集','当前页面尚未对应到有效分集。先选定集数，再检查分镜、参考图和视频。',['列出当前项目已有分集，帮我选择下一步要制作的一集']);
    if(['import','script'].includes(context.page))return hasBody?
      result('继续完善你自己的故事',`已保存 ${E.state.script.length.toLocaleString()} 字正文。可以先检查人物动机、剧情推进和对白，再进入分集规划。`,['检查现有剧本的逻辑与人物动机，先给修改建议，保留原文','根据现有正文补全故事设定与分集大纲，不替换已写正文'], '例如：把这一段对白改得自然一些，先给我预览…'):
      result('从你的故事想法开始','可以直接粘贴已有小说、导入文档，或告诉我题材、主角和想讲的冲突。我会按你的要求创作，无需示例剧本。',['我想创作一个新故事，请先帮我明确题材、主角目标与核心冲突','我已有故事想法，请根据我的要求分批创作剧本，先确认必要信息'], '告诉我故事题材、主角和核心冲突，或直接描述你的想法…');
    if(context.page==='episodes'){
      if(!hasBody)return result('先准备可分集的剧本正文','当前项目还没有正文。先写故事或导入小说，再规划分集，避免凭空建立集数。',['带我到故事创作页，先准备剧本正文']);
      if(!episodes.length)return result('把正文规划成可制作的分集','正文已准备。先确定每集目标时长和剧情范围，再分析原文覆盖与每集结尾。',['根据现有正文建议每集时长与集数，先说明分集思路']);
      return result(p.confirmed?'分集已确认，选择一集进入制作':'先检查分集方案，再确认制作',`当前共 ${episodes.length} 集。${p.confirmed?'可以检查每集准备状态，选择下一集继续。':'重点核对原文覆盖、剧情范围、重复遗漏和结尾落点。'}`,p.confirmed?['检查各集制作进度，建议接下来准备哪一集']:['检查当前分集方案是否遗漏或重复原文，先给检查结果','说明各集的剧情推进和结尾，待我确认后再采用方案']);
    }
    if(context.page==='episode'){
      if(!ep)return chooseEpisode();
      if(!ep.prepared)return result(`先规划第 ${ep.number||''} 集的镜头用途`,'先看本集原文和导演方案，再展开分镜及角色、场景、道具需求。不要直接跳到视频生成。',[`检查当前第 ${ep.number||''} 集原文与已有导演方案，先说明分镜思路和素材需求`]);
      const refs=['characters','scenes','props'].map(g=>counts(g,ep.assetIds||[]));
      const missing=refs.reduce((n,r)=>n+r.missing,0),waiting=refs.reduce((n,r)=>n+r.waiting,0);
      return result(missing?'先补齐本集参考素材':waiting?'先审核本集参考素材':'本集素材已就绪，可以进入视频创作',`本集仍有 ${missing} 项参考素材未生成、${waiting} 项需要审核或重做。`,[missing?'检查本集缺失的角色、场景和道具，给出补齐顺序':waiting?'检查本集哪些参考素材需要审核，列出具体项目':'打开当前集的视频创作页，检查第一镜生成条件']);
    }
    if(['characters','scenes','props'].includes(context.page)){
      const n=counts(context.page),name={characters:'角色',scenes:'场景',props:'道具'}[context.page];
      return result(!n.total?`先明确故事需要哪些${name}`:n.missing?`补齐${name}设定与参考图`:n.waiting?`检查${name}参考图后再放行`:`维护${name}一致性与镜头引用`,
        `当前有 ${n.total} 项${name}，${n.missing} 项未生成、${n.waiting} 项待审核或需复核。${context.page==='characters'?'先固定外观和服装，再绑定镜头。':context.page==='scenes'?'先固定空间、光线与环境，再绑定镜头。':'先固定外观、数量与使用状态，再绑定镜头。'}`,
        !n.total?[`结合现有剧本和已准备分集，检查需要哪些${name}，先给提取建议`]:[`读取当前${name}的完整提示词，检查遗漏和一致性，先提出修改计划`,`检查哪些${name}参考图尚未生成或需要审核，列出下一步`]);
    }
    if(context.page==='storyboard'){
      if((context.episodeId&&!ep)||(!context.episodeId&&episodes.length>1))return chooseEpisode();
      if(ep&&!ep.prepared)return result('先完成本集分镜与素材准备','当前集还未准备好。先规划镜头和参考素材，再安排视频生成。',['检查当前集缺少哪些分镜或素材准备，带我到对应步骤']);
      const n=counts('videos',ep?ep.videoIds||[]:null);
      return result(!n.total?'先建立本集分镜':n.missing?'逐镜检查后再生成视频':n.waiting?'先审片，再继续下一镜':'检查镜头衔接与成片节奏',
        `当前范围共 ${n.total} 镜，${n.missing} 镜未生成、${n.waiting} 镜待审核或需复核。先检查参考图和前镜条件；看过真实画面后再判断接戏。`,
        ['检查当前集镜头的参考素材、审核和尾帧衔接条件，说明下一步','读取当前集已生成视频的多时点画面，检查衔接问题并提出修改建议，不立即重生成'], '例如：检查当前集第2镜与第3镜的衔接，先给出依据与修改方案…');
    }
    if(context.page==='library')return result('检查成片和素材的可用版本','在这里比较版本、检查画面与修改影响。未审核的版本先人工播放检查，再用于后续镜头。',['检查当前项目哪些素材缺失、待审核或因修改需要复核','列出已有视频和选用版本，建议优先检查的衔接点']);
    if(context.page==='exports'){
      if(context.episodeId&&!ep)return chooseEpisode();
      const n=counts('videos',ep?ep.videoIds||[]:null);
      return result(!n.total||n.missing||n.waiting?'先检查交付条件':'选择要导出的成片或资料',`当前范围共 ${n.total} 镜，${n.missing} 镜未生成、${n.waiting} 镜待审核或需复核。导出粗剪前先确认选用版本、裁切和字幕。`,['检查当前导出范围的缺失镜头、审核和字幕，列出交付前待办','解释粗剪MP4、字幕SRT与完整项目包的区别，先不执行导出']);
    }
    return result('看清当前进度，再继续下一步',`当前项目有 ${episodes.length} 集、${E.data.characters?.length||0} 项角色、${E.data.videos?.length||0} 个镜头。按实际完成情况继续创作或制作。`,['检查当前项目已完成与未完成的步骤，建议下一步','解释当前项目的制作流程，带我到下一步对应页面']);
  }
  function guideCard(compact=false){
    const guide=guidance();
    const body=`<h3>${esc(guide.title)}</h3><p>${esc(guide.text)}</p><div class="agent-suggestions">${guide.suggestions.map(text=>`<button type="button" data-agent-suggestion="${esc(text)}">${esc(text)} ↗</button>`).join('')}</div>`;
    return compact?`<details class="agent-page-guide"><summary>当前页面：${esc(guide.label)} · 查看下一步建议</summary>${body}</details>`:`<div class="agent-intro"><span>✧</span><small>当前页面 · ${esc(guide.label)}</small>${body}</div>`;
  }
  function guideKey(){const ctx=pageContext();return `manju.agentGuide.v1:${E.data.project.id}:${ctx.page}:${ctx.episodeId||''}`;}
  function rememberGuide(){try{window.sessionStorage?.setItem(guideKey(),'seen');}catch{}}
  function shouldGuide(){
    if(!E.hasActiveProject||E.state.agentHistory?.length||E.state.productionTask||Object.keys(E.state.runningJobs||{}).length)return false;
    if(new URL(window.location.href).searchParams.get('assistant')==='1')return false;
    try{return Boolean(window.sessionStorage)&&window.sessionStorage.getItem(guideKey())!=='seen';}catch{return false;}
  }
  function directorRationale(a){
    if(!a)return '';
    const text=[['intent','创作意图'],['relationships','人物关系依据'],['strategy','具体处理'],['ending','结尾落点'],['soundIntent','声音意图']].filter(([k])=>a[k]).map(([k,label])=>`<p><strong>${label}</strong><br>${esc(a[k])}</p>`).join('');
    const lists=[['problems','观察与依据'],['issues','剧作风险'],['uncertainties','待确认事项']].filter(([k])=>a[k]?.length).map(([k,label])=>`<p><strong>${label}</strong></p><ul>${a[k].map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`).join('');
    const beats=(a.beats||[]).map(b=>`<li><strong>${esc(b.purpose||b.id)}</strong><p>${esc(b.action)} → ${esc(b.reaction)} · ${esc(b.change)}</p><small>原文依据：${esc(b.sourceText)}</small></li>`).join('');
    return `<details class="agent-plan"><summary>导演判断与创作依据</summary>${text}${lists}${beats?`<ol>${beats}</ol>`:''}</details>`;
  }
  function detail(a){
    if(a.type==='story.update')return Object.entries(a.fields).map(([key,text])=>`${({settings:'故事设定',outline:'分集大纲',body:'剧本正文'})[key]} · ${text.length}字\n${text}`).join('\n\n');
    if(a.type==="script.set" || a.type==="script.append")return `${a.text.length} 字\n${a.text}`;
    if(a.type==="render.enqueue")return `${a.cardIds.length} 项 · ${a.cardIds.join("、")}`;
    if(a.type==="refs.set")return `${a.id} ← ${a.assetIds.join("、")} ${a.chainPrevious?"· 衔接上一镜":""}`;
    return JSON.stringify(Object.fromEntries(Object.entries(a).filter(([key])=>key!=="type")),null,2);
  }
  function render() {
    if(!E.hasActiveProject)return `<div class="empty-state"><h3>在项目中使用 Agent</h3><p>打开一个项目，助手就能读取该项目的剧本、素材、分集与任务进度。</p><a class="btn-primary" href="/" data-navigate>打开我的项目</a></div>`;
    const history=E.state.agentHistory||[];
    return `<header class="project-agent-header"><span class="agent-symbol">✧</span><div><h2>项目 Agent</h2><p>${esc(E.data.project.title)} · ${esc(guidance().label)}</p></div><button type="button" class="btn-ghost-sm" data-open-settings aria-label="配置模型">模型设置</button><button type="button" class="dialog-close" data-agent-dismiss aria-label="收起项目助手">×</button></header><div class="project-agent-thread" aria-label="项目对话与引导">${history.length?guideCard(true):""}${memoryPanel()}${batchPanel()}${!history.length?guideCard():history.slice().reverse().map(h=>`<article class="agent-exchange"><div class="agent-user-message">${esc(h.input || "历史创作任务")}</div><div class="agent-reply"><div class="agent-reply-label">✧ Agent <small>${esc(h.model)}</small></div><div class="agent-answer">${esc(h.content)}</div>${activityMarkup(h.activity)}${activityMarkup(h.executionActivity)}${directorRationale(h.directorAssessment)}${h.directionChecks?.errors||h.directionChecks?.warnings?`<details class="agent-plan"><summary>镜头规则提示 · ${h.directionChecks.errors} 个冲突 / ${h.directionChecks.warnings} 个待检查项</summary>${h.directionChecks.shots.filter(r=>r.findings.some(f=>f.severity!=="info")).map(r=>`<p><strong>${esc(r.code||r.title)}</strong></p>${r.findings.filter(f=>f.severity!=="info").map(f=>`<p>${esc(f.message)}</p>`).join("")}`).join("")}</details>`:""}${h.actions?.length?`<details class="agent-plan" ${h.status==="proposed"?"open":""}><summary>${h.status==="complete"?"已执行":h.status==="undone"?"已撤销":"操作计划"} · ${h.actions.length} 项</summary>${batchProposal(h)}<ol>${h.actions.map((a,i)=>`<li><strong>${esc(names[a.type]||a.type)}</strong>${changePreview(h.preview?.[i])}<details><summary>完整操作内容</summary><pre>${esc(detail(a))}</pre></details></li>`).join("")}</ol></details>${h.status==="proposed"?`<button type="button" class="btn-primary" data-agent-execute="${esc(h.planId)}" ${busy?"disabled":""}>确认执行这 ${h.actions.length} 项操作</button>`:`<p class="agent-execution-status ${h.status==="error"?"form-error":""}" role="status">${esc(h.status==="paused"?"任务已暂停":h.execution?.message || (h.status==="executing"?"正在执行，请稍候…":"操作已保存"))}</p>${["waiting","paused","error","uncertain","executing"].includes(h.status)?`<button type="button" class="btn-secondary" data-studio-open="tasks">任务进度 / 暂停与继续</button>`:""}`}`:""}${undoControls(h)}</div></article>`).join("")}<div id="agent-live-progress">${busy?`<div class="agent-working" role="status"><span class="thinking-dot"></span>${esc(currentActivity?.message||(executing?"正在执行项目操作…":"正在读取项目并规划…"))}</div>`:""}${activityMarkup(currentActivity,{live:busy})}</div>${error?`<p class="form-error agent-error" role="alert">${esc(error)}</p>`:""}</div><form id="project-agent-form" class="project-agent-composer"><p class="agent-selection-label">当前目标：${esc(selectionLabel())}</p><label class="sr-only" for="project-agent-input">发送项目任务</label><textarea id="project-agent-input" rows="3" maxlength="20000" placeholder="${esc(guidance().placeholder)}" ${busy?"disabled":""}>${esc(input)}</textarea><div class="agent-compose-toolbar"><label><span class="sr-only">Agent 模型</span><select id="project-agent-model" ${busy?"disabled":""}><option value="">默认 · ${esc(config?.model||"请配置模型")}</option>${(config?.profiles||[]).map(p=>`<option value="${esc(p.id)}" ${selected===p.id?"selected":""}>${esc(p.name)} · ${esc(p.model)}</option>`).join("")}</select></label><button type="submit" class="btn-primary" ${busy?"disabled":""}>${busy?"处理中…":"发送 ↑"}</button></div><p>当前页面：${esc(guidance().label)} · 建议按钮只填写任务，修改与生成需先确认计划<br><span id="agent-draft-status">${draftSaved?'草稿已保存到本机':'输入后保留本项目草稿'}</span></p></form>`;
  }
  function updateLiveActivity(activity){
    currentActivity=activity;
    const host=document.getElementById("agent-live-progress");
    if(!host)return;
    const thread=host.closest(".project-agent-thread");
    const scroll=thread?.scrollTop||0;
    const atBottom=thread && thread.scrollHeight-scroll-thread.clientHeight<90;
    let working=host.querySelector(".agent-working");
    if(!working){working=document.createElement("div");working.className="agent-working";working.setAttribute("role","status");host.prepend(working);}
    if(working.textContent!==activity.message)working.textContent=activity.message||"正在处理…";
    const template=document.createElement("template");
    template.innerHTML=activityMarkup(activity,{live:true});
    const fresh=template.content.firstElementChild;
    let details=host.querySelector(".ai-execution-details");
    if(!details){host.appendChild(fresh);}
    else {
      const summary=details.querySelector("summary"),nextSummary=fresh.querySelector("summary");
      if(summary.textContent!==nextSummary.textContent)summary.textContent=nextSummary.textContent;
      const list=details.querySelector("ol"),nextList=fresh.querySelector("ol");
      const listScroll=list.scrollTop,followList=list.scrollHeight-listScroll-list.clientHeight<40;
      [...nextList.children].forEach((row,index)=>{
        const old=list.children[index];
        if(!old)list.appendChild(row);
        else if(old.innerHTML!==row.innerHTML)old.innerHTML=row.innerHTML;
      });
      while(list.children.length>(activity.events||[]).length)list.lastElementChild.remove();
      list.scrollTop=followList?list.scrollHeight:listScroll;
      const hint=details.querySelector(".form-hint"),nextHint=fresh.querySelector(".form-hint");
      if(nextHint){if(hint)hint.textContent=nextHint.textContent;else list.before(nextHint);}else hint?.remove();
    }
    if(thread)thread.scrollTop=atBottom?thread.scrollHeight:scroll;
  }
  let lastRenderedAgent="";
  function refresh(){
    const el=document.getElementById('project-agent-content');if(!el)return;
    const active=document.activeElement,focused=['project-agent-input','agent-memory-input'].includes(active?.id);
    const memoryPanel=document.getElementById('agent-memory-panel');if(memoryPanel)memoryOpen=Boolean(memoryPanel.open);
    const selection=focused?[active.selectionStart,active.selectionEnd]:null;
    const thread=el.querySelector('.project-agent-thread'),scroll=thread?.scrollTop||0;
    const atBottom=!thread||thread.scrollHeight-thread.scrollTop-thread.clientHeight<90;
    const html=render();
    if(html===lastRenderedAgent)return;
    const expanded=[...el.querySelectorAll('details')].map(d=>d.open);
    el.innerHTML=html;lastRenderedAgent=html;
    el.querySelectorAll('details').forEach((d,i)=>{if(i<expanded.length)d.open=expanded[i];});
    const next=el.querySelector('.project-agent-thread');if(next)next.scrollTop=atBottom?next.scrollHeight:scroll;
    if(focused){const editor=document.getElementById(active.id);editor?.focus();if(selection)editor?.setSelectionRange?.(...selection);}
  }
  async function loadConfig(){try{config=await U.api("/api/ai/config");if(config.comfyConfigured){E.state.settings.comfyUrl=config.comfyUrl;const field=document.getElementById("comfy-url-input");if(field){field.value=config.comfyUrl;field.disabled=true;field.title="服务地址统一在工作台设置 → ComfyUI 工作流中修改";}}if(open)refresh();}catch(err){error=err.message;if(open)refresh();}}
  function show(task=""){if(task&&busy){E.showToast('Agent 正在处理任务，请稍候','info');return;}if(task){input=task;pendingContinue=null;saveDraft();}if(!E.hasActiveProject){E.showToast("请先打开一个项目","info");return;}rememberGuide();focusReturn=document.activeElement;open=true;document.getElementById("project-agent-drawer").classList.remove("hidden");document.body.classList.add("agent-drawer-open");document.querySelector("[data-project-agent-open]")?.setAttribute("aria-expanded","true");refresh();document.getElementById("project-agent-input")?.focus();loadConfig();}
  function hide(){open=false;document.getElementById("project-agent-drawer").classList.add("hidden");document.body.classList.remove("agent-drawer-open");document.querySelector("[data-project-agent-open]")?.setAttribute("aria-expanded","false");focusReturn?.focus();}
  function lockWorkspace(lock){
    const main=document.getElementById('main-panel');
    if(lock){lockedContent=Array.from(main.children||[]).map(el=>[el,el.inert]);for(const [el] of lockedContent)el.inert=true;main.setAttribute('aria-busy','true');}
    else{for(const [el,wasInert] of lockedContent)el.inert=wasInert;lockedContent=[];main.setAttribute('aria-busy','false');}
  }
  async function run(){
    if(busy)return;
    input=document.getElementById("project-agent-input").value.trim();if(!input)return;
    selected=document.getElementById("project-agent-model").value;saveDraft();
    busy=true;error="";currentActivity=null;lockWorkspace(true);refresh();
    try {const context=pageContext();if(E.dirty)await E.persistStateNow();const result=await requestWithActivity(url("/api/agent/plan"),{input,profileId:selected||null,revision:E.revision,pageContext:context,continuationId:pendingContinue},updateLiveActivity);E.acceptServerState(result.state);if(result.result?.activity)currentActivity=null;input="";pendingContinue=null;saveDraft(true);}
    catch(err){error=err.message;}finally{busy=false;lockWorkspace(false);refresh();}
  }
  async function execute(planId){
    if(busy)return;busy=true;executing=true;error="";currentActivity=null;lockWorkspace(true);refresh();
    try {
      if(E.dirty)await E.persistStateNow();
      const result=await requestWithActivity(url("/api/agent/execute"),{planId},updateLiveActivity);E.acceptServerState(result.state);if(E.state.agentHistory?.find(h=>h.planId===planId)?.executionActivity)currentActivity=null;
      if(["error","uncertain"].includes(result.status))throw new Error(result.message);
      E.showToast(result.message,"success");
      const record=E.state.agentHistory.find(h=>h.planId===planId);
      for(const action of result.clientActions||[])if(action.type==="export")U.exportFile(action.kind);
      const nav=result.clientActions?.find(a=>a.type==="navigate");
      if(nav){const target=new URL(U.href(nav.page),window.location.href);if(nav.episodeId)target.searchParams.set("episode",nav.episodeId);await U.navigate(target.href);}
    }catch(err){error=err.message;}finally{busy=false;executing=false;lockWorkspace(false);refresh();}
  }
  window.MANJU_PROJECT_AGENT={show,activityMarkup,requestWithActivity,async ask(task){if(busy){E.showToast('Agent 正在处理任务，请稍候','info');return;}show(task);await loadConfig();return run();},renderPage:render,getGuidance:guidance,get busy(){return busy;},init(engine,ui){
    E=engine;U=ui;restoreDraft();
    const topbar=document.querySelector('.topbar');
    if(topbar&&window.ResizeObserver)new window.ResizeObserver(()=>document.body.style.setProperty('--workspace-top',`${topbar.getBoundingClientRect().bottom}px`)).observe(topbar);
    document.body.insertAdjacentHTML("beforeend",'<aside id="project-agent-drawer" class="project-agent-drawer hidden" aria-label="当前项目 Agent"><div id="project-agent-content"></div></aside>');
    if(E.hasActiveProject){const tools=document.querySelector(".project-tools");tools?.insertAdjacentHTML("beforeend",'<button type="button" class="btn-secondary project-agent-trigger" data-project-agent-open aria-controls="project-agent-drawer" aria-expanded="false">✧ 项目 Agent</button>');loadConfig();}
    document.addEventListener("click",event=>{const t=event.target;const object=t.closest("[data-agent-card-id],[data-card-id],[data-select-shot],[data-select-ver],[data-edit-card],[data-studio-review-card]");if(object){const d=object.dataset;const id=d.agentCardId||d.cardId||d.selectShot||d.selectVer||d.editCard||d.studioReviewCard;if(id){focusedCard=id;focusedVersion=d.agentVersionIndex!==undefined?Number(d.agentVersionIndex):null;Promise.resolve().then(()=>{if(open&&!busy)refresh();});}}const continuation=t.closest("[data-agent-continue]");if(continuation){const work=E.state.agentWork;if(work?.id===continuation.dataset.agentContinue&&work.status==="ready"){show(work.nextInstruction||"继续处理剩余项");pendingContinue=work.id;saveDraft();}return;}if(t.closest("[data-project-agent-open],a[data-page=agent],a[href*='agent.html']")){event.preventDefault();event.stopImmediatePropagation();show();return;}if(t.closest("[data-agent-dismiss]")){hide();return;}const suggestion=t.closest("[data-agent-suggestion]");if(suggestion){input=suggestion.dataset.agentSuggestion;pendingContinue=null;saveDraft();refresh();document.getElementById("project-agent-input")?.focus();return;}const undoPreview=t.closest("[data-agent-undo-preview]");if(undoPreview){undoPlan(undoPreview.dataset.agentUndoPreview);return;}const undo=t.closest("[data-agent-undo]");if(undo){undoPlan(undo.dataset.agentUndo,true);return;}const undoDismiss=t.closest("[data-agent-undo-dismiss]");if(undoDismiss){delete undoPreviews[undoDismiss.dataset.agentUndoDismiss];refresh();return;}const executeButton=t.closest("[data-agent-execute]");if(executeButton)execute(executeButton.dataset.agentExecute);},true);
    document.addEventListener("input",event=>{if(event.target.id==="project-agent-input"){input=event.target.value;pendingContinue=null;saveDraft();}if(event.target.id==='agent-memory-input'){memoryDraft=event.target.value;memoryDirty=true;saveDraft();}});
    document.addEventListener("change",event=>{if(event.target.id==="project-agent-model"){selected=event.target.value;saveDraft();}});
    document.addEventListener("submit",event=>{if(event.target.id==="project-agent-form"){event.preventDefault();return run();}if(event.target.id==='agent-memory-form'){event.preventDefault();return saveMemory();}});
    document.addEventListener("keydown",event=>{if(event.key==="Escape" && open && !document.querySelector("dialog[open]")){event.preventDefault();hide();}if(event.target.id==="project-agent-input" && event.key==="Enter" && (event.ctrlKey||event.metaKey)){event.preventDefault();run();}});
    window.addEventListener("manju-models-changed",loadConfig);
    window.addEventListener("manju-project-updated",()=>{if(open&&!busy)refresh();});
    window.addEventListener("beforeunload",event=>{if(busy){event.preventDefault();event.returnValue="";}});
    if(shouldGuide())show();
  }};
})();
