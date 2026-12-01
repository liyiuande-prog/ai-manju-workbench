(function(){
  "use strict";
  let E,U,data=null,section="review",focusId="",episode="",busy=false,polling=false,checked=new Set(),playMode="episode",playIndex=0,seamIndex=1,seamPart=0,playerEpoch=0,editorEpoch=0;
  const labels={pending:"待审核",approved:"已通过",needs_redo:"需重做",legacy:"历史版本",missing:"未生成",queued:"排队中",blocked:"等待审核",preparing:"准备素材",submitting:"提交中",running:"运行中",archiving:"归档中",complete:"已完成",error:"失败",review:"提交待核对",stalled:"追踪中断",paused:"已暂停",interrupted:"可恢复",waiting:"等待前序阶段",uncertain:"执行待核对",proposed:"待执行"};
  const esc=v=>U.e(v??"");
  const editDrafts=new Map(),inspections=new Map();
  let renderedReview=null,exportIssues=[];
  const editKey=(kind,id,versionUrl)=>JSON.stringify([E.data.project.id,kind,id,versionUrl]);
  const draftFor=(kind,id,versionUrl)=>editDrafts.get(editKey(kind,id,versionUrl));
  function inspection(id){
    const item=E.state.items[id]||{},versions=item.versions||[],selected=inspections.get(editKey('selection',id,''));
    return versions.find(v=>v.localUrl===selected)||version(id);
  }
  function rememberInput(target){
    if(target.id==='studio-review-note'&&renderedReview){
      const index=Number(document.getElementById('studio-version-select')?.value||0),url=renderedReview.versions[index];
      if(url)editDrafts.set(editKey('review',renderedReview.id,url),{note:target.value});
      return;
    }
    const form=target.closest?.('form[data-studio-trim],form[data-studio-subtitles]');if(!form?.dataset||(!form.dataset.studioTrim&&!form.dataset.studioSubtitles))return;
    const kind=form.dataset.studioTrim?'trim':'subtitles',id=form.dataset.studioTrim||form.dataset.studioSubtitles;
    const values=kind==='trim'?{in:form.querySelector('[name="in"]').value,out:form.querySelector('[name="out"]').value}:{srt:form.querySelector('[name="srt"]').value};
    editDrafts.set(editKey(kind,id,form.dataset.versionUrl),values);
  }
  const url=path=>`${path}?projectId=${encodeURIComponent(E.data.project.id)}`;
  const card=id=>["characters","scenes","props","videos"].flatMap(g=>E.data[g].map(c=>({...c,group:g}))).find(c=>c.id===id);
  const version=id=>E.getActiveVersion(E.state.items[id]||{});
  const status=id=>(E.state.items[id]?.needsReview?"需要复核":labels[version(id)?.review?.status || (version(id)?"legacy":"missing")]);
  const seconds=value=>`${Math.floor(Number(value||0)/60)}:${String(Math.floor(Number(value||0)%60)).padStart(2,"0")}`;
  function feedback(text,error=false){const el=document.getElementById("studio-feedback");if(el){el.textContent=text;el.className=error?"form-error":"form-hint";}}
  function filteredVideos(){return E.data.videos.filter(c=>!episode||c.episodeId===episode);}
  function episodeSelect(){return `<label class="studio-episode-filter">集数<select id="studio-episode"><option value="">全部镜头</option>${(E.state.production?.episodes||[]).map(ep=>`<option value="${esc(ep.id)}" ${ep.id===episode?"selected":""}>第 ${ep.number} 集 · ${esc(ep.title)}</option>`).join("")}</select></label>`;}
  function reviewRows(){return (data?.quality.items||[]).filter(r=>!episode||r.group!=="videos"||card(r.id)?.episodeId===episode);}
  function review(){
    const rows=reviewRows();
    const target=card(focusId),item=E.state.items[focusId]||{},v=inspection(focusId),versions=item.versions||[],isActive=v===version(focusId);
    renderedReview={id:focusId,versions:versions.map(row=>row.localUrl)};
    return `<div class="studio-section-heading"><div><h2>生成审核与修改影响</h2><p>先检查画面，再放行给后续镜头。历史版本保持可用，可随时补做审核。</p></div>${episodeSelect()}</div><div class="studio-mode"><label>生成方式<select id="studio-review-mode"><option value="manual" ${(data?.quality.reviewMode||"manual")==="manual"?"selected":""}>逐镜人工审核</option><option value="auto" ${data?.quality.reviewMode==="auto"?"selected":""}>自动技术检测后继续</option></select></label><span>自动模式检查解码、时长与黑场，不代替人物和剧情审片。</span></div><div class="studio-review-layout"><div class="studio-review-list">${rows.map(r=>`<div class="studio-review-list-row ${r.id===focusId?"active":""}"><input type="checkbox" data-studio-check="${esc(r.id)}" aria-label="选择 ${esc(r.title)} 重做" ${checked.has(r.id)?"checked":""}><button type="button" data-studio-inspect="${esc(r.id)}"><strong>${esc(r.title)}</strong><small class="review-${r.reviewStatus}">${r.needsReview?"需要复核":labels[r.reviewStatus]}</small></button></div>`).join("")}</div><div class="studio-inspector">${target?`<h3>${esc(target.name||target.title)}</h3><p class="form-hint">${esc(target.code)} · ${esc(labels[v?.review?.status||(v?"legacy":"missing")])} · ${isActive?"当前选用版本":"历史版本"}</p>${v?`<label class="form-field">审核的生成版本<select id="studio-version-select">${versions.map((row,i)=>`<option value="${i}" ${row===v?"selected":""}>版本 ${i+1} · ${labels[row.review?.status||"legacy"]}</option>`).join("")}</select></label><div class="studio-review-preview">${target.group==="videos"?`<video id="studio-review-media" src="${esc(v.localUrl)}" controls preload="metadata" playsinline></video>`:`<img id="studio-review-media" src="${esc(v.localUrl)}" alt="${esc(target.name||target.title)}">`}</div>${isActive&&item.needsReview?`<div class="studio-impact"><strong>需要复核</strong>${(item.impactReasons||[]).map(r=>`<p>${esc(r)}</p>`).join("")}</div>`:""}${!isActive?`<p class="form-hint">正在审核历史版本；此操作不会切换当前选用版本。</p>`:""}${v.analysisError?`<p class="form-hint">${esc(v.analysisError)}</p>`:""}<label class="form-field">审核备注<textarea id="studio-review-note" rows="2" maxlength="2000" placeholder="例如：人物一致，接戏通过；或右手多指，需要重做">${esc(draftFor("review",focusId,v.localUrl)?.note??v.review?.note??"")}</textarea></label><div class="form-actions"><button class="btn-primary" type="button" data-studio-review="approved">通过审核</button><button class="btn-secondary" type="button" data-studio-review="needs_redo">标记需重做</button><button class="btn-ghost-sm" type="button" data-studio-review="pending">暂不放行</button></div>`:`<p class="form-hint">尚未生成。加入队列后，可在这里审核结果。</p>`}`:`<div class="settings-blank">选择左侧素材或镜头，检查生成结果与修改影响。</div>`}</div></div><div class="studio-batch"><span id="studio-selected-count">已选择 ${checked.size} 项</span><button class="btn-secondary" type="button" data-studio-select-affected>选中受影响项目</button><button class="btn-primary" type="button" data-studio-regenerate ${checked.size?"":"disabled"}>将所选项加入重做队列</button></div>`;
  }
  function player(){
    const videos=filteredVideos();
    return `<div class="studio-section-heading"><div><h2>整集连播与衔接检查</h2><p>按当前选中版本与裁切区间播放；缺失素材会明确提示。</p></div>${episodeSelect()}</div><div class="studio-player-modes"><button type="button" data-studio-playmode="episode" class="${playMode==="episode"?"active":""}">整集连播</button><button type="button" data-studio-playmode="seam" class="${playMode==="seam"?"active":""}">衔接循环对比</button></div>${playMode==="seam"?`<label class="form-field">选择镜头接点<select id="studio-seam-select">${videos.slice(1).map((c,i)=>`<option value="${i+1}" ${seamIndex===i+1?"selected":""}>${esc(videos[i].code)} → ${esc(c.code)}</option>`).join("")}</select></label><p class="form-hint">循环播放上一镜末尾约 2 秒与下一镜开头约 2 秒。跨集接点请分别检查。</p>`:""}<video id="studio-player" class="studio-player" controls playsinline preload="metadata"></video><p id="studio-player-label" role="status" class="form-hint">点击开始播放</p><div class="form-actions"><button type="button" class="btn-primary" data-studio-play>开始播放</button><button type="button" class="btn-secondary" data-studio-player-stop>停止</button><label class="mini-check"><input type="checkbox" id="studio-skip-missing">连播时跳过缺失镜头</label></div><div class="studio-filmstrip">${videos.map((c,i)=>`<button type="button" data-studio-play-shot="${i}"><strong>${esc(c.code)}</strong><span>${esc(c.title||c.name)}</span><small>${status(c.id)}</small></button>`).join("")}</div>`;
  }
  function pacing(){
    const rows=(data?.quality.items||[]).filter(r=>r.group==="videos"&&(!episode||card(r.id)?.episodeId===episode));
    return `<div class="studio-section-heading"><div><h2>对白、动作与裁切</h2><p>对白时长为估算，动作密度和静音只作提示，请结合播放确认。</p></div>${episodeSelect()}</div><div class="studio-pacing-list">${rows.map(r=>{
      const c=card(r.id),v=version(r.id),duration=v?.media?.duration||r.pacing.duration;
      return `<article class="studio-pacing-card"><div><h3>${esc(r.title)}</h3><span class="form-hint">计划 ${r.pacing.duration}s · 估计发声 ${r.pacing.estimatedSpeechSeconds}s${v?.media?` · 实际 ${duration.toFixed(2)}s`:""}</span></div><p>${esc(c.dialogue||"无对白")}</p>${r.pacing.warnings.map(w=>`<p class="studio-impact">${esc(w)}</p>`).join("")}${v?`<video src="${esc(v.localUrl)}" controls preload="none" playsinline></video><form data-studio-trim="${esc(r.id)}" data-version-url="${esc(v.localUrl)}"><label>起点（秒）<input name="in" type="number" min="0" max="${duration}" step="0.01" value="${esc(draftFor("trim",r.id,v.localUrl)?.in??v.trim?.in??0)}" required></label><label>终点（秒）<input name="out" type="number" min="0" max="${duration}" step="0.01" value="${esc(draftFor("trim",r.id,v.localUrl)?.out??v.trim?.out??duration)}" required></label><button type="submit" class="btn-secondary">保存裁切并重新审核</button></form>
      <details><summary>字幕时间校准${v.subtitleCues!==undefined?' · 已保存':''}</summary><p class="form-hint">试听本镜头原视频，修改每条字幕的起止时间。也可导入本镜头的 UTF-8 SRT；时间从原视频 0 秒计起，导出时自动适配裁切。整集 SRT 请先拆分到对应镜头。清空并保存可关闭此版本字幕。</p>
      <form data-studio-subtitles="${esc(r.id)}" data-version-url="${esc(v.localUrl)}"><label class="form-field">导入本镜头 SRT<input type="file" accept=".srt,text/plain,application/x-subrip" data-studio-subtitle-file></label><label class="form-field">字幕与时间<textarea name="srt" rows="7" maxlength="500000" spellcheck="false">${esc(draftFor("subtitles",r.id,v.localUrl)?.srt??subtitleText(c,v,duration))}</textarea></label><button type="submit" class="btn-secondary">保存字幕校准</button></form></details>`:`<p class="form-hint">生成后可试听并设置裁切。</p>`}</article>`;
    }).join("")}</div>`;
  }
  function subtitleText(c,v,duration){
    const time=value=>{let ms=Math.round(value*1000);const h=Math.floor(ms/3600000);ms%=3600000;const m=Math.floor(ms/60000);ms%=60000;const s=Math.floor(ms/1000);return `${String(h).padStart(2,'0')}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')},${String(ms%1000).padStart(3,'0')}`;};
    const cues=v.subtitleCues??(c.dialogue?[{start:0,end:duration,text:c.dialogue}]:[]);
    return cues.map((cue,i)=>`${i+1}\n${time(cue.start)} --> ${time(cue.end)}\n${cue.text}\n`).join('\n');
  }
  function direction(){
    const report=data?.quality.direction||{},rows=(report.shots||[]).filter(r=>!episode||r.episodeId===episode);
    return `<div class="studio-section-heading"><div><h2>导演检查与观看节奏</h2><p>结合人物意图、镜头用途和真实画面判断。规则提示不是剧情评分。</p></div>${episodeSelect()}</div><div class="form-actions"><button class="btn-primary" type="button" data-studio-director-agent>让项目 Agent 诊断并提出方案</button></div><p class="form-hint">Agent 会读取原文与完整提示词；已生成镜头可检查六个时点的画面。抽帧不能证明运动、口型或配音通过，修改计划由你预览后执行。</p>${(report.longContinuousRuns||[]).filter(ids=>ids.some(id=>rows.some(r=>r.id===id))).map(ids=>`<p class="studio-impact">连续续拍 ${ids.length} 镜：${ids.map(id=>esc(card(id)?.code||id)).join(' → ')}。请确认构图和人物关系有变化，是否需要反应或细节镜头。</p>`).join('')}<div class="studio-pacing-list">${rows.map(r=>`<article class="studio-pacing-card"><h3>${esc(r.code)} · ${esc(r.title)}</h3><p>${esc(r.directorNote||'尚未记录镜头用途，可让 Agent 结合原文分析。')}</p>${r.shotSize?`<p>景别：${esc(r.shotSize)}</p>`:''}${r.performance?`<p>表演与视线：${esc(r.performance)}</p>`:''}${r.editSeconds?`<p>建议成片使用 ${esc(r.editSeconds)} 秒（尚未裁切）</p>`:''}${r.findings.map(f=>`<p class="${f.severity==='error'?'form-error':f.severity==='warning'?'studio-impact':'form-hint'}">${esc(f.message)}</p>`).join('')}</article>`).join('')}</div>`;
  }
  function variants(){
    const cards=["characters","scenes","props"].flatMap(g=>E.data[g].map(c=>({...c,group:g})));
    return `<div class="studio-section-heading"><div><h2>角色造型与场景状态</h2><p>为同一人物管理校服、便装、雨中等独立造型，或为场景建立日夜状态。镜头内可分别选择参考图。</p></div></div><div class="studio-variant-grid">${cards.map(c=>`<article class="studio-variant-card">${version(c.id)?`<img src="${esc(version(c.id).localUrl)}" alt="${esc(c.name)}" loading="lazy">`:""}<h3>${esc(c.name||c.title)}</h3><p>${c.baseAssetId?`关联：${esc(card(c.baseAssetId)?.name||c.baseAssetId)} · ${esc(c.variantName||"")}`:"基础资产"}</p><details><summary>＋ 新建造型 / 状态</summary><form data-studio-variant="${esc(c.id)}"><label class="form-field">造型 / 状态名称<input name="name" placeholder="例如：沈知夏 · 雨中校服" required maxlength="100"></label><label class="form-field">此造型的提示词<textarea name="prompt" rows="5" required>${esc(E.state.items[c.id]?.prompt||c.prompt)}</textarea></label><button class="btn-primary" type="submit">创建独立参考素材</button></form></details></article>`).join("")}</div>`;
  }
  function tasks(){
    const jobs=data?.jobs||[],tasks=data?.tasks||[];
    return `<div class="studio-section-heading"><div><h2>队列与长任务恢复</h2><p>进度显示来自 ComfyUI 的节点事件；百分比按节点估算。提交不确定时先核对，再重试。</p></div><button type="button" class="btn-secondary" data-studio-refresh>刷新状态</button></div><div class="form-actions"><button type="button" class="btn-secondary" data-studio-queue="pause">暂停队列</button><button type="button" class="btn-primary" data-studio-queue="resume">恢复队列 / 追踪</button></div><div class="studio-task-list">${jobs.slice().reverse().slice(0,50).map(j=>`<article><div><strong>${esc(card(j.card_id)?.name||card(j.card_id)?.title||j.card_id)}</strong><span>${labels[j.status]||esc(j.status)}</span></div><p>${esc(j.nodeName||j.statusText||"")}${j.steps?` · ${j.step}/${j.steps} 步`:""}${j.queuePosition?` · 排队第 ${j.queuePosition} 位`:""} · 已耗时 ${seconds(j.elapsedSeconds)}</p>${j.progressPct?`<progress max="100" value="${j.progressPct}"></progress>`:""}${j.error?`<p class="form-error">${esc(j.error)}</p>`:""}${["review","stalled"].includes(j.status)?`<div class="form-actions"><button type="button" class="btn-secondary" data-studio-reconcile="${esc(j.card_id)}">重新核对并追踪</button><details><summary>确认任务不存在后重新提交</summary><p class="form-hint">请先检查 ComfyUI 队列与历史。此按钮可能重新消耗生成时间。</p><button type="button" class="btn-secondary" data-studio-confirm-retry="${esc(j.card_id)}">我已核对，确认重新提交</button></details></div>`:""}</article>`).join("")}${tasks.filter(t=>!t.id.startsWith("delivery_")).map(t=>`<article><div><strong>${t.id.startsWith("agent_")?"Agent 分阶段任务":"分集制作任务"}</strong><span>${labels[t.status]||esc(t.status)}</span></div><p>${esc(t.message||"")}</p>${t.nextPhase!==undefined?`<p>已完成 ${t.nextPhase} 个阶段</p>`:""}<div class="form-actions">${["running","waiting","proposed"].includes(t.status)?`<button class="btn-secondary" type="button" data-studio-task="pause" data-task-id="${esc(t.id)}">暂停</button>`:""}${["error","paused","interrupted","waiting","proposed"].includes(t.status)?`<button class="btn-primary" type="button" data-studio-task="resume" data-task-id="${esc(t.id)}">从检查点继续</button>`:""}</div></article>`).join("")}</div>`;
  }
  function delivery(){
    return `<div class="studio-section-heading"><div><h2>成片与完整项目导出</h2><p>粗剪采用当前选中的已审核版本与裁切区间；字幕优先采用逐镜校准时间，未校准镜头仍按对白区间生成。</p></div>${episodeSelect()}</div>${exportIssues.length?`<div class="studio-impact" role="alert"><strong>以下 ${exportIssues.length} 个镜头需要先处理</strong><ul style="max-height:240px;overflow:auto">${exportIssues.map(issue=>`<li>${esc(issue.code)} · ${esc(issue.title)}：${esc(issue.reason)}</li>`).join("")}</ul></div>`:""}<div class="studio-delivery-grid">${[["roughcut","整集粗剪 MP4","统一尺寸与音频格式，顺序合成已审核镜头。"],["subtitles","对白字幕 SRT","优先采用已校准字幕，自动换算裁切后的整集时间。"],["package","完整项目 ZIP","包含项目数据、全部保留媒体版本、生成快照引用素材与原始文档。"]].map(([kind,name,desc])=>`<article><h3>${name}</h3><p>${desc}</p><button type="button" class="btn-primary" data-studio-delivery="${kind}">开始导出</button></article>`).join("")}</div><div class="studio-task-list">${(data?.tasks||[]).filter(t=>t.id.startsWith("delivery_")).map(t=>`<article><div><strong>${esc(t.kind)}</strong><span>${labels[t.status]||esc(t.status)}</span></div><p>${esc(t.message)}</p>${t.status==="complete"?`<a class="btn-primary" href="${url('/api/delivery/file')}&taskId=${esc(t.id)}" download>下载 ${esc(t.filename)}</a>${t.subtitleFilename&&t.filename!==t.subtitleFilename?` <a class="btn-secondary" href="${url('/api/delivery/file')}&taskId=${esc(t.id)}&name=subtitles.srt" download>下载字幕</a>`:""}`:""}</article>`).join("")}</div>`;
  }
  function render(){
    const el=document.getElementById("studio-content");if(!el)return;
    el.innerHTML=`<div class="studio-control-shell"><aside class="studio-control-nav"><strong>制作检查</strong>${[["direction","导演与可看性"],["review","审核与影响"],["player","连播与衔接"],["pacing","节奏与裁切"],["variants","造型与状态"],["tasks","任务与恢复"],["delivery","成片与导出"]].map(([id,name])=>`<button type="button" data-studio-section="${id}" class="${id===section?"active":""}">${name}</button>`).join("")}</aside><div class="studio-control-main"><button type="button" class="dialog-close studio-control-close" data-close-dialog aria-label="关闭制作检查">×</button><div class="studio-control-scroll">${({direction,review,player,pacing,variants,tasks,delivery})[section]()}</div><footer><p id="studio-feedback" class="form-hint" role="status">${busy?"正在处理…":"修改操作会保存到当前项目。"}</p></footer></div></div>`;
  }
  async function refresh(renderUI=true){
    if(polling||!E.hasActiveProject)return;polling=true;
    const projectId=E.data.project.id,revision=E.revision,edit=editorEpoch,tab=section;
    const current=()=>E.data.project.id===projectId&&E.revision===revision&&!E.dirty&&editorEpoch===edit&&section===tab;
    try {
      const result=await U.api(url("/api/studio/status"));if(!current())return;
      const saved=await U.api(E.projectApi('/api/state'));if(!current())return;
      E.applyServerState(saved);data=result;
      if(renderUI&&document.getElementById('studio-dialog')?.open)render();
    }
    catch(err){feedback(err.message,true);}finally{polling=false;}
  }
  async function show(tab="review",id=""){
    if(!E.hasActiveProject)return;section=tab;focusId=id||focusId;
    const current=new URL(location.href).searchParams.get('episode')||"";if(current!==episode){checked.clear();exportIssues=[];}episode=current;
    const dialog=document.getElementById('studio-dialog');if(!dialog.open)dialog.showModal();render();feedback('正在读取项目制作状态…');
    try{if(E.dirty)await E.persistStateNow();await refresh();}catch(err){feedback(err.message,true);}
  }
  async function update(payload){
    if(busy)return;busy=true;
    const key=editKey(payload.action,payload.cardId,payload.versionUrl),submitted=JSON.stringify(editDrafts.get(key));
    try{if(E.dirty)await E.persistStateNow();const result=await U.post(url('/api/studio/update'),{...payload,revision:E.revision});E.acceptServerState(result.state);data={...data,quality:result.quality};if(JSON.stringify(editDrafts.get(key))===submitted)editDrafts.delete(key);render();feedback('已保存。审核通过后，等待中的依赖任务会自动继续。');}
    catch(err){feedback(err.message,true);}finally{busy=false;}
  }
  function stopPlayer(){
    playerEpoch++;const video=document.getElementById('studio-player');if(!video)return;
    video.onloadedmetadata=video.ontimeupdate=video.onended=video.onerror=null;video.pause();
  }
  function play(){
    const token=++playerEpoch,videos=filteredVideos(),video=document.getElementById('studio-player');if(!video||!videos.length)return;
    const current=()=>token===playerEpoch;
    let index=playMode==='seam'?(seamPart===0?seamIndex-1:seamIndex):playIndex;
    if(index<0||index>=videos.length){stopPlayer();return;}
    const c=videos[index],v=version(c.id),label=document.getElementById('studio-player-label');
    if(!v?.localUrl){video.pause();label.textContent=`${c.code} 缺失生成版本`;if(playMode==='episode'&&document.getElementById('studio-skip-missing')?.checked){playIndex++;play();}return;}
    if(playMode==='seam'&&(!videos[index+(seamPart===0?1:-1)]||videos[index+(seamPart===0?1:-1)].episodeId!==c.episodeId)){video.pause();label.textContent='此接点跨集，请选择同一集内接点';return;}
    const duration=v.media?.duration||E.state.items[c.id]?.durationOverride||c.duration||5,start=v.trim?.in||0,end=v.trim?.out||duration;
    const from=playMode==='seam'&&seamPart===0?Math.max(start,end-2):start;
    const to=playMode==='seam'&&seamPart===1?Math.min(end,start+2):end;
    let advancing=false;const advance=()=>{if(!current()||advancing)return;advancing=true;if(playMode==='seam')seamPart=1-seamPart;else playIndex++;play();};
    video.onloadedmetadata=()=>{if(!current())return;video.currentTime=Math.min(from,video.duration||from);video.play().catch(()=>{if(current())label.textContent+=' · 点击播放器继续';});};
    video.ontimeupdate=()=>{if(video.currentTime>=to-0.025)advance();};video.onended=advance;
    video.onerror=()=>{if(!current())return;label.textContent=`${c.code} 媒体文件读取失败`;};
    label.textContent=`${c.code} · ${c.title||c.name} · ${from.toFixed(2)}–${to.toFixed(2)}s · ${status(c.id)}`;
    video.src=v.localUrl;video.load();
  }
  window.MANJU_STUDIO={show,enhance(panel,tab){
    if(!E?.hasActiveProject)return;
    panel.querySelectorAll('[data-card-id]').forEach(el=>{if(el.querySelector('.studio-review-strip'))return;const id=el.dataset.cardId,v=version(id);if(!v)return;el.insertAdjacentHTML('beforeend',`<div class="studio-review-strip"><span>${status(id)}</span><button type="button" class="btn-ghost-sm" data-studio-review-card="${esc(id)}">审核 / 查看影响</button></div>`);});
    if(['videos','storyboard','exports','overview','episode','library'].includes(tab)){const heading=panel.querySelector('.page-actions,.section-meta-pills');if(heading&&!heading.querySelector('[data-studio-open]'))heading.insertAdjacentHTML('beforeend',`<button type="button" class="btn-secondary" data-studio-open="${tab==='exports'?'delivery':tab==='videos'||tab==='storyboard'?'player':'review'}">${tab==='exports'?'导出成片与项目包':tab==='videos'||tab==='storyboard'?'整集连播 / 衔接检查':'制作审核与检查'}</button>`);}
  },init(engine,ui){
    E=engine;U=ui;
    document.body.insertAdjacentHTML('beforeend','<dialog id="studio-dialog" class="studio-dialog studio-control-dialog" aria-label="制作检查"><div id="studio-content"></div></dialog>');
    if(E.hasActiveProject)document.querySelector('.project-tools')?.insertAdjacentHTML('beforeend','<button class="btn-secondary studio-trigger" type="button" data-studio-open="review">制作检查</button>');
    document.getElementById('studio-dialog').addEventListener('close',stopPlayer);
    setInterval(()=>{if(document.getElementById('studio-dialog').open&&!busy&&['tasks','delivery'].includes(section))refresh();},4000);
    document.addEventListener('click',async event=>{
      const t=event.target.closest('button');if(!t)return;
      if(t.dataset.studioOpen){await show(t.dataset.studioOpen);return;}
      if(t.dataset.studioReviewCard){await show('review',t.dataset.studioReviewCard);return;}
      if(t.dataset.studioSection){stopPlayer();section=t.dataset.studioSection;render();return;}
      if(t.hasAttribute('data-studio-director-agent')){const ids=filteredVideos().map(c=>c.id);document.getElementById('studio-dialog').close();window.MANJU_PROJECT_AGENT.show(`请按共用导演规范检查${episode?'当前分集 '+episode:'当前项目'}的剧本、分镜和提示词，关注人物动机、剧情变化、重复问答、镜头用途、表演视线和切镜/续拍矛盾。先读原文与完整提示词，已生成视频用 read.video 分批取证。镜头ID：${ids.slice(0,40).join('、')}。先解释具体问题与依据，再给可预览的改进计划；不要立即改动或批量重生成。超过读取范围时明确未检查部分。`);return;}
      if(t.dataset.studioInspect){focusId=t.dataset.studioInspect;render();return;}
      if(t.hasAttribute('data-studio-refresh')){await refresh();return;}
      if(t.dataset.studioReview){const selected=Number(document.getElementById('studio-version-select').value),versionUrl=renderedReview?.versions[selected],index=(E.state.items[focusId]?.versions||[]).findIndex(v=>v.localUrl===versionUrl);if(index<0){feedback('版本已变更，请重新选择后审核。',true);return;}await update({action:'review',cardId:focusId,index,versionUrl,status:t.dataset.studioReview,note:document.getElementById('studio-review-note').value});return;}
      if(t.hasAttribute('data-studio-select-affected')){for(const r of reviewRows())if(r.needsReview||r.reviewStatus==='needs_redo')checked.add(r.id);render();return;}
      if(t.hasAttribute('data-studio-regenerate')){const result=await window.MANJU_BACKGROUND.enqueue([...checked]);if(result){checked.clear();await refresh();feedback('所选项已加入重做队列；未通过的依赖会阻止后续镜头。');}else feedback('未能加入队列，保留当前选择，请处理错误后重试。',true);return;}
      if(t.dataset.studioPlaymode){stopPlayer();playMode=t.dataset.studioPlaymode;seamPart=0;render();return;}
      if(t.hasAttribute('data-studio-play')){playIndex=0;seamPart=0;play();return;}
      if(t.hasAttribute('data-studio-player-stop')){stopPlayer();return;}
      if(t.hasAttribute('data-studio-play-shot')){playMode='episode';playIndex=Number(t.dataset.studioPlayShot);play();return;}
      if(t.dataset.studioQueue||t.dataset.studioReconcile||t.dataset.studioConfirmRetry){const action=t.dataset.studioQueue||(t.dataset.studioReconcile?'reconcile':'confirm-retry');await window.MANJU_BACKGROUND.action(action,t.dataset.studioReconcile||t.dataset.studioConfirmRetry);await refresh();return;}
      if(t.dataset.studioTask){busy=true;t.disabled=true;try{if(E.dirty)await E.persistStateNow();const id=t.dataset.taskId,isAgent=id.startsWith('agent_');await U.post(url(isAgent?'/api/agent/task-command':'/api/production/task-command'),{taskId:id,action:t.dataset.studioTask});await refresh();}catch(err){feedback(err.message,true);}finally{busy=false;t.disabled=false;}return;}
      if(t.dataset.studioDelivery){if(busy)return;busy=true;t.disabled=true;exportIssues=[];try{if(E.dirty)await E.persistStateNow();const result=await U.post(url('/api/delivery/start'),{kind:t.dataset.studioDelivery,episodeId:episode||null,revision:E.revision});await refresh();feedback(result.reused?'相同内容已有导出任务，正在继续等待原任务。':'已开始导出，可在下方查看进度。');}catch(err){exportIssues=Array.isArray(err.issues)?err.issues:[];render();feedback(err.message,true);}finally{busy=false;t.disabled=false;}}
    });
    document.addEventListener('input',event=>{if(event.target.closest?.('#studio-content')){editorEpoch++;rememberInput(event.target);}});
    document.addEventListener('change',event=>{if(event.target.closest?.('#studio-content')){editorEpoch++;rememberInput(event.target);}const t=event.target;if(t.id==='studio-episode'){stopPlayer();episode=t.value;checked.clear();exportIssues=[];if(!reviewRows().some(r=>r.id===focusId))focusId='';playIndex=0;seamIndex=1;render();}if(t.id==='studio-review-mode')update({action:'mode',mode:t.value});if(t.dataset.studioCheck){t.checked?checked.add(t.dataset.studioCheck):checked.delete(t.dataset.studioCheck);const button=document.querySelector('[data-studio-regenerate]');if(button)button.disabled=!checked.size;const count=document.getElementById('studio-selected-count');if(count)count.textContent=`已选择 ${checked.size} 项`;}if(t.id==='studio-seam-select'){stopPlayer();seamIndex=Number(t.value);seamPart=0;}if(t.id==='studio-version-select'){const url=renderedReview?.versions[Number(t.value)];if(url)inspections.set(editKey('selection',focusId,''),url);render();}});
    document.addEventListener('change',async event=>{
      const input=event.target;if(!input.hasAttribute?.('data-studio-subtitle-file'))return;
      const file=input.files?.[0];if(!file)return;
      try{
        if(file.size>2*1024*1024)throw new Error('字幕文件不能超过2MB');
        const form=input.closest('form'),text=await file.text();
        const textarea=form.querySelector('textarea[name="srt"]');textarea.value=text;rememberInput(textarea);
        feedback('字幕已载入编辑框，检查时间后点击「保存字幕校准」。');
      }catch(error){feedback(error.message,true);}finally{input.value='';}
    });
    document.addEventListener('submit',async event=>{const form=event.target;if(form.dataset.studioTrim){event.preventDefault();const values=Object.fromEntries(new FormData(form));await update({action:'trim',cardId:form.dataset.studioTrim,versionUrl:form.dataset.versionUrl,in:Number(values.in),out:Number(values.out)});}if(form.dataset.studioVariant){event.preventDefault();const values=Object.fromEntries(new FormData(form));await update({action:'variant',cardId:form.dataset.studioVariant,...values,episodeId:episode||null});}if(form.dataset.studioSubtitles){event.preventDefault();const values=Object.fromEntries(new FormData(form));await update({action:'subtitles',cardId:form.dataset.studioSubtitles,versionUrl:form.dataset.versionUrl,srt:values.srt});}});
  }};
})();
