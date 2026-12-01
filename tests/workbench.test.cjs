const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function boot(fetchImpl = async () => ({ok:true, json:async()=>({ok:true,revision:1})}), workspace = null) {
  const elements = new Map();
  function element() {return {textContent:'',innerHTML:'',style:{},dataset:{},classList:{add(){},remove(){},toggle(){}},appendChild(){},remove(){},setAttribute(){},querySelectorAll(){return []},addEventListener(){},focus(){}};}
  const document = {getElementById(id){if(!elements.has(id))elements.set(id,element());return elements.get(id)},querySelector(){return null},querySelectorAll(){return []},createElement:element,addEventListener(){}};
  const context = {window:{addEventListener(){}},document,console:{warn(){}},fetch:fetchImpl,Map,URL,Date,AbortController,AbortSignal,CSS:{escape:s=>s},setTimeout:()=>1,clearTimeout(){},setInterval:()=>1};
  if(workspace) context.window.MANJU_WORKSPACE=workspace;
  vm.createContext(context);
  context.window.MANJU_STORY_DATA=JSON.parse(JSON.stringify(require('./fixtures/catalog.cjs')));
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/js/qwen_workflow.js'),'utf8'), context);
  const app = fs.readFileSync(path.join(__dirname,'../frontend/js/app.js'),'utf8').replace('  bootstrap();',
    '  window.audit = {state, initAllItems, persistStateNow, scheduleSaveState, deleteCardVersions, submitVideoGeneration, submitImageGeneration, finishJobSuccess, buildQwenImageWorkflow, buildMinimaxH3Workflow, loadPersistedState, bindGlobalEvents, bootstrap, renderMainContent, syncTopControlsFromState, applyServerState, applyServerProgress, get revision(){return stateRevision;}, restoreProjectBackup: typeof restoreProjectBackup === "function" ? restoreProjectBackup : undefined};');
  vm.runInContext(app, context);
  const api = context.window.audit;
  api.initAllItems();
  return {api,context,elements,data:context.window.MANJU_STORY_DATA};
}

test('empty workspace opens after deleting the bundled project and never recreates state', async()=>{
  const calls=[];
  const workspace={activeTab:'projects',connect(engine){this.engine=engine;},init(){},render(){return true;}};
  const {api}=boot(async(url,opts)=>{
    calls.push({url,method:opts?.method || 'GET'});
    if(url==='/api/projects')return {ok:true,json:async()=>({ok:true,projects:[]})};
    if(url.startsWith('/api/health'))return {ok:true,json:async()=>({ok:false})};
    throw new Error('Empty workspace must not read or write deleted project data');
  },workspace);
  await api.bootstrap();
  assert.equal(workspace.engine.hasActiveProject,false);
  assert.equal(workspace.engine.data.project.id,'');
  await api.persistStateNow();
  assert.equal(calls.some(c=>c.url.startsWith('/api/state')),false);
});

test('HTTP 500 must reject persistence instead of reporting success', async () => {
  const {api} = boot(async()=>({ok:false,status:500,json:async()=>({error:'disk full'})}));
  await assert.rejects(api.persistStateNow(), /disk full/);
});

test('late server state cannot roll back a saved revision or apply foreign progress',async()=>{
  const {api,data}=boot(async()=>({ok:true,json:async()=>({ok:true,revision:5,editRevision:1})}));
  await api.persistStateNow();
  api.applyServerState({projectId:data.project.id,_revision:4,items:{}});
  assert.equal(api.revision,5);
  api.applyServerProgress({projectId:'another-project',revision:5,runningJobs:{bad:{}}});
  api.applyServerProgress({projectId:data.project.id,revision:4,runningJobs:{old:{}}});
  assert.equal(Object.keys(api.state.runningJobs).length,0);
  api.applyServerProgress({projectId:data.project.id,revision:5,runningJobs:{current:{step:2}},batchQueue:[]});
  assert.equal(api.state.runningJobs.current.step,2);
});

test('failed save keeps versions and never deletes their files', async () => {
  const calls=[];
  const {api}=boot(async(url)=>{calls.push(url);return {ok:false,status:500,json:async()=>({error:'disk full'})}});
  const item=api.state.items.vid_01;
  item.versions=[{localUrl:'/media/keep.mp4'}];item.activeIndex=0;
  await api.deleteCardVersions('vid_01',[0]);
  assert.equal(item.versions.length,1);
  assert.equal(calls.includes('/api/media/delete'),false);
});

test('concurrent saves are serialized using the returned revision', async () => {
  const revisions=[];
  const {api}=boot(async(url,options)=>{const b=JSON.parse(options.body);revisions.push(b._revision);await Promise.resolve();return {ok:true,json:async()=>({ok:true,revision:revisions.length})}});
  await Promise.all([api.persistStateNow(),api.persistStateNow()]);
  assert.deepEqual(revisions,[0,1]);
});

