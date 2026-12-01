const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');

function fixture({page='script',history=[],session=new Map(),storage=new Map(),episode=null,body='',running={},projectId='project_test',timers=false}={}){
  const handlers={},windowHandlers={},elements=new Map(),calls=[];
  let document;
  class Element{
    constructor(id=''){this.id=id;this.value='';this.selectionStart=0;this.selectionEnd=0;this.scrollTop=0;this.scrollHeight=0;this.clientHeight=100;this.classList={add(){},remove(){}};}
    set innerHTML(value){
      this.html=value;
      for(const match of value.matchAll(/id="([^"]+)"/g))elements.set(match[1],new Element(match[1]));
      const input=value.match(/<textarea id="project-agent-input"[^>]*>([\s\S]*?)<\/textarea>/);
      if(input)elements.get('project-agent-input').value=input[1];
      const memory=value.match(/<textarea id="agent-memory-input"[^>]*>([\s\S]*?)<\/textarea>/);
      if(memory)elements.get('agent-memory-input').value=memory[1];
    }
    get innerHTML(){return this.html||'';}
    insertAdjacentHTML(_,value){this.innerHTML=this.innerHTML+value;}
    querySelector(selector){return selector==='.project-agent-thread'?new Element('thread'):null;}
    focus(){document.activeElement=this;}
    setSelectionRange(a,b){this.selectionStart=a;this.selectionEnd=b;}
    setAttribute(){}
  }
  const bodyEl=new Element('body');bodyEl.dataset={page};
  document={body:bodyEl,activeElement:new Element('body-focus'),getElementById:id=>elements.get(id)||null,
    querySelector:selector=>selector==='.project-tools'?tools:selector==='[data-project-agent-open]'?trigger:null,
    addEventListener:(type,fn)=>(handlers[type]??=[]).push(fn)};
  const tools=new Element('tools'),trigger=new Element('trigger');
  elements.set('main-panel',new Element('main-panel'));
  const state={script:body,agentHistory:history,settings:{},items:{},production:{episodes:[],confirmed:false},runningJobs:running};
  const engine={data:{project:{id:projectId,title:'测试项目'},characters:[],scenes:[],props:[],videos:[]},state,hasActiveProject:true,dirty:false,revision:1,
    getActiveVersion(item){return item.versions?.[item.activeIndex??item.versions.length-1];},
    async persistStateNow(){calls.push({save:true});},acceptServerState(s){this.state=s;},showToast(){}};
  const ui={e:v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),
    async api(url){calls.push({read:url});return{model:'test-model',profiles:[]};},
    async post(url,payload){calls.push({url,payload});return {state:{...engine.state,agentHistory:[{input:payload.input,content:'已回答',status:'answered'}]}};}};
  const window={location:{href:`http://localhost/${page}.html?project=${projectId}${episode?'&episode='+episode:''}`},
    sessionStorage:{getItem:k=>session.get(k)||null,setItem:(k,v)=>session.set(k,v)},
    localStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v)},
    addEventListener:(type,fn)=>(windowHandlers[type]??=[]).push(fn)};
  if(timers){window.setTimeout=()=>1;window.clearTimeout=()=>{};}
  const context={window,document,URL,console};
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/js/project_agent_ui.js'),'utf8'),context);
  window.MANJU_PROJECT_AGENT.init(engine,ui);
  const click=async dataset=>{const target={dataset,closest(selector){if(selector==='[data-agent-suggestion]'&&dataset.agentSuggestion)return this;if(selector==='[data-agent-dismiss]'&&dataset.dismiss)return this;if(selector==='[data-agent-continue]'&&dataset.agentContinue)return this;if(selector==='[data-agent-undo-preview]'&&dataset.agentUndoPreview)return this;if(selector==='[data-agent-undo]'&&dataset.agentUndo)return this;if(selector.startsWith('[data-agent-card-id],')&&(dataset.cardId||dataset.agentCardId))return this;return null;}};
    for(const fn of handlers.click||[])await fn({target,preventDefault(){},stopImmediatePropagation(){}});};
  return{api:window.MANJU_PROJECT_AGENT,engine,calls,elements,handlers,windowHandlers,document,window,session,storage,ui,click};
}
const flush=()=>new Promise(resolve=>setImmediate(resolve));

test('opening a page does not create a floating activity panel or start global log polling',async()=>{
  const f=fixture({timers:true});await flush();
  assert.equal(f.elements.has('agent-activity-panel'),false);
  assert.equal(f.calls.some(c=>c.read?.includes('/api/agent/activity')),false);
});

