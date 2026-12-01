(function () {
  "use strict";

  let DATA = window.MANJU_STORY_DATA;
  if (!DATA) {
    document.body.innerHTML = "<p style='color:#f87171;padding:24px'>未加载 story_data.js</p>";
    return;
  }

  const ASSET_GROUPS = ["characters", "scenes", "props"];
  const workspace = window.MANJU_WORKSPACE;
  const originalProjectId = DATA.project.id;
  let requestedProjectId = window.location ? new URL(window.location.href).searchParams.get("project") : null;
  let noActiveProject = false;
  function projectApi(path) {
    return requestedProjectId && requestedProjectId !== originalProjectId
      ? `${path}${path.includes("?") ? "&" : "?"}projectId=${encodeURIComponent(requestedProjectId)}` : path;
  }

  const NODE_LABELS_QWEN = {
    "1": "加载 Qwen 2.1 扩散模型",
    "2": "加载 Qwen3-VL 编码器",
    "3": "加载 Qwen VAE",
    "4": "配置 Int8 显存缓存",
    "5": "计算 32 倍数分辨率",
    "7": "初始化空潜空间",
    "28": "文本提示词编码",
    "22": "EasyCache 动态缓存",
    "33": "SeedVR2 2K 细节恢复",
    "18": "Qwen 2.1 采样推理中",
    "19": "VAE 图像解码中",
    "20": "导出 PNG 高清图"
  };

  const VIDEO_PRESET_KEY = "w720p5s_relayvsr_7min";

  const NODE_LABELS_H3 = {
    "1": "加载 MiniMax H3 模型",
    "2": "加载 Turbo LoRA",
    "3": "加载 Qwen3-VL 32B 编码器",
    "4": "加载视频 VAE",
    "5": "加载音频 VAE",
    "103": "配置高速注意力后端 (comfy kitchen)",
    "14": "配置稀疏注意力 (sol-attn)",
    "19": "MiniMax H3 一采推理中",
    "20": "多参考图视听编码",
    "40": "读取上一镜尾帧",
    "41": "MiniMaxH3AddGuide 锁定第 0 帧",
    "35": "桥接一采音视频数据",
    "36": "RelayVSR ×2 放大解码中",
    "34": "封装 MP4 高清音视频"
  };

  const DEFAULT_SETTINGS = {
    comfyUrl: "http://127.0.0.1:8188",
    globalRatio: "16:9",
    globalImageMp: "2.0",
    globalImageCfg: "1",
    globalImageSteps: 18,
    globalImageTurbo: false,
    globalImageWorkflow: "qwenimage2k.json",
    globalVideoPreset: VIDEO_PRESET_KEY,
    globalVideoSteps: 4,
    globalVideoTurbo: true
  };

  const state = {
    activeTab: "overview",
    videoActFilter: "all",
    settings: { ...DEFAULT_SETTINGS },
    items: {}, // id -> itemState
    selectedCards: {}, // cardId -> boolean
    batchQueue: [], // [{ cardId, kind, failed?: boolean }]
    queuePaused: false,
    runningJobs: {} // cardId -> { promptId, clientId, kind, startedAt, nodeId, progressPct, statusText, metaLabel, fromBatch }
  };

  const wsConnections = new Map();
  const activePollers = new Map();
  let saveStateTimer = null;
  let isPumpingQueue = false;
  let pickerContext = null;
  let customUploadContext = null;
  let stateRevision = 0;
  let editRevision=0;
  let baseItems={};
  let saveInFlight=false;
  let saveChain = Promise.resolve();
  let saveBlockedReason = "";
  let unsavedChanges = false;
  let editSequence = 0;
  const deletingCards = new Set();
  let modalReturnFocus = null;
  let restoringProject = false;
  let pendingSubmissionBlocked = false;
  const pageSessionId = (() => {
    const generated = `page_${Date.now()}_${Math.random().toString(36).slice(2)}`;
    try {
      const existing = window.sessionStorage?.getItem("manju-page-session");
      if (existing) return existing;
      window.sessionStorage?.setItem("manju-page-session", generated);
    } catch {}
    return generated;
  })();

  // ---------------- 工具函数 ----------------

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg, type = "info") {
    const stack = document.getElementById("toast-stack");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.2s";
      setTimeout(() => el.remove(), 220);
    }, 3800);
  }

  function calcResolution(ratioKey, megapixels) {
    const [wr, hr] = ratioKey === "9:16" ? [9, 16] : [16, 9];
    const tp = Number(megapixels) * 1024 * 1024;
    const sc = Math.sqrt(tp / (wr * hr));
    const w = Math.round((wr * sc) / 32) * 32;
    const h = Math.round((hr * sc) / 32) * 32;
    return { width: w, height: h };
  }

  function getVideoEffectiveDims(ratioKey) {
    // 严格保留 720p5s_二采放大7分钟.json Node 6 (megapixels: 0.9) + Node 36 (RelayVSR ×2) 原参数
    const base = calcResolution(ratioKey, 0.9);
    return {
      mp: 0.9,
      secondPass: false,
      relayVsr: true,
      outW: base.width * 2,
      outH: base.height * 2,
      label: `${base.width * 2}×${base.height * 2}`
    };
  }

  function getImageOutputDims(ratioKey) {
    return ratioKey === "9:16" ? {width:1428,height:2560} : {width:2560,height:1428};
  }

  function getVideoIndex(videoId) {
    return DATA.videos.findIndex((x) => x.id === videoId);
  }

  function getPrevVideoCard(videoId) {
    const idx = getVideoIndex(videoId);
    if (idx <= 0) return null;
    const previous = DATA.videos[idx - 1];
    return previous.episodeId === DATA.videos[idx].episodeId ? previous : null;
  }

  function buildChainedVideoPrompt(basePrompt, prevVideo) {
    const raw = (basePrompt || "").trim();
    if (!raw || !prevVideo) return raw;
    if (raw.includes("The opening composition is anchored to the preceding clip's final frame at 0.00 seconds.")) return raw;
    let out = raw;
    if (out.includes("[reference generation]")) {
      out = out.replace(
        "[reference generation]",
        `[reference generation + keyframe completion] The opening frame at 0.00 seconds is keyframe-locked to the ending frame of ${prevVideo.code}, preserving exact subject count, spatial layout, lighting, and costumes without duplicating figures.`
      );
    }
    const cue = `Continuing seamlessly at 0.00 seconds from the keyframe-locked opening composition, lighting, and character positions carried over from ${prevVideo.code} without jump cuts, `;
    const descriptionIndex = out.indexOf("detailed_description:");
    const shotIndex = descriptionIndex >= 0 ? out.indexOf("[Shot 1]", descriptionIndex) : -1;
    if (shotIndex >= 0) {
      const insertAt = shotIndex + "[Shot 1]".length;
      out = `${out.slice(0, insertAt)} ${cue}${out.slice(insertAt)}`;
    } else if (descriptionIndex >= 0) {
      const insertAt = descriptionIndex + "detailed_description:".length;
      out = `${out.slice(0, insertAt)}\n${cue}${out.slice(insertAt)}`;
    } else {
      out = `${cue}\n${out}`;
    }
    return out;
  }

  function getCatalogAssetById(id) {
    for (const group of ASSET_GROUPS) {
      const found = DATA[group].find((x) => x.id === id);
      if (found) return { ...found, group };
    }
    return null;
  }

  function getCardCatalog(id) {
    const asset = getCatalogAssetById(id);
    if (asset) return asset;
    const vid = DATA.videos.find((x) => x.id === id);
    if (vid) return { ...vid, group: "videos" };
    return null;
  }

  function ensureItemState(card) {
    if (!state.items[card.id]) {
      const isVideo = card.group === "videos";
      state.items[card.id] = {
        prompt: card.prompt,
        negativePrompt: card.negativePrompt || "",
        ratioOverride: card.group === "characters" ? "16:9" : "global",
        mpOverride: "global",
        cfgOverride: "global",
        seed: -1,
        durationOverride: isVideo ? card.duration : undefined,
        videoPresetOverride: isVideo ? VIDEO_PRESET_KEY : undefined,
        autoUsePrevLastFrame: isVideo ? Boolean(card.defaultChainPrev) : undefined,
        refs: isVideo ? (card.defaultRefs || []).map((aid) => ({ type: "asset", assetId: aid })) : undefined,
        versions: [],
        activeIndex: -1,
        lastError: null
      };
    }
    return state.items[card.id];
  }

  function initAllItems() {
    for (const group of ASSET_GROUPS) {
      for (const item of DATA[group]) {
        ensureItemState({ ...item, group });
      }
    }
    for (const v of DATA.videos) {
      ensureItemState({ ...v, group: "videos" });
    }
  }

  function scheduleSaveState() {
    unsavedChanges = true;
    editSequence += 1;
    setSaveStatus("pending", "有未保存更改");
    if (saveStateTimer) clearTimeout(saveStateTimer);
    saveStateTimer = setTimeout(() => persistStateNow().catch(() => {}), 300);
  }

  function setSaveStatus(status, text) {
    const el = document.getElementById("save-status");
    if (!el) return;
    el.dataset.status = status;
    el.textContent = text;
    el.title = text;
  }

  function serializeProject() {
    return {
      initialized: true, _revision: stateRevision, _editRevision:editRevision, _baseItems:baseItems, projectId: DATA.project.id,
      dataVersion: DATA.project.dataVersion || 1,
      catalog: DATA,
      script: state.script || "", storySections:state.storySections || {}, storyTemplate:state.storyTemplate || null, agentHistory: state.agentHistory || [], archivedShots:state.archivedShots || [], timelineRevision:state.timelineRevision || 0,
      agentMemory:state.agentMemory || {requirements:[]},agentWork:state.agentWork || null,
      production: state.production || null, productionTask: state.productionTask || null, productionError: state.productionError || "",
      settings: state.settings, items: state.items, timeline:state.timeline || {},
      selectedCards: state.selectedCards, batchQueue: state.batchQueue,
      queuePaused: state.queuePaused, runningJobs: state.runningJobs
    };
  }

  function persistStateNow() {
    if(noActiveProject) return Promise.resolve({ok:true,revision:0});
    if (saveStateTimer) clearTimeout(saveStateTimer);
    saveStateTimer = null;
    const operation = saveChain.catch(() => {}).then(async () => {
      if (saveBlockedReason || restoringProject) throw new Error(saveBlockedReason || "正在恢复项目，请稍候");
      const sequence = editSequence;
      saveInFlight=true;
      setSaveStatus("saving", "正在保存…");
      const resp = await fetch(projectApi("/api/state"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(serializeProject()),
        signal: AbortSignal.timeout(15000)
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        const message = data.error || "保存失败，请检查本地服务";
        if (resp.status === 409) saveBlockedReason = message;
        throw new Error(message);
      }
      if (!Number.isInteger(data.revision)) throw new Error("本地服务版本过旧，请重启工作台服务");
      stateRevision = data.revision;
      editRevision=data.editRevision ?? editRevision+1;
      if(data.state)mergeServerOutputs(data.state);
      saveInFlight=false;
      unsavedChanges = editSequence !== sequence;
      setSaveStatus(unsavedChanges ? "pending" : "saved", unsavedChanges ? "有未保存更改" : `已保存 · ${new Date().toLocaleTimeString()}`);
      return data;
    });
    saveChain = operation.catch((err) => {
      saveInFlight=false;
      unsavedChanges = true;
      setSaveStatus("error", `保存失败：${err.message}`);
      throw err;
    });
    return saveChain;
  }

  async function loadPersistedState() {
    initAllItems();
    if(noActiveProject){setSaveStatus("saved","还没有项目");return;}
    try {
      const resp = await fetch(projectApi("/api/state"), { cache: "no-store" });
      const saved = await resp.json();
      if (!resp.ok) throw new Error(saved.error || "无法读取项目状态");
      stateRevision = saved._revision || 0;
      editRevision=saved._editRevision || 0;
      captureBase(saved.items || {});
      state.timeline=saved.timeline || {};state.archivedShots=saved.archivedShots || [];state.timelineRevision=saved.timelineRevision || 0;
      if (saved.projectId && saved.projectId !== (requestedProjectId || originalProjectId)) throw new Error("项目已切换，请刷新页面载入新故事");
      if (saved.catalog) {
        DATA = saved.catalog;
        state.items = {};
        initAllItems();
      }
      state.script = saved.script || "";
      state.storySections = saved.storySections || {};
      state.storyTemplate = saved.storyTemplate || null;
      state.production = saved.production || null;
      state.productionTask = saved.productionTask || null;
      state.productionError = saved.productionError || "";
      state.agentHistory = Array.isArray(saved.agentHistory) ? saved.agentHistory : [];
      state.agentMemory=saved.agentMemory || {requirements:[]};state.agentWork=saved.agentWork || null;
      setSaveStatus("saved", "项目已载入");
      if (!saved || !saved.initialized) return;

      let migratedVideoPreset = false;
      if (saved.settings) {
        state.settings = { ...DEFAULT_SETTINGS, ...saved.settings };
        if (saved.settings.globalVideoPreset !== VIDEO_PRESET_KEY) {
          state.settings.globalVideoPreset = VIDEO_PRESET_KEY;
          migratedVideoPreset = true;
        }
        if (Number(state.settings.globalVideoSteps) !== 4 || state.settings.globalVideoTurbo !== true) {
          state.settings.globalVideoSteps = 4;
          state.settings.globalVideoTurbo = true;
          migratedVideoPreset = true;
        }
      }
      Object.assign(state.settings, {globalImageWorkflow:"qwenimage2k.json",globalImageSteps:18,globalImageCfg:"1",globalImageMp:"2.0",globalImageTurbo:false});
      const needsDataUpgrade = (saved.dataVersion || 1) < (DATA.project.dataVersion || 1);
      if (saved.items && typeof saved.items === "object") {
        for (const [id, val] of Object.entries(saved.items)) {
          if (state.items[id] && val && typeof val === "object") {
            const merged = { ...state.items[id], ...val };
            if (id.startsWith("vid_")) {
              if (merged.videoPresetOverride !== VIDEO_PRESET_KEY) {
                merged.videoPresetOverride = VIDEO_PRESET_KEY;
                migratedVideoPreset = true;
              }
              const orig = getCardCatalog(id);
              const vIdx = getVideoIndex(id);
              if (vIdx === 0 && merged.autoUsePrevLastFrame !== false) {
                merged.autoUsePrevLastFrame = false;
                migratedVideoPreset = true;
              } else if (vIdx > 0 && val.autoUsePrevLastFrame === undefined) {
                merged.autoUsePrevLastFrame = Boolean(orig?.defaultChainPrev);
                migratedVideoPreset = true;
              }
            }
            // Upgrade only legacy prompt schemas; a catalog update must not reset custom edits.
            const needsPromptSchemaUpgrade = (saved.dataVersion || 1) < 6;
            if (needsPromptSchemaUpgrade && id.startsWith("vid_")) {
              const orig = getCardCatalog(id);
              if (orig) {
                merged.prompt = orig.prompt;
                merged.refs = (orig.defaultRefs || []).map((aid) => ({ type: "asset", assetId: aid }));
                merged.autoUsePrevLastFrame = Boolean(orig.defaultChainPrev);
              }
            }
            state.items[id] = merged;
          }
        }
      }
      const splitMap = DATA.project.splitCards || {};
      if (saved.selectedCards && typeof saved.selectedCards === "object") {
        const nextSelected = {};
        for (const [id, checked] of Object.entries(saved.selectedCards)) {
          if (!checked) continue;
          const targets = Array.isArray(splitMap[id]) ? splitMap[id] : [id];
          for (const targetId of targets) {
            if (getCardCatalog(targetId)) nextSelected[targetId] = true;
          }
        }
        state.selectedCards = nextSelected;
      }
      if (Array.isArray(saved.batchQueue)) {
        const expanded = [];
        const seen = new Set();
        for (const q of saved.batchQueue) {
          if (!q || !q.cardId) continue;
          const targets = Array.isArray(splitMap[q.cardId]) ? splitMap[q.cardId] : [q.cardId];
          for (const targetId of targets) {
            if (!seen.has(targetId) && getCardCatalog(targetId)) {
              seen.add(targetId);
              expanded.push({ ...q, cardId: targetId });
            }
          }
        }
        state.batchQueue = expanded;
      }
      if (state.activeTab === "shots") {
        state.activeTab = "overview";
      }
      if (typeof saved.queuePaused === "boolean") {
        state.queuePaused = saved.queuePaused;
      }
      if (saved.runningJobs && typeof saved.runningJobs === "object") {
        state.runningJobs = saved.runningJobs;
      }
      if (Object.values(state.runningJobs).some((job) => job.promptId === "pending" && job.ownerId !== "server" && job.ownerId !== pageSessionId)) {
        pendingSubmissionBlocked = true;
        saveBlockedReason = "另一页面存在未确认的任务提交。请回到原页面或刷新查看；原页面已关闭时，可先中断当前任务再接管。";
        setSaveStatus("error", saveBlockedReason);
      }
      if (needsDataUpgrade || migratedVideoPreset) {
        scheduleSaveState();
      }
    } catch (err) {
      stateRevision = null;
      saveBlockedReason = `读取项目失败：${err.message}。请通过备份恢复，避免覆盖原数据。`;
      setSaveStatus("error", saveBlockedReason);
      console.warn("加载状态失败:", err);
    }
  }

  function getEffectiveRatio(itemState) {
    return itemState.ratioOverride && itemState.ratioOverride !== "global"
      ? itemState.ratioOverride
      : state.settings.globalRatio;
  }

  function getActiveVersion(itemState) {
    if (!itemState) return null;
    if (!itemState.versions || !itemState.versions.length) return null;
    const idx = itemState.activeIndex >= 0 && itemState.activeIndex < itemState.versions.length
      ? itemState.activeIndex
      : itemState.versions.length - 1;
    return itemState.versions[idx];
  }

  function getQueueIndex(cardId) {
    return state.batchQueue.findIndex((q) => q.cardId === cardId);
  }

  function createGenerationSnapshot(card, itemState, workflow, references = [], previousVideo = null, settings = state.settings) {
    const ratio = itemState.ratioOverride && itemState.ratioOverride !== "global" ? itemState.ratioOverride : settings.globalRatio;
    return JSON.parse(JSON.stringify({
      schemaVersion: 1, capturedAt: new Date().toISOString(), cardId: card.id,
      prompt: workflow["30"]?.inputs.value ?? itemState.prompt,
      negativePrompt: itemState.negativePrompt || "",
      seed: (workflow["31"]?.class_type === "RandomNoise" ? workflow["31"] : workflow["12"]).inputs.noise_seed,
      ratio, settings, references, previousVideo, workflow
    }));
  }

  function inspectVideoReferences(itemState) {
    const referencedNumbers = [...(itemState.prompt || "").matchAll(/<Picture\s+(\d+)>/gi)].map((m) => Number(m[1]));
    const refs = [...(itemState.refs || [])];
    while (refs.length && !refs[refs.length - 1] && !referencedNumbers.includes(refs.length)) refs.pop();
    if (refs.length > 9) throw new Error("参考图最多 9 张，请先调整槽位与提示词");
    for (const number of referencedNumbers) {
      if (number < 1 || number > refs.length) throw new Error(`提示词引用 <Picture ${number}>，但没有对应参考槽位，请先修正`);
    }
    const resolved = refs.map((ref, i) => ({ picNum: i + 1, ...resolveRefPreview(ref) }));
    return { resolved, missing: resolved.filter((ref) => !ref.ready) };
  }

  // ---------------- ComfyUI 工作流构建 ----------------

  function buildQwenImageWorkflow(card, itemState) {
    if (!window.MANJU_QWEN_TEMPLATE) throw new Error("qwenimage2k.json 模板未载入，请刷新工作台");
    const prompt = (itemState.prompt || "").trim();
    if (!prompt) throw new Error("请先填写生图提示词");
    const graph = JSON.parse(JSON.stringify(window.MANJU_QWEN_TEMPLATE));
    const rawSeed = Number(itemState.seed);
    graph["9"].inputs.value = prompt;
    graph["12"].inputs.noise_seed = Number.isSafeInteger(rawSeed) && rawSeed >= 0 ? rawSeed : Math.floor(Math.random() * 9007199254740991);
    graph["5"].inputs.aspect_ratio = getEffectiveRatio(itemState) === "9:16" ? "9:16 (Portrait Widescreen)" : "16:9 (Widescreen)";
    graph["20"].inputs.filename_prefix = `Manju_${card.code}`;
    return graph;
  }

  function buildMinimaxH3Workflow(videoCard, itemState, uploadedImageNames, promptOverride = null, prevLastFrameComfyName = null, settings = state.settings) {
    // 严格保持 720p5s_二采放大7分钟.json 原版工作流所有节点与参数不做任何更改；仅按需接入原生 MiniMaxH3AddGuide(frame_idx=0) 锁定第 0 帧
    const ratioKey = itemState.ratioOverride && itemState.ratioOverride !== "global" ? itemState.ratioOverride : settings.globalRatio;
    const aspectRatioStr = ratioKey === "9:16" ? "9:16 (Portrait Widescreen)" : "16:9 (Widescreen)";
    const duration = Number(itemState.durationOverride || videoCard.duration || 5);
    const turbo = true;
    const turboSteps = 4;
    const fullSteps = 20;
    const hasPrevGuide = Boolean(prevLastFrameComfyName);
    const positiveCondRef = hasPrevGuide ? ["41", 0] : ["20", 0];

    const rawSeed = Number(itemState.seed);
    const seed = Number.isSafeInteger(rawSeed) && rawSeed >= 0
      ? rawSeed
      : Math.floor(Math.random() * 9007199254740991);

    const rawPromptText = ((promptOverride !== null ? promptOverride : itemState.prompt) || "").trim();
    const promptText = hasPrevGuide
      ? rawPromptText
      : rawPromptText.replace("[reference generation + keyframe completion]", "[reference generation]");
    if (!promptText) throw new Error("请先填写视频提示词");

    const h3Inputs = {
      clip: ["3", 0],
      vae: ["4", 0],
      audio_vae: ["5", 0],
      prompt: ["30", 0],
      width: ["6", 0],
      height: ["6", 1],
      length: ["8", 1],
      ref_image_size: "match"
    };

    const graph = {
      "1": {
        class_type: "UNETLoader",
        inputs: {
          unet_name: "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
          weight_dtype: "default"
        }
      },
      "2": {
        class_type: "LoraLoaderModelOnly",
        inputs: {
          model: ["1", 0],
          lora_name: "minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors",
          strength_model: 1
        }
      },
      "3": {
        class_type: "CLIPLoader",
        inputs: {
          clip_name: "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
          type: "minimax",
          device: "default"
        }
      },
      "4": {
        class_type: "VAELoader",
        inputs: { vae_name: "minimax_h3_video_vae_int8_convrot.safetensors" }
      },
      "5": {
        class_type: "VAELoader",
        inputs: { vae_name: "minimax_h3_audio_vae_fp32.safetensors" }
      },
      "6": {
        class_type: "ResolutionSelector",
        inputs: {
          aspect_ratio: aspectRatioStr,
          megapixels: 0.9,
          multiple: 32
        }
      },
      "7": {
        class_type: "PrimitiveFloat",
        inputs: { value: duration }
      },
      "8": {
        class_type: "ComfyMathExpression",
        inputs: {
          "values.a": ["7", 0],
          expression: "max(5, round(a * 24)) + (5 - (max(5, round(a * 24)) % 17)) % 17"
        }
      },
      "9": {
        class_type: "PrimitiveBoolean",
        inputs: { value: turbo }
      },
      "10": {
        class_type: "ComfySwitchNode",
        inputs: { on_false: ["1", 0], on_true: ["2", 0], switch: ["9", 0] }
      },
      "103": {
        class_type: "ModelAttentionBackend",
        inputs: {
          model: ["10", 0],
          attention: "comfy kitchen attention"
        }
      },
      "11": {
        class_type: "PrimitiveInt",
        inputs: { value: fullSteps }
      },
      "12": {
        class_type: "PrimitiveInt",
        inputs: { value: turboSteps }
      },
      "13": {
        class_type: "ComfySwitchNode",
        inputs: { on_false: ["11", 0], on_true: ["12", 0], switch: ["9", 0] }
      },
      "14": {
        class_type: "BlockSparseAttention",
        inputs: {
          model: ["103", 0],
          selection: "sol-attn",
          "selection.tau": 1.3,
          start_percent: 0.2,
          end_percent: 1,
          dense_blocks: "",
          min_tokens: 12288,
          extra_tokens: 256,
          sink_conditioning: "exact_kv_and_rows",
          verbose: false
        }
      },
      "15": {
        class_type: "BasicGuider",
        inputs: { model: ["14", 0], conditioning: positiveCondRef }
      },
      "16": {
        class_type: "BasicScheduler",
        inputs: { model: ["14", 0], scheduler: "simple", steps: 4, denoise: 1 }
      },
      "19": {
        class_type: "SamplerCustomAdvanced",
        inputs: {
          noise: ["31", 0],
          guider: ["15", 0],
          sampler: ["32", 0],
          sigmas: ["16", 0],
          latent_image: ["20", 1]
        }
      },
      "20": {
        class_type: "MiniMaxH3ReferenceToVideo",
        inputs: h3Inputs
      },
      "30": {
        class_type: "PrimitiveStringMultiline",
        inputs: { value: promptText }
      },
      "31": {
        class_type: "RandomNoise",
        inputs: { noise_seed: seed }
      },
      "32": {
        class_type: "KSamplerSelect",
        inputs: { sampler_name: "res_multistep" }
      },
      "35": {
        class_type: "NativeH3ToAICG3DPass1Bridge",
        inputs: {
          model: ["14", 0],
          positive: positiveCondRef,
          latent: ["19", 0],
          video_vae: ["4", 0],
          audio_vae: ["5", 0],
          fps: 24,
          aspect_ratio: ratioKey
        }
      },
      "36": {
        class_type: "AICG3D_H3RenderPass2RelayVSR",
        inputs: {
          pass1: ["35", 0],
          second_pass: false,
          sampler_name: "er_sde",
          scheduler: "beta",
          steps: 4,
          second_pass_seed: 0,
          second_pass_denoise: 0.3,
          tiled_sampling: "开",
          tile_width: 768,
          tile_height: 768,
          tile_overlap: 128,
          tile_fade: 32,
          latent_upscale_model: "minimax_h3_latent_upscaler_3d_fp16_V2.safetensors",
          upscale_scale: 1.5,
          upscale_device: "cuda",
          upscale_precision: "fp16",
          upscale_chunking: true,
          output_first_pass: "关",
          cleanup_after_run: "卸载模型",
          sample_preview: "关",
          preview_interval: 1,
          upscale_mode: "按倍数放大",
          target_width: 1920,
          target_height: 1088,
          repair_engine: "关闭（仅 H3 二采）",
          repair_model: "自动选择",
          repair_scale: 1,
          repair_batch_size: 5,
          repair_temporal_overlap: 2,
          repair_color_correction: "lab",
          repair_quality: "ULTRA",
          repair_device: "cuda",
          repair_blocks_to_swap: 0,
          repair_offload_device: "cpu",
          repair_vae_tiling: true,
          relay_vsr_enabled: true,
          relay_vsr_model: "RelayVSR\\relayvsr_x2_lightx2v_int8_convrot.safetensors",
          relay_vsr_vae: "RelayVSR\\relayvsr_flash_vae_x2_fp32.safetensors",
          relay_vsr_detail: 0.5,
          relay_lock_source_exposure: true
        }
      },
      "34": {
        class_type: "SaveVideo",
        inputs: {
          video: ["36", 2],
          filename_prefix: `video/Manju_${videoCard.code}`,
          format: "auto",
          "format.codec": "auto"
        }
      }
    };

    for (let i = 0; i < uploadedImageNames.length && i < 9; i++) {
      const nodeId = String(21 + i);
      graph[nodeId] = {
        class_type: "LoadImage",
        inputs: { image: uploadedImageNames[i] }
      };
      h3Inputs[`ref_images.ref_image_${i}`] = [nodeId, 0];
    }

    if (hasPrevGuide) {
      graph["40"] = {
        class_type: "LoadImage",
        inputs: { image: prevLastFrameComfyName }
      };
      graph["41"] = {
        class_type: "MiniMaxH3AddGuide",
        inputs: {
          positive: ["20", 0],
          vae: ["4", 0],
          latent: ["20", 1],
          image: ["40", 0],
          frame_idx: 0
        }
      };
    }

    return graph;
  }

  // ---------------- 严格顺序批量排队引擎 ----------------

  function enqueueCards(cardIds, options = {}) {
    if(window.MANJU_BACKGROUND_ENABLED)return window.MANJU_BACKGROUND.enqueue(cardIds);
    const { front = false, resume = true } = options;
    const added = [];
    const incoming = front ? [...cardIds].reverse() : cardIds;

    for (const cid of incoming) {
      const card = getCardCatalog(cid);
      if (!card) continue;
      if (state.runningJobs[cid]) continue;
      if (getQueueIndex(cid) !== -1) continue;

      if (card.group === "videos" && workspace && !workspace.canGenerateVideo(card)) continue;
      const entry = {
        cardId: cid,
        kind: card.group === "videos" ? "video" : "image",
        failed: false
      };
      if (front) {
        state.batchQueue.unshift(entry);
      } else {
        state.batchQueue.push(entry);
      }
      added.push(card.code);
    }

    if (resume) {
      state.queuePaused = false;
    }

    scheduleSaveState();
    updateSidebarMonitor();
    renderMainContent();

    if (added.length > 0) {
      showToast(`已加入顺序队列 ${added.length} 项（上一项完成即自动执行下一项，不跳过）`, "success");
    } else if (cardIds.length > 0) {
      showToast("所选项已在运行中或已位于队列内", "info");
    }

    if (!state.queuePaused) {
      pumpBatchQueue();
    }
  }

  function removeFromQueue(cardId) {
    if(window.MANJU_BACKGROUND_ENABLED)return window.MANJU_BACKGROUND.action("remove",cardId);
    const idx = getQueueIndex(cardId);
    if (idx === -1) return;
    state.batchQueue.splice(idx, 1);
    scheduleSaveState();
    updateSidebarMonitor();
    renderMainContent();
  }

  function moveQueueItemUp(cardId) {
    if(window.MANJU_BACKGROUND_ENABLED)return window.MANJU_BACKGROUND.action("move",cardId);
    const idx = getQueueIndex(cardId);
    if (idx <= 0) return;
    const [item] = state.batchQueue.splice(idx, 1);
    state.batchQueue.splice(idx - 1, 0, item);
    scheduleSaveState();
    updateSidebarMonitor();
    renderMainContent();
  }

  function clearPendingQueue() {
    if(window.MANJU_BACKGROUND_ENABLED)return window.MANJU_BACKGROUND.action("clear");
    state.batchQueue = [];
    state.queuePaused = false;
    scheduleSaveState();
    updateSidebarMonitor();
    renderMainContent();
    showToast("已清空待排队列（当前运行中任务不受影响）", "info");
  }

  function togglePauseQueue() {
    if(window.MANJU_BACKGROUND_ENABLED)return window.MANJU_BACKGROUND.action(state.queuePaused?"resume":"pause");
    state.queuePaused = !state.queuePaused;
    if (!state.queuePaused && state.batchQueue.length > 0 && state.batchQueue[0].failed) {
      state.batchQueue[0].failed = false;
    }
    scheduleSaveState();
    updateSidebarMonitor();
    renderMainContent();
    if (state.queuePaused) {
      showToast("队列已暂停：当前正在生成的这项完成后将停在下一项前", "warn");
    } else {
      showToast("继续执行顺序队列", "success");
      pumpBatchQueue();
    }
  }

  async function pumpBatchQueue() {
    if(window.MANJU_BACKGROUND_ENABLED)return;
    if (isPumpingQueue || state.queuePaused) return;
    if (Object.keys(state.runningJobs).length > 0) return;
    if (state.batchQueue.length === 0) return;

    const head = state.batchQueue[0];
    if (head.failed) {
      state.queuePaused = true;
      updateSidebarMonitor();
      return;
    }

    isPumpingQueue = true;
    try {
      const next = state.batchQueue.shift();
      if (!next) return;
      scheduleSaveState();
      if (next.kind === "video") {
        await submitVideoGeneration(next.cardId, { skipMissing: true, fromBatch: true });
      } else {
        await submitImageGeneration(next.cardId, { fromBatch: true });
      }
    } finally {
      isPumpingQueue = false;
    }
  }

  function handleSmartSingleTrigger(cardId, kind) {
    // 若当前已有任务在运行，平滑并入顺序排队（不冲突）
    if (Object.keys(state.runningJobs).length > 0) {
      enqueueCards([cardId], { front: false, resume: true });
      return;
    }
    if (kind === "video") {
      submitVideoGeneration(cardId, { skipMissing: false, fromBatch: false });
    } else {
      submitImageGeneration(cardId, { fromBatch: false });
    }
  }

  function handleBatchVideosWithDepCheck(videoIds) {
    if (!videoIds.length) {
      showToast("没有符合条件的视频段可加入排队", "warn");
      return;
    }

    // 始终按剧情先后顺序排列，保证前序视频完成后下一视频准确拿到其最后一帧
    const sortedVideoIds = [...videoIds].sort((a, b) => getVideoIndex(a) - getVideoIndex(b));

    const existingReadyOrQueued = new Set();
    for (const q of state.batchQueue) existingReadyOrQueued.add(q.cardId);
    for (const rid of Object.keys(state.runningJobs)) existingReadyOrQueued.add(rid);

    const missingAssetIds = [];
    const missingSet = new Set();
    const missingDetails = [];

    const plannedVideos = new Set(existingReadyOrQueued);
    const missingPrevVideoIds = [];
    const missingPrevSet = new Set();
    const missingPrevDetails = [];

    for (const vid of sortedVideoIds) {
      const vState = state.items[vid];
      const refs = vState?.refs || [];
      for (const r of refs) {
        if (r?.type === "asset" && r.assetId) {
          const aState = state.items[r.assetId];
          const hasImg = Boolean(getActiveVersion(aState));
          if (!hasImg && !existingReadyOrQueued.has(r.assetId) && !missingSet.has(r.assetId)) {
            missingSet.add(r.assetId);
            missingAssetIds.push(r.assetId);
            const asset = getCatalogAssetById(r.assetId);
            missingDetails.push(asset ? `${asset.code} ${asset.name}` : r.assetId);
          }
        }
      }

      const prevVideo = getPrevVideoCard(vid);
      if (prevVideo && vState?.autoUsePrevLastFrame !== false) {
        const prevReady = Boolean(getActiveVersion(state.items[prevVideo.id])) || plannedVideos.has(prevVideo.id);
        if (!prevReady && !missingPrevSet.has(prevVideo.id)) {
          missingPrevSet.add(prevVideo.id);
          missingPrevVideoIds.push(prevVideo.id);
          const curCard = getCardCatalog(vid);
          missingPrevDetails.push(`${prevVideo.code}（用于供给 ${curCard ? curCard.code : vid} 衔接尾帧）`);
        }
      }
      plannedVideos.add(vid);
    }

    if (missingAssetIds.length === 0 && missingPrevVideoIds.length === 0) {
      enqueueCards(sortedVideoIds, { front: false, resume: true });
      return;
    }

    showBatchVideoDepModal(sortedVideoIds, missingAssetIds, missingDetails, missingPrevVideoIds, missingPrevDetails);
  }

  // ---------------- ComfyUI 通信与任务追踪 ----------------

  async function checkComfyHealth(silent = false) {
    const dot = document.getElementById("comfy-status-dot");
    const meta = document.getElementById("comfy-meta-text");
    dot.className = "status-dot checking";
    try {
      const resp = await fetch(`/api/health?comfyUrl=${encodeURIComponent(state.settings.comfyUrl)}`, { cache: "no-store" });
      const data = await resp.json();
      if (data.ok) {
        dot.className = "status-dot online";
        const qRun = data.queue?.queue_running?.length || 0;
        const qPen = data.queue?.queue_pending?.length || 0;
        const wfOk = [];
        if (data.workflows?.qwenimage) wfOk.push("Qwen2.1");
        if (data.workflows?.minimaxH3) wfOk.push("H3+RelayVSR");
        const vramBytes = data.systemStats?.devices?.[0]?.vram_total;
        const vramGb = vramBytes ? `${(vramBytes / 1024 ** 3).toFixed(1)}GB VRAM` : "";
        meta.textContent = `已连接 · ${wfOk.join(" + ") || "工作流待校验"} ${vramGb ? "· " + vramGb : ""} · 队列 ${qRun}/${qPen}`;
        if (!silent) showToast("Comfy Desktop 连接正常", "success");
      } else {
        dot.className = "status-dot offline";
        meta.textContent = data.error || "Comfy Desktop 未启动";
        if (!silent) showToast(meta.textContent, "warn");
      }
    } catch {
      dot.className = "status-dot offline";
      meta.textContent = "无法访问本地代理服务";
      if (!silent) showToast("无法连接本地服务", "error");
    }
    updateSidebarMonitor();
  }

  function attachComfyWebSocket(cardId, clientId, kind) {
    try {
      const parsed = new URL(state.runningJobs[cardId]?.comfyUrl || state.settings.comfyUrl);
      const wsProto = parsed.protocol === "https:" ? "wss:" : "ws:";
      const wsUrl = `${wsProto}//${parsed.host}/ws?clientId=${encodeURIComponent(clientId)}`;
      const ws = new WebSocket(wsUrl);
      wsConnections.set(clientId, ws);

      ws.onmessage = (evt) => {
        if (typeof evt.data !== "string") return;
        let msg;
        try {
          msg = JSON.parse(evt.data);
        } catch {
          return;
        }
        const job = state.runningJobs[cardId];
        if (!job) return;
        const labels = kind === "video" ? NODE_LABELS_H3 : NODE_LABELS_QWEN;

        if (msg.type === "executing" && msg.data?.prompt_id === job.promptId) {
          const nid = msg.data.node;
          if (nid === null) {
            job.statusText = "正在封装与拉取成片...";
            job.progressPct = 98;
          } else {
            job.nodeId = String(nid);
            job.statusText = labels[String(nid)] || `执行节点 #${nid}`;
          }
          updateCardProgressDom(cardId);
          updateSidebarMonitor();
        } else if (msg.type === "progress" && msg.data?.prompt_id === job.promptId) {
          const val = Number(msg.data.value || 0);
          const max = Math.max(1, Number(msg.data.max || 1));
          const pct = Math.min(97, Math.round((val / max) * 100));
          job.progressPct = pct;
          const nid = msg.data.node ? String(msg.data.node) : job.nodeId;
          const nodeName = labels[nid] || "采样计算中";
          job.statusText = `${nodeName} (${val}/${max})`;
          updateCardProgressDom(cardId);
          updateSidebarMonitor();
        }
      };

      ws.onerror = () => {};
      ws.onclose = () => { wsConnections.delete(clientId); };
    } catch {}
  }

  function closeWsForJob(clientId) {
    const ws = wsConnections.get(clientId);
    if (ws) {
      try { ws.close(); } catch {}
      wsConnections.delete(clientId);
    }
  }

  function isPromptInQueue(queueJson, promptId) {
    if (!queueJson || typeof queueJson !== "object") return false;
    for (const key of ["queue_running", "queue_pending"]) {
      const list = queueJson[key];
      if (Array.isArray(list)) {
        for (const entry of list) {
          if (Array.isArray(entry) && entry[1] === promptId) {
            return key === "queue_running" ? "running" : "pending";
          }
        }
      }
    }
    return false;
  }

  function extractComfyError(record) {
    const messages = record?.status?.messages;
    if (Array.isArray(messages)) {
      for (const entry of messages) {
        if (Array.isArray(entry) && entry[0] === "execution_error" && entry[1]) {
          const detail = entry[1];
          return `节点 ${detail.node_type || ""} 执行失败: ${detail.exception_message || "请检查 Comfy Desktop 日志"}`;
        }
      }
    }
    return "ComfyUI 工作流执行失败，请查看 Comfy Desktop 控制台日志";
  }

  function startJobPolling(cardId) {
    if (activePollers.has(cardId)) return;
    let missingCount = 0;

    const tick = async () => {
      const job = state.runningJobs[cardId];
      if (!job) {
        activePollers.delete(cardId);
        return;
      }

      try {
        const histResp = await fetch(
          `/comfy/history/${encodeURIComponent(job.promptId)}?comfyUrl=${encodeURIComponent(job.comfyUrl || state.settings.comfyUrl)}`,
          { cache: "no-store" }
        );
        if (histResp.ok) {
          const histJson = await histResp.json();
          const record = histJson?.[job.promptId];

          if (record) {
            if (record.status?.status_str === "error") {
              finishJobWithError(cardId, extractComfyError(record));
              return;
            }
            const outNodeId = job.kind === "video" ? "34" : "20";
            const outNode = record.outputs?.[outNodeId];
            const files = outNode?.images?.length ? outNode.images : (outNode?.videos?.length ? outNode.videos : []);

            if (files.length > 0) {
              const fileObj = files[0];
              job.statusText = "正在本地归档保存...";
              job.progressPct = 99;
              updateCardProgressDom(cardId);

              const saveResp = await fetch(projectApi("/api/media/save-from-comfy"), {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  comfyUrl: job.comfyUrl || state.settings.comfyUrl,
                  filename: fileObj.filename,
                  subfolder: fileObj.subfolder || "",
                  type: fileObj.type || "output",
                  cardId: cardId,
                  mediaType: job.kind
                })
              });
              const saveJson = await saveResp.json();
              if (!saveResp.ok || !saveJson.ok) {
                finishJobWithError(cardId, saveJson.error || "保存生成结果失败");
                return;
              }
              await finishJobSuccess(cardId, saveJson);
              return;
            }

            if (record.status?.completed === true) {
              finishJobWithError(cardId, "ComfyUI 任务已完成但未输出媒体文件");
              return;
            }
          } else {
            const qResp = await fetch(`/comfy/queue?comfyUrl=${encodeURIComponent(job.comfyUrl || state.settings.comfyUrl)}`, { cache: "no-store" });
            if (qResp.ok) {
              const qJson = await qResp.json();
              const qState = isPromptInQueue(qJson, job.promptId);
              if (qState === "running") {
                missingCount = 0;
                if (!job.statusText || job.statusText.includes("排队")) {
                  job.statusText = job.kind === "video" ? "Comfy 正在运行 720p5s_二采放大7分钟 流水线..." : "Comfy 正在生成高清图片...";
                }
              } else if (qState === "pending") {
                missingCount = 0;
                job.statusText = "已在 ComfyUI 队列排队等待...";
              } else {
                missingCount += 1;
                if (missingCount >= 4) {
                  finishJobWithError(cardId, "ComfyUI 队列和历史中未找到该任务（可能已被取消）");
                  return;
                }
              }
              updateCardProgressDom(cardId);
              updateSidebarMonitor();
            }
          }
        }
      } catch (err) {
        console.warn("轮询状态异常:", err);
      }

      if (state.runningJobs[cardId]) {
        const t = setTimeout(tick, 1400);
        activePollers.set(cardId, t);
      } else {
        activePollers.delete(cardId);
      }
    };

    const t = setTimeout(tick, 900);
    activePollers.set(cardId, t);
  }

  async function finishJobSuccess(cardId, saveJson) {
    const job = state.runningJobs[cardId];
    if (job) closeWsForJob(job.clientId);
    delete state.runningJobs[cardId];
    activePollers.delete(cardId);

    const card = getCardCatalog(cardId);
    const itemState = state.items[cardId];
    if (itemState) {
      itemState.lastError = null;
      itemState.versions.push({
        localUrl: saveJson.localUrl,
        lastFrameUrl: saveJson.lastFrameUrl || null,
        comfyFile: saveJson.comfyFile,
        createdAt: new Date().toISOString(),
        ratio: job?.snapshot?.ratio || getEffectiveRatio(itemState),
        meta: job?.metaLabel || "",
        snapshot: job?.snapshot || null
      });
      itemState.activeIndex = itemState.versions.length - 1;
    }

    try {
      await persistStateNow();
    } catch (err) {
      state.queuePaused = true;
      showToast(`结果已保留在当前页面，保存失败，后续队列已暂停：${err.message}。请手动保存或导出当前编辑。`, "error");
    }
    updateNavCounts();
    updateSidebarMonitor();
    renderMainContent();
    if (job?.kind === "video" && saveJson.lastFrameUrl) {
      showToast(`${card ? card.code : cardId} 生成完成（已自动提取最后一帧供下一镜头衔接）！`, "success");
    } else if (job?.kind === "video" && saveJson.lastFrameError) {
      showToast(`${card ? card.code : cardId} 已成片，但尾帧预提取失败: ${saveJson.lastFrameError}`, "warn");
    } else {
      showToast(`${card ? card.code : cardId} 生成完成！`, "success");
    }

    // 严格顺序队列：上一个完成且归档后，立即自动启动下一个
    if (!state.queuePaused && state.batchQueue.length > 0) {
      setTimeout(() => pumpBatchQueue(), 350);
    }
  }

  function finishJobWithError(cardId, errorMessage, manualCancel = false) {
    const job = state.runningJobs[cardId];
    const wasFromBatch = Boolean(job?.fromBatch);
    if (job) closeWsForJob(job.clientId);
    delete state.runningJobs[cardId];
    activePollers.delete(cardId);

    const itemState = state.items[cardId];
    if (itemState) {
      itemState.lastError = errorMessage;
    }

    // 绝不跳过策略：如果是在队列中执行失败（非手动取消），把该项放回队首并暂停队列等待处理
    if ((wasFromBatch || state.batchQueue.length > 0) && !manualCancel) {
      if (getQueueIndex(cardId) === -1) {
        state.batchQueue.unshift({
          cardId,
          kind: job?.kind || "image",
          failed: true
        });
      } else {
        state.batchQueue[getQueueIndex(cardId)].failed = true;
      }
      state.queuePaused = true;
      showToast(`队列任务出错已暂停在当前项（不会跳过）：${errorMessage}`, "error");
    } else {
      showToast(errorMessage, manualCancel ? "warn" : "error");
    }

    scheduleSaveState();
    updateSidebarMonitor();
    renderMainContent();
  }

  async function submitImageGeneration(cardId, opts = {}) {
    if(window.MANJU_BACKGROUND_ENABLED)return window.MANJU_BACKGROUND.enqueue([cardId]);
    const { fromBatch = false } = opts;
    if (state.runningJobs[cardId]) return;
    const card = getCatalogAssetById(cardId);
    if (!card) return;
    const itemState = state.items[cardId];
    itemState.lastError = null;

    let workflowGraph;
    try {
      workflowGraph = buildQwenImageWorkflow(card, itemState);
    } catch (err) {
      finishJobWithError(cardId, err.message);
      return;
    }

    const ratioKey = getEffectiveRatio(itemState);
    const mp = Number(itemState.mpOverride !== "global" ? itemState.mpOverride : state.settings.globalImageMp);
    const dims = getImageOutputDims(ratioKey);
    const clientId = `manju_${cardId}_${Date.now()}`;

    state.runningJobs[cardId] = {
      promptId: "pending",
      clientId,
      kind: "image",
      startedAt: Date.now(),
      progressPct: 3,
      statusText: "提交 qwenimage2k.json 原版工作流...",
      metaLabel: `${dims.width}×${dims.height}`,
      fromBatch,
      ownerId: pageSessionId,
      comfyUrl: state.settings.comfyUrl,
      snapshot: createGenerationSnapshot(card, itemState, workflowGraph)
    };
    renderMainContent();
    updateSidebarMonitor();

    try {
      await persistStateNow();
      const resp = await fetch(`/comfy/prompt?comfyUrl=${encodeURIComponent(state.runningJobs[cardId].comfyUrl)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: workflowGraph, client_id: clientId })
      });
      const data = await resp.json();
      if (!resp.ok || data.error || (data.node_errors && Object.keys(data.node_errors).length > 0)) {
        const msg = data.error?.message || JSON.stringify(data.node_errors || data);
        throw new Error(`ComfyUI 提交失败: ${msg}`);
      }
      state.runningJobs[cardId].promptId = data.prompt_id;
      state.runningJobs[cardId].statusText = "任务已入队，准备推理...";
      scheduleSaveState();
      attachComfyWebSocket(cardId, clientId, "image");
      startJobPolling(cardId);
      updateCardProgressDom(cardId);
      updateSidebarMonitor();
    } catch (err) {
      finishJobWithError(cardId, err.message || "无法连接 Comfy Desktop");
    }
  }

  function resolveRefPreview(refSlot) {
    if (!refSlot) return { ready: false, title: "未绑定", localUrl: null, comfyFile: null };
    if (refSlot.type === "custom") {
      return {
        ready: Boolean(refSlot.localUrl),
        title: refSlot.name || "本地上传参考图",
        localUrl: refSlot.localUrl || null,
        comfyFile: null
      };
    }
    const asset = getCatalogAssetById(refSlot.assetId);
    if (!asset) return { ready: false, title: "未知资产", localUrl: null, comfyFile: null };
    const aState = state.items[asset.id];
    const ver = getActiveVersion(aState);
    return {
      ready: Boolean(ver),
      title: `${asset.code} ${asset.name}`,
      assetId: asset.id,
      group: asset.group,
      localUrl: ver?.localUrl || null,
      comfyFile: ver?.comfyFile || null,
      versionIndex: aState.activeIndex,
      versionCreatedAt: ver?.createdAt || null
    };
  }

  async function extractLastFrameForVersion(ver) {
    if (!ver || !ver.localUrl) return null;
    if (ver.lastFrameUrl) return ver.lastFrameUrl;
    const resp = await fetch(projectApi("/api/media/extract-last-frame"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ localUrl: ver.localUrl })
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok || !data.localUrl) {
      throw new Error(data.error || "提取上一视频最后一帧失败");
    }
    ver.lastFrameUrl = data.localUrl;
    scheduleSaveState();
    return data.localUrl;
  }

  async function submitVideoGeneration(videoId, opts = {}) {
    if(window.MANJU_BACKGROUND_ENABLED)return window.MANJU_BACKGROUND.enqueue([videoId]);
    const { skipMissing = false, skipPrevChain = false, fromBatch = false } = opts;
    if (state.runningJobs[videoId]) return;
    const videoCard = DATA.videos.find((x) => x.id === videoId);
    if (videoCard && workspace && !workspace.canGenerateVideo(videoCard)) return;
    if (!videoCard) return;
    const itemState = JSON.parse(JSON.stringify(state.items[videoId]));
    const settings = { ...state.settings };
    itemState.lastError = null;

    let resolvedRefs, missing;
    try {
      ({ resolved: resolvedRefs, missing } = inspectVideoReferences(itemState));
      if (missing.length && (skipMissing || fromBatch)) {
        throw new Error(`参考图未就绪：${missing.map((r) => `<Picture ${r.picNum}> ${r.title}`).join("、")}。已阻止槽位重排，请补齐后重试。`);
      }
    } catch (err) {
      if (fromBatch) state.runningJobs[videoId] = { kind: "video", fromBatch: true };
      finishJobWithError(videoId, err.message);
      return;
    }

    const prevVideo = getPrevVideoCard(videoId);
    const wantsPrevChain = Boolean(prevVideo && itemState.autoUsePrevLastFrame !== false && !skipPrevChain);
    const sourcePrevVer = wantsPrevChain ? getActiveVersion(state.items[prevVideo.id]) : null;
    const prevVer = sourcePrevVer ? JSON.parse(JSON.stringify(sourcePrevVer)) : null;
    const missingPrevVideo = wantsPrevChain && !prevVer ? prevVideo : null;

    if ((missing.length > 0 || missingPrevVideo) && !skipMissing) {
      showMissingRefsDialog(videoCard, missing, missingPrevVideo);
      return;
    }
    if (missingPrevVideo && fromBatch) {
      state.runningJobs[videoId] = { kind: "video", fromBatch: true };
      finishJobWithError(videoId, `上一镜 ${prevVideo.code} 尚未完成，已暂停队列，请补齐尾帧或明确关闭衔接`);
      return;
    }

    const willChainPrev = Boolean(wantsPrevChain && prevVer);
    const readyRefs = resolvedRefs;
    const ratioKey = itemState.ratioOverride !== "global" ? itemState.ratioOverride : settings.globalRatio;
    const dims = getVideoEffectiveDims(ratioKey);
    const clientId = `manju_${videoId}_${Date.now()}`;
    const totalUploadCount = readyRefs.length + (willChainPrev ? 1 : 0);

    state.runningJobs[videoId] = {
      promptId: "pending",
      clientId,
      kind: "video",
      startedAt: Date.now(),
      progressPct: 2,
      statusText: totalUploadCount ? `正在同步 ${totalUploadCount} 张参考图到 ComfyUI...` : "准备提交视频工作流...",
      metaLabel: `${dims.label} · ${itemState.durationOverride || videoCard.duration}s${willChainPrev ? ` · 首帧锁${prevVideo.code}` : ""}`,
      fromBatch,
      ownerId: pageSessionId,
      comfyUrl: settings.comfyUrl,
      inputPins: {
        references: readyRefs.map((ref) => ({ slot: ref.picNum, localUrl: ref.localUrl, assetId: ref.assetId || null })),
        previousVideo: willChainPrev ? { localUrl: prevVer.localUrl, lastFrameUrl: prevVer.lastFrameUrl || null } : null
      }
    };
    renderMainContent();
    updateSidebarMonitor();

    try {
      await persistStateNow();
      const uploadedNames = [];
      for (let i = 0; i < readyRefs.length; i++) {
        const rr = readyRefs[i];
        state.runningJobs[videoId].statusText = `正在上传 <Picture ${i + 1}> (${rr.title})...`;
        updateCardProgressDom(videoId);
        const upResp = await fetch("/api/comfy/upload-ref", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            comfyUrl: settings.comfyUrl,
            localUrl: rr.localUrl,
            comfyFile: rr.comfyFile
          })
        });
        const upJson = await upResp.json();
        if (!upResp.ok || !upJson.ok) {
          throw new Error(upJson.error || `上传参考图 ${rr.title} 失败`);
        }
        uploadedNames.push(upJson.name);
      }

      let effectivePrompt = itemState.prompt;
      let prevLastFrameComfyName = null;
      if (willChainPrev && prevVer) {
        state.runningJobs[videoId].statusText = `正在准备上一视频 (${prevVideo.code}) 尾帧用于 AddGuide 第 0 帧锁定...`;
        updateCardProgressDom(videoId);
        const prevLastFrameUrl = await extractLastFrameForVersion(prevVer);
        state.runningJobs[videoId].statusText = `正在同步上一镜 ${prevVideo.code} 尾帧至 MiniMaxH3AddGuide...`;
        updateCardProgressDom(videoId);
        const chainUpResp = await fetch("/api/comfy/upload-ref", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            comfyUrl: settings.comfyUrl,
            localUrl: prevLastFrameUrl,
            comfyFile: null
          })
        });
        const chainUpJson = await chainUpResp.json();
        if (!chainUpResp.ok || !chainUpJson.ok) {
          throw new Error(chainUpJson.error || `上传上一视频 ${prevVideo.code} 尾帧失败`);
        }
        prevLastFrameComfyName = chainUpJson.name;
        effectivePrompt = buildChainedVideoPrompt(itemState.prompt, prevVideo);
      }

      const workflowGraph = buildMinimaxH3Workflow(videoCard, itemState, uploadedNames, effectivePrompt, prevLastFrameComfyName, settings);
      state.runningJobs[videoId].snapshot = createGenerationSnapshot(videoCard, itemState, workflowGraph,
        readyRefs.map((ref) => ({ slot: ref.picNum, assetId: ref.assetId || null, localUrl: ref.localUrl,
          versionIndex: ref.versionIndex, versionCreatedAt: ref.versionCreatedAt })),
        willChainPrev ? { id: prevVideo.id, code: prevVideo.code, localUrl: prevVer.localUrl, lastFrameUrl: prevVer.lastFrameUrl } : null,
        settings);
      await persistStateNow();
      state.runningJobs[videoId].statusText = willChainPrev
        ? "正在提交 720p5s_二采放大7分钟 + AddGuide 锁帧工作流..."
        : "正在提交 720p5s_二采放大7分钟 原版工作流...";
      updateCardProgressDom(videoId);

      const resp = await fetch(`/comfy/prompt?comfyUrl=${encodeURIComponent(settings.comfyUrl)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Manju-Kind":"video", "X-Manju-Project":DATA.project.id, "X-Manju-Episode":videoCard.episodeId || "" },
        body: JSON.stringify({ prompt: workflowGraph, client_id: clientId })
      });
      const data = await resp.json();
      if (!resp.ok || data.error || (data.node_errors && Object.keys(data.node_errors).length > 0)) {
        const msg = data.error?.message || JSON.stringify(data.node_errors || data);
        throw new Error(`ComfyUI 提交失败: ${msg}`);
      }
      state.runningJobs[videoId].promptId = data.prompt_id;
      state.runningJobs[videoId].statusText = "已在队列中，准备启动 MiniMax H3...";
      scheduleSaveState();
      attachComfyWebSocket(videoId, clientId, "video");
      startJobPolling(videoId);
      updateCardProgressDom(videoId);
      updateSidebarMonitor();
    } catch (err) {
      finishJobWithError(videoId, err.message || "提交视频生成失败");
    }
  }

  async function interruptComfyTask(cardId = null) {
    if(window.MANJU_BACKGROUND_ENABLED)return window.MANJU_BACKGROUND.action("cancel",cardId);
    try {
      const comfyUrl = state.runningJobs[cardId]?.comfyUrl || state.settings.comfyUrl;
      await fetch(`/comfy/interrupt?comfyUrl=${encodeURIComponent(comfyUrl)}`, { method: "POST" });
      if (cardId && state.runningJobs[cardId]) {
        const job = state.runningJobs[cardId];
        if (job.promptId && job.promptId !== "pending") {
          await fetch(`/comfy/queue?comfyUrl=${encodeURIComponent(comfyUrl)}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ delete: [job.promptId] })
          }).catch(() => {});
        }
        // 中断当前任务后自动暂停队列，防止擅自往下跑或跳过
        if (state.batchQueue.length > 0) {
          state.queuePaused = true;
        }
        finishJobWithError(cardId, "已手动中断当前任务", true);
        if (pendingSubmissionBlocked) {
          pendingSubmissionBlocked = false;
          saveBlockedReason = "";
          scheduleSaveState();
        }
      } else {
        showToast("已向 ComfyUI 发送中断指令", "warn");
      }
    } catch {
      showToast("发送中断指令失败", "error");
    }
  }

  // ---------------- 界面渲染 ----------------

  function updateNavCounts() {
    for (const group of ASSET_GROUPS) {
      const total = DATA[group].length;
      const done = DATA[group].filter((c) => state.items[c.id]?.versions?.length > 0).length;
      const el = document.getElementById(`count-${group}`);
      if (el) el.textContent = `${done}/${total}`;
    }
    const vTotal = DATA.videos.length;
    const vDone = DATA.videos.filter((c) => state.items[c.id]?.versions?.length > 0).length;
    const vEl = document.getElementById("count-videos");
    if (vEl) vEl.textContent = `${vDone}/${vTotal}`;
  }

  function mountQueueDialog() {
    const monitor = document.getElementById("task-monitor");
    if (!monitor || document.getElementById("queue-dialog")) return;
    const dialog = document.createElement("dialog");
    dialog.id = "queue-dialog";
    dialog.className = "studio-dialog queue-dialog";
    dialog.setAttribute("aria-labelledby", "queue-dialog-title");
    dialog.innerHTML = '<div class="dialog-heading"><h2 id="queue-dialog-title">顺序排队</h2><button type="button" class="dialog-close" aria-label="关闭队列">×</button></div><p class="form-hint">任务按列表顺序逐条执行；失败时暂停，重试后继续。</p>';
    [...monitor.children].slice(1).forEach(child => dialog.appendChild(child));
    document.body.appendChild(dialog);
    monitor.setAttribute("role", "button");
    monitor.setAttribute("tabindex", "0");
    monitor.setAttribute("aria-haspopup", "dialog");
    monitor.setAttribute("aria-controls", "queue-dialog");
    monitor.insertAdjacentHTML("beforeend", '<span class="queue-open-hint">点击查看逐条队列 →</span>');
    monitor.addEventListener("click", () => dialog.showModal());
    monitor.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); dialog.showModal(); }
    });
    dialog.querySelector(".dialog-close").addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
  }

  function updateSidebarMonitor() {
    const badge = document.getElementById("queue-badge");
    const body = document.getElementById("active-task-body");
    const controlsRow = document.getElementById("queue-controls-row");
    const btnToggle = document.getElementById("btn-toggle-queue");
    const btnClear = document.getElementById("btn-clear-queue");
    const btnInt = document.getElementById("btn-interrupt-active");
    const upcomingEl = document.getElementById("queue-upcoming-list");

    const runningKeys = Object.keys(state.runningJobs);
    const pendingCount = state.batchQueue.length;

    if (!runningKeys.length && pendingCount === 0) {
      badge.textContent = "空闲";
      badge.className = "queue-badge";
      body.textContent = "当前没有运行中的任务，点击任意卡片或各页面顶部的「批量排队」即可顺序自动执行。";
      controlsRow.classList.add("hidden");
      btnInt.classList.add("hidden");
      upcomingEl.classList.add("hidden");
      upcomingEl.innerHTML = "";
      return;
    }

    controlsRow.classList.remove("hidden");

    if (state.queuePaused && pendingCount > 0) {
      badge.textContent = `已暂停 · 剩 ${pendingCount}`;
      badge.className = "queue-badge paused";
      btnToggle.textContent = state.batchQueue[0]?.failed ? "重试并继续" : "继续队列";
    } else if (runningKeys.length > 0) {
      badge.textContent = pendingCount > 0 ? `运行中 · 排队 ${pendingCount}` : "运行 1 项";
      badge.className = "queue-badge running";
      btnToggle.textContent = state.queuePaused ? "继续队列" : "暂停后续";
    } else {
      badge.textContent = `待排 ${pendingCount}`;
      badge.className = "queue-badge paused";
      btnToggle.textContent = "开始队列";
    }

    btnToggle.classList.toggle("hidden", pendingCount === 0 && !runningKeys.length);
    btnClear.classList.toggle("hidden", pendingCount === 0);
    btnInt.classList.toggle("hidden", runningKeys.length === 0);

    if (runningKeys.length > 0) {
      const lines = runningKeys.map((cid) => {
        const card = getCardCatalog(cid);
        const job = state.runningJobs[cid];
        const elapsed = Math.max(0, Math.round((Date.now() - (job.startedAt || Date.now())) / 1000));
        return `<div style="margin-bottom:4px">
          <strong style="color:#7dd3fc">▶ ${escapeHtml(card ? card.code : cid)}</strong>
          <span style="color:#fde68a">(${job.progressPct || 0}% · ${elapsed}s)</span><br/>
          <span>${escapeHtml(job.statusText || "运行中...")}</span>
        </div>`;
      });
      body.innerHTML = lines.join("");
    } else if (state.queuePaused && state.batchQueue[0]?.failed) {
      const fCard = getCardCatalog(state.batchQueue[0].cardId);
      body.innerHTML = `<span style="color:#fda4af">队列已在 <strong>${escapeHtml(fCard?.code || "")}</strong> 处暂停（不跳过），请点击「重试并继续」。</span>`;
    } else {
      body.textContent = state.queuePaused ? "队列已暂停，点击「继续队列」恢复自动顺序执行。" : "准备拉起下一项...";
    }

    if (pendingCount > 0) {
      upcomingEl.classList.remove("hidden");
      const queueHtml = state.batchQueue.map((q, idx) => {
        const card = getCardCatalog(q.cardId);
        const label = card ? `${card.code} ${card.name || card.title}` : q.cardId;
        return `
          <div class="queue-item-row ${q.failed ? "failed-head" : ""}">
            <span class="queue-item-info" title="${escapeHtml(label)}">
              ${q.failed ? "⚠ " : `#${idx + 1} `}${escapeHtml(label)}
            </span>
            <div class="queue-item-actions">
              ${idx > 0 ? `<button type="button" class="queue-mini-btn" data-q-up="${escapeHtml(q.cardId)}" title="上移">↑</button>` : ""}
              <button type="button" class="queue-mini-btn" data-q-del="${escapeHtml(q.cardId)}" title="移出队列">×</button>
            </div>
          </div>
        `;
      }).join("");
      if (upcomingEl.innerHTML !== queueHtml) upcomingEl.innerHTML = queueHtml;
    } else {
      upcomingEl.classList.add("hidden");
      upcomingEl.innerHTML = "";
    }
  }

  function updateCardProgressDom(cardId) {
    const cardEl = document.querySelector(`[data-card-id="${CSS.escape(cardId)}"]`);
    if (!cardEl) return;
    const job = state.runningJobs[cardId];
    const overlay = cardEl.querySelector(".progress-overlay");
    if (!overlay || !job) return;
    const fill = overlay.querySelector(".progress-bar-fill");
    const lbl = overlay.querySelector(".progress-label");
    if (fill) fill.style.width = `${job.progressPct || 5}%`;
    if (lbl) lbl.textContent = `${job.statusText || "处理中..."} (${job.progressPct || 0}%)`;
  }

  function renderBatchToolbar(items, kindLabel, kind) {
    const ungenerated = items.filter((c) => !(state.items[c.id]?.versions?.length > 0));
    const selected = items.filter((c) => Boolean(state.selectedCards[c.id]));
    const selectedWithVideos = kind === "videos"
      ? selected.filter((c) => (state.items[c.id]?.versions?.length || 0) > 0)
      : [];
    return `
      <div class="batch-toolbar">
        <div class="batch-toolbar-left">
          <span class="batch-toolbar-title">严格顺序批量排队</span>
          <button type="button" class="btn-ghost-sm" data-batch-select="ungenerated" data-batch-kind="${kind}">勾选未生成 (${ungenerated.length})</button>
          <button type="button" class="btn-ghost-sm" data-batch-select="all" data-batch-kind="${kind}">全选本页 (${items.length})</button>
          <button type="button" class="btn-ghost-sm" data-batch-select="none" data-batch-kind="${kind}">清空勾选</button>
          ${kind === "videos" ? `<button type="button" class="btn-ghost-danger-sm" data-batch-del-videos ${selectedWithVideos.length === 0 ? "disabled" : ""} title="删除勾选卡片此前生成的视频及尾帧缓存">删除勾选视频 (${selectedWithVideos.length})</button>` : ""}
        </div>
        <div class="batch-toolbar-right">
          <button type="button" class="btn-primary" data-batch-run="ungenerated" data-batch-kind="${kind}" ${ungenerated.length === 0 ? "disabled" : ""}>
            批量排队未生成${escapeHtml(kindLabel)} (${ungenerated.length})
          </button>
          <button type="button" class="btn-secondary" data-batch-run="selected" data-batch-kind="${kind}" ${selected.length === 0 ? "disabled" : ""}>
            排队已勾选项 (${selected.length})
          </button>
          <button type="button" class="btn-secondary" data-batch-run="all" data-batch-kind="${kind}">
            本页全部排队 (${items.length})
          </button>
        </div>
      </div>
    `;
  }

  function renderOverview() {
    const counts = {};
    let allAssetsUngenerated = 0;
    for (const g of ASSET_GROUPS) {
      const done = DATA[g].filter((c) => state.items[c.id]?.versions?.length > 0).length;
      counts[g] = { total: DATA[g].length, done };
      allAssetsUngenerated += DATA[g].length - done;
    }
    const vTotal = DATA.videos.length;
    const vDone = DATA.videos.filter((c) => state.items[c.id]?.versions?.length > 0).length;
    const vUngenerated = vTotal - vDone;

    const actsMap = new Map();
    for (const v of DATA.videos) {
      if (!actsMap.has(v.act)) actsMap.set(v.act, []);
      actsMap.get(v.act).push(v);
    }

    return `
      <div class="section-header">
        <div>
          <h2>全剧拆解总览与制作进度</h2>
          <p class="section-desc">${escapeHtml(DATA.project.summary)}</p>
        </div>
        <div class="section-meta-pills">
          <span class="badge badge-era">${escapeHtml(DATA.project.styleName)}</span>
          ${DATA.project.analysisUrl ? `<a class="btn-ghost-sm" href="${escapeHtml(DATA.project.analysisUrl)}" target="_blank" rel="noopener">故事分析与制作方案</a>` : ""}
          ${DATA.project.promptExportUrl ? `<a class="btn-ghost-sm" href="${escapeHtml(DATA.project.promptExportUrl)}" download>下载全部提示词</a>` : ""}
        </div>
      </div>

      <div class="batch-toolbar">
        <div class="batch-toolbar-left">
          <span class="batch-toolbar-title">全剧一键顺序排队（上一项完成立即归档并执行下一项，绝不跳过）</span>
        </div>
        <div class="batch-toolbar-right">
          <button type="button" class="btn-primary" id="btn-overview-queue-images" ${allAssetsUngenerated === 0 ? "disabled" : ""}>
            全剧未生图资产顺序排队 (${allAssetsUngenerated}张)
          </button>
          <button type="button" class="btn-secondary" id="btn-overview-queue-videos" ${vUngenerated === 0 ? "disabled" : ""}>
            全剧未生成视频顺序排队 (${vUngenerated}段)
          </button>
        </div>
      </div>

      <div class="overview-grid">
        <div class="stat-card" data-jump="characters">
          <div class="stat-label">人物角色四视图 (qwenimage)</div>
          <div class="stat-value">${counts.characters.done} / ${counts.characters.total}</div>
          <div class="stat-sub">${DATA.characters.slice(0, 6).map((c) => escapeHtml(c.name)).join(" · ")}${DATA.characters.length > 6 ? " 等" : ""}</div>
        </div>
        <div class="stat-card" data-jump="scenes">
          <div class="stat-label">纯空景场景图 (qwenimage)</div>
          <div class="stat-value">${counts.scenes.done} / ${counts.scenes.total}</div>
          <div class="stat-sub">${DATA.scenes.slice(0, 4).map((c) => escapeHtml(c.name)).join(" · ")}</div>
        </div>
        <div class="stat-card" data-jump="props">
          <div class="stat-label">关键道具图 (qwenimage)</div>
          <div class="stat-value">${counts.props.done} / ${counts.props.total}</div>
          <div class="stat-sub">${DATA.props.slice(0, 4).map((c) => escapeHtml(c.name)).join(" · ")}</div>
        </div>
        <div class="stat-card" data-jump="videos">
          <div class="stat-label">漫剧分镜视频 (720p5s_二采放大7分钟)</div>
          <div class="stat-value">${vDone} / ${vTotal}</div>
          <div class="stat-sub">${DATA.videos.filter((v) => v.defaultChainPrev).length} 段默认首帧衔接 · ${Math.floor(DATA.videos.reduce((s, v) => s + Number(v.duration), 0) / 60)} 分 ${DATA.videos.reduce((s, v) => s + Number(v.duration), 0) % 60} 秒名义时长</div>
        </div>
      </div>

      <div class="overview-panels">
        <div class="panel-box">
          <h3>全剧 ${actsMap.size} 幕时间线（共 ${DATA.videos.length} 段）</h3>
          <div class="act-timeline">
            ${Array.from(actsMap.entries()).map(([act, vids]) => `
              <div class="act-row">
                <strong>${escapeHtml(act)}（${vids[0].code} ~ ${vids[vids.length - 1].code} · 共 ${vids.length} 段）</strong>
                <span>${vids.map((v) => escapeHtml(`${v.code} ${v.title}`)).join(" → ")}</span>
              </div>
            `).join("")}
          </div>
        </div>

        <div class="panel-box">
          <h3>全片角色音色表（每段 H3 内按实际发声顺序编号）</h3>
          <div class="speaker-list">
            ${DATA.project.speakers.map((s) => `
              <div class="speaker-row">
                <span class="speaker-id">${escapeHtml(s.id)}</span>
                <div>
                  <div class="speaker-role">${escapeHtml(s.role)}</div>
                  <div class="speaker-voice">${escapeHtml(s.voice)}</div>
                </div>
              </div>
            `).join("")}
          </div>
          <p class="sidebar-hint" style="margin-top:12px">
            推荐用法：如果觉得单张生图慢，可在各资产页顶部点击「批量排队未生成图片」，系统会在本地顺序串行跑完每一张（做完一张自动开始下一张，不跳过任何一张）；视频同理，在「视频分镜工作区」顶部可批量将整幕或全部视频排入顺序队列，甚至能自动先把缺失参考图插到队首生成！
          </p>
        </div>
      </div>
    `;
  }

  function renderAssetGroup(group, heading, subtitle) {
    const cards = DATA[group];
    const doneCount = cards.filter((c) => state.items[c.id]?.versions?.length > 0).length;

    return `
      <div class="section-header">
        <div>
          <h2>${escapeHtml(heading)}</h2>
          <p class="section-desc">${escapeHtml(subtitle)}</p>
        </div>
        <div class="section-meta-pills">
          <span class="badge badge-code">工作流：qwenimage2k.json</span>
          <span class="badge badge-ready">已完成 ${doneCount} / ${cards.length}</span>
        </div>
      </div>

      ${renderBatchToolbar(cards, "图片", group)}

      <div class="cards-grid">
        ${cards.map((card) => renderAssetCardHtml(card, group)).join("")}
      </div>
    `;
  }

  function renderAssetCardHtml(card, group) {
    const itemState = state.items[card.id];
    const activeVer = getActiveVersion(itemState);
    const job = state.runningJobs[card.id];
    const qIdx = getQueueIndex(card.id);
    const isQueued = qIdx !== -1;
    const isChecked = Boolean(state.selectedCards[card.id]);
    const ratio = getEffectiveRatio(itemState);
    const mp = itemState.mpOverride !== "global" ? itemState.mpOverride : state.settings.globalImageMp;
    const dims = getImageOutputDims(ratio);
    const isPortrait = ratio === "9:16";

    const statusBadge = job
      ? `<span class="badge badge-running">生成中 ${job.progressPct || 0}%</span>`
      : isQueued
        ? `<span class="badge badge-queued">${state.batchQueue[qIdx].failed ? "出错暂停于队首" : `队列第 ${qIdx + 1} 位`}</span>`
        : activeVer
          ? `<span class="badge badge-ready">已生成 v${itemState.activeIndex + 1}</span>`
          : `<span class="badge badge-idle">待生成</span>`;

    return `
      <article class="asset-card ${job ? "is-running" : ""} ${isQueued ? "is-queued" : ""}" data-card-id="${escapeHtml(card.id)}" data-group="${escapeHtml(group)}">
        <div class="card-head">
          <div class="card-title-group">
            <div class="card-badges">
              <label class="card-select-check" title="勾选加入批量排队">
                <input type="checkbox" data-card-check="${escapeHtml(card.id)}" ${isChecked ? "checked" : ""} />
                <span>批选</span>
              </label>
              <span class="badge badge-code">${escapeHtml(card.code)}</span>
              <span class="badge badge-tag">${escapeHtml(card.roleTag)}</span>
              ${statusBadge}
            </div>
            <h3 class="card-title">${escapeHtml(card.name)}</h3>
          </div>
          <span class="badge badge-tag">${dims.width}×${dims.height}</span>
        </div>

        <p class="card-summary">${escapeHtml(card.summary)}</p>

        <div class="media-viewport ${isPortrait ? "portrait" : ""}">
          ${activeVer
            ? `<img src="${escapeHtml(activeVer.localUrl)}" alt="${escapeHtml(card.name)}" data-preview-card="${escapeHtml(card.id)}" />`
            : `<div class="media-placeholder"><strong>尚未生成图像</strong><span>点击下方按钮单独生成或加入顺序排队 (${dims.width}×${dims.height})</span></div>`
          }
          ${job ? `
            <div class="progress-overlay">
              <div class="progress-bar-track"><div class="progress-bar-fill" style="width:${job.progressPct || 5}%"></div></div>
              <div class="progress-label">${escapeHtml(job.statusText || "排队中...")} (${job.progressPct || 0}%)</div>
            </div>
          ` : ""}
        </div>

        ${activeVer ? `
          <div class="version-bar">
            <div class="version-pills">
              ${itemState.versions.map((v, idx) => `
                <button type="button" class="ver-pill ${idx === itemState.activeIndex ? "active" : ""}" data-select-ver="${escapeHtml(card.id)}" data-ver-idx="${idx}">
                  v${idx + 1}${v.meta ? ` · ${escapeHtml(v.meta)}` : ""}
                </button>
              `).join("")}
            </div>
            <div class="version-pills">
              <button type="button" class="btn-ghost-sm" data-preview-card="${escapeHtml(card.id)}">放大查看</button>
              <a class="btn-ghost-sm" href="${escapeHtml(activeVer.localUrl)}" download="${escapeHtml(card.code)}_v${itemState.activeIndex + 1}.png">下载 PNG</a>
            </div>
          </div>
        ` : ""}

        ${activeVer ? renderSnapshotDetails(activeVer, card.id) : ""}

        <div class="card-params-row">
          <label class="param-item">
            <span>画幅</span>
            <select data-field="ratioOverride" data-card="${escapeHtml(card.id)}">
              <option value="global" ${itemState.ratioOverride === "global" ? "selected" : ""}>跟随全局 (${escapeHtml(state.settings.globalRatio)})</option>
              <option value="16:9" ${itemState.ratioOverride === "16:9" ? "selected" : ""}>16:9 横屏</option>
              <option value="9:16" ${itemState.ratioOverride === "9:16" ? "selected" : ""}>9:16 竖屏</option>
            </select>
          </label>
          <label class="param-item">
            <span>画质</span>
            <select data-field="mpOverride" data-card="${escapeHtml(card.id)}">
              <option value="global" ${itemState.mpOverride === "global" ? "selected" : ""}>跟随全局</option>
              <option value="2.0" ${itemState.mpOverride === "2.0" ? "selected" : ""}>1080p (2.0MP)</option>
              <option value="1.0" ${itemState.mpOverride === "1.0" ? "selected" : ""}>1K (1.0MP)</option>
              <option value="4.0" ${itemState.mpOverride === "4.0" ? "selected" : ""}>2K (4.0MP)</option>
            </select>
          </label>
          <label class="param-item">
            <span>CFG</span>
            <select data-field="cfgOverride" data-card="${escapeHtml(card.id)}">
              <option value="global" ${itemState.cfgOverride === "global" ? "selected" : ""}>跟随全局</option>
              <option value="1" ${itemState.cfgOverride === "1" ? "selected" : ""}>1.0 (快速)</option>
              <option value="3.5" ${itemState.cfgOverride === "3.5" ? "selected" : ""}>3.5 (反向词生效)</option>
            </select>
          </label>
          <label class="param-item">
            <span>种子</span>
            <input type="number" data-field="seed" data-card="${escapeHtml(card.id)}" value="${escapeHtml(itemState.seed)}" title="-1 表示每次随机" />
          </label>
        </div>

        <div class="prompt-block">
          <div class="prompt-label-row">
            <span>正面提示词（可自由编辑微调）</span>
            <button type="button" class="btn-ghost-sm" data-reset-prompt="${escapeHtml(card.id)}">还原默认提示词</button>
          </div>
          <textarea class="prompt-textarea" data-field="prompt" data-card="${escapeHtml(card.id)}">${escapeHtml(itemState.prompt)}</textarea>
        </div>

        <div class="prompt-block">
          <div class="prompt-label-row">
            <span>反向提示词（需 CFG &gt; 1 时过滤生效）</span>
          </div>
          <textarea class="prompt-textarea neg" data-field="negativePrompt" data-card="${escapeHtml(card.id)}">${escapeHtml(itemState.negativePrompt)}</textarea>
        </div>

        ${itemState.lastError ? `<div class="card-error-msg">${escapeHtml(itemState.lastError)}</div>` : ""}

        <div class="card-footer">
          <span style="font-size:11px;color:var(--text-muted)">输出：${dims.width}×${dims.height} PNG</span>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            ${job
              ? `<button type="button" class="btn-danger-sm" data-cancel-job="${escapeHtml(card.id)}">中断取消</button>`
              : isQueued
                ? `<button type="button" class="btn-ghost-sm" data-q-del="${escapeHtml(card.id)}">移出排队</button>
                   ${state.batchQueue[qIdx]?.failed ? `<button type="button" class="btn-primary" data-retry-queue="${escapeHtml(card.id)}">重试并继续队列</button>` : ""}`
                : `<button type="button" class="btn-secondary" data-enqueue-one="${escapeHtml(card.id)}">+ 加入排队</button>
                   <button type="button" class="btn-primary" data-gen-image="${escapeHtml(card.id)}">${activeVer ? "重新生成" : "立即生成"}</button>`
            }
          </div>
        </div>
      </article>
    `;
  }

  function getFilteredVideos() {
    return state.videoActFilter === "all"
      ? DATA.videos
      : DATA.videos.filter((v) => v.act === state.videoActFilter);
  }

  function renderVideosView() {
    const acts = ["all", ...Array.from(new Set(DATA.videos.map((v) => v.act)))];
    const filtered = getFilteredVideos();
    const doneCount = DATA.videos.filter((v) => state.items[v.id]?.versions?.length > 0).length;

    return `
      <div class="section-header">
        <div>
          <h2>视频分镜工作区（共 ${DATA.videos.length} 段）</h2>
          <p class="section-desc">近景优先；逐镜承接上一段尾帧，按首尾落点接续动作、视线和光线。跨时空通过遮挡换景。首帧引导不能替代生成后的接镜审查。</p>
        </div>
        <div class="section-meta-pills">
          <span class="badge badge-code">工作流：720p5s_二采放大7分钟.json</span>
          <span class="badge badge-ready">已生成 ${doneCount} / ${DATA.videos.length}</span>
        </div>
      </div>

      ${renderBatchToolbar(filtered, "视频", "videos")}

      <div class="video-filter-bar">
        ${acts.map((act) => `
          <button type="button" class="filter-pill ${state.videoActFilter === act ? "active" : ""}" data-act-filter="${escapeHtml(act)}">
            ${act === "all" ? `全部镜头 (${DATA.videos.length})` : escapeHtml(act)}
          </button>
        `).join("")}
      </div>

      <div class="video-list">
        ${filtered.map((v) => renderVideoCardHtml(v)).join("")}
      </div>
    `;
  }

  function renderVideoCardHtml(video) {
    const itemState = state.items[video.id];
    const activeVer = getActiveVersion(itemState);
    const job = state.runningJobs[video.id];
    const qIdx = getQueueIndex(video.id);
    const isQueued = qIdx !== -1;
    const isChecked = Boolean(state.selectedCards[video.id]);
    const ratio = getEffectiveRatio(itemState);
    const dims = getVideoEffectiveDims(ratio);
    const dims16 = getVideoEffectiveDims("16:9");
    const dims9 = getVideoEffectiveDims("9:16");
    const duration = Number(itemState.durationOverride || video.duration || 5);
    const isPortrait = ratio === "9:16";

    const refs = itemState.refs || [];
    const resolvedRefs = refs.map((r, i) => ({ slotIndex: i, picNum: i + 1, raw: r, ...resolveRefPreview(r) }));
    const readyCount = resolvedRefs.filter((r) => r.ready).length;

    const prevVideo = getPrevVideoCard(video.id);
    const prevState = prevVideo ? state.items[prevVideo.id] : null;
    const prevVer = prevState ? getActiveVersion(prevState) : null;
    const chainEnabled = Boolean(prevVideo && itemState.autoUsePrevLastFrame === true);
    const maxStaticAllowed = 9;
    const totalReadyWithChain = readyCount + (chainEnabled && prevVer ? 1 : 0);

    const statusBadge = job
      ? `<span class="badge badge-running">渲染中 ${job.progressPct || 0}%</span>`
      : isQueued
        ? `<span class="badge badge-queued">${state.batchQueue[qIdx].failed ? "出错暂停于队首" : `队列第 ${qIdx + 1} 位`}</span>`
        : activeVer
          ? `<span class="badge badge-ready">已成片 v${itemState.activeIndex + 1}</span>`
          : `<span class="badge badge-idle">待生成</span>`;

    return `
      <article class="video-card ${job ? "is-running" : ""} ${isQueued ? "is-queued" : ""}" data-card-id="${escapeHtml(video.id)}" data-group="videos">
        <div class="card-head">
          <div class="card-title-group">
            <div class="card-badges">
              <label class="card-select-check" title="勾选加入批量排队">
                <input type="checkbox" data-card-check="${escapeHtml(video.id)}" ${isChecked ? "checked" : ""} />
                <span>批选</span>
              </label>
              <span class="badge badge-code">${escapeHtml(video.code)}</span>
              <span class="badge badge-era">${escapeHtml(video.act)}</span>
              <span class="badge badge-tag">${duration} 秒</span>
              <span class="badge badge-tag">说话人：${escapeHtml(video.speaker)}</span>
              ${statusBadge}
            </div>
            <h3 class="card-title">${escapeHtml(video.title)}</h3>
          </div>
          <span class="badge badge-tag">直出 ${dims.label} · 24fps</span>
        </div>

        <div class="story-quote">
          <strong>本段剧情／对白：</strong>${escapeHtml(video.storyQuote)}
        </div>

        ${video.continuity ? `
          <details class="snapshot-details continuity-details">
            <summary>${escapeHtml(video.camera?.scale || "close-up")} · ${escapeHtml(video.continuity.note)} · 查看首尾落点与对白</summary>
            <p><strong>本段声音：</strong>${escapeHtml(video.speaker)} · ${escapeHtml(video.dialogue || "无对白")}</p>
            <p><strong>首帧接点：</strong>${escapeHtml(video.continuity.entry)}</p>
            <p><strong>尾帧落点：</strong>${escapeHtml(video.continuity.exit)}</p>
            ${video.postText ? `<p><strong>后期叠字：</strong>${escapeHtml(video.postText)}</p>` : ""}
            <p><strong>音频衔接：</strong>${escapeHtml(video.audioBridge || "后期铺统一环境底与配乐")}</p>
          </details>
        ` : ""}

        <div class="video-card-body">
          <div style="display:flex;flex-direction:column;gap:10px">
            <div class="media-viewport ${isPortrait ? "portrait" : ""}">
              ${activeVer
                ? `<video src="${escapeHtml(activeVer.localUrl)}" controls playsinline preload="metadata"></video>`
                : `<div class="media-placeholder"><strong>尚未生成视频</strong><span>点击右下角按钮单独渲染或加入顺序排队 ${dims.label} (${duration}s)</span></div>`
              }
              ${job ? `
                <div class="progress-overlay">
                  <div class="progress-bar-track"><div class="progress-bar-fill" style="width:${job.progressPct || 5}%"></div></div>
                  <div class="progress-label">${escapeHtml(job.statusText || "正在生成...")} (${job.progressPct || 0}%)</div>
                </div>
              ` : ""}
            </div>

            ${activeVer ? `
              <div class="version-bar">
                <div class="version-pills">
                  ${itemState.versions.map((ver, idx) => `
                    <div class="ver-pill-group ${idx === itemState.activeIndex ? "active" : ""}">
                      <button type="button" class="ver-pill-main" data-select-ver="${escapeHtml(video.id)}" data-ver-idx="${idx}">
                        v${idx + 1}${ver.meta ? ` · ${escapeHtml(ver.meta)}` : ""}
                      </button>
                      <button type="button" class="ver-pill-del" data-del-ver="${escapeHtml(video.id)}" data-ver-idx="${idx}" title="删除版本 v${idx + 1}">×</button>
                    </div>
                  `).join("")}
                </div>
                <div class="version-pills">
                  <button type="button" class="btn-ghost-sm" data-preview-card="${escapeHtml(video.id)}">大屏播放</button>
                  <a class="btn-ghost-sm" href="${escapeHtml(activeVer.localUrl)}" download="${escapeHtml(video.code)}_v${itemState.activeIndex + 1}.mp4">下载 MP4</a>
                  ${itemState.versions.length > 1 ? `<button type="button" class="btn-ghost-sm" data-prune-old-ver="${escapeHtml(video.id)}" title="删除其余旧版本，仅保留当前选定版本">仅留当前</button>` : ""}
                  <button type="button" class="btn-ghost-danger-sm" data-del-active-ver="${escapeHtml(video.id)}" title="删除当前选中视频并清理缓存文件">删除视频</button>
                </div>
              </div>
            ` : ""}

            ${activeVer ? renderSnapshotDetails(activeVer, video.id) : ""}

            <div class="card-params-row">
              <label class="param-item">
                <span>画幅</span>
                <select data-field="ratioOverride" data-card="${escapeHtml(video.id)}">
                  <option value="global" ${itemState.ratioOverride === "global" ? "selected" : ""}>跟随全局 (${escapeHtml(state.settings.globalRatio)})</option>
                  <option value="16:9" ${itemState.ratioOverride === "16:9" ? "selected" : ""}>16:9 (${dims16.label})</option>
                  <option value="9:16" ${itemState.ratioOverride === "9:16" ? "selected" : ""}>9:16 (${dims9.label})</option>
                </select>
              </label>
              <label class="param-item">
                <span>视频规格</span>
                <select data-field="videoPresetOverride" data-card="${escapeHtml(video.id)}" title="固定使用 720p5s_二采放大7分钟.json 原版工作流">
                  <option value="${VIDEO_PRESET_KEY}" selected>720p5s_二采放大7分钟</option>
                </select>
              </label>
              <label class="param-item">
                <span>时长</span>
                <select data-field="durationOverride" data-card="${escapeHtml(video.id)}">
                  ${[4, 5, 6, 7, 8, 10].map((d) => `<option value="${d}" ${duration === d ? "selected" : ""}>${d} 秒</option>`).join("")}
                </select>
              </label>
              <label class="param-item">
                <span>种子</span>
                <input type="number" data-field="seed" data-card="${escapeHtml(video.id)}" value="${escapeHtml(itemState.seed)}" />
              </label>
            </div>
          </div>

          <div style="display:flex;flex-direction:column;gap:10px">
            <div class="refs-panel">
              <div class="refs-header">
                <span>参考图绑定区（已就绪 ${readyCount}/${resolvedRefs.length} · 对应 &lt;Picture 1..N&gt;）</span>
                <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                  ${prevVideo ? `
                    <label class="ref-chain-toggle" title="通过原生 MiniMaxH3AddGuide(frame_idx=0) 锁定上一个视频 (${escapeHtml(prevVideo.code)}) 最后一帧为本镜第 0 帧">
                      <input type="checkbox" data-field="autoUsePrevLastFrame" data-card="${escapeHtml(video.id)}" ${chainEnabled ? "checked" : ""} />
                      <span>${video.defaultChainPrev ? `首帧锁 ${escapeHtml(prevVideo.code)} 尾帧 (AddGuide)` : `衔接 ${escapeHtml(prevVideo.code)} 尾帧 (跨场切镜建议关闭)`}</span>
                    </label>
                  ` : ""}
                  ${resolvedRefs.length < maxStaticAllowed ? `<button type="button" class="btn-ghost-sm" data-add-ref="${escapeHtml(video.id)}">+ 添加槽位</button>` : ""}
                </div>
              </div>
              <div class="refs-strip">
                ${resolvedRefs.map((r) => `
                  <div class="ref-slot ${r.ready ? "ready" : "missing"}">
                    <div class="ref-slot-top">
                      <span class="ref-tag">&lt;Picture ${r.picNum}&gt;</span>
                      <span style="color:${r.ready ? "#6ee7b7" : "#fbbf24"}">${r.ready ? "已就绪" : "待生图"}</span>
                    </div>
                    <div class="ref-thumb">
                      ${r.ready
                        ? `<img src="${escapeHtml(r.localUrl)}" alt="${escapeHtml(r.title)}" data-preview-url="${escapeHtml(r.localUrl)}" data-preview-title="${escapeHtml(r.title)}" />`
                        : `<span>尚未生成<br/>${escapeHtml(r.title)}</span>`
                      }
                    </div>
                    <div class="ref-name" title="${escapeHtml(r.title)}">${escapeHtml(r.title)}</div>
                    <div class="ref-actions">
                      ${!r.ready && r.assetId ? `<button type="button" class="btn-ghost-sm" data-goto-asset="${escapeHtml(r.assetId)}">去生图</button>` : ""}
                      <button type="button" class="btn-ghost-sm" data-pick-ref="${escapeHtml(video.id)}" data-slot-idx="${r.slotIndex}">换图</button>
                      <button type="button" class="btn-ghost-sm" data-upload-ref="${escapeHtml(video.id)}" data-slot-idx="${r.slotIndex}">上传</button>
                      <button type="button" class="btn-ghost-sm" data-del-ref="${escapeHtml(video.id)}" data-slot-idx="${r.slotIndex}" title="移除">×</button>
                    </div>
                  </div>
                `).join("")}
                ${prevVideo && chainEnabled ? `
                  <div class="ref-slot ${prevVer ? "chained" : "chained-missing"}">
                    <div class="ref-slot-top">
                      <span class="ref-tag">首帧锁 · frame 0</span>
                      <span style="color:${prevVer ? "#38bdf8" : "#fbbf24"}">${prevVer ? (prevVer.lastFrameUrl ? "AddGuide就绪" : "待抽尾帧") : `待${escapeHtml(prevVideo.code)}`}</span>
                    </div>
                    <div class="ref-thumb">
                      ${prevVer?.lastFrameUrl
                        ? `<img src="${escapeHtml(prevVer.lastFrameUrl)}" alt="${escapeHtml(prevVideo.code)} 尾帧" data-preview-url="${escapeHtml(prevVer.lastFrameUrl)}" data-preview-title="${escapeHtml(prevVideo.code)} 最后一帧" />`
                        : prevVer
                          ? `<span>${escapeHtml(prevVideo.code)} 已生成<br/>点击立即提取尾帧</span>`
                          : `<span>等待上一镜完成<br/>自动截取 ${escapeHtml(prevVideo.code)} 尾帧</span>`
                      }
                    </div>
                    <div class="ref-name" title="通过 MiniMaxH3AddGuide 锁定 ${escapeHtml(prevVideo.code)} 最后一帧">AddGuide 锁 ${escapeHtml(prevVideo.code)} 尾帧</div>
                    <div class="ref-actions">
                      ${prevVer && !prevVer.lastFrameUrl
                        ? `<button type="button" class="btn-ghost-sm" data-extract-prev-frame="${escapeHtml(prevVideo.id)}">提取尾帧</button>`
                        : `<span style="font-size:10px;color:var(--text-muted);text-align:center;width:100%">锁定第 0 帧起始</span>`
                      }
                    </div>
                  </div>
                ` : ""}
              </div>
            </div>

            <div class="prompt-block">
              <div class="prompt-label-row">
                <span>MiniMax H3 Ref2VA 六段式提示词（已内置主体绑定、对白 &lt;d&gt; 与音效；可直接编辑）</span>
                <button type="button" class="btn-ghost-sm" data-reset-prompt="${escapeHtml(video.id)}">还原默认提示词</button>
              </div>
              ${prevVideo && chainEnabled ? `
                <div class="prompt-chain-banner">
                  已接入原生 <strong>MiniMaxH3AddGuide (frame_idx=0)</strong>：上一视频 <strong>${escapeHtml(prevVideo.code)}</strong> 尾帧作为本镜第 0 帧的生成引导，不占用 <code>&lt;Picture 1..N&gt;</code> 参考图槽位；实际接镜仍需审片。
                </div>
              ` : ""}
              <textarea class="prompt-textarea video-prompt-area" data-field="prompt" data-card="${escapeHtml(video.id)}">${escapeHtml(itemState.prompt)}</textarea>
            </div>
          </div>
        </div>

        ${itemState.lastError ? `<div class="card-error-msg">${escapeHtml(itemState.lastError)}</div>` : ""}

        <div class="card-footer">
          <span style="font-size:11px;color:var(--text-muted)">
            工作流：720p5s_二采放大7分钟.json → ${dims.label} · ${duration}秒 · ${totalReadyWithChain}张参考图${prevVideo && chainEnabled ? `（含 ${escapeHtml(prevVideo.code)} 尾帧）` : ""}
          </span>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            ${job
              ? `<button type="button" class="btn-danger-sm" data-cancel-job="${escapeHtml(video.id)}">中断取消</button>`
              : isQueued
                ? `<button type="button" class="btn-ghost-sm" data-q-del="${escapeHtml(video.id)}">移出排队</button>
                   ${state.batchQueue[qIdx]?.failed ? `<button type="button" class="btn-primary" data-retry-queue="${escapeHtml(video.id)}">重试并继续队列</button>` : ""}`
                : `<button type="button" class="btn-secondary" data-enqueue-one="${escapeHtml(video.id)}">+ 加入排队</button>
                   <button type="button" class="btn-primary" data-gen-video="${escapeHtml(video.id)}">${activeVer ? "重新生成视频" : "立即生成视频"}</button>`
            }
          </div>
        </div>
      </article>
    `;
  }

  function renderMainContent() {
    const panel = document.getElementById("main-panel");
    const tab = state.activeTab;
    if (workspace?.render(panel, tab)) return;
    if (tab === "overview") {
      panel.innerHTML = renderOverview();
    } else if (tab === "characters") {
      panel.innerHTML = renderAssetGroup("characters", `人物角色四视图设定（${DATA.characters.length} 位／套角色设定）`, "先确定人物外观、服装与视觉风格，再绑定到分镜中保持角色一致。");
    } else if (tab === "scenes") {
      panel.innerHTML = renderAssetGroup("scenes", `场景概念设计图（${DATA.scenes.length} 处空景设定）`, "建立场景参考图，固定光线、空间结构和关键环境元素。");
    } else if (tab === "props") {
      panel.innerHTML = renderAssetGroup("props", `关键道具精细设定图（${DATA.props.length} 件／组关键物件）`, "固定数量、磨损与材质；重要数字、姓名和界面文字按分镜标注在后期制作。");
    } else if (tab === "videos") {
      panel.innerHTML = renderVideosView();
    }
    workspace?.enhance(panel, tab);
  }

  // ---------------- 模态框与交互 ----------------

  function renderSnapshotDetails(version, cardId) {
    const snapshot = version.snapshot;
    if (!snapshot) return `<details class="snapshot-details"><summary>生成记录 · 历史版本</summary><p>此版本生成于升级前，未记录完整参数快照。原素材保持可用。</p></details>`;
    return `<details class="snapshot-details">
      <summary>生成记录 · Seed ${escapeHtml(snapshot.seed)} · ${escapeHtml(snapshot.ratio)}</summary>
      <p>${escapeHtml(new Date(snapshot.capturedAt).toLocaleString())} · ${escapeHtml(snapshot.references?.length || 0)} 张参考图${snapshot.previousVideo ? ` · 衔接 ${escapeHtml(snapshot.previousVideo.code)}` : ""}</p>
      <pre>${escapeHtml(snapshot.prompt)}</pre>
      <div class="snapshot-actions"><button type="button" class="btn-ghost-sm" data-export-snapshot="${escapeHtml(cardId)}">下载完整参数</button></div>
    </details>`;
  }

  function downloadJson(value, filename) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function showModal(modal) {
    modalReturnFocus = document.activeElement;
    modal.classList.remove("hidden");
    modal.setAttribute("aria-hidden", "false");
    modal.querySelector("button")?.focus();
  }

  async function openProjectBackups() {
    pickerContext = null;
    const modal = document.getElementById("picker-modal");
    const grid = document.getElementById("picker-grid");
    document.getElementById("picker-title").textContent = "项目备份与恢复";
    document.getElementById("picker-sub").textContent = "每次保存前自动保留旧状态，最近 30 份。恢复会同步找回回收区中的媒体，并暂停后续队列。";
    grid.innerHTML = `<p>正在读取备份…</p>`;
    showModal(modal);
    try {
      const resp = await fetch(projectApi("/api/backups"), { cache: "no-store" });
      const data = await resp.json();
      if (!resp.ok || !data.ok) throw new Error(data.error || "读取备份失败，请重启本地服务");
      grid.innerHTML = `<div class="backup-list">
        <p class="recovery-notice">恢复将替换整个项目状态。当前未保存的编辑请先通过顶部「导出当前编辑」留存。恢复前也会自动备份当前磁盘状态。</p>
        ${data.backups.length ? data.backups.map((backup) => `<div class="backup-row"><div><strong>${escapeHtml(new Date(backup.createdAt).toLocaleString())}</strong><small>修订 ${escapeHtml(backup.revision)} · ${escapeHtml(backup.versions)} 个生成版本 · ${(backup.sizeBytes / 1024).toFixed(0)} KB</small></div><button type="button" class="btn-secondary" data-restore-backup="${escapeHtml(backup.id)}">查看恢复确认</button></div>`).join("") : `<p>还没有自动备份。点击顶部「立即保存」即可保留当前磁盘状态的备份。</p>`}
      </div>`;
    } catch (err) {
      grid.innerHTML = `<p class="card-error-msg">${escapeHtml(err.message)}</p>`;
    }
  }

  function confirmRestoreBackup(backupId) {
    if (Object.keys(state.runningJobs).length) {
      showToast("请先等待运行中的任务完成，或中断后再恢复项目", "warn");
      return;
    }
    const grid = document.getElementById("picker-grid");
    document.getElementById("picker-title").textContent = "确认恢复整个项目";
    grid.innerHTML = `<div class="backup-list"><p class="recovery-notice">将恢复所选备份中的提示词、参考绑定、生成版本和设置。${unsavedChanges ? "当前页面有未保存编辑，请先导出留存。" : ""}恢复完成后刷新页面，队列保持暂停。</p><div class="snapshot-actions"><button type="button" class="btn-secondary" id="btn-restore-cancel">返回备份列表</button><button type="button" class="btn-primary" id="btn-restore-confirm">确认恢复并刷新</button></div></div>`;
    document.getElementById("btn-restore-cancel").addEventListener("click", openProjectBackups);
    document.getElementById("btn-restore-confirm").addEventListener("click", async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await restoreProjectBackup(backupId);
        window.location.reload();
      } catch (err) {
        restoringProject = false;
        button.disabled = false;
        showToast(err.message, "error");
      }
    });
    document.getElementById("btn-restore-cancel").focus();
  }

  async function restoreProjectBackup(backupId) {
    if (Object.keys(state.runningJobs).length) throw new Error("仍有运行或未确认的任务，请先处理后再恢复");
    if (saveStateTimer) clearTimeout(saveStateTimer);
    saveStateTimer = null;
    await saveChain.catch(() => {});
    // A recovery backup of disk state cannot preserve dirty in-memory edits.
    // Flush those first; conflicts/failures must keep the page open for export.
    if (unsavedChanges) await persistStateNow();
    restoringProject = true;
    try {
      const resp = await fetch(projectApi("/api/backups/restore"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ backupId, revision: stateRevision }) });
      const data = await resp.json();
      if (!resp.ok || !data.ok) throw new Error(data.error || "恢复失败");
      unsavedChanges = false;
      return data;
    } catch (err) {
      restoringProject = false;
      throw err;
    }
  }

  function openMediaModal(url, title, code, isVideo) {
    const modal = document.getElementById("media-modal");
    document.getElementById("modal-code").textContent = code || "预览";
    document.getElementById("modal-title").textContent = title || "媒体预览";
    const dl = document.getElementById("modal-download");
    dl.href = url;
    dl.download = `${code || "asset"}.${isVideo ? "mp4" : "png"}`;
    const stage = document.getElementById("modal-stage");
    stage.innerHTML = isVideo
      ? `<video src="${escapeHtml(url)}" controls autoplay playsinline></video>`
      : `<img src="${escapeHtml(url)}" alt="${escapeHtml(title)}" />`;
    showModal(modal);
  }

  function closeMediaModal() {
    const modal = document.getElementById("media-modal");
    document.getElementById("modal-stage").innerHTML = "";
    modal.classList.add("hidden");
    modal.setAttribute("aria-hidden", "true");
    modalReturnFocus?.focus();
  }

  function openPickerModal(videoId, slotIndex) {
    pickerContext = { videoId, slotIndex };
    const modal = document.getElementById("picker-modal");
    const grid = document.getElementById("picker-grid");
    document.getElementById("picker-title").textContent =
      slotIndex === -1 ? "选择要添加为新参考槽的资产图片" : `为 <Picture ${slotIndex + 1}> 选择参考图`;
    document.getElementById("picker-sub").textContent = "从已生成的人物、场景或道具资产中选择一张图片绑定到该参考槽位";

    const cards = [];
    for (const g of ASSET_GROUPS) {
      for (const item of DATA[g]) {
        const aState = state.items[item.id];
        const ver = getActiveVersion(aState);
        cards.push({
          id: item.id,
          code: item.code,
          name: item.name,
          ready: Boolean(ver),
          localUrl: ver?.localUrl || null
        });
      }
    }

    grid.innerHTML = cards.map((c) => `
      <div class="picker-card" data-pick-asset="${escapeHtml(c.id)}" style="${c.ready ? "" : "opacity:0.55"}">
        ${c.ready
          ? `<img src="${escapeHtml(c.localUrl)}" alt="${escapeHtml(c.name)}" />`
          : `<div class="ref-thumb" style="height:110px"><span>尚未生图<br/>(选定后可稍后再生成)</span></div>`
        }
        <div class="picker-card-title">${escapeHtml(c.code)} · ${escapeHtml(c.name)}</div>
        <div class="picker-card-sub">${c.ready ? "已就绪 · 点击绑定" : "未生图 · 点击先预绑定"}</div>
      </div>
    `).join("");

    showModal(modal);
  }

  function closePickerModal() {
    pickerContext = null;
    document.getElementById("picker-modal").classList.add("hidden");
    document.getElementById("picker-modal").setAttribute("aria-hidden", "true");
    modalReturnFocus?.focus();
  }

  async function cleanupUnreferencedMediaUrls(candidateUrls) {
    const uniq = Array.from(new Set((candidateUrls || []).filter((u) => typeof u === "string" && u.startsWith("/media/"))));
    if (uniq.length === 0) return;

    const stillReferenced = new Set();
    for (const st of Object.values(state.items)) {
      if (!st) continue;
      for (const ver of st.versions || []) {
        if (ver?.localUrl) stillReferenced.add(ver.localUrl);
        if (ver?.lastFrameUrl) stillReferenced.add(ver.lastFrameUrl);
      }
      for (const ref of st.refs || []) {
        if (ref?.localUrl) stillReferenced.add(ref.localUrl);
      }
    }

    const toDelete = uniq.filter((u) => !stillReferenced.has(u));
    if (toDelete.length === 0) return;
    try {
      await fetch(projectApi("/api/media/delete"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ urls: toDelete, revision: stateRevision })
      });
    } catch (err) {
      console.warn("清理本地缓存文件失败:", err);
    }
  }

  async function deleteCardVersions(cardId, indicesList) {
    if (deletingCards.has(cardId)) return;
    if (state.runningJobs[cardId]) {
      showToast("该镜头正在生成中，请先中断取消后再删除", "warn");
      return;
    }
    const itemState = state.items[cardId];
    if (!itemState || !Array.isArray(itemState.versions) || itemState.versions.length === 0) return;
    const removeSet = new Set(indicesList);
    if (removeSet.size === 0) return;

    const oldActive = itemState.activeIndex >= 0 && itemState.activeIndex < itemState.versions.length
      ? itemState.activeIndex
      : itemState.versions.length - 1;
    const oldActiveVer = itemState.versions[oldActive];
    const originalVersions = itemState.versions;

    const removedMediaUrls = [];
    const kept = [];
    itemState.versions.forEach((ver, idx) => {
      if (removeSet.has(idx)) {
        if (ver?.localUrl) removedMediaUrls.push(ver.localUrl);
        if (ver?.lastFrameUrl) removedMediaUrls.push(ver.lastFrameUrl);
      } else {
        kept.push(ver);
      }
    });

    deletingCards.add(cardId);
    itemState.versions = kept;
    if (kept.length === 0) {
      itemState.activeIndex = -1;
    } else if (oldActiveVer && !removeSet.has(oldActive)) {
      itemState.activeIndex = kept.indexOf(oldActiveVer);
    } else {
      itemState.activeIndex = Math.min(oldActive, kept.length - 1);
    }

    try {
      await persistStateNow();
    } catch (err) {
      itemState.versions = originalVersions;
      itemState.activeIndex = oldActive;
      deletingCards.delete(cardId);
      showToast(`删除已取消，原版本和文件均已保留：${err.message}`, "error");
      return;
    }
    await cleanupUnreferencedMediaUrls(removedMediaUrls);
    deletingCards.delete(cardId);
    updateNavCounts();
    updateSidebarMonitor();
    renderMainContent();
    const card = getCardCatalog(cardId);
    showToast(`已移除 ${card ? card.code : cardId} 的 ${removeSet.size} 个视频版本，可通过备份恢复`, "info");
  }

  function showConfirmDeleteVideosModal(videoCards) {
    const modal = document.getElementById("picker-modal");
    const grid = document.getElementById("picker-grid");
    const totalVers = videoCards.reduce((acc, v) => acc + (state.items[v.id]?.versions?.length || 0), 0);
    document.getElementById("picker-title").textContent = `确认删除已勾选的 ${videoCards.length} 段视频（共 ${totalVers} 个版本）`;
    document.getElementById("picker-sub").textContent =
      "将移除所选镜头的历史版本，未被引用的媒体移入本地回收区；可通过操作前的自动备份恢复。提示词与参考图绑定保留。";

    grid.innerHTML = `
      <div style="grid-column:1/-1;display:flex;flex-direction:column;gap:12px">
        <div class="speaker-row" style="flex-direction:column;gap:4px;border-color:rgba(244,63,94,0.4)">
          <strong style="color:#fda4af">即将删除以下镜头的所有已生成视频：</strong>
          <span style="font-size:12px;color:#cbd5e1">${videoCards.map((v) => `${escapeHtml(v.code)} ${escapeHtml(v.title)}`).join("、")}</span>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:10px;flex-wrap:wrap">
          <button type="button" class="btn-secondary" id="delvid-cancel">取消</button>
          <button type="button" class="btn-danger-sm" id="delvid-confirm" style="padding:8px 14px;font-size:13px">确认删除 (${totalVers} 个视频)</button>
        </div>
      </div>
    `;
    showModal(modal);

    document.getElementById("delvid-cancel")?.addEventListener("click", closePickerModal);
    document.getElementById("delvid-confirm")?.addEventListener("click", async () => {
      closePickerModal();
      for (const v of videoCards) {
        const st = state.items[v.id];
        if (!st || !st.versions?.length) continue;
        await deleteCardVersions(v.id, st.versions.map((_, idx) => idx));
      }
    });
  }

  function showMissingRefsDialog(videoCard, missingList, missingPrevVideo = null) {
    const modal = document.getElementById("picker-modal");
    const grid = document.getElementById("picker-grid");
    const hasMissingAssets = missingList.length > 0;
    document.getElementById("picker-title").textContent = missingPrevVideo && !hasMissingAssets
      ? `${videoCard.code} 需要衔接上一视频 ${missingPrevVideo.code} 的最后一帧`
      : `${videoCard.code} 存在前置未就绪依赖`;
    document.getElementById("picker-sub").textContent =
      "为保持剧情画面与状态连续，可一键自动先按顺序生成前置参考内容，再自动生成本段视频；也可跳过前置依赖直接生成。";

    const chainCards = [];
    if (missingPrevVideo) {
      chainCards.push(`
        <div class="speaker-row" style="justify-content:space-between;align-items:center;border-color:rgba(56,189,248,0.4)">
          <div>
            <strong style="color:#38bdf8">上一视频尾帧衔接</strong> · ${escapeHtml(missingPrevVideo.code)} ${escapeHtml(missingPrevVideo.title)}（尚未生成，无法获取最后一帧）
          </div>
        </div>
      `);
    }
    for (const m of missingList) {
      chainCards.push(`
        <div class="speaker-row" style="justify-content:space-between;align-items:center">
          <div>
            <strong style="color:#fbbf24">&lt;Picture ${m.picNum}&gt;</strong> · ${escapeHtml(m.title)}
          </div>
          ${m.assetId ? `<button type="button" class="btn-ghost-sm" data-dialog-goto="${escapeHtml(m.assetId)}">前往查看</button>` : ""}
        </div>
      `);
    }

    const prereqIds = [
      ...Array.from(new Set(missingList.map((m) => m.assetId).filter(Boolean))),
      ...(missingPrevVideo ? [missingPrevVideo.id] : [])
    ];

    grid.innerHTML = `
      <div style="grid-column:1/-1;display:flex;flex-direction:column;gap:12px">
        ${chainCards.join("")}
        <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:6px;flex-wrap:wrap">
          <button type="button" class="btn-secondary" id="dialog-cancel-btn">取消</button>
          ${!hasMissingAssets ? `<button type="button" class="btn-secondary" id="dialog-skip-btn">暂不衔接尾帧，立即生成</button>` : ""}
          <button type="button" class="btn-primary" id="dialog-auto-chain-btn">先自动顺序生成前置项，再连续生成 ${escapeHtml(videoCard.code)}</button>
        </div>
      </div>
    `;
    showModal(modal);

    document.getElementById("dialog-cancel-btn")?.addEventListener("click", closePickerModal);
    document.getElementById("dialog-skip-btn")?.addEventListener("click", () => {
      closePickerModal();
      submitVideoGeneration(videoCard.id, { skipMissing: true, skipPrevChain: Boolean(missingPrevVideo), fromBatch: false });
    });
    document.getElementById("dialog-auto-chain-btn")?.addEventListener("click", () => {
      closePickerModal();
      enqueueCards([...prereqIds, videoCard.id], { front: false, resume: true });
    });
    grid.querySelectorAll("[data-dialog-goto]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const aid = btn.getAttribute("data-dialog-goto");
        closePickerModal();
        jumpToAsset(aid);
      });
    });
  }

  function showBatchVideoDepModal(videoIds, missingAssetIds, missingDetails, missingPrevVideoIds = [], missingPrevDetails = []) {
    const modal = document.getElementById("picker-modal");
    const grid = document.getElementById("picker-grid");
    const parts = [];
    if (missingAssetIds.length > 0) parts.push(`${missingAssetIds.length} 张参考图`);
    if (missingPrevVideoIds.length > 0) parts.push(`${missingPrevVideoIds.length} 段前置视频尾帧`);

    document.getElementById("picker-title").textContent = `准备批量排队 ${videoIds.length} 段视频（检测到缺少 ${parts.join(" 与 ")}）`;
    document.getElementById("picker-sub").textContent =
      "推荐先让顺序队列补齐前置参考图/上一镜头视频，随后按镜头先后自动抽取上一镜最后一帧并无缝连续生成，绝不跳过。";

    const prereqAll = [...missingAssetIds, ...missingPrevVideoIds];
    const combinedQueue = Array.from(new Set([...prereqAll, ...videoIds]));

    grid.innerHTML = `
      <div style="grid-column:1/-1;display:flex;flex-direction:column;gap:12px">
        ${missingAssetIds.length > 0 ? `
          <div class="speaker-row" style="flex-direction:column;gap:4px">
            <strong style="color:#fbbf24">缺失参考图资产（共 ${missingAssetIds.length} 张）：</strong>
            <span style="font-size:12px;color:#cbd5e1">${missingDetails.map((d) => escapeHtml(d)).join("、")}</span>
          </div>
        ` : ""}
        ${missingPrevVideoIds.length > 0 ? `
          <div class="speaker-row" style="flex-direction:column;gap:4px;border-color:rgba(56,189,248,0.4)">
            <strong style="color:#38bdf8">缺失前置连贯视频（共 ${missingPrevVideoIds.length} 段）：</strong>
            <span style="font-size:12px;color:#cbd5e1">${missingPrevDetails.map((d) => escapeHtml(d)).join("、")}</span>
          </div>
        ` : ""}
        <div style="display:flex;justify-content:flex-end;gap:10px;flex-wrap:wrap">
          <button type="button" class="btn-secondary" id="bdep-cancel">取消</button>
          <button type="button" class="btn-secondary" id="bdep-videos-only">忽略缺失前置项，仅排队所选 ${videoIds.length} 段视频</button>
          <button type="button" class="btn-primary" id="bdep-chain-all">先自动补齐前置依赖 + 再按顺序连续生成</button>
        </div>
      </div>
    `;
    showModal(modal);

    document.getElementById("bdep-cancel")?.addEventListener("click", closePickerModal);
    document.getElementById("bdep-videos-only")?.addEventListener("click", () => {
      closePickerModal();
      enqueueCards(videoIds, { front: false, resume: true });
    });
    document.getElementById("bdep-chain-all")?.addEventListener("click", () => {
      closePickerModal();
      enqueueCards(combinedQueue, { front: false, resume: true });
    });
  }

  function jumpToAsset(assetId) {
    const asset = getCatalogAssetById(assetId);
    if (!asset) return;
    setActiveTab(asset.group);
    setTimeout(() => {
      const el = document.querySelector(`[data-card-id="${CSS.escape(assetId)}"]`);
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        el.style.borderColor = "#f59e0b";
        setTimeout(() => { el.style.borderColor = ""; }, 2000);
      }
    }, 60);
  }

  function setActiveTab(tab) {
    if (workspace && tab !== state.activeTab) { workspace.openTab(tab); return; }
    state.activeTab = tab;
    document.querySelectorAll("#nav-tabs .nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-tab") === tab);
    });
    renderMainContent();
  }

  function syncTopControlsFromState() {
    document.title = DATA.project.title;
    document.getElementById("project-title").textContent = DATA.project.title;
    document.getElementById("project-era").textContent = DATA.project.era;
    document.querySelectorAll("#global-ratio-toggle .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-ratio") === state.settings.globalRatio);
    });
    document.getElementById("global-image-mp").value = state.settings.globalImageMp;
    document.getElementById("global-image-cfg").value = state.settings.globalImageCfg;
    document.getElementById("global-image-steps").value = state.settings.globalImageSteps;
    document.getElementById("global-image-turbo").checked = state.settings.globalImageTurbo;
    document.getElementById("global-video-preset").value = state.settings.globalVideoPreset;
    document.getElementById("global-video-steps").value = state.settings.globalVideoSteps;
    document.getElementById("global-video-turbo").checked = state.settings.globalVideoTurbo;
    document.getElementById("comfy-url-input").value = state.settings.comfyUrl;
    if(window.MANJU_QWEN_TEMPLATE){
      document.getElementById("global-image-mp").innerHTML='<option value="2.0" selected>原版快速 2K（SeedVR2）</option>';
      document.getElementById("global-image-cfg").innerHTML='<option value="1" selected>原版 CFG 1.0</option>';
      document.getElementById("global-image-steps").value=18;
    }
  }

  function getTabItemsByKind(kind) {
    if (kind === "videos") return getFilteredVideos();
    return DATA[kind] || [];
  }

  // ---------------- 事件绑定 ----------------

  function bindGlobalEvents() {
    document.getElementById("btn-save-project").addEventListener("click", () => {
      persistStateNow().then(() => showToast("项目已保存，旧状态已自动备份", "success")).catch((err) => showToast(err.message, "error"));
    });
    document.getElementById("btn-project-backups").addEventListener("click", openProjectBackups);
    document.getElementById("btn-export-project").addEventListener("click", () => {
      downloadJson(serializeProject(), `${DATA.project.id}_editing_${Date.now()}.json`);
      showToast("已导出当前编辑（JSON）；媒体文件仍保存在项目 data/media 目录", "success");
    });
    window.addEventListener("beforeunload", (event) => {
      if (window.MANJU_NAVIGATING) return;
      if (unsavedChanges || (!window.MANJU_BACKGROUND_ENABLED && (Object.keys(state.runningJobs).length || (!state.queuePaused && state.batchQueue.length)))) {
        event.preventDefault();
        event.returnValue = "";
      }
    });
    document.getElementById("nav-tabs").addEventListener("click", (e) => {
      const btn = e.target.closest(".nav-item");
      if (!btn) return;
      setActiveTab(btn.getAttribute("data-tab"));
    });

    document.getElementById("global-ratio-toggle").addEventListener("click", (e) => {
      const btn = e.target.closest(".seg-btn");
      if (!btn) return;
      state.settings.globalRatio = btn.getAttribute("data-ratio");
      syncTopControlsFromState();
      scheduleSaveState();
      renderMainContent();
      showToast(`全局画幅已切换为 ${state.settings.globalRatio}`, "info");
    });

    document.getElementById("global-image-mp").addEventListener("change", (e) => {
      state.settings.globalImageMp = e.target.value;
      scheduleSaveState();
      renderMainContent();
    });

    document.getElementById("global-image-cfg").addEventListener("change", (e) => {
      state.settings.globalImageCfg = e.target.value;
      scheduleSaveState();
    });

    document.getElementById("global-image-steps").addEventListener("change", (e) => {
      state.settings.globalImageSteps = Math.max(1, Math.min(60, Number(e.target.value) || 25));
      scheduleSaveState();
    });

    document.getElementById("global-image-turbo").addEventListener("change", (e) => {
      state.settings.globalImageTurbo = e.target.checked;
      scheduleSaveState();
    });

    document.getElementById("global-video-preset").addEventListener("change", (e) => {
      state.settings.globalVideoPreset = e.target.value || VIDEO_PRESET_KEY;
      scheduleSaveState();
      renderMainContent();
    });

    document.getElementById("global-video-steps").addEventListener("change", (e) => {
      state.settings.globalVideoSteps = 4;
      e.target.value = 4;
      scheduleSaveState();
    });

    document.getElementById("global-video-turbo").addEventListener("change", (e) => {
      state.settings.globalVideoTurbo = true;
      e.target.checked = true;
      scheduleSaveState();
    });

    document.getElementById("comfy-url-input").addEventListener("change", (e) => {
      state.settings.comfyUrl = e.target.value.trim().replace(/\/+$/, "") || "http://127.0.0.1:8188";
      scheduleSaveState();
      checkComfyHealth(false);
    });

    document.getElementById("btn-check-comfy").addEventListener("click", () => {
      state.settings.comfyUrl = document.getElementById("comfy-url-input").value.trim().replace(/\/+$/, "") || "http://127.0.0.1:8188";
      scheduleSaveState();
      checkComfyHealth(false);
    });

    // 左侧队列控制面板事件
    mountQueueDialog();
    document.getElementById("btn-toggle-queue").addEventListener("click", togglePauseQueue);
    document.getElementById("btn-clear-queue").addEventListener("click", clearPendingQueue);
    document.getElementById("btn-interrupt-active").addEventListener("click", () => {
      const firstId = Object.keys(state.runningJobs)[0] || null;
      interruptComfyTask(firstId);
    });
    document.getElementById("queue-upcoming-list").addEventListener("click", (e) => {
      const upBtn = e.target.closest("[data-q-up]");
      if (upBtn) {
        moveQueueItemUp(upBtn.getAttribute("data-q-up"));
        return;
      }
      const delBtn = e.target.closest("[data-q-del]");
      if (delBtn) {
        removeFromQueue(delBtn.getAttribute("data-q-del"));
      }
    });

    document.getElementById("modal-close").addEventListener("click", closeMediaModal);
    document.getElementById("media-modal").addEventListener("click", (e) => {
      if (e.target.id === "media-modal") closeMediaModal();
    });

    document.getElementById("picker-close").addEventListener("click", closePickerModal);
    document.getElementById("picker-modal").addEventListener("click", (e) => {
      if (e.target.id === "picker-modal") closePickerModal();
    });

    document.getElementById("picker-grid").addEventListener("click", (e) => {
      const restore = e.target.closest("[data-restore-backup]");
      if (restore) {
        confirmRestoreBackup(restore.getAttribute("data-restore-backup"));
        return;
      }
      const card = e.target.closest("[data-pick-asset]");
      if (!card || !pickerContext) return;
      const assetId = card.getAttribute("data-pick-asset");
      const vState = state.items[pickerContext.videoId];
      if (!vState) return;
      if (!vState.refs) vState.refs = [];
      if (pickerContext.slotIndex === -1) {
        const emptySlot = vState.refs.findIndex((ref) => !ref);
        if (emptySlot !== -1) vState.refs[emptySlot] = { type: "asset", assetId };
        else if (vState.refs.length < 9) vState.refs.push({ type: "asset", assetId });
      } else {
        vState.refs[pickerContext.slotIndex] = { type: "asset", assetId };
      }
      closePickerModal();
      scheduleSaveState();
      renderMainContent();
    });

    document.getElementById("hidden-ref-upload").addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      e.target.value = "";
      if (!file || !customUploadContext) return;
      const ctx = customUploadContext;
      customUploadContext = null;

      const reader = new FileReader();
      reader.onload = async () => {
        try {
          const resp = await fetch(projectApi("/api/media/upload"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              dataUrl: reader.result,
              filename: file.name,
              cardId: `${ctx.videoId}_ref`
            })
          });
          const data = await resp.json();
          if (!resp.ok || !data.ok) throw new Error(data.error || "上传失败");
          const vState = state.items[ctx.videoId];
          if (vState) {
            if (!vState.refs) vState.refs = [];
            vState.refs[ctx.slotIndex] = { type: "custom", localUrl: data.localUrl, name: file.name };
            scheduleSaveState();
            renderMainContent();
            showToast(`已替换 <Picture ${ctx.slotIndex + 1}> 为本地图片`, "success");
          }
        } catch (err) {
          showToast(err.message, "error");
        }
      };
      reader.readAsDataURL(file);
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeMediaModal();
        closePickerModal();
      }
      if (e.key === "Tab") {
        const modal = document.querySelector(".modal-backdrop:not(.hidden)");
        const focusable = modal ? [...modal.querySelectorAll('button:not([disabled]), a[href], input, select, textarea, summary')].filter((el) => el.offsetParent !== null) : [];
        if (focusable.length && e.shiftKey && document.activeElement === focusable[0]) {
          e.preventDefault(); focusable[focusable.length - 1].focus();
        } else if (focusable.length && !e.shiftKey && document.activeElement === focusable[focusable.length - 1]) {
          e.preventDefault(); focusable[0].focus();
        }
      }
    });

    const mainPanel = document.getElementById("main-panel");

    mainPanel.addEventListener("input", (e) => {
      const target = e.target;
      const cardId = target.getAttribute("data-card");
      const field = target.getAttribute("data-field");
      if (!cardId || !field || !state.items[cardId]) return;
      if (field === "prompt" || field === "negativePrompt" || field === "seed") {
        state.items[cardId][field] = target.value;
        scheduleSaveState();
      }
    });

    mainPanel.addEventListener("change", (e) => {
      const target = e.target;
      const checkId = target.getAttribute("data-card-check");
      if (checkId) {
        state.selectedCards[checkId] = target.checked;
        scheduleSaveState();
        renderMainContent();
        return;
      }

      const cardId = target.getAttribute("data-card");
      const field = target.getAttribute("data-field");
      if (!cardId || !field || !state.items[cardId]) return;
      if (field === "autoUsePrevLastFrame") {
        state.items[cardId].autoUsePrevLastFrame = Boolean(target.checked);
        scheduleSaveState();
        renderMainContent();
        return;
      }
      if (["ratioOverride", "mpOverride", "cfgOverride", "durationOverride", "videoPresetOverride"].includes(field)) {
        state.items[cardId][field] = target.value;
        scheduleSaveState();
        renderMainContent();
      }
    });

    mainPanel.addEventListener("click", (e) => {
      const snapshotButton = e.target.closest("[data-export-snapshot]");
      if (snapshotButton) {
        const id = snapshotButton.getAttribute("data-export-snapshot");
        const snapshot = getActiveVersion(state.items[id])?.snapshot;
        if (snapshot) downloadJson(snapshot, `${id}_generation_${snapshot.seed}.json`);
        return;
      }
      // 总览一键顺序排队
      if (e.target.closest("#btn-overview-queue-images")) {
        const ids = [];
        for (const g of ASSET_GROUPS) {
          for (const item of DATA[g]) {
            if (!(state.items[item.id]?.versions?.length > 0)) ids.push(item.id);
          }
        }
        enqueueCards(ids, { front: false, resume: true });
        return;
      }
      if (e.target.closest("#btn-overview-queue-videos")) {
        const vids = DATA.videos
          .filter((v) => !(state.items[v.id]?.versions?.length > 0))
          .map((v) => v.id);
        handleBatchVideosWithDepCheck(vids);
        return;
      }

      // 批量选择快捷按钮
      const batchSel = e.target.closest("[data-batch-select]");
      if (batchSel) {
        const mode = batchSel.getAttribute("data-batch-select");
        const kind = batchSel.getAttribute("data-batch-kind");
        const items = getTabItemsByKind(kind);
        for (const item of items) {
          if (mode === "all") state.selectedCards[item.id] = true;
          else if (mode === "none") state.selectedCards[item.id] = false;
          else if (mode === "ungenerated") state.selectedCards[item.id] = !(state.items[item.id]?.versions?.length > 0);
        }
        scheduleSaveState();
        renderMainContent();
        return;
      }

      // 批量排队按钮
      const batchRun = e.target.closest("[data-batch-run]");
      if (batchRun) {
        const mode = batchRun.getAttribute("data-batch-run");
        const kind = batchRun.getAttribute("data-batch-kind");
        const items = getTabItemsByKind(kind);
        let targetIds = [];
        if (mode === "ungenerated") {
          targetIds = items.filter((c) => !(state.items[c.id]?.versions?.length > 0)).map((c) => c.id);
        } else if (mode === "selected") {
          targetIds = items.filter((c) => Boolean(state.selectedCards[c.id])).map((c) => c.id);
        } else if (mode === "all") {
          targetIds = items.map((c) => c.id);
        }
        if (kind === "videos") {
          handleBatchVideosWithDepCheck(targetIds);
        } else {
          enqueueCards(targetIds, { front: false, resume: true });
        }
        return;
      }

      const jumpCard = e.target.closest("[data-jump]");
      if (jumpCard) {
        setActiveTab(jumpCard.getAttribute("data-jump"));
        return;
      }

      const actFilter = e.target.closest("[data-act-filter]");
      if (actFilter) {
        state.videoActFilter = actFilter.getAttribute("data-act-filter");
        renderMainContent();
        return;
      }

      const enqOne = e.target.closest("[data-enqueue-one]");
      if (enqOne) {
        const cid = enqOne.getAttribute("data-enqueue-one");
        const card = getCardCatalog(cid);
        if (card?.group === "videos") {
          handleBatchVideosWithDepCheck([cid]);
        } else {
          enqueueCards([cid], { front: false, resume: true });
        }
        return;
      }

      const retryQ = e.target.closest("[data-retry-queue]");
      if (retryQ) {
        const cid = retryQ.getAttribute("data-retry-queue");
        const idx = getQueueIndex(cid);
        if (idx !== -1) state.batchQueue[idx].failed = false;
        state.queuePaused = false;
        scheduleSaveState();
        updateSidebarMonitor();
        pumpBatchQueue();
        return;
      }

      const qDel = e.target.closest("[data-q-del]");
      if (qDel) {
        removeFromQueue(qDel.getAttribute("data-q-del"));
        return;
      }

      const genImg = e.target.closest("[data-gen-image]");
      if (genImg) {
        handleSmartSingleTrigger(genImg.getAttribute("data-gen-image"), "image");
        return;
      }

      const genVid = e.target.closest("[data-gen-video]");
      if (genVid) {
        handleSmartSingleTrigger(genVid.getAttribute("data-gen-video"), "video");
        return;
      }

      const cancelBtn = e.target.closest("[data-cancel-job]");
      if (cancelBtn) {
        interruptComfyTask(cancelBtn.getAttribute("data-cancel-job"));
        return;
      }

      const verBtn = e.target.closest("[data-select-ver]");
      if (verBtn) {
        const cid = verBtn.getAttribute("data-select-ver");
        const idx = Number(verBtn.getAttribute("data-ver-idx"));
        if (state.items[cid]) {
          state.items[cid].activeIndex = idx;
          scheduleSaveState();
          renderMainContent();
        }
        return;
      }

      const delVerBtn = e.target.closest("[data-del-ver]");
      if (delVerBtn) {
        const cid = delVerBtn.getAttribute("data-del-ver");
        const idx = Number(delVerBtn.getAttribute("data-ver-idx"));
        deleteCardVersions(cid, [idx]);
        return;
      }

      const delActiveVerBtn = e.target.closest("[data-del-active-ver]");
      if (delActiveVerBtn) {
        const cid = delActiveVerBtn.getAttribute("data-del-active-ver");
        const itemSt = state.items[cid];
        if (itemSt && itemSt.versions?.length > 0) {
          const idx = itemSt.activeIndex >= 0 && itemSt.activeIndex < itemSt.versions.length
            ? itemSt.activeIndex
            : itemSt.versions.length - 1;
          deleteCardVersions(cid, [idx]);
        }
        return;
      }

      const pruneOldBtn = e.target.closest("[data-prune-old-ver]");
      if (pruneOldBtn) {
        const cid = pruneOldBtn.getAttribute("data-prune-old-ver");
        const itemSt = state.items[cid];
        if (itemSt && itemSt.versions?.length > 1) {
          const activeIdx = itemSt.activeIndex >= 0 && itemSt.activeIndex < itemSt.versions.length
            ? itemSt.activeIndex
            : itemSt.versions.length - 1;
          const indices = itemSt.versions.map((_, i) => i).filter((i) => i !== activeIdx);
          deleteCardVersions(cid, indices);
        }
        return;
      }

      const batchDelVideosBtn = e.target.closest("[data-batch-del-videos]");
      if (batchDelVideosBtn) {
        const selectedDoneCards = getFilteredVideos().filter(
          (v) => Boolean(state.selectedCards[v.id]) && (state.items[v.id]?.versions?.length || 0) > 0
        );
        if (selectedDoneCards.length > 0) {
          showConfirmDeleteVideosModal(selectedDoneCards);
        }
        return;
      }

      const resetBtn = e.target.closest("[data-reset-prompt]");
      if (resetBtn) {
        const cid = resetBtn.getAttribute("data-reset-prompt");
        const orig = getCardCatalog(cid);
        if (orig && state.items[cid]) {
          state.items[cid].prompt = orig.prompt;
          if (orig.negativePrompt !== undefined) state.items[cid].negativePrompt = orig.negativePrompt;
          if (orig.group === "videos") {
            state.items[cid].refs = (orig.defaultRefs || []).map((aid) => ({ type: "asset", assetId: aid }));
            state.items[cid].autoUsePrevLastFrame = Boolean(orig.defaultChainPrev);
          }
          scheduleSaveState();
          renderMainContent();
          showToast(orig.group === "videos" ? "已恢复默认提示词与默认参考图槽位" : "已恢复默认分析提示词", "info");
        }
        return;
      }

      const previewBtn = e.target.closest("[data-preview-card]");
      if (previewBtn) {
        const cid = previewBtn.getAttribute("data-preview-card");
        const card = getCardCatalog(cid);
        const ver = getActiveVersion(state.items[cid]);
        if (card && ver) {
          openMediaModal(ver.localUrl, card.name || card.title, card.code, card.group === "videos");
        }
        return;
      }

      const previewUrlEl = e.target.closest("[data-preview-url]");
      if (previewUrlEl) {
        openMediaModal(
          previewUrlEl.getAttribute("data-preview-url"),
          previewUrlEl.getAttribute("data-preview-title"),
          "参考图",
          false
        );
        return;
      }

      const gotoAsset = e.target.closest("[data-goto-asset]");
      if (gotoAsset) {
        jumpToAsset(gotoAsset.getAttribute("data-goto-asset"));
        return;
      }

      const extractPrevBtn = e.target.closest("[data-extract-prev-frame]");
      if (extractPrevBtn) {
        const prevVidId = extractPrevBtn.getAttribute("data-extract-prev-frame");
        const prevVer = getActiveVersion(state.items[prevVidId]);
        if (prevVer) {
          extractPrevBtn.disabled = true;
          extractPrevBtn.textContent = "提取中...";
          extractLastFrameForVersion(prevVer)
            .then(() => {
              renderMainContent();
              showToast("已提取上一视频最后一帧，可作为下一镜头参考图", "success");
            })
            .catch((err) => {
              extractPrevBtn.disabled = false;
              extractPrevBtn.textContent = "提取尾帧";
              showToast(err.message || "提取尾帧失败", "error");
            });
        }
        return;
      }

      const pickRef = e.target.closest("[data-pick-ref]");
      if (pickRef) {
        openPickerModal(pickRef.getAttribute("data-pick-ref"), Number(pickRef.getAttribute("data-slot-idx")));
        return;
      }

      const addRef = e.target.closest("[data-add-ref]");
      if (addRef) {
        openPickerModal(addRef.getAttribute("data-add-ref"), -1);
        return;
      }

      const uploadRef = e.target.closest("[data-upload-ref]");
      if (uploadRef) {
        customUploadContext = {
          videoId: uploadRef.getAttribute("data-upload-ref"),
          slotIndex: Number(uploadRef.getAttribute("data-slot-idx"))
        };
        document.getElementById("hidden-ref-upload").click();
        return;
      }

      const delRef = e.target.closest("[data-del-ref]");
      if (delRef) {
        const vid = delRef.getAttribute("data-del-ref");
        const idx = Number(delRef.getAttribute("data-slot-idx"));
        if (state.items[vid]?.refs) {
          state.items[vid].refs[idx] = null;
          scheduleSaveState();
          renderMainContent();
        }
      }
    });
  }

  function captureBase(items){
    baseItems=Object.fromEntries(Object.entries(items).map(([id,item])=>{
      const versions=item.versions || [], index=item.activeIndex ?? -1;
      return [id,{urls:versions.map(v=>v.localUrl),activeUrl:versions[index]?.localUrl || null}];
    }));
  }
  function mergeServerOutputs(saved){
    for(const [id,item] of Object.entries(saved.items || {})){
      if(!state.items[id])state.items[id]=item;
      else {state.items[id].versions=item.versions || [];state.items[id].activeIndex=item.activeIndex ?? -1;state.items[id].lastError=item.lastError || null;state.items[id].needsReview=Boolean(item.needsReview);state.items[id].impactReasons=item.impactReasons || [];}
    }
    for(const key of ["runningJobs","batchQueue","queuePaused","queueEngine"])if(saved[key]!==undefined)state[key]=saved[key];
    if(saved.agentHistory)state.agentHistory=saved.agentHistory;
    if(saved.agentWork!==undefined)state.agentWork=saved.agentWork;
    if(saved.agentMemory!==undefined)state.agentMemory=saved.agentMemory;
    captureBase(saved.items || {});
  }
  function applyServerState(saved){
    if(unsavedChanges || saveInFlight || saved.projectId!==DATA.project.id || !Number.isInteger(saved._revision) || saved._revision<=stateRevision)return;
    if(saved._automationEdit?.editRevision===saved._editRevision && state.agentHistory?.some(h=>h.planId===saved._automationEdit.taskId && ["waiting","executing","proposed"].includes(h.status))){acceptServerState(saved);return;}
    if(saved._editRevision!==undefined && saved._editRevision!==editRevision){saveBlockedReason="另一页面修改了项目，请刷新后继续编辑";setSaveStatus("error",saveBlockedReason);return;}
    stateRevision=saved._revision;mergeServerOutputs(saved);updateNavCounts();updateSidebarMonitor();
    if(!document.querySelector("textarea:focus,input:focus,select:focus"))renderMainContent();
    window.dispatchEvent(new Event("manju-project-updated"));
  }

  function applyServerProgress(result){
    if(saveBlockedReason || result.projectId!==DATA.project.id || result.revision!==stateRevision)return;
    for(const key of ['runningJobs','batchQueue'])if(result[key]!==undefined)state[key]=result[key];
    updateSidebarMonitor();
  }

  function acceptServerState(saved){
    if(unsavedChanges || saveInFlight)throw new Error("项目仍有未保存编辑，请先保存后刷新");
    if(saved.projectId!==DATA.project.id)throw new Error("返回内容不属于当前项目");
    DATA=saved.catalog || DATA;
    for(const key of ["script","storySections","storyTemplate","production","productionTask","productionError","agentHistory","agentMemory","agentWork","items","runningJobs","batchQueue","queuePaused","queueEngine","timeline","archivedShots","timelineRevision"])
      if(saved[key]!==undefined)state[key]=saved[key];
    state.settings={...DEFAULT_SETTINGS,...saved.settings};
    stateRevision=saved._revision;editRevision=saved._editRevision || 0;
    captureBase(saved.items || {});initAllItems();
    updateNavCounts();renderMainContent();updateSidebarMonitor();syncTopControlsFromState();
    setSaveStatus("saved","项目已保存");
    window.dispatchEvent(new Event("manju-project-updated"));
  }

  // ---------------- 启动初始化 ----------------

  async function bootstrap() {
    if(workspace?.activeTab==="projects" || (["settings","agent"].includes(workspace?.activeTab) && !requestedProjectId)){
      noActiveProject=true;
      DATA={project:{id:"",title:workspace.activeTab==="agent"?"Agent 助手":"我的项目",era:"",summary:"",styleName:"",speakers:[]},characters:[],scenes:[],props:[],videos:[]};
      state.items={};
    }
    await loadPersistedState();
    let workspaceEngine;
    if (workspace) {
      workspaceEngine={get data() { return DATA; }, state, escapeHtml, showToast,
        persistStateNow, scheduleSaveState, ensureItemState, updateNavCounts, enqueueCards,
        renderVideoCardHtml, renderBatchToolbar, getPrevVideoCard,
        get revision() { return stateRevision; },
        get hasActiveProject() { return !noActiveProject; },
        get dirty() { return unsavedChanges || saveInFlight; },
        applyServerState, applyServerProgress, acceptServerState,
        renderMainContent, downloadJson, serializeProject, showModal, closeMediaModal,
        getActiveVersion, projectApi, get blocked() { return saveBlockedReason; }};
      workspace.connect(workspaceEngine);
      state.activeTab = workspace.activeTab;
    }
    syncTopControlsFromState();
    bindGlobalEvents();
    workspace?.init();
    updateNavCounts();
    renderMainContent();
    updateSidebarMonitor();
    checkComfyHealth(true);

    if(window.MANJU_BACKGROUND_ENABLED)window.MANJU_BACKGROUND.connect(workspaceEngine);
    // 恢复刷新前正在执行的任务，以及队列中尚未启动的下一项
    const runningIds = Object.keys(state.runningJobs);
    for (const cardId of (window.MANJU_BACKGROUND_ENABLED?[]:runningIds)) {
      const job = state.runningJobs[cardId];
      if (!job.promptId || job.promptId === "pending") {
        job.statusText = "任务提交状态待确认。请先检查原页面及 ComfyUI 队列与输出；原页面已关闭可先中断当前任务再重试，避免重复生成。";
        continue;
      }
      attachComfyWebSocket(cardId, job.clientId, job.kind);
      startJobPolling(cardId);
    }
    if (!window.MANJU_BACKGROUND_ENABLED && runningIds.length === 0 && !state.queuePaused && state.batchQueue.length > 0) {
      pumpBatchQueue();
    }

    setInterval(() => { checkComfyHealth(true); }, 15000);
    setInterval(() => {
      if (Object.keys(state.runningJobs).length > 0) {
        updateSidebarMonitor();
      }
    }, 1000);
  }

  if(window.MANJU_BRIDGE){
    window.MANJU_BRIDGE_API={state,initAllItems,getCardCatalog,getPrevVideoCard,buildChainedVideoPrompt,buildQwenImageWorkflow,buildMinimaxH3Workflow,createGenerationSnapshot};
    return;
  }
  bootstrap();
})();