test('missing reference cannot be skipped and compacted into a different Picture slot', async () => {
  const calls=[];
  const {api}=boot(async(url)=>{calls.push(url);return {ok:true,json:async()=>({ok:true,name:'ref.png',prompt_id:'123'})}});
  api.state.items.vid_01.refs=[null,{type:'custom',localUrl:'/media/second.png'}];
  api.state.items.vid_01.prompt='Use <Picture 1> and <Picture 2>';
  await api.submitVideoGeneration('vid_01',{skipMissing:true,fromBatch:true});
  assert.equal(calls.some(u=>u==='/api/comfy/upload-ref'||u.startsWith('/comfy/prompt')),false);
  assert.match(api.state.items.vid_01.lastError,/Picture 1/);
  assert.equal(api.state.queuePaused,true);
});

test('out-of-range prompt references are blocked before upload', async () => {
  const calls=[];
  const {api}=boot(async(url)=>{calls.push(url);return {ok:true,json:async()=>({ok:true,name:'a.png',prompt_id:'123'})}});
  api.state.items.vid_01.refs=[{type:'custom',localUrl:'/media/a.png'}];
  api.state.items.vid_01.prompt='Use <Picture 2>';
  await api.submitVideoGeneration('vid_01',{skipMissing:true});
  assert.equal(calls.length,0);
  assert.match(api.state.items.vid_01.lastError,/Picture 2/);
});

test('generation freezes seed, prompt and settings before asynchronous submission', async () => {
  let submitted;
  const {api,data}=boot(async(url,options)=>{if(url.startsWith('/comfy/prompt')){submitted=JSON.parse(options.body).prompt;api.state.items[data.scenes[0].id].prompt='edited while submitting';api.state.settings.globalRatio='9:16';return {ok:true,json:async()=>({prompt_id:'image-1'})}};return {ok:true,json:async()=>({ok:true,revision:1})}});
  const id=data.scenes[0].id;
  const original=api.state.items[id].prompt;
  await api.submitImageGeneration(id);
  await api.finishJobSuccess(id,{localUrl:'/media/result.png'});
  const version=api.state.items[id].versions[0];
  assert.equal(version.ratio,'16:9');
  assert.ok(version.snapshot,'version must contain a snapshot');
  assert.equal(version.snapshot.prompt,original);
  assert.equal(version.snapshot.seed,submitted['12'].inputs.noise_seed);
  assert.equal(version.snapshot.settings.globalRatio,'16:9');
  assert.match(version.createdAt,/^\d{4}-\d{2}-\d{2}T/);
});

test('unreadable project blocks writes so defaults cannot overwrite it', async () => {
  const calls=[];
  const {api}=boot(async(url,opts)=>{calls.push(opts?.method||'GET');return {ok:false,status:500,json:async()=>({error:'corrupt file'})}});
  await api.loadPersistedState();
  await assert.rejects(api.persistStateNow(),/corrupt file/);
  assert.deepEqual(calls,['GET']);
});

test('revision conflict blocks subsequent automatic writes', async () => {
  let posts=0;
  const {api}=boot(async()=>{posts++;return {ok:false,status:409,json:async()=>({error:'newer state exists'})}});
  await assert.rejects(api.persistStateNow(),/newer state/);
  await assert.rejects(api.persistStateNow(),/newer state/);
  assert.equal(posts,1);
});

test('video upload uses frozen prompt, ratio, reference and service URL', async () => {
  let graph;let revision=0;
  const {api}=boot(async(url,options)=>{
    if(url==='/api/state')return {ok:true,json:async()=>({ok:true,revision:++revision})};
    if(url==='/api/comfy/upload-ref'){
      assert.equal(JSON.parse(options.body).localUrl,'/media/original.png');
      api.state.settings.globalRatio='9:16';api.state.settings.comfyUrl='http://127.0.0.1:9999';
      api.state.items.vid_01.prompt='changed';api.state.items.vid_01.refs=[];
      return {ok:true,json:async()=>({ok:true,name:'uploaded.png'})};
    }
    assert.match(url,/comfyUrl=http%3A%2F%2F127\.0\.0\.1%3A8188/);
    graph=JSON.parse(options.body).prompt;return {ok:true,json:async()=>({prompt_id:'video-1'})};
  });
  api.state.items.vid_01.refs=[{type:'custom',localUrl:'/media/original.png'}];
  api.state.items.vid_01.prompt='Original <Picture 1>';
  await api.submitVideoGeneration('vid_01');
  assert.equal(graph['30'].inputs.value,'Original <Picture 1>');
  assert.equal(graph['6'].inputs.aspect_ratio,'16:9 (Widescreen)');
  await api.finishJobSuccess('vid_01',{localUrl:'/media/video.mp4'});
  const v=api.state.items.vid_01.versions[0];
  assert.equal(v.ratio,'16:9');
  assert.equal(v.snapshot.references[0].localUrl,'/media/original.png');
  assert.equal(v.snapshot.settings.comfyUrl,'http://127.0.0.1:8188');
});