test('request progress and tools appear inside the current Agent reply and remain beside its error',async()=>{
  const f=fixture({page:'episode',timers:true});
  let rejectRequest;
  f.ui.api=async url=>url.includes('/api/agent/activity')?{activities:[{requestId:new URL(url,'http://localhost').searchParams.get('requestId'),status:'running',message:'正在读取剧本',events:[{kind:'tool.start',message:'正在读取剧本',tool:'read.script',time:'2026-12-01T10:00:00Z'}]}]}:{model:'test',profiles:[]};
  f.ui.post=async()=>new Promise((_,reject)=>{rejectRequest=reject;});
  const pending=f.api.ask('检查本集');await flush();await flush();
  assert.match(f.elements.get('project-agent-content').innerHTML,/read.script/);
  assert.equal(f.elements.has('agent-activity-panel'),false);
  rejectRequest(new Error('AI 服务读取超时'));await pending;
  const html=f.elements.get('project-agent-content').innerHTML;
  assert.match(html,/AI 服务读取超时/);assert.match(html,/read.script/);
});

test('fresh story page offers original creation without making a model request or adding chat',async()=>{
  const f=fixture();await flush();
  assert.match(f.elements.get('project-agent-content').innerHTML,/从你的故事想法开始/);
  assert.match(f.api.getGuidance().text,/无需示例剧本/);
  assert.equal(f.calls.filter(c=>c.payload).length,0);
  assert.equal(f.engine.state.agentHistory.length,0);
  assert.equal(f.session.size,1);
});

test('a dismissed guide stays dismissed on same-page reload; another page has its own guide',()=>{
  const session=new Map();fixture({page:'script',session});
  const reload=fixture({page:'script',session});
  assert.equal(reload.elements.get('project-agent-content').innerHTML,'');
  const next=fixture({page:'characters',session});
  assert.match(next.elements.get('project-agent-content').innerHTML,/先明确故事需要哪些角色/);
});

test('existing project chat remains intact and current-page help stays compact',()=>{
  const history=[{input:'旧问题',content:'旧回答',status:'answered'}];
  const f=fixture({page:'scenes',history});
  assert.equal(f.elements.get('project-agent-content').innerHTML,'');
  f.api.show();
  const html=f.elements.get('project-agent-content').innerHTML;
  assert.match(html,/当前页面：场景设计/);assert.match(html,/旧问题/);assert.match(html,/旧回答/);
  assert.equal(history.length,1);assert.equal(f.calls.filter(c=>c.payload).length,0);
});

test('page guidance reflects source, episode and review prerequisites instead of blindly generating',()=>{
  const f=fixture({page:'episodes'});
  assert.match(f.api.getGuidance().title,/先准备/);
  f.engine.state.script='自己的正文';assert.match(f.api.getGuidance().title,/规划/);
  f.engine.state.production.episodes=[{id:'ep1',number:1,prepared:false}];
  assert.match(f.api.getGuidance().title,/检查分集方案/);
  f.engine.state.production.confirmed=true;assert.match(f.api.getGuidance().title,/分集已确认/);
  const v=fixture({page:'storyboard',episode:'ep1'});
  v.engine.state.production.episodes=[{id:'ep1',number:1,prepared:false}];
  assert.match(v.api.getGuidance().title,/先完成/);
  const a=fixture({page:'characters'});a.engine.data.characters=[{id:'c1'}];
  assert.match(a.api.getGuidance().text,/1 项未生成/);
  a.engine.state.items.c1={versions:[{localUrl:'/media/c.png',review:{status:'pending'}}]};
  assert.match(a.api.getGuidance().title,/检查角色参考图/);
});

test('unknown episode link never silently switches to a valid episode',()=>{
  const f=fixture({page:'storyboard',episode:'foreign'});
  f.engine.state.production.episodes=[{id:'ep1',number:1,prepared:true}];
  assert.match(f.api.getGuidance().title,/先选择/);
});

test('running work prevents automatic opening and suggesting a task only fills the composer',async()=>{
  const f=fixture({running:{v1:{promptId:'active'}}});
  assert.equal(f.elements.get('project-agent-content').innerHTML,'');
  f.api.show();await f.click({agentSuggestion:'检查当前剧本'});
  assert.equal(f.elements.get('project-agent-input').value,'检查当前剧本');
  assert.equal(f.calls.filter(c=>c.payload).length,0);
});

test('sending includes current page and episode without changing or dropping existing conversation',async()=>{
  const f=fixture({page:'storyboard',episode:'ep2',history:[{input:'前一页的问题',content:'原回答',status:'answered'}]});
  f.engine.state.production.episodes=[{id:'ep2',number:2,prepared:true}];
  f.api.show();await flush();
  f.elements.get('project-agent-input').value='帮我检查本集';
  for(const fn of f.handlers.submit)await fn({target:{id:'project-agent-form'},preventDefault(){}});
  const request=f.calls.find(c=>c.payload);
  assert.equal(request.payload.pageContext.page,'storyboard');assert.equal(request.payload.pageContext.episodeId,'ep2');
  assert.equal(request.payload.input,'帮我检查本集');
});

