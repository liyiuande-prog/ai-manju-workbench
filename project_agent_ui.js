(function () {
  "use strict";
  let E,U,config=null,busy=false,executing=false,error="",input="",selected="",open=false,focusReturn;
  const names={"project.update":"更新项目设定","story.update":"更新故事设定 / 大纲 / 正文","script.set":"替换剧本","script.append":"补写剧本","card.add":"添加素材 / 镜头","card.update":"修改素材 / 镜头","card.remove":"移出素材目录","refs.set":"绑定镜头参考图","version.select":"切换素材版本","settings.update":"调整项目画幅","episode.update":"修改分集内容","production.analyze":"分析原文并规划分集","production.append":"追加后续剧情并新增集数","production.confirm":"确认分集方案","production.direction":"规划剧情节拍与导演方案","production.prepare":"生成本集分镜与素材需求","render.enqueue":"加入 ComfyUI 生成队列","render.command":"管理生成队列","export":"导出项目资料","navigate":"打开项目页面","review.set":"审核生成版本","delivery.start":"导出成片 / 项目包"};
  const esc=v=>U.e(v??"");
  const url=path=>`${path}?projectId=${encodeURIComponent(E.data.project.id)}`;
  function directorRationale(a){
    if(!a)return '';
    const text=[['intent','创作意图'],['relationships','人物关系依据'],['strategy','具体处理'],['ending','结尾落点'],['soundIntent','声音意图']].filter(([k])=>a[k]).map(([k,label])=>`<p><strong>${label}</strong><br>${esc(a[k])}</p>`).join('');
    const lists=[['problems','观察与依据'],['issues','剧作风险'],['uncertainties','待确认事项']].filter(([k])=>a[k]?.length).map(([k,label])=>`<p><strong>${label}</strong></p><ul>${a[k].map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`).join('');
    const beats=(a.beats||[]).map(b=>`<li><strong>${esc(b.purpose||b.id)}</strong><p>${esc(b.action)} → ${esc(b.reaction)} · ${esc(b.change)}</p><small>原文依据：${esc(b.sourceText)}</small></li>`).join('');
    return `<details class="agent-plan"><summary>导演判断与创作依据</summary>${text}${lists}${beats?`<ol>${beats}</ol>`:''}</details>`;
  }
  function detail(a){
    if(a.type==='story.update')return Object.entries(a.fields).map(([key,text])=>`${({settings:'故事设定',outline:'分集大纲',body:'剧本正文'})[key]} · ${text.length}字\n${text}`).join('\n\n');
    if(a.type==="script.set" || a.type==="script.append")return `${a.text.length} 字 · ${a.text.slice(0,120)}`;
    if(a.type==="render.enqueue")return `${a.cardIds.length} 项 · ${a.cardIds.join("、")}`;
    if(a.type==="refs.set")return `${a.id} ← ${a.assetIds.join("、")} ${a.chainPrevious?"· 衔接上一镜":""}`;
    return JSON.stringify(Object.fromEntries(Object.entries(a).filter(([key])=>key!=="type")),null,2);
  }
  function render() {
    if(!E.hasActiveProject)return `<div class="empty-state"><h3>在项目中使用 Agent</h3><p>打开一个项目，助手就能读取该项目的剧本、素材、分集与任务进度。</p><a class="btn-primary" href="/" data-navigate>打开我的项目</a></div>`;
    const history=E.state.agentHistory||[];
    return `<header class="project-agent-header"><span class="agent-symbol">✧</span><div><h2>项目 Agent</h2><p>${esc(E.data.project.title)}</p></div><button type="button" class="btn-ghost-sm" data-open-settings aria-label="配置模型">模型设置</button><button type="button" class="dialog-close" data-agent-dismiss aria-label="收起项目助手">×</button></header><div class="project-agent-thread" role="log" aria-label="项目对话">${!history.length?`<div class="agent-intro"><span>✧</span><h3>接下来，一起完成什么？</h3><p>从剧本到分镜、参考图和视频生成，直接告诉我你的目标。我会先分析人物动机、剧情变化与镜头用途，再写清表演、视线和节奏；支持查看视频多个时点，结合证据提出修改方案。</p><div class="agent-suggestions">${["检查当前项目进度，告诉我下一步该做什么","检查人物动机和剧情节拍，结合视频多时点画面诊断尴尬感，先给改进方案","按当前视觉风格通用模板，帮我优化或补全角色、场景、道具和视频提示词","把缺失的角色、场景和道具图片加入生成队列"].map(text=>`<button type="button" data-agent-suggestion="${esc(text)}">${text} ↗</button>`).join("")}</div></div>`:history.slice().reverse().map(h=>`<article class="agent-exchange"><div class="agent-user-message">${esc(h.input || "历史创作任务")}</div><div class="agent-reply"><div class="agent-reply-label">✧ Agent <small>${esc(h.model)}</small></div><div class="agent-answer">${esc(h.content)}</div>${directorRationale(h.directorAssessment)}${h.directionChecks?.errors||h.directionChecks?.warnings?`<details class="agent-plan"><summary>镜头规则提示 · ${h.directionChecks.errors} 个冲突 / ${h.directionChecks.warnings} 个待检查项</summary>${h.directionChecks.shots.filter(r=>r.findings.some(f=>f.severity!=="info")).map(r=>`<p><strong>${esc(r.code||r.title)}</strong></p>${r.findings.filter(f=>f.severity!=="info").map(f=>`<p>${esc(f.message)}</p>`).join("")}`).join("")}</details>`:""}${h.actions?.length?`<details class="agent-plan" ${h.status==="proposed"?"open":""}><summary>${h.status==="complete"?"已执行":"操作计划"} · ${h.actions.length} 项</summary><ol>${h.actions.map(a=>`<li><strong>${esc(names[a.type]||a.type)}</strong><pre>${esc(detail(a))}</pre></li>`).join("")}</ol></details>${h.status==="proposed"?`<button type="button" class="btn-primary" data-agent-execute="${esc(h.planId)}" ${busy?"disabled":""}>确认执行这 ${h.actions.length} 项操作</button>`:`<p class="agent-execution-status ${h.status==="error"?"form-error":""}" role="status">${esc(h.status==="paused"?"任务已暂停":h.execution?.message || (h.status==="executing"?"正在执行，请稍候…":"操作已保存"))}</p>${["waiting","paused","error","uncertain","executing"].includes(h.status)?`<button type="button" class="btn-secondary" data-studio-open="tasks">任务进度 / 暂停与继续</button>`:""}`}`:""}</div></article>`).join("")}${busy?`<div class="agent-working" role="status"><span class="thinking-dot"></span>${executing?"正在执行项目操作…":"正在读取项目并规划…"}</div>`:""}${error?`<p class="form-error agent-error" role="alert">${esc(error)}</p>`:""}</div><form id="project-agent-form" class="project-agent-composer"><label class="sr-only" for="project-agent-input">发送项目任务</label><textarea id="project-agent-input" rows="3" maxlength="20000" placeholder="描述任务，例如：看第 2 镜真实尾帧，按一镜到底帮我改第 3 镜提示词…" ${busy?"disabled":""}>${esc(input)}</textarea><div class="agent-compose-toolbar"><label><span class="sr-only">Agent 模型</span><select id="project-agent-model" ${busy?"disabled":""}><option value="">默认 · ${esc(config?.model||"请配置模型")}</option>${(config?.profiles||[]).map(p=>`<option value="${esc(p.id)}" ${selected===p.id?"selected":""}>${esc(p.name)} · ${esc(p.model)}</option>`).join("")}</select></label><button type="submit" class="btn-primary" ${busy?"disabled":""}>${busy?"处理中…":"发送 ↑"}</button></div><p>已关联当前项目、视觉风格模板与尾帧识图能力 · 修改与生成会先展示执行计划</p></form>`;
  }
  function refresh(){const el=document.getElementById("project-agent-content");if(el){const thread=el.querySelector(".project-agent-thread"),atBottom=!thread || thread.scrollHeight-thread.scrollTop-thread.clientHeight<90;el.innerHTML=render();if(atBottom){const next=el.querySelector(".project-agent-thread");if(next)next.scrollTop=next.scrollHeight;}}}
  async function loadConfig(){try{config=await U.api("/api/ai/config");if(config.comfyConfigured){E.state.settings.comfyUrl=config.comfyUrl;const field=document.getElementById("comfy-url-input");if(field){field.value=config.comfyUrl;field.disabled=true;field.title="服务地址统一在工作台设置 → ComfyUI 工作流中修改";}}if(open)refresh();}catch(err){error=err.message;if(open)refresh();}}
  function show(task=""){if(task)input=task;if(!E.hasActiveProject){E.showToast("请先打开一个项目","info");return;}focusReturn=document.activeElement;open=true;document.getElementById("project-agent-drawer").classList.remove("hidden");document.body.classList.add("agent-drawer-open");document.querySelector("[data-project-agent-open]")?.setAttribute("aria-expanded","true");refresh();document.getElementById("project-agent-input")?.focus();loadConfig();}
  function hide(){open=false;document.getElementById("project-agent-drawer").classList.add("hidden");document.body.classList.remove("agent-drawer-open");document.querySelector("[data-project-agent-open]")?.setAttribute("aria-expanded","false");focusReturn?.focus();}
  async function run(){
    if(busy)return;
    input=document.getElementById("project-agent-input").value.trim();if(!input)return;
    selected=document.getElementById("project-agent-model").value;
    busy=true;error="";document.getElementById("main-panel").inert=true;refresh();
    try {if(E.dirty)await E.persistStateNow();const result=await U.post(url("/api/agent/plan"),{input,profileId:selected||null,revision:E.revision});E.acceptServerState(result.state);input="";}
    catch(err){error=err.message;}finally{busy=false;document.getElementById("main-panel").inert=false;refresh();}
  }
  async function execute(planId){
    if(busy)return;busy=true;executing=true;error="";document.getElementById("main-panel").inert=true;refresh();
    try {
      if(E.dirty)await E.persistStateNow();
      const result=await U.post(url("/api/agent/execute"),{planId});E.acceptServerState(result.state);
      if(["error","uncertain"].includes(result.status))throw new Error(result.message);
      E.showToast(result.message,"success");
      const record=E.state.agentHistory.find(h=>h.planId===planId);
      for(const action of result.clientActions||[])if(action.type==="export")U.exportFile(action.kind);
      const nav=result.clientActions?.find(a=>a.type==="navigate");
      if(nav){const target=new URL(U.href(nav.page),window.location.href);if(nav.episodeId)target.searchParams.set("episode",nav.episodeId);await U.navigate(target.href);}
    }catch(err){error=err.message;}finally{busy=false;executing=false;document.getElementById("main-panel").inert=false;refresh();}
  }
  window.MANJU_PROJECT_AGENT={show,async ask(task){if(busy){E.showToast('Agent 正在处理任务，请稍候','info');return;}show(task);await loadConfig();return run();},renderPage:render,get busy(){return busy;},init(engine,ui){
    E=engine;U=ui;
    document.body.insertAdjacentHTML("beforeend",'<aside id="project-agent-drawer" class="project-agent-drawer hidden" aria-label="当前项目 Agent"><div id="project-agent-content"></div></aside>');
    if(E.hasActiveProject){const tools=document.querySelector(".project-tools");tools?.insertAdjacentHTML("beforeend",'<button type="button" class="btn-secondary project-agent-trigger" data-project-agent-open aria-controls="project-agent-drawer" aria-expanded="false">✧ 项目 Agent</button>');loadConfig();}
    document.addEventListener("click",event=>{const t=event.target;if(t.closest("[data-project-agent-open],a[data-page=agent],a[href*='agent.html']")){event.preventDefault();event.stopImmediatePropagation();show();return;}if(t.closest("[data-agent-dismiss]")){hide();return;}const suggestion=t.closest("[data-agent-suggestion]");if(suggestion){input=suggestion.dataset.agentSuggestion;refresh();document.getElementById("project-agent-input")?.focus();return;}const executeButton=t.closest("[data-agent-execute]");if(executeButton)execute(executeButton.dataset.agentExecute);},true);
    document.addEventListener("input",event=>{if(event.target.id==="project-agent-input")input=event.target.value;});
    document.addEventListener("change",event=>{if(event.target.id==="project-agent-model")selected=event.target.value;});
    document.addEventListener("submit",event=>{if(event.target.id==="project-agent-form"){event.preventDefault();run();}});
    document.addEventListener("keydown",event=>{if(event.key==="Escape" && open && !document.querySelector("dialog[open]")){event.preventDefault();hide();}if(event.target.id==="project-agent-input" && event.key==="Enter" && (event.ctrlKey||event.metaKey)){event.preventDefault();run();}});
    window.addEventListener("manju-models-changed",loadConfig);
    window.addEventListener("manju-project-updated",()=>{if(open&&!busy)refresh();});
    window.addEventListener("beforeunload",event=>{if(busy){event.preventDefault();event.returnValue="";}});
  }};
})();