test('batch video requiring missing previous frame pauses instead of silently generating unchained', async () => {
  const calls=[];const {api}=boot(async(url)=>{calls.push(url);return {ok:true,json:async()=>({ok:true,revision:1})}});
  api.state.items.vid_02.refs=[];api.state.items.vid_02.prompt='A continuous shot';
  api.state.items.vid_02.autoUsePrevLastFrame=true;
  await api.submitVideoGeneration('vid_02',{skipMissing:true,fromBatch:true});
  assert.equal(calls.length,0);
  assert.equal(api.state.queuePaused,true);
  assert.equal(api.state.batchQueue[0].cardId,'vid_02');
});

test('opening another tab cannot discard or overwrite a live pending submission', async () => {
  const calls=[];
  const saved={initialized:true,dataVersion:6,_revision:3,items:{},settings:{},batchQueue:[],runningJobs:{vid_01:{promptId:'pending',clientId:'live-upload',ownerId:'other-tab',kind:'video'}}};
  const {api}=boot(async(url,opts)=>{calls.push(opts?.method||'GET');return {ok:true,json:async()=>saved}});
  await api.bootstrap();
  assert.equal(api.state.runningJobs.vid_01?.promptId,'pending');
  await assert.rejects(api.persistStateNow(),/提交|页面/);
  assert.equal(calls.includes('POST'),false);
});

test('unknown asset slot does not reset custom prompt and other references on load', async () => {
  const saved={initialized:true,dataVersion:6,_revision:0,settings:{},items:{vid_01:{prompt:'custom prompt <Picture 1>',refs:[{type:'asset',assetId:'removed-asset'},{type:'custom',localUrl:'/media/mine.png'}],versions:[]}}};
  const {api}=boot(async()=>({ok:true,json:async()=>saved}));
  await api.loadPersistedState();
  assert.equal(api.state.items.vid_01.prompt,'custom prompt <Picture 1>');
  assert.equal(api.state.items.vid_01.refs[0].assetId,'removed-asset');
  assert.equal(api.state.items.vid_01.refs[1].localUrl,'/media/mine.png');
});

test('backup restore aborts when dirty edits cannot be saved', async () => {
  const calls=[];
  const {api}=boot(async(url)=>{calls.push(url);return {ok:false,status:500,json:async()=>({error:'disk full'})}});
  api.state.items.vid_01.prompt='only unsaved copy';api.scheduleSaveState();
  await assert.rejects(async()=>api.restoreProjectBackup('state-1.json'),/disk full/);
  assert.equal(calls.includes('/api/backups/restore'),false);
  assert.equal(api.state.items.vid_01.prompt,'only unsaved copy');
});

test('project branding and asset headings follow the current catalog',()=>{
  const {api,data,elements}=boot();
  api.syncTopControlsFromState();
  assert.equal(elements.get('project-title').textContent,data.project.title);
  api.state.activeTab='characters';api.renderMainContent();
  assert.ok(elements.get('main-panel').innerHTML.includes(`（${data.characters.length} 位`));
});

test('loading another project blocks merges and stale writes',async()=>{
  const calls=[];const saved={initialized:true,_revision:5,projectId:'a-different-story',dataVersion:6,settings:{},items:{vid_01:{prompt:'foreign prompt',versions:[{localUrl:'/media/foreign.mp4'}]}}};
  const {api}=boot(async(url,opts)=>{calls.push(opts?.method||'GET');return {ok:true,json:async()=>saved}});
  await api.loadPersistedState();
  assert.notEqual(api.state.items.vid_01.prompt,'foreign prompt');
  await assert.rejects(api.persistStateNow(),/项目|刷新/);
  assert.equal(calls.includes('POST'),false);
});

test('real chained submission preserves retention grammar and adds the guide to the detailed shot',async()=>{
  let submitted;let revision=0;
  const {api}=boot(async(url,opts)=>{
    if(url==='/api/state')return {ok:true,json:async()=>({ok:true,revision:++revision})};
    if(url==='/api/comfy/upload-ref')return {ok:true,json:async()=>({ok:true,name:'input.png'})};
    submitted=JSON.parse(opts.body).prompt;return {ok:true,json:async()=>({prompt_id:'chained-1'})};
  });
  api.state.items.vid_01.versions=[{localUrl:'/media/first.mp4',lastFrameUrl:'/media/last.png'}];api.state.items.vid_01.activeIndex=0;
  const retention='<Subject 1> (appears in [Shot 1]): fully_preserved - keep the boy.';
  api.state.items.vid_02.refs=[{type:'custom',localUrl:'/media/ref.png'}];
  api.state.items.vid_02.prompt='subject_definitions:\n<Subject 1> is the boy in <Picture 1>.\n\nsummary:\n[reference generation] The boy moves.\n\nretention_analysis:\n'+retention+'\n\ndetailed_description:\n[Shot 1] The boy moves slowly.\n\noverall_soundscape:\nWind.\n\nnon_diegetic_music:\nN/A';
  api.state.items.vid_02.autoUsePrevLastFrame=true;
  await api.submitVideoGeneration('vid_02');
  const prompt=submitted['30'].inputs.value;
  assert.equal(prompt.split('retention_analysis:\n')[1].split('\n\ndetailed_description:')[0],retention);
  assert.match(prompt.split('detailed_description:')[1],/Continuing seamlessly/);
  assert.equal(submitted['41'].inputs.frame_idx,0);
});