test('configuration refresh preserves a typed draft and its cursor',async()=>{
  const f=fixture({history:[{input:'old',content:'reply'}]});f.api.show();
  const input=f.elements.get('project-agent-input');input.value='不要丢失的草稿';input.focus();input.setSelectionRange(3,3);
  for(const fn of f.handlers.input)fn({target:input});
  await flush();
  assert.equal(f.elements.get('project-agent-input').value,'不要丢失的草稿');
  assert.equal(f.document.activeElement.id,'project-agent-input');
  assert.equal(f.document.activeElement.selectionStart,3);
});

test('selected shot and its actual active version are sent with the task',async()=>{
  const f=fixture({page:'storyboard',episode:'ep1'});
  f.window.MANJU_PRODUCTION={selectedCardId:'v2'};
  f.engine.data.videos=[{id:'v2',episodeId:'ep1',title:'第二镜'}];
  f.engine.state.items.v2={versions:[{localUrl:'/media/old.mp4'},{localUrl:'/media/current.mp4'}],activeIndex:1};
  f.api.show();await flush();
  f.elements.get('project-agent-input').value='改这个镜头';
  for(const fn of f.handlers.submit)await fn({target:{id:'project-agent-form'},preventDefault(){}});
  const ctx=f.calls.find(c=>c.payload).payload.pageContext;
  assert.equal(ctx.cardId,'v2');assert.equal(ctx.versionIndex,1);assert.equal(ctx.versionUrl,'/media/current.mp4');
});

test('clicking a library version targets that version without changing the chosen production version',async()=>{
  const f=fixture({page:'library'});
  f.engine.data.characters=[{id:'a',name:'女主'}];
  f.engine.state.items.a={versions:[{localUrl:'/media/old.png'},{localUrl:'/media/new.png'}],activeIndex:1};
  f.api.show();await f.click({agentCardId:'a',agentVersionIndex:'0'});await flush();
  assert.match(f.elements.get('project-agent-content').innerHTML,/女主 · v1/);
  f.elements.get('project-agent-input').value='检查这个版本';
  for(const fn of f.handlers.submit)await fn({target:{id:'project-agent-form'},preventDefault(){}});
  assert.equal(f.calls.find(c=>c.payload).payload.pageContext.versionIndex,0);
  assert.equal(f.engine.state.items.a.activeIndex,1);
});

test('plan previews show concrete old and new text with safe escaping',()=>{
  const f=fixture({history:[{input:'修改','content':'计划','status':'proposed',planId:'plan_test',
    actions:[{type:'card.update',id:'a',fields:{summary:'新梗概'}}],
    preview:[{target:'女主',fields:[{key:'summary',before:'旧梗概',after:'<新梗概>'}],affected:[]}]}]});
  f.api.show();const html=f.elements.get('project-agent-content').innerHTML;
  assert.match(html,/修改前/);assert.match(html,/修改后/);assert.match(html,/旧梗概/);assert.match(html,/&lt;新梗概>/);
});

test('manual requirements save is project-scoped and makes no AI planning request',async()=>{
  const f=fixture();f.api.show();await flush();
  f.elements.get('agent-memory-input').value='人物服装保持一致\n对白简洁自然';
  for(const fn of f.handlers.submit)await fn({target:{id:'agent-memory-form'},preventDefault(){}});
  const request=f.calls.find(c=>c.payload);assert.match(request.url,/\/api\/agent\/memory\?projectId=project_test/);
  assert.deepEqual(Array.from(request.payload.requirements),['人物服装保持一致','对白简洁自然']);
  assert.equal(f.calls.filter(c=>c.url?.includes('/api/agent/plan')).length,0);
});

test('continuation button prepares a task with the saved work ID before sending',async()=>{
  const f=fixture();
  f.engine.state.agentWork={id:'work_1',title:'优化角色',status:'ready',version:1,completed:['card:a'],
    targets:[{kind:'card',id:'a',title:'女主'},{kind:'card',id:'b',title:'男主'}],nextInstruction:'继续优化剩余角色'};
  f.api.show();await flush();await f.click({agentContinue:'work_1'});
  assert.equal(f.calls.filter(c=>c.payload).length,0);
  assert.equal(f.elements.get('project-agent-input').value,'继续优化剩余角色');
  for(const fn of f.handlers.submit)await fn({target:{id:'project-agent-form'},preventDefault(){}});
  assert.equal(f.calls.find(c=>c.payload).payload.continuationId,'work_1');
});


