(function () {
  "use strict";
  let E, U;
  let busy = false;
  let message = "";
  let failed=false;
  let activity=null,alignActivity=null;
  let polling = false;
  let selectedShot = null;
  let selectedTab = "all";
  let durationChoice = 0;
  let shootingModeChoice = "standard";
  let countChoice = "";
  let aligning = false;
  let alignError = "";
  let alignInstruction = "";
  let alignProposal = null;
  let appendOpen = false;
  let appendMode = "ai";
  let appendText = "";
  let appendTitle = "";
  let appendSynopsis = "";
  let appendCliffhanger = "";
  let appendDuration = 0;
  let appendCount = "";
  let appendManualDuration = 90;
  let appendFile = null;
  let storyIdea='';
  function storyEditor(locked){
    const value=E.state.script||'',disabled=busy||locked;
    return `<section class="studio-panel source-editor story-documents"><div id="story-document-panel"><div class="panel-heading"><h3>剧本正文</h3><span id="story-section-count">${value.length.toLocaleString()} 字</span></div><label class="sr-only" for="source-text">剧本正文</label><textarea id="source-text" class="story-section-editor" rows="19" maxlength="1000000" ${disabled?'disabled':''} placeholder="按集与场景编写时间地点、出场人物、动作和对白，或直接粘贴已有小说与剧本……">${U.e(value)}</textarea><div class="source-editor-actions"><span>${locked?'本集已进入制作，正文保留；如需大改请新建项目。':'输入后自动保存到当前项目'}</span><button type="button" class="btn-secondary" data-save-story ${disabled?'disabled':''}>保存剧本正文</button></div></div><details class="story-import"><summary>导入已有小说或剧本</summary><p class="form-hint">导入 TXT / Markdown / DOCX 文件，内容自动填入剧本正文。</p><label class="source-drop ${busy||locked?'disabled':''}"><strong>${U.e(P()?.source?.filename||'选择 TXT / Markdown / DOCX')}</strong><small>最大 12MB，支持 UTF-8 / GB18030</small><input id="source-file" type="file" accept=".txt,.md,.docx" ${busy||locked?'disabled':''}></label></details></section>`;
  }
  function storyStarter(){
    return `<section class="studio-panel story-starter"><div><span class="eyebrow">从一句话开始</span><h3>让 Agent 帮你写自己的故事</h3><p>输入故事想法，带到 Agent 中补充要求后发送。先预览剧本，确认后保存到当前项目。</p></div><label class="sr-only" for="story-idea">想创作什么故事</label><textarea id="story-idea" rows="2" maxlength="8000" placeholder="例如：写一个都市校园双向暗恋故事，女主主动、男主外冷内热，共6集，结局温暖。">${U.e(storyIdea)}</textarea><div class="form-actions"><button type="button" class="btn-primary" data-story-agent ${busy?'disabled':''}>${U.spark} 交给项目 Agent 创作</button></div></section>`;
  }
  function editStoryBody(text){
    E.state.script=text;
    const p=P();if(p){if(p.episodes?.some(e=>e.prepared))p.storyContextNeedsReview=true;else Object.assign(p,{episodes:[],confirmed:false,stage:'source'});if(p.source)p.source.characters=(E.state.script||'').length;}
    const count=document.getElementById('story-section-count');if(count)count.textContent=`${text.length.toLocaleString()} 字`;
    const analyze=document.querySelector('[data-analyze-source]');if(analyze)analyze.disabled=busy||Boolean(p?.episodes?.some(e=>e.prepared))||!E.state.script?.trim();
    E.scheduleSaveState();
  }
  const page = document.body.dataset.page;
  let episodeId = new URL(window.location.href).searchParams.get("episode");
  const groupNames = {characters:"角色", scenes:"场景", props:"道具"};
  const P = () => E.state.production;
  const ep = () => P()?.episodes?.find(item => item.id === episodeId);
  const route = (page, episode) => `/${page}.html?project=${encodeURIComponent(E.data.project.id)}${episode ? `&episode=${encodeURIComponent(episode)}`:""}`;
  function selectInitialEpisode(){
    const episodes=P()?.episodes||[];
    if(episodeId||!['storyboard','episode'].includes(page)||episodes.length!==1)return;
    episodeId=episodes[0].id;
    const current=new URL(window.location.href);current.searchParams.set('episode',episodeId);
    window.history?.replaceState(null,'',current.href);
  }
  function videoEpisodePicker(){
    const episodes=P()?.episodes||[];
    return U.heading('VIDEO PRODUCTION',episodeId?'未找到指定集数':'选择要创作的一集',episodeId?'此集可能已移除，请从当前项目重新选择。':'选择分集，查看已有视频或继续创作。')+
      `<div class="episode-grid">${episodes.map(item=>{const videos=E.data.videos.filter(v=>v.episodeId===item.id),done=videos.filter(v=>E.state.items[v.id]?.versions?.length).length;return `<article class="studio-panel episode-card"><span class="eyebrow">EPISODE ${String(item.number).padStart(2,'0')}</span><h3>第 ${item.number} 集 · ${U.e(item.title)}</h3><p>${U.e(item.synopsis||'')}</p><div class="episode-card-stats"><span>${videos.length} 个镜头</span><span>已生成 ${done} 个</span><span>${ready(item)?'可以生成视频':item.prepared?'参考素材待准备 / 审核':'待规划分镜'}</span></div><a class="btn-primary wide-button" href="${route(videos.length?'storyboard':'episode',item.id)}" data-navigate>${videos.length?'查看 / 创作本集视频':'进入本集准备'} ${U.arrow}</a></article>`;}).join('')}</div>`;
  }
  function directionPreview(item){
    const plan=item.directionDraft?.plan;if(!plan)return '';
    const assessment=plan.directorAssessment||{},shots=plan.shotPlan||plan.shots||[];
    const used=shots.reduce((n,s)=>n+Number(s.editSeconds||5),0);
    return `<section class="studio-panel director-preview"><div class="list-heading"><div><h3>开拍前 · 导演方案</h3><p>${shots.length} 段生成素材 × 5秒 · 建议成片约 ${used.toFixed(1)} 秒（需生成后实际裁切）</p></div></div><p>${U.e(assessment.intent||'结合下列节拍检查本集观看动机。')}</p>${assessment.relationships?`<p>人物关系：${U.e(assessment.relationships)}</p>`:''}${(assessment.issues||[]).map(x=>`<p class="studio-impact">${U.e(x)}</p>`).join('')}<details><summary>查看剧情节拍与镜头用途</summary>${(assessment.beats||[]).map(b=>`<article><strong>${U.e(b.id)} · ${U.e(b.purpose)}</strong><p>依据：${U.e(b.sourceText)}</p><p>${U.e(b.action)} → ${U.e(b.reaction)} · ${U.e(b.change)}</p></article>`).join('')}${shots.map((s,i)=>`<article><strong>${i+1}. ${U.e(s.title)} · ${U.e(s.shotSize||'景别待明确')}</strong><p>${U.e(s.directorNote||s.summary)}</p><p>${U.e(s.performance||'')}</p><p>${U.e(s.dialogue||'无对白')} · 建议使用 ${U.e(s.editSeconds||5)} 秒 · ${s.chainPrevious?'连续续拍':'独立切镜'}</p></article>`).join('')}</details><p>结尾：${U.e(assessment.ending||'检查信息落点与人物反应。')}</p>${assessment.soundIntent?`<p>声音意图：${U.e(assessment.soundIntent)}</p>`:''}<button class="btn-secondary" data-plan-direction ${busy?'disabled':''}>重新规划导演方案</button></section>`;
  }
  function asset(id) {
    for (const group of Object.keys(groupNames)) {
      const card = E.data[group].find(item => item.id === id);
      if (card) return {...card, group};
    }
    return null;
  }
  function ready(episode) {
    return Boolean(P()?.confirmed && episode?.prepared && episode.videoIds?.length && (episode.assetIds||[]).every(id => {const item=E.state.items[id]||{},v=E.getActiveVersion(item);return v?.localUrl&&!item.needsReview&&(!v.review||['approved','legacy'].includes(v.review.status));}));
  }
  function flow(step) {
    return `<nav class="production-flow" aria-label="制作流程">${[["01","故事创作"],["02","确认分集"],["03","分镜与素材"],["04","视频创作"]].map(([num,label],i)=>`<span class="${i===step?"current":i<step?"complete":""}"><i>${i<step?"✓":num}</i>${label}</span>`).join("")}</nav>`;
  }
  function statusBar() {
    const canReanalyze = !(P()?.episodes || []).some(item => item.prepared);
    const backBtn = canReanalyze && page !== "import" ? `<a class="btn-secondary" href="${route("import")}" data-navigate>返回修改时长 / 重新分集</a>` : "";
    const recoverBtn = message && /中断|检查点|暂停/.test(message) ? `<button type="button" class="btn-secondary" data-studio-open="tasks">打开任务恢复</button>` : "";
    const details=window.MANJU_PROJECT_AGENT?.activityMarkup?.(activity,{live:busy})||"";
    return (busy ? `<div class="production-busy" role="status"><span class="thinking-dot"></span><div><strong>AI 正在处理制作内容</strong><p>${U.e(activity?.status==="running"?activity.message:message || "请求已提交，请稍候…")}</p></div></div>` : failed || (!message && E.state.productionError) ? `<div class="production-error" role="alert"><span>${U.e(message||E.state.productionError)}</span>${backBtn}</div>` : message ? `<div class="production-message" role="status"><span>${U.e(message)}</span>${recoverBtn}${backBtn}</div>` : "")+details;
  }
  function renderSource() {
    const source = P()?.source;
    const locked = P()?.episodes?.some(item=>item.prepared);
    return U.heading("STORY FIRST", "故事创作", "用一句话开始原创，或直接粘贴、导入剧本正文。") + flow(0) + statusBar() + storyStarter() + `
    <div class="source-layout">${storyEditor(locked)}
      <aside class="source-options"><section class="studio-panel"><h3>改编目标</h3><label class="form-field">视觉风格<input data-project-field="styleName" value="${U.e(E.data.project.styleName)}" maxlength="100" ${busy||locked?"disabled":""}></label><label class="form-field">拍摄节奏模式<select id="episode-shooting-mode" ${busy||locked?"disabled":""}>${[["onetake","一镜到底（按连续动作与空间调度）"],["standard","常规影视切镜（推荐 · 按叙事选择景别）"]].map(([value,label])=>`<option value="${value}" ${shootingModeChoice===value?"selected":""}>${label}</option>`).join("")}</select></label><label class="form-field">每集目标时长<select id="episode-duration" ${busy||locked?"disabled":""}>${[[0,"由 AI 推荐（按剧情、对白与反应评估）"],[30,"30 秒"],[60,"1 分钟"],[90,"1 分 30 秒"],[120,"2 分钟"],[180,"3 分钟"],[300,"5 分钟"]].map(([value,label])=>`<option value="${value}" ${durationChoice===value?"selected":""}>${label}</option>`).join("")}</select></label><label class="form-field">期望集数（可选）<input id="episode-count" type="number" min="1" max="60" value="${U.e(countChoice)}" placeholder="留空，由 AI 推荐" ${busy||locked?"disabled":""}></label><p class="form-hint">先分析人物意图和剧情节拍，再规划镜头。生成素材每段约5秒，成片使用时长可不同；对白不设字数配额。</p><button class="btn-primary wide-button" data-analyze-source ${busy||locked||!E.state.script?.trim()?"disabled":""}>${U.spark} AI 分析并生成集数</button>${P()?.episodes?.length?`<a class="btn-secondary wide-button" href="${route("episodes")}" data-navigate>查看已有分集方案 ${U.arrow}</a>`:""}</section><section class="studio-panel source-next"><span class="metric-icon mint">${U.spark}</span><h3>接下来会发生什么？</h3><p>① 按剧情变化评估时长与集数<br>② 预览每集故事与收尾<br>③ 确认分集，选择要制作的一集<br>④ 预览导演方案，再展开分镜提示词与素材需求<br>⑤ 逐镜生成视频（支持看上一镜真实尾帧 AI 对齐改写）</p></section></aside></div>`;
  }
  function renderAppendPanel(episodes) {
    if (!appendOpen) return "";
    const nextNum = episodes.length + 1;
    const remaining = Math.max(0, 60 - episodes.length);
    return `<section class="studio-panel append-episode-panel" id="append-episode-panel">
      <div class="append-episode-head">
        <div>
          <span class="eyebrow">CONTINUE STORY · ADD EPISODES</span>
          <h3>向后追加新集数（保留前 ${episodes.length} 集与全部已生成素材）</h3>
          <p>不会覆盖前面已制作的分集；新集在规划分镜时会自动复用当前项目已有的角色、场景和道具参考图。</p>
        </div>
        <button type="button" class="btn-ghost-sm" data-close-append-episode ${busy?"disabled":""}>收起</button>
      </div>
      <div class="append-mode-tabs" role="tablist" aria-label="新增集数方式">
        <button type="button" role="tab" aria-selected="${appendMode==="ai"}" class="${appendMode==="ai"?"active":""}" data-append-mode="ai" ${busy?"disabled":""}>追加后续正文 · AI 自动拆新集</button>
        <button type="button" role="tab" aria-selected="${appendMode==="manual"}" class="${appendMode==="manual"?"active":""}" data-append-mode="manual" ${busy?"disabled":""}>手动新增单集（第 ${nextNum} 集）</button>
      </div>
      ${appendMode==="ai"
        ? `<div class="append-episode-row">
            <label class="form-field">新增每集目标时长<select id="append-episode-duration" ${busy?"disabled":""}>${[[0,"由 AI 推荐（按新增剧情节奏评估）"],[30,"30 秒"],[60,"1 分钟"],[90,"1 分 30 秒"],[120,"2 分钟"],[180,"3 分钟"],[300,"5 分钟"]].map(([v,l])=>`<option value="${v}" ${appendDuration===v?"selected":""}>${l}</option>`).join("")}</select></label>
            <label class="form-field">期望新增集数（可选，最多 ${remaining} 集）<input id="append-episode-count" type="number" min="1" max="${remaining}" value="${U.e(appendCount)}" placeholder="留空，由 AI 自动拆集" ${busy?"disabled":""}></label>
          </div>`
        : `<div class="append-episode-row">
            <label class="form-field">第 ${nextNum} 集标题<input id="append-manual-title" type="text" maxlength="200" value="${U.e(appendTitle)}" placeholder="例如：深山采药遇险" ${busy?"disabled":""}></label>
            <label class="form-field">目标时长<select id="append-manual-duration" ${busy?"disabled":""}>${[[30,"30 秒"],[60,"1 分钟"],[90,"1 分 30 秒"],[120,"2 分钟"],[180,"3 分钟"],[300,"5 分钟"]].map(([v,l])=>`<option value="${v}" ${appendManualDuration===v?"selected":""}>${l}</option>`).join("")}</select></label>
          </div>
          <div class="append-episode-row">
            <label class="form-field">本集简介（可选，留空自动截取开头）<input id="append-manual-synopsis" type="text" maxlength="500" value="${U.e(appendSynopsis)}" placeholder="一句话概括本集核心剧情" ${busy?"disabled":""}></label>
            <label class="form-field">收尾 / 悬念（可选）<input id="append-manual-cliffhanger" type="text" maxlength="300" value="${U.e(appendCliffhanger)}" placeholder="例如：林远在山洞深处发现了神秘足迹" ${busy?"disabled":""}></label>
          </div>`}
      <label class="form-field">${appendMode==="ai"?"新追加的后续小说 / 剧本正文":"第 " + nextNum + " 集剧本正文"}
        <textarea id="append-episode-text" rows="8" maxlength="1000000" ${busy?"disabled":""} placeholder="${appendMode==="ai"?"粘贴后续章节正文（从第 " + nextNum + " 集开始的内容），或点击下方按钮导入 TXT / Markdown / DOCX 文件…":"粘贴或编写第 " + nextNum + " 集的剧本正文…"}">${U.e(appendText)}</textarea>
      </label>
      <div class="append-episode-actions">
        <div class="episode-confirm-actions">
          <label class="btn-secondary append-file-btn ${busy?"disabled":""}">导入 TXT / MD / DOCX<input id="append-episode-file" type="file" accept=".txt,.md,.docx" ${busy?"disabled":""}></label>
          ${appendFile ? `<span class="form-hint">已选文件：${U.e(appendFile.filename)} <button type="button" class="btn-ghost-sm" data-clear-append-file>清除</button></span>` : `<span class="form-hint">新增正文 ${appendText.length.toLocaleString()} 字 · 会自动拼接到项目正文末尾</span>`}
        </div>
        ${appendMode==="ai"
          ? `<button type="button" class="btn-primary" data-submit-append-ai ${busy||(!appendText.trim()&&!appendFile)?"disabled":""}>${U.spark} 追加正文并拆出新集数</button>`
          : `<button type="button" class="btn-primary" data-submit-append-manual ${busy||!appendTitle.trim()||(!appendText.trim()&&!appendFile)?"disabled":""}>＋ 直接新增第 ${nextNum} 集</button>`}
      </div>
    </section>`;
  }
  function renderEpisodes() {
    const episodes = P()?.episodes || [];
    if (!episodes.length) return U.heading("EPISODE PLANNING", "分集规划", "先导入故事，获得适合改编的集数方案。") + flow(1) + statusBar() + U.empty("故事还没有分集", "上传或粘贴原文后，让 AI 评估集数、剧情范围和每集的收尾。", `<a class="btn-primary" href="${route("import")}" data-navigate>导入原文 ${U.arrow}</a>`);
    const confirmed = P().confirmed;
    const hasPrepared = episodes.some(item => item.prepared);
    const rationaleActions = !confirmed
      ? `<div class="episode-confirm-actions"><a class="btn-secondary" href="${route("import")}" data-navigate>调整集数与时长后重新分析</a><button class="btn-primary" data-confirm-episodes ${busy?"disabled":""}>确认这 ${episodes.length} 集，下一步 ${U.arrow}</button></div>`
      : (!hasPrepared ? `<div class="episode-confirm-actions"><a class="btn-secondary" href="${route("import")}" data-navigate>返回修改时长 / 重新分集</a></div>` : "");
    const allSameDuration = episodes.every(item => item.durationSeconds === episodes[0].durationSeconds);
    const totalSeconds = episodes.reduce((sum, item) => sum + Number(item.durationSeconds || 0), 0);
    const durationSummary = P()?.durationMode === "auto"
      ? (allSameDuration ? `AI 推荐每集 ${episodes[0].durationSeconds} 秒` : `AI 推荐总时长 ${totalSeconds} 秒（按每集节奏评估）`)
      : `每集目标 ${episodes[0].durationSeconds} 秒`;
    const headerActions = `<button type="button" class="btn-primary" data-toggle-append-episode ${busy||episodes.length>=60?"disabled":""}>${appendOpen?"收起新增集数":"＋ 追加后续 / 新增集数"}</button><a class="btn-secondary" href="${route("import")}" data-navigate>${hasPrepared ? "查看原文" : "返回修改原文与时长"}</a>`;
    const addCard = episodes.length < 60
      ? `<button type="button" class="studio-panel episode-card add-episode-card" data-toggle-append-episode ${busy?"disabled":""}><span class="empty-icon">${U.plus || "＋"}</span><strong>＋ 追加第 ${episodes.length + 1} 集及后续剧情</strong><small>直接补充后续正文由 AI 自动拆新集，或手动新增单集，复用当前全部角色与场景</small></button>`
      : "";
    return U.heading("EPISODE PLANNING", confirmed ? "选择要制作的一集" : "确认你的分集方案", `共 ${episodes.length} 集 · ${durationSummary} · 已分析 ${Number(P().coveredCharacters || E.state.script?.length || 0).toLocaleString()} 字`, headerActions) + flow(1) + statusBar() + renderAppendPanel(episodes) + `<section class="studio-panel episode-rationale"><div><span class="eyebrow">ADAPTATION PLAN</span><h3>${confirmed?"分集方案已确认":`AI 建议改编为 ${episodes.length} 集`}</h3><p>${U.e(P().reasoning || "每集按剧情推进与自然悬念划分。")}</p></div>${rationaleActions}</section><div class="episode-grid">${episodes.map(item=>{
      const done = item.assetIds.filter(id=>E.state.items[id]?.versions?.length).length;
      return `<article class="studio-panel episode-card"><div class="episode-card-number"><span>EPISODE ${String(item.number).padStart(2,"0")}</span><span class="badge ${ready(item)?"badge-ready":"badge-idle"}">${ready(item)?"可以创作视频":item.prepared?"素材准备中":confirmed?"待拆分镜":"待确认"}</span></div><h3>第 ${item.number} 集 · ${U.e(item.title)}</h3><p>${U.e(item.synopsis)}</p><div class="episode-hook"><span>收尾 / 悬念</span>${U.e(item.cliffhanger || "按故事自然落点结束")}</div><div class="episode-card-stats"><span>${item.durationSeconds} 秒</span><span>${item.prepared?`${item.videoIds.length} 个镜头`:`镜头数由剧情节拍决定`}</span>${item.prepared?`<span>素材 ${done}/${item.assetIds.length}</span>`:""}</div>${confirmed?`<a class="btn-primary wide-button" href="${route("episode",item.id)}" data-navigate>${item.prepared?"继续本集制作":"进入本集，准备分镜"} ${U.arrow}</a>`:`<button class="btn-secondary wide-button" disabled>确认分集后开放制作</button>`}</article>`;
    }).join("")}${addCard}</div>`;
  }
  function renderEpisode() {
    const item = ep();
    if (!item || !P()?.confirmed) return U.heading("EPISODE WORKSPACE", "本集准备", "先确认分集方案，再选择要制作的一集。") + U.empty("尚未选择集数", "分集列表会保留每一集的素材准备与制作进度。", `<a class="btn-primary" href="${route("episodes")}" data-navigate>选择集数 ${U.arrow}</a>`);
    const canReanalyze = !(P()?.episodes || []).some(e => e.prepared);
    const readyCount = item.assetIds.filter(id=>E.state.items[id]?.versions?.length).length;
    const pendingIds = item.assetIds.filter(id=>{const it=E.state.items[id]||{},v=E.getActiveVersion(it);return v?.localUrl && !it.needsReview && v.review?.status==="pending";});
    const redoCount = item.assetIds.filter(id=>E.getActiveVersion(E.state.items[id]||{})?.review?.status==="needs_redo").length;
    let assets = item.assetIds.map(asset).filter(Boolean);
    if (selectedTab!=="all") assets=assets.filter(a=>a.group===selectedTab);
    const headerActions = `${canReanalyze ? `<a class="btn-secondary" href="${route("import")}" data-navigate>返回修改时长 / 重新分集</a>` : ""}<a class="btn-secondary" href="${route("episodes")}" data-navigate>返回分集</a>`;
    return U.heading(`EPISODE ${String(item.number).padStart(2,"0")} · PREPRODUCTION`, `第 ${item.number} 集 · ${U.e(item.title)}`, "先完成分镜规划和参考素材，再进入逐镜视频创作。", headerActions) + flow(2) + statusBar() + `<section class="studio-panel episode-synopsis"><div><span class="eyebrow">本集故事</span><p>${U.e(item.synopsis)}</p></div><span class="badge badge-code">${item.durationSeconds} 秒目标 · 素材约5秒/段</span></section>` + directionPreview(item) + (!item.prepared ? `<section class="studio-panel episode-prepare"><span class="empty-icon">${U.spark}</span><h3>让 AI 为这一集做好开拍准备</h3><p>先检查人物关系、剧情变化和镜头用途，预览节拍及表演方案；确认后再展开完整提示词与参考绑定。</p><div class="episode-confirm-actions"><button class="btn-primary" data-prepare-episode ${busy?"disabled":""}>${U.spark} ${item.directionDraft?"采用方案并展开分镜提示词":"先规划剧情节拍与导演方案"}</button>${canReanalyze ? `<a class="btn-secondary" href="${route("import")}" data-navigate>返回修改时长 / 重新分集</a>` : ""}</div></section>` : `<section class="episode-readiness studio-panel"><div><h3>${ready(item)?"本集素材已就绪":"检查并审核本集参考图"}</h3><p>${item.videoIds.length} 个镜头 · 参考素材 ${readyCount}/${item.assetIds.length} 已生成${pendingIds.length?` · <strong>${pendingIds.length} 张待审核</strong>`:""}${redoCount?` · ${redoCount} 张需重做`:""}</p>${!ready(item)&&readyCount===item.assetIds.length&&pendingIds.length?`<p class="form-hint">参考图已全部生成，但「生成完」不等于「审核通过」：请先在下方逐张预览，确认人物、场景、道具无误后审核放行，视频创作才会开放。</p>`:""}<div class="studio-progress"><i style="width:${item.assetIds.length?readyCount/item.assetIds.length*100:100}%"></i></div></div><div class="episode-confirm-actions"><button class="btn-secondary" data-generate-assets ${readyCount===item.assetIds.length?"disabled":""}>顺序生成缺失素材 (${item.assetIds.length-readyCount})</button>${pendingIds.length?`<button class="btn-primary" data-approve-all-assets ${busy?"disabled":""}>✓ 一键通过全部参考图（${pendingIds.length} 张待审核）</button>`:""}${ready(item)?`<a class="btn-primary" href="${route("storyboard",item.id)}" data-navigate>进入第 ${item.number} 集视频创作 ${U.arrow}</a>`:`<button class="btn-primary" disabled>${pendingIds.length?`还有 ${pendingIds.length} 张参考图待审核`:"素材审核通过后开放视频创作"}</button>`}</div></section><div class="list-heading"><div><h3>本集素材清单</h3><p>相同名称的已有素材会复用，生成版本继续保留。</p></div><div class="library-tabs">${[["all","全部"],...Object.entries(groupNames)].map(([key,name])=>`<button class="filter-btn ${selectedTab===key?"active":""}" data-production-filter="${key}">${name}</button>`).join("")}</div></div><div class="episode-assets">${assets.map(card=>{const version=E.getActiveVersion(E.state.items[card.id] || {});const job=E.state.runningJobs[card.id];return `<article class="studio-panel episode-asset"><div class="episode-asset-image">${version?`<img src="${U.e(version.localUrl)}" alt="${U.e(card.name)}">`:`<span>${U.film}</span>`}</div><div><span class="eyebrow">${groupNames[card.group]}</span><h3>${U.e(card.name)}</h3><small>${job?U.e(job.statusText):version?(E.state.items[card.id]?.needsReview?"需要复核":version.review?.status==="pending"?"待审核":version.review?.status==="needs_redo"?"需重做":"已生成"):"待生成"}</small></div><div class="episode-asset-actions">${version?`<button class="btn-ghost-sm" data-studio-review-card="${U.e(card.id)}">审核结果</button>`:""}<button class="btn-ghost-sm" data-edit-card="${U.e(card.id)}" data-group="${card.group}">编辑</button><button class="btn-secondary" data-generate-asset="${U.e(card.id)}" ${job?"disabled":""}>${version?"重新生成":"生成图片"}</button></div></article>`;}).join("")}</div><section class="studio-panel shot-plan"><div class="panel-heading"><h3>本集镜头计划</h3><span>${item.videoIds.length} 镜</span></div>${item.videoIds.map((id,index)=>{const card=E.data.videos.find(v=>v.id===id);return `<div class="shot-plan-row"><span>${String(index+1).padStart(2,"0")}</span><div><strong>${U.e(card.title)}</strong><p>${U.e(card.storyQuote)}</p><small>${U.e(card.dialogue || "无对白")}</small></div><span>${card.defaultRefs.length} 张参考图</span></div>`;}).join("")}</section>`);
  }
  function renderVideo() {
    selectInitialEpisode();
    const item = ep();
    if(!item && P()?.episodes?.length)return videoEpisodePicker();
    const videos = item ? E.data.videos.filter(v=>v.episodeId===item.id) : E.data.videos;
    if (!videos.length) return U.heading("VIDEO PRODUCTION", "视频创作", "从分镜计划开始制作。") + U.empty(item?"本集尚未建立分镜":"还没有镜头", "先完成剧情规划与分镜准备，再开始生成视频。", `<a class="btn-primary" href="${route(item?'episode':P()?.episodes?.length?'episodes':'import',item?.id)}" data-navigate>${item?'进入本集准备':P()?.episodes?.length?'选择集数':'导入原文并规划分集'}</a>`);
    const canGenerate=!P()||ready(item);
    const selector=(P()?.episodes?.length||0)>1?`<label class="studio-episode-filter">当前分集<select id="video-episode-select">${P().episodes.map(e=>`<option value="${U.e(e.id)}" ${e.id===item?.id?'selected':''}>第 ${e.number} 集 · ${U.e(e.title)}</option>`).join('')}</select></label>`:'';
    const notice=!canGenerate?`<section class="studio-panel studio-impact" role="status"><strong>已有视频可以查看，新生成需先完成素材审核</strong><p>请在本集准备页补齐并审核参考素材，然后继续提交生成任务。</p><a class="btn-secondary" href="${route('episode',item?.id)}" data-navigate>检查本集素材</a></section>`:'';
    if (!videos.some(v=>v.id===selectedShot)) selectedShot=videos[0].id;
    const current=videos.find(v=>v.id===selectedShot);
    const index=videos.indexOf(current);
    return U.heading(item?`EPISODE ${String(item.number).padStart(2,"0")} · VIDEO PRODUCTION`:"VIDEO PRODUCTION", item?`第 ${item.number} 集 · 视频创作`:"分镜视频创作", `${videos.length} 个镜头 · 已完成 ${videos.filter(v=>E.state.items[v.id]?.versions?.length).length} 个 · 每次专注一个镜头`, `${selector}<button class="btn-secondary" data-generation-settings>生成设置</button><button class="btn-primary" data-generate-episode ${canGenerate?'':'disabled'}>顺序生成未完成镜头</button>`) + notice + `<div class="compact-studio"><aside class="shot-rail"><div class="shot-rail-heading">镜头清单 <span>${videos.length}</span></div>${videos.map((video,i)=>{const job=E.state.runningJobs[video.id];const done=Boolean(E.state.items[video.id]?.versions?.length);return `<button class="shot-rail-item ${selectedShot===video.id?"active":""}" data-select-shot="${U.e(video.id)}"><span class="shot-rail-number">${String(i+1).padStart(2,"0")}</span><span><strong>${U.e(video.title)}</strong><small>${job?"生成中":done?"已生成":"待生成"} · ${video.duration || 5}s</small></span><i class="${done?"done":""}"></i></button>`;}).join("")}</aside><section class="shot-focus"><div class="shot-focus-navigation"><span>${U.e(current.code)} · ${index+1} / ${videos.length}</span><div><button class="btn-ghost-sm" data-select-shot="${U.e(videos[Math.max(0,index-1)].id)}" ${index===0?"disabled":""}>上一镜</button><button class="btn-ghost-sm" data-select-shot="${U.e(videos[Math.min(videos.length-1,index+1)].id)}" ${index===videos.length-1?"disabled":""}>下一镜</button></div></div>${E.renderVideoCardHtml(current)}</section></div>`;
  }
  function prevShotFor(videoId) {
    const item = ep();
    const videos = item ? E.data.videos.filter(v => v.episodeId === item.id) : E.data.videos;
    const idx = videos.findIndex(v => v.id === videoId);
    return idx > 0 ? videos[idx - 1] : null;
  }
  function renderLastFrameAlignHtml(videoId) {
    const prev = prevShotFor(videoId);
    if (!prev) return "";
    const prevVer = E.getActiveVersion(E.state.items[prev.id] || {});
    const hasPrevVideo = Boolean(prevVer?.localUrl);
    const thumb = prevVer?.lastFrameUrl
      ? `<img class="align-prev-thumb" src="${U.e(prevVer.lastFrameUrl)}" alt="${U.e(prev.code)} 尾帧" data-preview-url="${U.e(prevVer.lastFrameUrl)}" data-preview-title="${U.e(prev.code)} 真实尾帧（本镜第 0 帧）">`
      : `<div class="align-prev-thumb align-prev-empty">${hasPrevVideo ? "将自动<br>抽尾帧" : "待生成<br>上一镜"}</div>`;
    const proposal = alignProposal && alignProposal.cardId === videoId ? alignProposal : null;
    return `<div class="lastframe-align-panel">
      <div class="align-panel-head">
        ${thumb}
        <div class="align-panel-meta">
          <strong>一镜到底 · 看上一镜真实尾帧对齐</strong>
          <small>${hasPrevVideo ? `已检测到上一镜 ${U.e(prev.code)}（${U.e(prev.title)}），AI 可直接看图对齐 0.00s 起镜与入画路径` : `先生成上一镜 ${U.e(prev.code)} 视频后，即可让 AI 看着真实尾帧改写本镜提示词`}</small>
        </div>
        <button type="button" class="btn-secondary align-trigger-btn" data-align-prev-frame="${U.e(videoId)}" ${!hasPrevVideo || aligning ? "disabled" : ""}>${aligning ? "识图对齐中…" : "✦ 看尾帧对齐改写"}</button>
      </div>
      ${hasPrevVideo ? `<input type="text" id="align-frame-instruction" class="align-instruction-input" value="${U.e(alignInstruction)}" placeholder="可选补充要求，如：明确人物视线目标，听到回应后先停手再看向对方…" ${aligning ? "disabled" : ""}>` : ""}
      ${aligning ? `<div class="align-status"><span class="thinking-dot"></span>正在把上一镜真实尾帧发给 AI 审片并重写本镜提示词…</div>` : ""}
      ${window.MANJU_PROJECT_AGENT?.activityMarkup?.(alignActivity,{live:aligning})||""}
      ${alignError ? `<p class="form-error align-error" role="alert">${U.e(alignError)}</p>` : ""}
      ${proposal ? `<div class="align-preview-box">
        <div class="align-preview-row"><strong>AI 看到的上一镜尾帧：</strong><span>${U.e(proposal.observedPrevLastFrame || "已读取上一镜尾帧")}</span></div>
        ${proposal.continuityIssuesFixed ? `<div class="align-preview-row"><strong>本次修正点：</strong><span>${U.e(proposal.continuityIssuesFixed)}</span></div>` : ""}
        <div class="align-preview-row"><strong>首帧锁建议：</strong><span class="badge ${proposal.recommendedChainPrevious ? "badge-ready" : "badge-idle"}">${proposal.recommendedChainPrevious ? "建议开启首帧锁" : "建议关闭首帧锁"}</span> <span>${U.e(proposal.chainReason || "")}</span></div>
        <details class="align-prompt-details" open><summary>预览对齐后的完整 H3 提示词（${U.e(proposal.model || "")}）</summary><pre class="align-preview-prompt">${U.e(proposal.prompt)}</pre></details>
        <div class="align-preview-actions">
          <button type="button" class="btn-primary" data-apply-align="sync">应用提示词并同步首帧锁</button>
          <button type="button" class="btn-secondary" data-apply-align="prompt">仅应用提示词</button>
          <button type="button" class="btn-ghost-sm" data-dismiss-align>放弃</button>
        </div>
      </div>` : ""}
    </div>`;
  }
  async function runLastFrameAlign(videoId) {
    if (aligning) return;
    aligning = true; alignError = "";alignActivity=null;
    E.renderMainContent();
    try {
      await E.persistStateNow();
      const result = await window.MANJU_PROJECT_AGENT.requestWithActivity(E.projectApi("/api/shots/align-last-frame"), {cardId: videoId, instruction: alignInstruction},a=>{alignActivity=a;E.renderMainContent();});
      alignProposal = result;
      const prev = prevShotFor(videoId);
      if (prev && result.prevLastFrameUrl) {
        const pv = E.getActiveVersion(E.state.items[prev.id] || {});
        if (pv && !pv.lastFrameUrl) pv.lastFrameUrl = result.prevLastFrameUrl;
      }
      E.showToast("已完成上一镜真实尾帧识图与提示词对齐，请预览确认后应用", "success");
    } catch (error) {
      alignError = error.message;
      E.showToast(error.message, "error");
    } finally {
      aligning = false;
      E.renderMainContent();
    }
  }
  function simplifyVideo(panel) {
    const card=panel.querySelector(".video-card");
    if(!card)return;
    card.classList.add("focused-video-card");
    const currentJob=E.state.runningJobs[selectedShot];
    if(!currentJob)card.querySelector(".card-head")?.insertAdjacentHTML("beforeend",`<button class="btn-primary" data-gen-video="${U.e(selectedShot)}">${E.state.items[selectedShot]?.versions?.length?"重新生成本镜":"生成当前镜头"}</button>`);
    const bodyCols=card.querySelectorAll(".video-card-body > div");
    const mediaCol=bodyCols[0];
    const controlsCol=bodyCols[1];
    mediaCol?.classList.add("shot-media-col");
    controlsCol?.classList.add("shot-controls-col");
    const alignHtml = renderLastFrameAlignHtml(selectedShot);
    if (alignHtml && controlsCol) controlsCol.insertAdjacentHTML("afterbegin", alignHtml);
    const refs=card.querySelector(".refs-panel");
    if(refs){const details=document.createElement("details");details.className="production-details reference-details";const summary=document.createElement("summary");summary.textContent=`参考图绑定 · ${E.state.items[selectedShot]?.refs?.length || 0} 张 · 查看与调整`;refs.before(details);details.append(summary,refs);}
    card.querySelectorAll(".card-params-row, .prompt-block, .snapshot-details").forEach(node=>{
      if(node.classList.contains("continuity-details"))return;
      const isParams=node.classList.contains("card-params-row");
      const isSnapshot=node.classList.contains("snapshot-details");
      const details=document.createElement("details");
      details.className=`production-details ${isParams?"params-details":isSnapshot?"record-details":"prompt-details"}`;
      const summary=document.createElement("summary");
      summary.textContent=isParams?"高级生成参数":isSnapshot?"本次生成记录":"查看 / 编辑生成提示词";
      node.before(details);details.append(summary,node);
      if(isParams && controlsCol)controlsCol.append(details);
    });
    card.querySelector(".card-head")?.insertAdjacentHTML("beforeend",`<button class="btn-ghost-sm" data-edit-card="${U.e(selectedShot)}" data-group="videos">编辑镜头</button>`);
  }
  async function operation(action, payload={}) {
    if(busy)return;
    busy=true;failed=false;activity=null;message="正在保存并提交任务…";
    try {
      await E.persistStateNow();
      const revision=E.revision;
      E.renderMainContent();
      const result=await U.post(E.projectApi(`/api/production/${action}`),{...payload,revision});
      if(result.state&&E.acceptServerState)E.acceptServerState(result.state);
      if(result.jobId) {message="任务已提交，等待 AI 返回…";await poll(result.jobId,payload.action,payload.episodeId || episodeId);}
      else {window.MANJU_NAVIGATING=true;window.location.assign(route(action==="confirm"?"episodes":"import",episodeId));}
    }catch(error){busy=false;failed=true;message=error.message;E.renderMainContent();E.showToast(error.message,"error");}
  }
  async function poll(jobId, action, targetEpisodeId = episodeId) {
    if(polling)return;
    polling=true;busy=true;
    const tick=async()=>{
      try {
        const data=await U.api(E.projectApi(`/api/production/status?jobId=${encodeURIComponent(jobId)}`));
        if(data.state&&E.acceptServerState)E.acceptServerState(data.state);
        activity=data.activity||null;failed=data.status==='error';message=data.message;E.renderMainContent();
        if(data.status==="running"){setTimeout(tick,1500);return;}
        polling=false;busy=false;
        if(data.status==="complete"){
          window.MANJU_NAVIGATING=true;
          window.location.assign(route((action==="analyze" || action==="append")?"episodes":"episode", targetEpisodeId || episodeId));
          return;
        }
        E.state.productionTask=null;
        message=data.message || (data.status==="interrupted"?"服务重启中断了任务，可在「制作检查 → 任务与恢复」点击「从检查点继续」":"任务已停止");
        E.renderMainContent();
      }catch(error){polling=false;busy=false;failed=true;E.state.productionTask=null;message=error.message;E.renderMainContent();}
    };
    await tick();
  }
  window.MANJU_PRODUCTION={
    get selectedCardId(){return page==='storyboard'?selectedShot:null;},
    get busy(){return busy;},
    connect(engine,utils){E=engine;U=utils;selectInitialEpisode();const mode=P()?.durationMode;const existing=P()?.episodes?.[0]?.durationSeconds;durationChoice=mode==="auto"?0:([30,60,90,120,180,300].includes(existing)?existing:0);shootingModeChoice=P()?.shootingMode==="onetake"?"onetake":"standard";},
    canGenerate(card){
      if(!P())return true;
      const item=P().episodes.find(v=>v.id===card.episodeId);
      if(!ready(item)){E.showToast("请先完成本集分镜分析并生成全部必需素材","error");return false;}
      return true;
    },
    render(panel,tab){
      if(tab==="import" || tab==="script")panel.innerHTML=renderSource();
      else if(tab==="episodes")panel.innerHTML=renderEpisodes();
      else if(tab==="episode")panel.innerHTML=renderEpisode();
      else if(tab==="videos"){panel.innerHTML=renderVideo();simplifyVideo(panel);}
      else if(tab==="overview" && P())panel.innerHTML=P().episodes?.length?renderEpisodes():renderSource();
      else return false;
      return true;
    },
    enhance(panel,tab){
      if(Object.keys(groupNames).includes(tab)) {
        panel.querySelectorAll('[data-field="mpOverride"], [data-field="cfgOverride"]').forEach(node=>node.closest("label")?.remove());
        panel.querySelectorAll(".prompt-block:has(.neg)").forEach(node=>node.remove());
        panel.querySelectorAll(".card-params-row").forEach(row=>row.insertAdjacentHTML("beforeend",'<span class="fixed-workflow-note">qwenimage2k 原版 · 快速 2K · 固定18步</span>'));
      }
    },
    init(){
      if(page==="project" && (P() || (!E.data.characters.length && !E.data.videos.length))) {
        window.MANJU_NAVIGATING=true;window.location.replace(route(P()?.episodes?.length?"episodes":"import"));return;
      }
      document.querySelectorAll('a[data-page="episode"]').forEach(link=>{link.href=route(episodeId?"episode":"episodes",episodeId);});
      document.querySelectorAll(".studio-link.active").forEach(link=>link.classList.remove("active"));
      document.querySelectorAll(`.studio-link[data-page="${page}"]`).forEach(link=>link.classList.add("active"));
      document.querySelectorAll('.studio-link[data-page="script"]').forEach(link=>link.classList.add('hidden'));
      document.querySelectorAll('.studio-link[data-page="import"]').forEach(link=>{const label=link.querySelector('span:last-child');if(label)label.textContent='故事创作';if(page==='script')link.classList.add('active');});
      if(!P())document.querySelectorAll('a[data-page="import"],a[data-page="episodes"],a[data-page="episode"]').forEach(link=>link.classList.add("legacy-production-nav"));
      ["global-image-mp","global-image-cfg","global-image-steps","global-image-turbo"].forEach(id=>{const input=document.getElementById(id);if(input){input.disabled=true;input.title="参数固定沿用 qwenimage2k.json 原值";if(id==="global-image-steps")input.value=18;}});
      const mp=document.getElementById("global-image-mp");if(mp)mp.innerHTML='<option selected>原版快速 2K（SeedVR2）</option>';
      const cfg=document.getElementById("global-image-cfg");if(cfg)cfg.innerHTML='<option selected>原版 CFG 1.0</option>';
      if(P()){
        document.body.classList.add("production-project");
        document.querySelectorAll('a[data-page="project"]').forEach(link=>link.classList.add("hidden"));
        if(!P().episodes.some(item=>item.prepared))document.querySelectorAll('a[data-page="characters"],a[data-page="scenes"],a[data-page="props"],a[data-page="library"],a[data-page="exports"]').forEach(link=>link.classList.add("hidden"));
      }
      document.querySelectorAll('a[data-page="storyboard"] .nav-count').forEach(count=>{if(count.previousElementSibling)count.previousElementSibling.textContent="视频创作";});
      document.addEventListener("click",async event=>{
        const target=event.target;
        if(target.closest('[data-save-story]')){try{await E.persistStateNow();E.showToast('剧本正文已保存','success');}catch(err){E.showToast(err.message,'error');}return;}
        if(target.closest('[data-story-agent]')){if(!storyIdea.trim()){E.showToast('先用一句话描述你想创作的故事','info');document.getElementById('story-idea')?.focus();return;}if(window.MANJU_PROJECT_AGENT.busy){E.showToast('Agent 正在处理任务，请稍候','info');return;}window.MANJU_PROJECT_AGENT.show(`请为当前项目创作剧本正文。\n创作要求：${storyIdea.trim()}\n先给我可预览的剧本与修改计划，确认后保存。`);return;}
        if(target.closest("[data-save-source]")) {await operation("source",{text:E.state.script||'',preserveStoryContext:true,filename:P()?.source?.filename || "剧本正文.txt"});return;}
        if(target.closest("[data-analyze-source]")) {
          const text=E.state.script||"";
          const seconds=Number(document.getElementById("episode-duration").value),count=Number(document.getElementById("episode-count").value || 0);
          const shootingMode=document.getElementById("episode-shooting-mode")?.value || shootingModeChoice || "standard";
          if(!text.trim()){E.showToast("请先上传或粘贴原文","error");return;}
          if(text!==E.state.script || !P()?.source){
            busy=true;
            try {await E.persistStateNow();await U.post(E.projectApi("/api/production/source"),{text,filename:"剧本正文.txt",preserveStoryContext:true,revision:E.revision});window.MANJU_NAVIGATING=true;sessionStorage.setItem(`manju-analyze-${E.data.project.id}`,JSON.stringify({durationSeconds:seconds,episodeCount:count,shootingMode}));window.location.reload();}
            catch(error){busy=false;E.showToast(error.message,"error");}return;
          }
          await operation("start",{action:"analyze",durationSeconds:seconds,episodeCount:count,shootingMode});return;
        }
        if(target.closest("[data-toggle-append-episode]")){appendOpen=!appendOpen;E.renderMainContent();if(appendOpen)document.getElementById("append-episode-panel")?.scrollIntoView?.({behavior:"smooth",block:"nearest"});return;}
        if(target.closest("[data-close-append-episode]")){appendOpen=false;E.renderMainContent();return;}
        const modeTab=target.closest("[data-append-mode]");if(modeTab){appendMode=modeTab.dataset.appendMode;E.renderMainContent();return;}
        if(target.closest("[data-clear-append-file]")){appendFile=null;E.renderMainContent();return;}
        if(target.closest("[data-submit-append-ai]")){
          if(!appendText.trim() && !appendFile){E.showToast("请先粘贴后续正文或导入文件","error");return;}
          const payload={action:"append",durationSeconds:Number(appendDuration || 0),episodeCount:Number(appendCount || 0),shootingMode:P()?.shootingMode || shootingModeChoice || "standard"};
          if(appendFile){payload.filename=appendFile.filename;payload.base64=appendFile.base64;}else{payload.text=appendText;}
          appendOpen=false;appendText="";appendFile=null;appendCount="";
          await operation("start",payload);return;
        }
        if(target.closest("[data-submit-append-manual]")){
          if(!appendTitle.trim()){E.showToast("请填写新分集标题","error");return;}
          if(!appendText.trim() && !appendFile){E.showToast("请粘贴本集剧本正文或导入文件","error");return;}
          if(busy)return;
          busy=true;message="正在新增分集…";E.renderMainContent();
          try {
            await E.persistStateNow();
            const payload={title:appendTitle.trim(),synopsis:appendSynopsis.trim(),cliffhanger:appendCliffhanger.trim(),durationSeconds:Number(appendManualDuration || 90),revision:E.revision};
            if(appendFile){payload.filename=appendFile.filename;payload.base64=appendFile.base64;}else{payload.text=appendText;}
            const result=await U.post(E.projectApi("/api/production/append-episode"),payload);
            if(result.state && E.acceptServerState)E.acceptServerState(result.state);
            appendOpen=false;appendText="";appendTitle="";appendSynopsis="";appendCliffhanger="";appendFile=null;
            busy=false;message="";E.renderMainContent();
            E.showToast(`已新增第 ${result.episode?.number || ""} 集：${result.episode?.title || ""}`,"success");
          }catch(error){busy=false;message=error.message;E.renderMainContent();E.showToast(error.message,"error");}
          return;
        }
        if(target.closest("[data-approve-all-assets]")){
          const item=ep();if(!item||busy)return;
          const ids=item.assetIds.filter(id=>{const it=E.state.items[id]||{},v=E.getActiveVersion(it);return v?.localUrl && !it.needsReview && v.review?.status==="pending";});
          if(!ids.length){E.showToast("没有待审核的参考图","info");return;}
          busy=true;message="正在批量通过参考图审核…";E.renderMainContent();
          try {
            await E.persistStateNow();
            const result=await U.post(E.projectApi("/api/studio/update"),{action:"review-batch",cardIds:ids,revision:E.revision});
            if(result.state && E.acceptServerState)E.acceptServerState(result.state);
            const blocked=(E.state.batchQueue||[]).some(q=>q.status==="blocked");
            if(blocked && E.state.queuePaused && window.MANJU_BACKGROUND?.action)await window.MANJU_BACKGROUND.action("resume");
            busy=false;message="";E.renderMainContent();
            const skipped=(result.skipped||[]).length;
            E.showToast(`已通过 ${result.approved?.length||0} 张参考图${skipped?`，${skipped} 张需单独处理`:""}${blocked?"，已自动恢复等待中的视频队列":""}`,"success");
          }catch(error){busy=false;message=error.message;E.renderMainContent();E.showToast(error.message,"error");}
          return;
        }
        if(target.closest("[data-confirm-episodes]")){await operation("confirm");return;}
        if(target.closest("[data-plan-direction]")){await operation("start",{action:"direction",episodeId});return;}
        if(target.closest("[data-prepare-episode]")){await operation("start",{action:ep()?.directionDraft?"prepare":"direction",episodeId});return;}
        if(target.closest("[data-generate-assets]")){E.enqueueCards(ep().assetIds.filter(id=>!E.state.items[id]?.versions?.length),{resume:true});return;}
        const generate=target.closest("[data-generate-asset]");if(generate){E.enqueueCards([generate.dataset.generateAsset],{resume:true});return;}
        const filter=target.closest("[data-production-filter]");if(filter){selectedTab=filter.dataset.productionFilter;E.renderMainContent();return;}
        const shot=target.closest("[data-select-shot]");if(shot){selectedShot=shot.dataset.selectShot;alignError="";E.renderMainContent();return;}
        const alignBtn=target.closest("[data-align-prev-frame]");if(alignBtn){await runLastFrameAlign(alignBtn.dataset.alignPrevFrame);return;}
        const applyAlign=target.closest("[data-apply-align]");
        if(applyAlign && alignProposal && alignProposal.cardId===selectedShot){
          const item=E.state.items[selectedShot];
          const card=E.data.videos.find(v=>v.id===selectedShot);
          if(item){
            if(item.prompt && item.prompt!==alignProposal.prompt){
              item.promptHistory=Array.isArray(item.promptHistory)?item.promptHistory:[];
              item.promptHistory.push({prompt:item.prompt,at:new Date().toISOString()});
            }
            item.prompt=alignProposal.prompt;
            if(applyAlign.dataset.applyAlign==="sync")item.autoUsePrevLastFrame=Boolean(alignProposal.recommendedChainPrevious);
          }
          if(card){card.prompt=alignProposal.prompt;if(applyAlign.dataset.applyAlign==="sync")card.defaultChainPrev=Boolean(alignProposal.recommendedChainPrevious);}
          alignProposal=null;alignError="";
          E.scheduleSaveState();E.renderMainContent();
          E.showToast(applyAlign.dataset.applyAlign==="sync"?"已按上一镜真实尾帧更新提示词并同步首帧锁开关":"已更新本镜提示词","success");
          return;
        }
        if(target.closest("[data-dismiss-align]")){alignProposal=null;alignError="";E.renderMainContent();return;}
        if(target.closest("[data-generate-episode]")){if(P()&&!ready(ep())){E.showToast('请先完成本集参考素材审核','info');return;}const videos=ep()?E.data.videos.filter(v=>v.episodeId===episodeId):E.data.videos;E.enqueueCards(videos.filter(v=>!E.state.items[v.id]?.versions?.length).map(v=>v.id),{resume:true});return;}
      });
      document.addEventListener("input",event=>{
        if(event.target.id==='source-text'){editStoryBody(event.target.value);return;}
        if(event.target.id==='story-idea'){storyIdea=event.target.value;return;}
        if(event.target.id==="align-frame-instruction")alignInstruction=event.target.value;
        if(event.target.id==="append-episode-text"){
          appendText=event.target.value;
          const aiBtn=document.querySelector("[data-submit-append-ai]");if(aiBtn)aiBtn.disabled=busy||(!appendText.trim()&&!appendFile);
          const manBtn=document.querySelector("[data-submit-append-manual]");if(manBtn)manBtn.disabled=busy||!appendTitle.trim()||(!appendText.trim()&&!appendFile);
          return;
        }
        if(event.target.id==="append-manual-title"){
          appendTitle=event.target.value;
          const manBtn=document.querySelector("[data-submit-append-manual]");if(manBtn)manBtn.disabled=busy||!appendTitle.trim()||(!appendText.trim()&&!appendFile);
          return;
        }
        if(event.target.id==="append-manual-synopsis"){appendSynopsis=event.target.value;return;}
        if(event.target.id==="append-manual-cliffhanger"){appendCliffhanger=event.target.value;return;}
        if(event.target.id==="append-episode-count"){appendCount=event.target.value;return;}
      });
      document.addEventListener("change",event=>{
        if(event.target.id==='video-episode-select'){U.navigate(route('storyboard',event.target.value));return;}
        if(event.target.id==="episode-duration")durationChoice=Number(event.target.value);
        if(event.target.id==="episode-shooting-mode")shootingModeChoice=event.target.value;
        if(event.target.id==="episode-count")countChoice=event.target.value;
        if(event.target.id==="append-episode-duration"){appendDuration=Number(event.target.value);return;}
        if(event.target.id==="append-manual-duration"){appendManualDuration=Number(event.target.value);return;}
        if(event.target.id==="append-episode-file"){
          const file=event.target.files[0];if(!file)return;
          if(file.size>12*1024*1024){E.showToast("文件超过12MB，请拆分后上传","error");return;}
          const reader=new FileReader();
          reader.onload=()=>{appendFile={filename:file.name,base64:String(reader.result).split(",")[1]};E.renderMainContent();};
          reader.onerror=()=>E.showToast("读取文件失败","error");
          reader.readAsDataURL(file);
          return;
        }
        if(event.target.id!=="source-file")return;
        const file=event.target.files[0];if(!file)return;
        if(file.size>12*1024*1024){E.showToast("文件超过12MB，请拆分后上传","error");return;}
        const reader=new FileReader();reader.onload=()=>operation("source",{filename:file.name,base64:String(reader.result).split(",")[1]});reader.onerror=()=>E.showToast("读取文件失败","error");reader.readAsDataURL(file);
      });
      window.addEventListener("beforeunload",event=>{if(busy && !window.MANJU_NAVIGATING){event.preventDefault();event.returnValue="";}});
      if(E.state.productionTask){setTimeout(()=>poll(E.state.productionTask.id,E.state.productionTask.action,E.state.productionTask.episodeId || episodeId),0);}
      else {
        const key=`manju-analyze-${E.data.project.id}`, pending=sessionStorage.getItem(key);
        if(pending){sessionStorage.removeItem(key);setTimeout(()=>operation("start",{action:"analyze",...JSON.parse(pending)}),0);}
      }
    }
  };
})();
