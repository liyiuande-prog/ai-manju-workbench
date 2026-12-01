(function () {
  "use strict";
  let E, U, draft, section = "defaults", selected = "", workflowId = "", loading = false, saving=false, editVersion=0, savedVersion=0;
  const clone=value=>JSON.parse(JSON.stringify(value));
  function touch(){editVersion++;}
  function acceptSaved(result,sent,version){
    if(editVersion===version){draft=result;savedVersion=version;refresh();return;}
    // Keep later additions, removals and edits. Consume only credentials just saved.
    for(const p of draft.profiles){
      const submitted=sent.profiles.find(row=>row.id===p.id),saved=result.profiles.find(row=>row.id===p.id);
      if(!submitted||!saved)continue;
      p.hasKey=saved.hasKey;
      if(p.apiKey===submitted.apiKey)delete p.apiKey;
      if(p.clearKey===submitted.clearKey)delete p.clearKey;
    }
    savedVersion=version;
    const key=document.querySelector?.('[data-profile-field="apiKey"]');
    if(key&&profile())key.value=profile().apiKey||'';
    const clear=document.querySelector?.('[data-profile-field="clearKey"]');
    if(clear&&profile())clear.checked=!!profile().clearKey;
  }
  const presets = [["自定义兼容服务", ""], ["OpenAI", "https://api.openai.com/v1"], ["DeepSeek", "https://api.deepseek.com/v1"], ["OpenRouter", "https://openrouter.ai/api/v1"], ["Ollama 本地", "http://127.0.0.1:11434/v1"], ["LM Studio 本地", "http://127.0.0.1:1234/v1"]];
  const id = prefix => `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2,7)}`;
  const esc = value => U.e(value ?? "");
  function message(text, error = false) {
    const el = document.getElementById("settings-feedback");
    if (el) { el.textContent = text; el.className = error ? "form-error" : "form-hint"; }
  }
  function options(rows, current) { return rows.map(([value, name]) => `<option value="${esc(value)}" ${value===current?"selected":""}>${esc(name)}</option>`).join(""); }
  function profile() { return draft.profiles.find(p => p.id === selected); }
  function defaults() {
    const agents = draft.profiles.map(p => [p.id, `${p.name} · ${p.model}`]);
    return `<div class="settings-section-title"><span class="eyebrow">MODEL ROUTING</span><h2>让合适的模型，完成各自的工作</h2><p>Agent 负责理解与执行，ComfyUI 工作流负责生成图片和视频。</p></div><div class="model-routing-grid">${[["agent","01","Agent 默认模型","项目对话、剧本创作、分集分析与操作规划", agents.length?agents:[["","先添加模型服务"]]], ["image","02","图片生成","角色、场景与道具参考图", [["builtin-image","Qwen Image · qwenimage2k.json"], ...draft.workflows.filter(w=>w.kind==="image").map(w=>[w.id,w.name])]], ["video","03","视频生成","分镜视频与连续镜头", [["builtin-video","MiniMax H3 · 720p5s_二采放大7分钟.json"], ...draft.workflows.filter(w=>w.kind==="video").map(w=>[w.id,w.name])]]].map(([key,n,title,desc,rows])=>`<article class="routing-card"><span class="routing-index">${n}</span><h3>${title}</h3><p>${desc}</p><label class="form-field">默认${key==="agent"?"模型服务":"工作流"}<select data-default="${key}">${options(rows,draft.defaults[key])}</select></label><button type="button" class="text-button" data-settings-section="${key==="agent"?"providers":"workflows"}">管理${key==="agent"?"模型服务":"工作流"} →</button></article>`).join("")}</div><div class="settings-note">默认分工对后续新任务生效。图片与视频任务共用顺序队列，已有任务保留提交时的工作流快照。</div>`;
  }
  function providers() {
    const p = profile();
    return `<div class="settings-section-title"><span class="eyebrow">MODEL PROVIDERS</span><h2>模型服务</h2><p>可保存不同服务与模型的组合，按需切换 Agent。支持 Chat Completions 与 Responses 兼容接口。</p></div><div class="settings-master-detail"><div class="settings-item-list">${draft.profiles.map(p=>`<button type="button" class="settings-item ${selected===p.id?"active":""}" data-profile-select="${esc(p.id)}"><strong>${esc(p.name)}</strong><small>${esc(p.model)}</small></button>`).join("")}<button type="button" class="btn-secondary" data-profile-add>＋ 添加模型服务</button></div><div class="settings-detail">${p?`<div class="form-columns"><label class="form-field">显示名称<input data-profile-field="name" value="${esc(p.name)}" maxlength="100"></label><label class="form-field">快速填写地址<select data-provider-preset>${options(presets.map(([n,v])=>[v,n]),"")}</select></label></div><label class="form-field">API Base URL<input data-profile-field="baseUrl" type="url" value="${esc(p.baseUrl)}" placeholder="https://your-provider.com/v1" autocomplete="off"></label><label class="form-field">接口类型<select data-profile-field="apiType">${options([["auto","自动兼容"],["chat_completions","Chat Completions"],["responses","Responses"]],p.apiType||"auto")}</select></label><label class="form-field">API Key<input data-profile-field="apiKey" type="password" value="${esc(p.apiKey || "")}" placeholder="${p.hasKey?"已保存 · 留空保留原密钥":"本地免密服务可留空"}" autocomplete="new-password"></label><label class="mini-check"><input type="checkbox" data-profile-field="clearKey" ${p.clearKey?"checked":""}>清除已保存密钥</label><label class="form-field">模型 ID<input data-profile-field="model" value="${esc(p.model)}" placeholder="填写服务商提供的准确模型 ID" list="provider-model-list"><datalist id="provider-model-list"></datalist></label><div class="form-actions"><button type="button" class="btn-secondary" data-provider-models>获取模型列表</button><button type="button" class="btn-secondary" data-provider-test>测试连接</button><button type="button" class="btn-ghost-sm" data-profile-remove>移除此配置</button></div><p class="form-hint">测试使用当前填写的配置，会发送一条简短请求。更换服务地址后请重新填写密钥或清除旧密钥。</p>`:`<div class="settings-blank">添加第一个模型服务，连接你的云端或本地模型。</div>`}</div></div>`;
  }
  function workflows() {
    const w = draft.workflows.find(w=>w.id===workflowId);
    return `<div class="settings-section-title"><span class="eyebrow">COMFYUI WORKFLOWS</span><h2>图片与视频工作流</h2><p>沿用现有工作流，或导入 ComfyUI API 格式 JSON 并绑定输入。</p></div><label class="form-field comfy-service-field">ComfyUI 服务地址<input data-comfy-url type="url" value="${esc(draft.comfyUrl)}" placeholder="http://127.0.0.1:8188"></label><div class="builtin-workflows"><div><span class="badge badge-ready">内置 · 图片</span><strong>qwenimage2k.json</strong><small>Qwen Image 参考图工作流</small></div><div><span class="badge badge-ready">内置 · 视频</span><strong>720p5s_二采放大7分钟.json</strong><small>MiniMax H3 · 5 秒镜头</small></div></div><div class="settings-master-detail"><div class="settings-item-list">${draft.workflows.map(row=>`<button type="button" class="settings-item ${row.id===workflowId?"active":""}" data-workflow-select="${esc(row.id)}"><strong>${esc(row.name)}</strong><small>${row.kind==="video"?"视频":"图片"} · 自定义工作流</small></button>`).join("")}<label class="btn-secondary workflow-import">＋ 导入工作流<input id="workflow-file" type="file" accept=".json,application/json"></label></div><div class="settings-detail">${w?`<div class="form-columns"><label class="form-field">工作流名称<input data-workflow-field="name" value="${esc(w.name)}" maxlength="100"></label><label class="form-field">生成用途<select data-workflow-field="kind">${options([["image","图片生成"],["video","视频生成"]],w.kind)}</select></label></div><label class="form-field">媒体输出节点<select data-workflow-field="outputNode">${options(Object.entries(w.graph).map(([id,node])=>[id,`${id} · ${node.class_type}`]),w.outputNode)}</select></label><div class="binding-heading"><h3>输入绑定</h3><button type="button" class="btn-ghost-sm" data-binding-add>＋ 添加输入</button></div><p class="form-hint">至少绑定提示词。参考图槽位与镜头中 Picture 顺序对应；尾帧绑定用于连续镜头。</p><div class="workflow-bindings">${w.bindings.map((b,i)=>{const inputs=Object.keys(w.graph[b.node]?.inputs || {});return `<div class="workflow-binding" data-binding="${i}"><label>来源<select data-binding-field="source">${options([["prompt","提示词"],["negativePrompt","反向提示词"],["seed","随机种子"],["width","宽度"],["height","高度"],["reference","参考图"],["previousFrame","上一镜尾帧"]],b.source)}</select></label><label>节点<select data-binding-field="node">${options(Object.entries(w.graph).map(([id,node])=>[id,`${id} · ${node.class_type}`]),String(b.node))}</select></label><label>输入<select data-binding-field="input">${options(inputs.map(n=>[n,n]),b.input)}</select></label>${b.source==="reference"?`<label>槽位<input type="number" min="1" max="9" data-binding-field="slot" value="${b.slot||1}"></label>`:""}<button type="button" class="dialog-close" data-binding-remove="${i}" aria-label="移除此输入">×</button></div>`;}).join("")}</div><button type="button" class="btn-ghost-sm" data-workflow-remove>移除此工作流配置</button>`:`<div class="settings-blank">可以直接使用内置工作流。添加其他模型时，在 ComfyUI 导出 API 格式工作流，再在这里导入。</div>`}</div></div>`;
  }
  function render() {
    if (!draft) return '<p class="form-hint">正在读取模型设置…</p>';
    return `<div class="settings-shell"><aside class="settings-rail"><div class="settings-brand"><span>◈</span><strong>工作台设置</strong><small>你的模型与生成环境</small></div><nav aria-label="设置分类">${[["defaults","默认分工","01"],["providers","模型服务","02"],["workflows","ComfyUI 工作流","03"]].map(([id,label,n])=>`<button type="button" data-settings-section="${id}" class="${section===id?"active":""}"><span>${n}</span>${label}</button>`).join("")}</nav><p>连接一次<br>在所有项目中复用</p></aside><div class="settings-content"><button type="button" class="dialog-close settings-dismiss" data-close-dialog aria-label="关闭工作台设置">×</button><div class="settings-scroll">${section==="providers"?providers():section==="workflows"?workflows():defaults()}</div><footer class="settings-footer"><p id="settings-feedback" role="status" aria-live="polite">修改后点击保存，在下次任务中使用。</p><button type="button" class="btn-primary" data-save-workspace-settings ${saving?"disabled":""}>保存设置</button></footer></div></div>`;
  }
  function refresh() { const el=document.getElementById("workspace-settings-content"); if(el)el.innerHTML=render(); }
  async function open() {
    const dialog=document.getElementById("workspace-settings-dialog");
    if (!dialog.open) dialog.showModal();
    if(draft&&(saving||editVersion!==savedVersion)){refresh();message('已保留未保存的设置，请检查后保存。');return;}
    if (loading) return;
    loading=true;
    document.getElementById("workspace-settings-content").innerHTML='<div class="settings-loading">正在读取工作台设置…</div>';
    try { draft=await U.api("/api/ai/config");if(!draft.comfyConfigured && E.hasActiveProject)draft.comfyUrl=E.state.settings.comfyUrl || draft.comfyUrl; selected=draft.profiles[0]?.id || "";workflowId=draft.workflows[0]?.id || "";editVersion=savedVersion=0;refresh(); }
    catch(error) { document.getElementById("workspace-settings-content").innerHTML=`<div class="settings-loading"><p role="alert">${esc(error.message)}</p><button class="btn-secondary" data-settings-retry>重试</button><button class="btn-secondary" data-close-dialog>关闭</button></div>`; }
    finally {loading=false;}
  }
  window.MANJU_SETTINGS={render,open, init(engine,ui) {
    E=engine;U=ui;
    document.body.insertAdjacentHTML("beforeend", '<dialog id="workspace-settings-dialog" class="studio-dialog workspace-settings-dialog" aria-label="工作台设置"><div id="workspace-settings-content"></div></dialog>');
    document.addEventListener("input", event=>{
      const t=event.target;
      if(t.dataset.profileField && profile()){profile()[t.dataset.profileField]=t.type==="checkbox"?t.checked:t.value;touch();}
      if(t.hasAttribute("data-comfy-url")){draft.comfyUrl=t.value;touch();}
      if(t.dataset.workflowField){const w=draft.workflows.find(w=>w.id===workflowId);w[t.dataset.workflowField]=t.value;touch();}
    });
    document.addEventListener("change", async event=>{
      const t=event.target;
      if(t.dataset.default){draft.defaults[t.dataset.default]=t.value;touch();}
      if(t.hasAttribute("data-provider-preset") && t.value){profile().baseUrl=t.value;touch();refresh();}
      if(t.dataset.bindingField){const w=draft.workflows.find(w=>w.id===workflowId),b=w.bindings[Number(t.closest("[data-binding]").dataset.binding)];b[t.dataset.bindingField]=t.dataset.bindingField==="slot"?Number(t.value):t.value;if(t.dataset.bindingField==="node")b.input=Object.keys(w.graph[b.node].inputs)[0];if(b.source==="reference")b.slot=b.slot||1;touch();refresh();}
      if(t.id==="workflow-file" && t.files[0]){
        try {
          if(t.files[0].size>6*1024*1024)throw new Error("工作流文件不能超过6MB");
          const raw=JSON.parse(await t.files[0].text()), graph=raw.prompt || raw;
          if(!graph || Array.isArray(graph) || !Object.keys(graph).length || Object.values(graph).some(n=>!n?.class_type || !n.inputs))throw new Error("请从 ComfyUI 导出 API 格式 JSON，当前文件不是 API 节点图");
          const nodes=Object.entries(graph), prompt=nodes.find(([,n])=>n.class_type==="CLIPTextEncode" && typeof n.inputs.text==="string") || nodes.find(([,n])=>Object.values(n.inputs).some(v=>typeof v==="string"));
          const output=nodes.find(([,n])=>/SaveImage|VideoCombine|SaveVideo/i.test(n.class_type)) || nodes.at(-1);
          workflowId=id("workflow");touch();
          draft.workflows.push({id:workflowId,name:t.files[0].name.replace(/\.json$/i,""),kind:"image",graph,outputNode:output[0],bindings:prompt?[{source:"prompt",node:prompt[0],input:Object.keys(prompt[1].inputs).find(k=>typeof prompt[1].inputs[k]==="string")}]:[]});
          refresh();message("已导入，请检查用途、输出节点和输入绑定后保存。");
        }catch(error){message(error.message,true);}
      }
    });
    document.addEventListener("click", async event=>{
      const t=event.target.closest("button");if(!t)return;
      if(t.hasAttribute("data-settings-retry")){await open();return;}
      if(t.dataset.settingsSection){section=t.dataset.settingsSection;refresh();return;}
      if(t.dataset.profileSelect){selected=t.dataset.profileSelect;refresh();return;}
      if(t.hasAttribute("data-profile-add")){touch();selected=id("model");draft.profiles.push({id:selected,name:"新模型服务",baseUrl:"",model:"",apiKey:"",apiType:"auto"});if(draft.profiles.length===1)draft.defaults.agent=selected;refresh();return;}
      if(t.hasAttribute("data-profile-remove")){touch();draft.profiles=draft.profiles.filter(p=>p.id!==selected);if(draft.defaults.agent===selected)draft.defaults.agent=draft.profiles[0]?.id||"";selected=draft.profiles[0]?.id||"";refresh();return;}
      if(t.dataset.workflowSelect){workflowId=t.dataset.workflowSelect;refresh();return;}
      if(t.hasAttribute("data-workflow-remove")){touch();draft.workflows=draft.workflows.filter(w=>w.id!==workflowId);for(const kind of ["image","video"])if(draft.defaults[kind]===workflowId)draft.defaults[kind]="builtin-"+kind;workflowId=draft.workflows[0]?.id||"";refresh();return;}
      if(t.hasAttribute("data-binding-add")){touch();const w=draft.workflows.find(w=>w.id===workflowId),node=Object.keys(w.graph)[0];w.bindings.push({source:"prompt",node,input:Object.keys(w.graph[node].inputs)[0]});refresh();return;}
      if(t.hasAttribute("data-binding-remove")){touch();draft.workflows.find(w=>w.id===workflowId).bindings.splice(Number(t.dataset.bindingRemove),1);refresh();return;}
      if(t.hasAttribute("data-provider-test") || t.hasAttribute("data-provider-models")){
        const sent=clone(profile()),view=JSON.stringify(sent);t.disabled=true;message("正在连接模型服务…");
        try {const get=t.hasAttribute("data-provider-models"),result=await U.post(get?"/api/ai/models":"/api/ai/test",sent);if(section!=="providers"||selected!==sent.id||JSON.stringify(profile())!==view)return;if(get){document.getElementById("provider-model-list").innerHTML=result.models.map(n=>`<option value="${esc(n)}"></option>`).join("");message(`读取到 ${result.models.length} 个模型，请在模型 ID 输入框中选择。`);}else message(`连接成功 · ${result.model} · ${result.latencyMs}ms`);}
        catch(error){message(error.message,true);}finally{t.disabled=false;}return;
      }
      if(t.hasAttribute("data-save-workspace-settings")){
        if(saving)return;saving=true;
        const sent=clone({profiles:draft.profiles,defaults:draft.defaults,workflows:draft.workflows,comfyUrl:draft.comfyUrl}),version=editVersion;
        t.disabled=true;message("正在保存…");
        try {const result=await U.post("/api/ai/config",sent);acceptSaved(result,sent,version);message(editVersion===version?"设置已保存，后续任务将使用新的默认分工。":"本次提交已保存；保存期间的新修改仍未保存，请再次保存。 ");window.dispatchEvent(new Event("manju-models-changed"));}
        catch(error){message(error.message,true);}finally{saving=false;t.disabled=false;const button=document.querySelector?.('[data-save-workspace-settings]');if(button)button.disabled=false;}
      }
    });
  }};
})();
