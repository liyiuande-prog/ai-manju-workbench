(function () {
  "use strict";
  let engine;
  let projects = [];
  let projectError = "";
  let projectsLoading = false;
  let projectSearch = "";
  let libraryFilter = "all";
  let editCardId = null;
  let deletePlan = null;
  let deletingProject = false;
  let deleteRequest = 0;
  let deleteProjectId = null;
  const stylePresetsCache = {};
  let stylePreviewTab = "character";
  let cardTemplateOriginal = null, cardTemplateKey = null, cardTemplateRequest = 0;
  const styleTabLabels = [["character","角色四视图"],["scene","场景空景"],["propMultiView","道具·单件居中"],["propSingleView","道具·多件数量锁"],["video","视频分镜 (H3)"]];
  const page = document.body.dataset.page || "projects";
  const tabs = {project: "overview", storyboard: "videos", projects: "projects"};
  const labels = {characters: "角色", scenes: "场景", props: "道具", videos: "分镜"};
  const e = (value) => engine.escapeHtml(value);
  const svg = (body) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
  const plus = svg('<path d="M12 5v14M5 12h14"/>');
  const film = svg('<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m10 8 6 4-6 4Z"/>');
  const spark = svg('<path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5Z"/>');
  const arrow = svg('<path d="M5 12h14m-5-5 5 5-5 5"/>');
  const trashIcon = svg('<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/>');
  const heading = (eyebrow, title, subtitle, actions = "") => `<header class="page-heading"><div><div class="eyebrow">${eyebrow}</div><h2>${title}</h2><p>${subtitle}</p></div><div class="page-actions">${actions}</div></header>`;
  const empty = (title, text, action = "") => `<div class="empty-state"><span class="empty-icon">${film}</span><h3>${title}</h3><p>${text}</p>${action}</div>`;
  function href(target, id = engine.data.project.id) {
    if(target==="projects")return "/";
    if(target==="agent")return `/agent.html?project=${encodeURIComponent(id)}`;
    if(target==="settings")return "#settings";
    const ep = new URL(window.location.href).searchParams.get("episode");
    return `/${target}.html?project=${encodeURIComponent(id)}${ep && id === engine.data.project.id ? `&episode=${encodeURIComponent(ep)}` : ""}`;
  }
  async function api(url, options) {
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok || data.ok === false) {
      const error=new Error(data.error || "请求失败，请检查本地服务");
      error.status=response.status;
      if(data.activity)error.activity=data.activity;
      if(Array.isArray(data.issues))error.issues=data.issues;
      throw error;
    }
    return data;
  }
  const post = (url, value) => api(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(value)});
  function busySwitch() {
    return Object.keys(engine.state.runningJobs).length > 0 || engine.state.batchQueue.length > 0;
  }
  async function navigate(url) {
    if(deletingProject){engine.showToast("正在清理项目文件，请稍候", "info");return;}
    const target = new URL(url, window.location.href);
    if(["/","/projects.html"].includes(target.pathname) && /已删除|不存在/.test(engine.blocked || "")){
      window.MANJU_NAVIGATING=true;window.location.assign("/");return;
    }
    if (window.MANJU_PRODUCTION?.busy) {engine.showToast("AI 制作任务运行中，请等待结果保存", "info");return;}
    const nextId = target.searchParams.get("project");
    if (!window.MANJU_BACKGROUND_ENABLED && (Object.keys(engine.state.runningJobs).length || (engine.state.batchQueue.length && !engine.state.queuePaused))) {
      engine.showToast("生成队列运行期间请保留当前页面；等待当前任务结束并暂停队列后再切换", "info"); return;
    }
    if (!window.MANJU_BACKGROUND_ENABLED && busySwitch() && nextId && nextId !== engine.data.project.id) {
      engine.showToast("请先完成或清空当前项目队列，再切换项目", "error"); return;
    }
    if (Object.values(engine.state.runningJobs).some(job => !job.promptId || job.promptId === "pending")) {
      engine.showToast("任务正在提交，请等待 ComfyUI 确认后再切换页面", "info"); return;
    }
    try {
      if (engine.blocked) throw new Error(engine.blocked);
      await engine.persistStateNow();
      window.MANJU_NAVIGATING = true;
      window.location.assign(target.href);
    } catch (error) { engine.showToast(error.message, "error"); }
  }
  async function loadProjects() {
    if (projectsLoading) return;
    projectsLoading = true;
    try { projects = (await api("/api/projects")).projects; projectError = ""; }
    catch (error) { projectError = error.message; }
    projectsLoading = false;
    if (page === "projects") engine.renderMainContent();
  }
  function projectCards() {
    const filtered = projects.filter(p => `${p.title} ${p.summary}`.toLowerCase().includes(projectSearch.toLowerCase()));
    return filtered.map((p, index) => {
      const progress = p.total ? Math.round(p.completed / p.total * 100) : 0;
      return `<article class="project-card-shell"><a class="project-card" href="${href(p.productionStage === "legacy" ? "project" : p.productionStage === "source" ? "import" : "episodes", p.id)}" data-navigate>
        <div class="project-cover cover-${index % 3}">${p.cover ? `<img src="${e(p.cover)}" alt="${e(p.title)} 项目封面" loading="lazy">` : `<div class="cover-art">${film}<span>${e(p.styleName)}</span></div>`}<span class="cover-ratio">${e(p.defaultRatio || "16:9")}</span><span class="cover-open">打开项目 ${arrow}</span></div>
        <div class="project-card-content"><div class="project-card-top"><span class="project-status ${p.running ? "working" : ""}"><i></i>${p.error ? "需要恢复" : p.running ? "正在生成" : p.completed ? "制作中" : "筹备中"}</span><span class="project-updated">${p.updatedAt ? new Date(p.updatedAt).toLocaleDateString("zh-CN") : "原有项目"}</span></div><h3>${e(p.title)}</h3><p>${e(p.summary || "故事即将从这里开始。添加剧本，创建你的第一个角色。")}</p><div class="project-card-stats"><span>${p.counts.characters} 角色</span><span>${p.counts.scenes} 场景</span><span>${p.counts.videos} 镜头</span></div><div class="project-progress"><span>制作进度</span><strong>${progress}%</strong></div><div class="studio-progress"><i style="width:${progress}%"></i></div></div></a><button type="button" class="project-delete-button" data-delete-project="${e(p.id)}" aria-label="删除项目：${e(p.title)}" title="删除项目及本地文件">${trashIcon}<span>删除</span></button></article>`;
    }).join("") + (filtered.length === 0 && projectSearch ? `<div class="search-empty">没有找到匹配的项目，试试其他名称。</div>` : "");
  }
  function renderProjects() {
    const totalVideos = projects.reduce((n, p) => n + p.counts.videos, 0);
    return heading("YOUR CREATIVE SPACE", "我的项目", "把灵感变成镜头，让每一个故事拥有自己的世界。", `<button class="btn-primary" data-new-project>${plus} 新建项目</button>`) + `
      <section class="studio-hero"><div class="hero-copy"><span class="hero-kicker"><i></i> 从灵感，到成片</span><h3>你的下一部漫剧，<br>从这里开始。</h3><p>剧本创作、角色设定、分镜生成。<br>让 AI 参与创作，让故事保持你的表达。</p><button class="hero-button" data-new-project>创建我的漫剧 ${arrow}</button></div><div class="hero-illustration" aria-hidden="true"><div class="illustration-grid"></div><div class="floating-note note-back"><span>SCENE 01</span><div class="note-landscape"><i></i><b></b></div><div class="note-lines"></div></div><div class="floating-note note-front"><span>${film} STORYBOARD</span><div class="note-shot"><div class="shot-window"></div><i></i><b></b></div><div class="note-footer"><span>一个故事，无限可能</span><strong>00:05</strong></div></div><div class="floating-spark">${spark}</div></div></section>
      <section class="workspace-metrics"><div><span class="metric-icon">${film}</span><span><small>漫剧项目</small><strong>${projects.length}<em>个创作计划</em></strong></span></div><div><span class="metric-icon mint">${svg('<circle cx="12" cy="8" r="4"/><path d="M5 21v-2a7 7 0 0 1 14 0v2"/>')}</span><span><small>角色与场景</small><strong>${projects.reduce((n,p)=>n+p.counts.characters+p.counts.scenes,0)}<em>个故事资产</em></strong></span></div><div><span class="metric-icon peach">${svg('<rect x="3" y="5" width="18" height="14" rx="3"/><path d="m10 9 5 3-5 3Z"/>')}</span><span><small>分镜计划</small><strong>${totalVideos}<em>个待讲述的画面</em></strong></span></div></section>
      <section class="project-list-section"><div class="list-heading"><div><h3>全部项目 <span>${projects.length}</span></h3><p>继续创作，或开启一段新的旅程。</p></div><label class="project-search">${svg('<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>')}<input id="project-search" value="${e(projectSearch)}" placeholder="搜索项目…" aria-label="搜索项目"></label></div>${projectError ? `<div class="form-error">${e(projectError)} <button class="btn-secondary" data-refresh-projects>重试</button></div>` : ""}<div class="project-grid" id="project-grid">${projectCards()}<button class="new-project-card" data-new-project><span>${plus}</span><strong>创建新项目</strong><small>下一个好故事，等你开始</small></button></div></section>
      <div class="workspace-tip">${spark}<span>创作小贴士</span>先确定角色与场景，再制作分镜，有助于保持整部漫剧的视觉一致性。<span>打开项目后，可随时使用项目 Agent 协作。</span></div>`;
  }

  function formatBytes(bytes){
    if(bytes<1024)return `${bytes} B`;
    const index=Math.min(3,Math.floor(Math.log(bytes)/Math.log(1024)));
    return `${(bytes/1024**index).toFixed(1)} ${["B","KB","MB","GB"][index]}`;
  }
  async function openDeleteProject(projectId){
    deleteProjectId=projectId;
    const request=++deleteRequest;
    deletePlan=null;
    const dialog=document.getElementById("delete-project-dialog");
    const content=document.getElementById("delete-project-content");
    document.getElementById("delete-project-confirmation").value="";
    document.getElementById("confirm-delete-project").disabled=true;
    document.getElementById("delete-project-error").textContent="";
    document.getElementById("retry-delete-preview").classList.add("hidden");
    document.getElementById("delete-confirm-field").classList.add("hidden");
    content.innerHTML='<p class="form-hint">正在检查项目目录、生成任务和共用素材…</p>';
    dialog.showModal();
    try{
      if(projectId===engine.data.project.id && engine.hasActiveProject)await engine.persistStateNow();
      const plan=await post("/api/projects/delete-preview",{projectId});
      if(request!==deleteRequest)return;
      deletePlan=plan;
      content.innerHTML=`<h3 class="delete-project-name">${e(plan.title)}</h3><p class="form-hint">将永久删除该项目的本地数据，包括项目目录、原文、备份，以及确认由本项目独占的媒体文件。此操作无法在工作台内撤销。</p><div class="delete-project-stats"><span><strong>${plan.fileCount}</strong> 个文件</span><span><strong>${formatBytes(plan.sizeBytes)}</strong> 清理空间</span><span><strong>${plan.sharedMediaCount}</strong> 个共用素材保留</span></div><details class="deletion-paths"><summary>查看将清理的目录 / 文件位置</summary><pre>${e(plan.directories.join("\n") || "无本地项目目录，仅移除项目记录")}</pre></details>`;
      document.getElementById("delete-confirm-name").textContent=plan.title;
      document.getElementById("delete-confirm-field").classList.remove("hidden");
    }catch(error){if(request===deleteRequest)document.getElementById("delete-project-error").textContent=error.message;}
  }
  async function confirmDeleteProject(){
    if(!deletePlan || deletingProject)return;
    if(document.getElementById("delete-project-confirmation").value!==deletePlan.title)return;
    deletingProject=true;
    const dialog=document.getElementById("delete-project-dialog");
    const buttons=dialog.querySelectorAll("button");buttons.forEach(button=>button.disabled=true);
    const submit=document.getElementById("confirm-delete-project");submit.textContent="正在清理本地文件…";
    try{
      await post("/api/projects/delete",{projectId:deletePlan.projectId,token:deletePlan.token,confirmation:deletePlan.title});
      window.MANJU_NAVIGATING=true;window.location.assign("/");
    }catch(error){
      document.getElementById("delete-project-error").textContent=error.message;
      // A changed revision or directory requires a fresh preview.
      deletePlan=null;buttons.forEach(button=>button.disabled=false);submit.disabled=true;submit.textContent="永久删除本地文件";
      document.getElementById("retry-delete-preview").classList.remove("hidden");
    }finally{deletingProject=false;}
  }
  function renderScript() {
    return heading("STORY & SCRIPT", "剧本创作", "先讲好一个故事，再让每个镜头为它服务。", `<a class="btn-secondary" href="${href("agent")}" data-navigate>${spark} Agent 协作</a>`) + `
    <div class="script-layout"><section class="studio-panel script-editor"><div class="panel-heading"><h3>故事正文</h3><span id="script-word-count">${(engine.state.script || "").length} 字</span></div><label class="sr-only" for="script-body">剧本正文</label><textarea id="script-body" placeholder="在这里粘贴小说、编写剧本，或记录一个故事想法…&#10;&#10;建议包含：场景、出场角色、动作、对白，以及每一场的情绪变化。">${e(engine.state.script || "")}</textarea><div class="editor-foot">输入后自动保存<span>小说 / 大纲 / 分场剧本</span></div></section><aside class="script-aside"><section class="studio-panel"><h3>项目设定</h3><label class="form-field">作品名称<input data-project-field="title" value="${e(engine.data.project.title)}" maxlength="100"></label><label class="form-field">视觉风格<input data-project-field="styleName" value="${e(engine.data.project.styleName)}" maxlength="100"></label><label class="form-field">故事梗概<textarea data-project-field="summary" rows="5">${e(engine.data.project.summary)}</textarea></label></section><section class="studio-panel creative-guide"><span>${spark}</span><h3>把剧本交给创作搭档</h3><p>提取角色、整理场景、拆解 5 秒镜头。Agent 的结果可以预览后加入项目。</p><a class="btn-secondary" href="${href("agent")}" data-navigate>打开 Agent 助手 ${arrow}</a></section></aside></div>`;
  }
  function mediaRecords() {
    return Object.entries(labels).flatMap(([group]) => engine.data[group].flatMap(card => (engine.state.items[card.id]?.versions || []).map((v, index) => ({...v, cardId:card.id, group, title: card.name || card.title, code: card.code, version: index + 1}))));
  }
  function renderLibrary() {
    const records = mediaRecords().filter(v => libraryFilter === "all" || v.group === libraryFilter);
    return heading("MEDIA LIBRARY", "成片与素材", "收集每一次创作成果，保留每一个生成版本。") + `<div class="library-tabs">${[["all","全部素材"],...Object.entries(labels)].map(([id,label])=>`<button class="filter-btn ${libraryFilter===id?"active":""}" data-library-filter="${id}">${label}</button>`).join("")}</div>` + (records.length ? `<div class="media-library-grid">${records.map(v=>`<article class="studio-panel library-card" data-agent-card-id="${e(v.cardId)}" data-agent-version-index="${v.version-1}"><div class="library-preview">${v.group === "videos" ? `<video src="${e(v.localUrl)}" controls preload="metadata" playsinline></video>` : `<a href="${e(v.localUrl)}" target="_blank" rel="noopener"><img src="${e(v.localUrl)}" alt="${e(v.title)}" loading="lazy"></a>`}</div><div class="library-card-info"><h3>${e(v.title)}</h3><p>${e(v.code)} · v${v.version} · ${labels[v.group]}</p><a class="btn-secondary" href="${e(v.localUrl)}" download>下载文件 ${arrow}</a></div></article>`).join("")}</div>` : empty("还没有生成素材", "创建角色或分镜并完成生成后，图片和视频的所有版本会出现在这里。", `<a class="btn-primary" href="${href("characters")}" data-navigate>开始角色设计</a>`));
  }
  function renderExports() {
    const records = mediaRecords();
    return heading("EXPORT & DELIVERY", "导出交付", "带走项目数据、制作提示词和已生成的素材。") + `<div class="export-grid"><section class="studio-panel export-card"><span class="metric-icon">${film}</span><h3>完整项目数据</h3><p>导出剧本、素材目录、提示词、版本记录和项目设置。媒体保留本地链接。</p><button class="btn-primary" data-export="project">导出项目 JSON</button></section><section class="studio-panel export-card"><span class="metric-icon mint">${spark}</span><h3>分镜与提示词</h3><p>按角色、场景、道具、镜头整理当前提示词，方便检查、备份和后期协作。</p><button class="btn-secondary" data-export="prompts">导出制作文档</button></section><section class="studio-panel export-card"><span class="metric-icon peach">${arrow}</span><h3>素材交付清单</h3><p>已有 ${records.length} 个生成版本。导出当前版本清单，或前往素材页逐个下载源文件。</p><button class="btn-secondary" data-export="manifest">导出素材清单</button></section></div><section class="studio-panel delivery-note"><h3>后期制作</h3><p>工作台支持导出粗剪 MP4、字幕 SRT 和项目包。需要精细剪辑、配乐或特效时，可下载素材并导入剪映等剪辑软件继续制作。</p><a class="btn-secondary" href="${href("library")}" data-navigate>查看已生成素材 ${arrow}</a></section>`;
  }
  function renderSettings() { return window.MANJU_SETTINGS.render(); }
  function renderAgent() { return window.MANJU_PROJECT_AGENT.renderPage(); }
  async function loadStylePresets(ratio = "16:9") {
    const key = ratio === "9:16" ? "9:16" : "16:9";
    if (stylePresetsCache[key]) return stylePresetsCache[key];
    try {
      const data = await api(`/api/style-presets?ratio=${encodeURIComponent(key)}`);
      stylePresetsCache[key] = data.presets || [];
    } catch {
      stylePresetsCache[key] = [];
    }
    return stylePresetsCache[key];
  }
  function matchStylePreset(presets, styleName) {
    if (!presets || !presets.length) return null;
    const compact = String(styleName || "").replace(/\s+/g, "").toLowerCase();
    if (!compact) return presets[0];
    const hit = presets.find(p => p.id === compact || (p.aliases || []).some(a => {
      const ac = String(a).replace(/\s+/g, "").toLowerCase();
      return compact === ac || (ac.length >= 3 && compact.includes(ac));
    }));
    return hit || presets.find(p => p.id === "custom") || presets[0];
  }
  function renderCustomPreviewText(preset, tab, customName, customNote) {
    let text = preset?.templates?.[tab] || "";
    if (preset?.id === "custom" && (customName || customNote)) {
      const label = customName.trim();
      const note = customNote.trim();
      if (label && label !== "自定义风格" && label !== "自定义") {
        const detail = note ? `（${note}）` : "";
        text = text
          .replace(preset.styleZh, `${label}${detail}视觉风格，统一造型语言、材质肌理与克制光影表现，避免偏离既定画风与塑料廉价感。`)
          .replace(preset.styleZhEnv, `${label}${detail}环境美术渲染，统一笔触材质、空间层次与克制光影表现，避免偏离既定画风。`)
          .replace(preset.styleEn, `Consistent ${label} visual aesthetic${note ? ` (${note})` : ""}, unified rendering texture, coherent color palette and restrained cinematic lighting without drifting into unrelated styles.`);
      } else if (note) {
        text = text
          .replace(preset.styleZh, `${note}；保持统一造型语言、材质肌理与克制光影表现，避免风格漂移。`)
          .replace(preset.styleZhEnv, `${note}；环境美术材质与光影完全统一，避免风格漂移。`)
          .replace(preset.styleEn, `Consistent custom visual style (${note}), unified rendering texture, coherent palette and restrained lighting without drifting into unrelated styles.`);
      }
    }
    return text;
  }
  async function updateCreateStylePreview() {
    const form = document.getElementById("create-project-form");
    if (!form) return;
    const styleVal = form.elements.style?.value || "3D 半写实国漫";
    const ratioVal = form.elements.ratio?.value || "16:9";
    const customWrap = document.getElementById("custom-style-fields");
    if (customWrap) customWrap.classList.toggle("hidden", styleVal !== "自定义风格");
    const presets = await loadStylePresets(ratioVal);
    const preset = matchStylePreset(presets, styleVal);
    if (!preset) return;
    const nameEl = document.getElementById("style-preview-name");
    const tagEl = document.getElementById("style-preview-tagline");
    const codeEl = document.getElementById("style-preview-code");
    const customName = form.elements.customStyleName?.value || "";
    const customNote = form.elements.customStyleNote?.value || "";
    if (nameEl) nameEl.textContent = styleVal === "自定义风格" && customName.trim() ? `${customName.trim()}（自定义）` : preset.name;
    if (tagEl) tagEl.textContent = `${preset.tagline} · 当前画幅 ${ratioVal}`;
    if (codeEl) codeEl.textContent = renderCustomPreviewText(preset, stylePreviewTab, customName, customNote);
    document.querySelectorAll("[data-style-preview-tab]").forEach(btn => {
      const active = btn.dataset.stylePreviewTab === stylePreviewTab;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
  }
  function mountStylePromptTools() {
    const createDialog = document.getElementById("create-project-dialog");
    const createForm = document.getElementById("create-project-form");
    if (createDialog && createForm && !document.getElementById("create-style-preview")) {
      createDialog.classList.add("create-project-dialog-wide");
      const columns = createForm.querySelector(".form-columns");
      columns?.insertAdjacentHTML("afterend", `
        <p class="form-hint">新项目从空白故事开始。创建后可用一句话让项目 Agent 创作，先预览内容，确认后保存剧本。</p>
        <div id="custom-style-fields" class="custom-style-fields hidden">
          <label class="form-field">自定义画风名称（可选）<input name="customStyleName" maxlength="80" placeholder="例如：复古港风胶片 / 皮克斯3D卡通 / 暗黑厚涂"></label>
          <label class="form-field">自定义画风说明（可选）<textarea name="customStyleNote" rows="2" maxlength="1000" placeholder="描述核心媒介、材质光影与需排除的画风，项目 Agent 与自动分镜都会遵循…"></textarea></label>
        </div>
        <details id="create-style-preview" class="style-preset-preview">
          <summary><span>参考提示词 · <strong id="style-preview-name">3D 半写实国漫</strong></span><small>角色 / 场景 / 道具 / 视频 (MiniMax H3)</small></summary>
          <div class="style-preset-body">
            <p id="style-preview-tagline" class="style-preset-tagline">正在加载当前视觉风格参考提示词…</p>
            <div class="style-preset-tabs" role="tablist">${styleTabLabels.map(([id,label])=>`<button type="button" role="tab" class="style-tab-btn ${id===stylePreviewTab?"active":""}" data-style-preview-tab="${id}">${label}</button>`).join("")}</div>
            <pre id="style-preview-code" class="style-preset-code"></pre>
            <div class="style-preset-actions">
              <button type="button" class="btn-ghost-sm" data-copy-style-template>复制当前模板</button>
              <a class="btn-ghost-sm" href="/docs/style-prompt-guide.md" target="_blank" rel="noopener">查看完整风格指南 (.md)</a>
            </div>
          </div>
        </details>
      `);
    }
    const addForm = document.getElementById("add-card-form");
    const promptTextarea = addForm?.elements?.prompt;
    if (addForm && promptTextarea && !document.getElementById("add-card-template-bar")) {
      promptTextarea.insertAdjacentHTML("beforebegin", `<div id="add-card-template-bar" class="prompt-template-bar"></div>`);
    }
  }
  function updateAddCardTemplateBar(group) {
    cardTemplateOriginal = null; cardTemplateKey = null; cardTemplateRequest++;
    const bar = document.getElementById("add-card-template-bar");
    if (!bar) return;
    const styleName = engine.data.project.styleName || "3D 半写实国漫";
    if (group === "props") {
      bar.innerHTML = `<span class="template-bar-label">风格：${e(styleName)}</span><div class="template-bar-actions"><button type="button" class="btn-ghost-sm" data-fill-style-template="propMultiView">填入单件居中模板</button><button type="button" class="btn-ghost-sm" data-fill-style-template="propSingleView">填入多件数量锁模板</button></div>`;
    } else {
      const map = {characters:["character","填入角色四视图模板"], scenes:["scene","填入纯空景模板"], videos:["video","填入 H3 视频六段式模板"]};
      const [key, label] = map[group] || ["character","填入风格模板"];
      bar.innerHTML = `<span class="template-bar-label">风格：${e(styleName)}</span><div class="template-bar-actions"><button type="button" class="btn-ghost-sm" data-fill-style-template="${key}">${label}</button></div>`;
    }
  }
  async function fillCardStyleTemplate(templateKey) {
    const form = document.getElementById("add-card-form");
    if (!form) return;
    const request = ++cardTemplateRequest;
    const buttons = document.querySelectorAll("[data-fill-style-template]");
    const updateButtons = () => buttons.forEach(button => {
      button.dataset.originalLabel ||= button.textContent;
      const selected = button.dataset.fillStyleTemplate === cardTemplateKey;
      button.setAttribute("aria-pressed", String(selected));
      button.textContent = selected ? "取消模板，恢复原内容" : button.dataset.originalLabel;
    });
    if (cardTemplateKey === templateKey) {
      form.elements.prompt.value = cardTemplateOriginal;
      cardTemplateOriginal = null; cardTemplateKey = null;
      updateButtons();
      return;
    }
    const ratio = engine.state.settings.globalRatio || engine.data.project.defaultRatio || "16:9";
    const styleName = engine.data.project.styleName || "3D 半写实国漫";
    const customNote = engine.data.project.customStyleNote || "";
    try {
      const data = await api(`/api/style-presets?ratio=${encodeURIComponent(ratio)}&style=${encodeURIComponent(styleName)}&note=${encodeURIComponent(customNote)}`);
      const preset = data.active || matchStylePreset(data.presets, styleName);
      const text = preset?.templates?.[templateKey];
      if (request !== cardTemplateRequest) return;
      if (!text) throw new Error("未找到对应模板");
      if (cardTemplateOriginal === null) cardTemplateOriginal = form.elements.prompt.value;
      cardTemplateKey = templateKey;
      form.elements.prompt.value = text;
      updateButtons();
      form.elements.prompt.focus();
      engine.showToast(`已填入「${preset.name}」通用模板，替换花括号占位说明即可`, "success");
    } catch (error) {
      engine.showToast(error.message || "读取风格模板失败", "error");
    }
  }
  function openCard(group, id = null) {
    editCardId = id;
    const dialog = document.getElementById("add-card-dialog");
    const form = document.getElementById("add-card-form");
    form.reset();
    form.elements.group.value = group;
    document.getElementById("add-card-title").textContent = `${id ? "编辑" : "添加"}${labels[group]}`;
    dialog.querySelector(".shot-only").classList.toggle("hidden", group !== "videos");
    updateAddCardTemplateBar(group);
    if (id) {
      const card = engine.data[group].find(c=>c.id===id);
      form.elements.name.value = card.name || card.title;
      form.elements.summary.value = card.summary || card.storyQuote || "";
      form.elements.prompt.value = engine.state.items[id].prompt;
      form.elements.act.value = card.act || "第1幕";
    }
    dialog.showModal();
  }
  function appendCard(group, values) {
    const prefixes = {characters: "char", scenes: "scene", props: "prop", videos: "vid"};
    const id = `${prefixes[group]}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2,8)}`;
    const ratio = engine.state.settings.globalRatio || "16:9";
    const preset = matchStylePreset(stylePresetsCache[ratio] || stylePresetsCache["16:9"], engine.data.project.styleName);
    const defaultNeg = preset?.negativeTemplates?.[group] || "";
    const card = {id, code: `${prefixes[group].toUpperCase()}-${String(engine.data[group].length + 1).padStart(2,"0")}`, name: values.name, title: values.name, prompt: values.prompt,
      summary: values.summary || "", roleTag: labels[group], defaultRatio: group === "characters" ? "16:9" : ratio, negativePrompt: defaultNeg};
    if (group === "videos") Object.assign(card, {act: values.act || "第1幕", duration: 5, speaker: "待设定", storyQuote: values.summary || values.dialogue || "", dialogue: values.dialogue || "", defaultRefs: [], defaultChainPrev: false});
    engine.data[group].push(card);
    engine.ensureItemState({...card, group});
    return card;
  }
  function exportFile(kind) {
    if (kind === "project") { engine.downloadJson(engine.serializeProject(), `${engine.data.project.id}.json`); return; }
    if (kind === "manifest") { engine.downloadJson({project:engine.data.project.title, media:mediaRecords()}, `${engine.data.project.id}_media.json`); return; }
    const text = [engine.data.project.title, engine.data.project.summary, "\n故事设定\n", engine.state.storySections?.settings||"", "\n分集大纲\n",engine.state.storySections?.outline||"", "\n剧本正文\n", engine.state.script || "", ...Object.keys(labels).flatMap(group=>[`\n## ${labels[group]}\n`, ...engine.data[group].map(c=>`${c.code} ${c.name || c.title}\n${engine.state.items[c.id]?.prompt || c.prompt}\n`)])].join("\n");
    const url = URL.createObjectURL(new Blob([text], {type:"text/plain;charset=utf-8"}));
    const link = document.createElement("a"); link.href=url; link.download=`${engine.data.project.id}_prompts.txt`; link.click(); setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  window.MANJU_WORKSPACE = {
    activeTab: tabs[page] || page,
    connect(value) {
      engine = value;
      window.MANJU_PRODUCTION?.connect(engine, {href,heading,empty,e,svg,plus,film,spark,arrow,post,api,navigate});
    },
    canGenerateVideo(card) { return window.MANJU_PRODUCTION?.canGenerate(card) ?? true; },
    openSettings: async function(){ return window.MANJU_SETTINGS.open(); },
    openTab(tab) { navigate(href(tab === "videos" ? "storyboard" : tab === "overview" ? "project" : tab)); },
    render(panel, tab) {
      if (window.MANJU_PRODUCTION?.render(panel, tab)) {window.MANJU_STUDIO?.enhance(panel,tab);return true;}
      const renderers = {projects:renderProjects, script:renderScript, library:renderLibrary, exports:renderExports, agent:renderAgent, settings:renderSettings};
      if (!renderers[tab]) return false;
      panel.innerHTML = renderers[tab]();window.MANJU_STUDIO?.enhance(panel,tab);return true;
    },
    enhance(panel, tab) {
      window.MANJU_PRODUCTION?.enhance(panel,tab);
      window.MANJU_STUDIO?.enhance(panel,tab);
      if (labels[tab]) {
        const actions = panel.querySelector(".section-meta-pills");
        actions?.insertAdjacentHTML("beforeend", `<button class="btn-primary" data-add-card="${tab}">${plus} 添加${labels[tab]}</button>`);
        if (!engine.data[tab].length) panel.insertAdjacentHTML("beforeend", empty(`创建第一个${labels[tab]}`, "手动添加素材和提示词，或让 Agent 根据剧本协助创建。", `<button class="btn-primary" data-add-card="${tab}">${plus} 添加${labels[tab]}</button>`));
        panel.querySelectorAll("[data-card-id]").forEach(card=>card.querySelector(".card-head")?.insertAdjacentHTML("beforeend", `<button class="btn-ghost-sm" data-edit-card="${e(card.dataset.cardId)}" data-group="${tab}">编辑设定</button>`));
      }
      if (tab === "overview") {
        panel.insertAdjacentHTML("afterbegin", `<div class="project-welcome"><span class="eyebrow">PROJECT WORKSPACE</span><div><h2>${e(engine.data.project.title)}</h2><button class="btn-secondary" data-generation-settings>生成设置</button></div><p>从剧本到分镜，按你的节奏创作。</p><div class="creation-steps">${[["script","01","剧本"],["characters","02","角色"],["scenes","03","场景"],["storyboard","04","分镜"],["library","05","成片"]].map(([p,n,l])=>`<a href="${href(p)}" data-navigate><span>${n}</span>${l}${arrow}</a>`).join("")}</div></div>`);
        panel.querySelectorAll("[data-jump]").forEach(card=> {card.setAttribute("tabindex","0"); card.setAttribute("role","link"); card.addEventListener("keydown",event=>{if(event.key==="Enter")navigate(href(card.dataset.jump==="videos"?"storyboard":card.dataset.jump));});});
      }
    },
    init() {
      const ui={href,heading,empty,e,svg,plus,film,spark,arrow,post,api,navigate,exportFile};
      window.MANJU_SETTINGS.init(engine,ui);
      window.MANJU_PROJECT_AGENT.init(engine,ui);
      window.MANJU_STUDIO?.init(engine,ui);
      mountStylePromptTools();
      loadStylePresets(engine.state.settings.globalRatio || "16:9");
      if(page==="projects"){
        document.body.insertAdjacentHTML("beforeend",`<dialog id="delete-project-dialog" class="studio-dialog delete-project-dialog"><form id="delete-project-form"><div class="dialog-heading"><span class="delete-dialog-icon">${trashIcon}</span><button type="button" class="dialog-close" data-close-dialog aria-label="取消删除">×</button></div><h2>删除项目及本地文件</h2><div id="delete-project-content"></div><label id="delete-confirm-field" class="form-field hidden">输入项目名称确认：<strong id="delete-confirm-name"></strong><input id="delete-project-confirmation" autocomplete="off" spellcheck="false" placeholder="完整输入上方项目名称"></label><p id="delete-project-error" class="form-error" role="alert"></p><button type="button" id="retry-delete-preview" class="btn-secondary hidden" data-retry-delete>重新检查删除范围</button><div class="dialog-footer"><button type="button" class="btn-secondary" data-close-dialog>取消</button><button type="submit" class="btn-danger" id="confirm-delete-project" disabled>永久删除本地文件</button></div></form></dialog>`);
        document.getElementById("delete-project-dialog").addEventListener("cancel",event=>{if(deletingProject)event.preventDefault();});
      }
      if(!engine.hasActiveProject){["btn-save-project","btn-project-backups","btn-export-project"].forEach(id=>{document.getElementById(id).disabled=true;});}
      window.MANJU_PRODUCTION?.init();
      const titles = {import:"导入原文",episodes:"分集规划",episode:"本集准备",projects:"我的项目",project:"项目概览",script:"剧本创作",characters:"角色设定",scenes:"场景设计",props:"道具资产",storyboard:"分镜制作",library:"成片与素材",agent:"Agent 助手",settings:"工作台设置",exports:"导出交付"};
      document.title = `${titles[page] || "AI 漫剧工作台"} · 漫剧工作台`;
      document.querySelectorAll("[data-page]").forEach(link=> { if (link.tagName === "A") link.href=href(link.dataset.page); });
      if(new URL(window.location.href).searchParams.get("settings")==="1" || window.location.hash==="#settings")window.MANJU_WORKSPACE.openSettings();
      if (page === "projects") { document.getElementById("project-title").textContent="我的项目"; loadProjects(); }
      if(page==="agent" && engine.hasActiveProject){window.MANJU_NAVIGATING=true;window.location.replace(href("project")+"&assistant=1");}
      if(new URL(window.location.href).searchParams.get("assistant")==="1"){
        window.MANJU_PROJECT_AGENT.show();
        const current=new URL(window.location.href);current.searchParams.delete('assistant');
        window.history?.replaceState(null,'',current.href);
      }
      document.addEventListener("click", async (event)=> {
        const target = event.target;
        if(target.closest('[data-open-settings],a[data-page="settings"],a[href*="settings.html"],a[href="#settings"]')){event.preventDefault();await window.MANJU_WORKSPACE.openSettings();return;}
        const remove=target.closest("[data-delete-project]");if(remove){event.preventDefault();await openDeleteProject(remove.dataset.deleteProject);return;}
        if(target.closest("[data-retry-delete]")){await openDeleteProject(deleteProjectId);return;}
        const link = target.closest("a[data-page], a[data-navigate]");
        if (link) { if(event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return; event.preventDefault(); if(window.MANJU_PROJECT_AGENT?.busy){engine.showToast("请等待 Agent 当前操作完成","info");return;} await navigate(link.href);return; }
        if (target.closest("[data-new-project]")) { if (!window.MANJU_BACKGROUND_ENABLED && busySwitch()) {engine.showToast("请先完成或清空当前项目队列", "error");return;} document.getElementById("create-project-dialog").showModal(); updateCreateStylePreview(); return; }
        const styleTab = target.closest("[data-style-preview-tab]"); if (styleTab) { stylePreviewTab = styleTab.dataset.stylePreviewTab; updateCreateStylePreview(); return; }
        if (target.closest("[data-copy-style-template]")) { const text = document.getElementById("style-preview-code")?.textContent || ""; if (text && navigator.clipboard) { navigator.clipboard.writeText(text).then(()=>engine.showToast("已复制当前风格参考提示词", "success")).catch(()=>engine.showToast("复制失败，请手动框选复制", "error")); } return; }
        const fillBtn = target.closest("[data-fill-style-template]"); if (fillBtn) { await fillCardStyleTemplate(fillBtn.dataset.fillStyleTemplate); return; }
        if (target.closest("[data-close-dialog]")) {target.closest("dialog").close();return;}
        if (target.closest("[data-generation-settings]")) {document.getElementById("generation-settings").showModal();return;}
        const add = target.closest("[data-add-card]"); if(add) {openCard(add.dataset.addCard);return;}
        const edit = target.closest("[data-edit-card]"); if(edit) {openCard(edit.dataset.group,edit.dataset.editCard);return;}
        const filter = target.closest("[data-library-filter]"); if(filter) {libraryFilter=filter.dataset.libraryFilter;engine.renderMainContent();return;}
        if(target.closest("[data-refresh-projects]")) {loadProjects();return;}
        const exportButton=target.closest("[data-export]"); if(exportButton) {exportFile(exportButton.dataset.export);return;}

      });
      // Capture project links in the legacy overview before its in-page tab handler.
      document.getElementById("main-panel").addEventListener("click", event=> {const jump=event.target.closest("[data-jump]");if(jump){event.stopImmediatePropagation();navigate(href(jump.dataset.jump==="videos"?"storyboard":jump.dataset.jump));}},true);
      document.addEventListener("input",event=> {
        const target=event.target;
        if(target.id==="delete-project-confirmation")document.getElementById("confirm-delete-project").disabled=!deletePlan || target.value!==deletePlan.title || deletingProject;
        if(target.id==="project-search") {projectSearch=target.value;document.getElementById("project-grid").innerHTML=projectCards()+`<button class="new-project-card" data-new-project><span>${plus}</span><strong>创建新项目</strong><small>下一个好故事，等你开始</small></button>`;}
        if(target.id==="script-body") {engine.state.script=target.value;document.getElementById("script-word-count").textContent=`${target.value.length} 字`;engine.scheduleSaveState();}
        if(target.dataset.projectField) {engine.data.project[target.dataset.projectField]=target.value;engine.scheduleSaveState();}
        if(target.closest("#create-project-form") && ["customStyleName","customStyleNote"].includes(target.name)) {updateCreateStylePreview();}
      });
      document.addEventListener("change", event => {
        const target = event.target;
        if(target.closest("#create-project-form") && ["style","ratio"].includes(target.name)) {updateCreateStylePreview();}
      });
      document.addEventListener("submit",async event=> {
        const form=event.target;
        if(form.id==="delete-project-form"){event.preventDefault();await confirmDeleteProject();return;}
        if(!["create-project-form","add-card-form"].includes(form.id))return;
        event.preventDefault();const button=form.querySelector('[type="submit"]');button.disabled=true;
        try {
          const values=Object.fromEntries(new FormData(form));
          if(form.id==="create-project-form") {await engine.persistStateNow();const result=await post("/api/projects",values);await navigate(href("import",result.projectId)+"&assistant=1");}
          if(form.id==="add-card-form") {
            const group=values.group;
            const previous = JSON.stringify({catalog:engine.data,items:engine.state.items});
            try {
              if(editCardId) {const card=engine.data[group].find(c=>c.id===editCardId);Object.assign(card,{name:values.name,title:values.name,summary:values.summary,prompt:values.prompt});if(group==="videos") Object.assign(card,{act:values.act,storyQuote:values.summary});engine.state.items[editCardId].prompt=values.prompt;}
              else appendCard(group,values);
              engine.scheduleSaveState();await engine.persistStateNow();engine.updateNavCounts();engine.renderMainContent();document.getElementById("add-card-dialog").close();engine.showToast("素材设定已保存","success");
            } catch(error) {
              const restored=JSON.parse(previous);Object.assign(engine.data,restored.catalog);engine.state.items=restored.items;throw error;
            }
          }
        }catch(error){if(form.id==="create-project-form")document.getElementById("create-project-error").textContent=error.message;else engine.showToast(error.message,"error");}
        finally{button.disabled=false;}
      });
    }
  };
})();