test('planning locks content controls while preserving the main scroll container and restores prior locks',async()=>{
  const f=fixture();f.api.show();await flush();
  const main=f.elements.get('main-panel'),editable={inert:false},locked={inert:true};main.children=[editable,locked];
  let resolve;f.engine.dirty=false;
  const post=f.calls.length;
  f.elements.get('project-agent-input').value='检查项目';
  // Stop the request at persistence so the busy state can be inspected.
  f.engine.dirty=true;f.engine.persistStateNow=()=>new Promise(r=>resolve=r);
  const request=f.handlers.submit[0]({target:{id:'project-agent-form'},preventDefault(){}});
  assert.equal(main.inert,undefined);assert.equal(editable.inert,true);assert.equal(locked.inert,true);
  resolve();await request;
  assert.equal(editable.inert,false);assert.equal(locked.inert,true);
  assert.ok(f.calls.length>post);
});

test('opening a prepared story task leaves chat history and the workspace unlocked until submit',async()=>{
  const f=fixture({history:[{input:'历史任务',content:'历史回答'}]});await flush();
  f.api.show('请创作书店故事，先预览');await flush();
  assert.equal(f.elements.get('project-agent-input').value,'请创作书店故事，先预览');
  assert.equal(f.engine.state.agentHistory.length,1);assert.equal(f.calls.filter(c=>c.payload).length,0);
  assert.equal(f.elements.get('main-panel').inert,undefined);
});


test('unsent chat and requirements drafts survive page changes while staying project-scoped',async()=>{
  const storage=new Map(),f=fixture({storage});f.api.show();await flush();
  const input=f.elements.get('project-agent-input');input.value='继续写书店故事';
  for(const fn of f.handlers.input)fn({target:input});
  const memory=f.elements.get('agent-memory-input');memory.value='尚未保存的服装要求';
  for(const fn of f.handlers.input)fn({target:memory});
  const next=fixture({page:'characters',storage});next.api.show();await flush();
  assert.equal(next.elements.get('project-agent-input').value,'继续写书店故事');
  assert.equal(next.elements.get('agent-memory-input').value,'尚未保存的服装要求');
  assert.equal(next.calls.filter(c=>c.payload).length,0);
  const other=fixture({storage,projectId:'other_project'});other.api.show();await flush();
  assert.equal(other.elements.get('project-agent-input').value,'');
});

test('a successful send clears its saved draft, while a failed request preserves it',async()=>{
  const storage=new Map(),f=fixture({storage});f.api.show();await flush();
  f.elements.get('project-agent-input').value='成功的任务';
  await f.handlers.submit[0]({target:{id:'project-agent-form'},preventDefault(){}});
  const reload=fixture({storage});reload.api.show();await flush();assert.equal(reload.elements.get('project-agent-input').value,'');
  reload.ui.post=async()=>{throw new Error('offline');};reload.elements.get('project-agent-input').value='失败后保留';
  await reload.handlers.submit[0]({target:{id:'project-agent-form'},preventDefault(){}});
  const retry=fixture({storage});retry.api.show();await flush();assert.equal(retry.elements.get('project-agent-input').value,'失败后保留');
});

test('a completed request cannot clear a newer draft written in another tab',async()=>{
  const storage=new Map(),first=fixture({storage});first.api.show();await flush();
  let release;first.engine.dirty=true;first.engine.persistStateNow=()=>new Promise(r=>release=r);
  first.elements.get('project-agent-input').value='原来的任务';
  const sending=first.handlers.submit[0]({target:{id:'project-agent-form'},preventDefault(){}});
  const other=fixture({storage});other.api.show();await flush();
  const editor=other.elements.get('project-agent-input');editor.value='另一个标签页的新草稿';
  for(const fn of other.handlers.input)fn({target:editor});
  release();await sending;
  const reload=fixture({storage});reload.api.show();await flush();assert.equal(reload.elements.get('project-agent-input').value,'另一个标签页的新草稿');
});

test('undo requires a preview and explicit confirmation with its revision',async()=>{
  const history=[{planId:'plan_1',status:'complete',undoAvailable:true,input:'改名字',content:'已执行',actions:[{type:'project.update',fields:{title:'New'}}]}];
  const f=fixture({history});f.api.show();await flush();
  f.ui.post=async(url,payload)=>{f.calls.push({url,payload});return url.includes('undo-preview')?
    {revision:12,preview:{target:'撤销',fields:[{key:'title',before:'New',after:'Old'}]},note:'只还原这些字段'}:
    {state:{...f.engine.state,agentHistory:[{...history[0],status:'undone',undoAvailable:false}]},message:'已撤销'};};
  await f.click({agentUndoPreview:'plan_1'});await flush();
  assert.match(f.elements.get('project-agent-content').innerHTML,/确认撤销这些修改/);
  assert.equal(f.calls.filter(c=>c.url?.endsWith('/api/agent/undo')).length,0);
  await f.click({agentUndo:'plan_1'});await flush();
  const call=f.calls.find(c=>c.url?.includes('/api/agent/undo?'));
  assert.equal(call.payload.revision,12);assert.equal(f.engine.state.agentHistory[0].status,'undone');
});
