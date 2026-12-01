const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');

function fixture(){
  const handlers={},elements=new Map(),calls=[];
  class Element{
    constructor(){this.open=false;this.textContent='';}
    set innerHTML(value){this.html=value;for(const match of value.matchAll(/\bid="([^"]+)"/g))elements.set(match[1],new Element());}
    get innerHTML(){return this.html||'';}
    insertAdjacentHTML(_,value){this.innerHTML=value;}
    showModal(){this.open=true;}
  }
  const config={profiles:[{id:'p1',name:'First',model:'model-1',baseUrl:'https://example.invalid/v1',hasKey:true},{id:'p2',name:'Second',model:'model-2',baseUrl:'https://second.invalid/v1',hasKey:false}],defaults:{agent:'p1',image:'builtin-image',video:'builtin-video'},workflows:[],comfyUrl:'http://127.0.0.1:8188',comfyConfigured:true};
  const document={body:new Element(),getElementById:id=>elements.get(id),addEventListener:(name,fn)=>(handlers[name]??=[]).push(fn)};
  const ui={e:v=>String(v??'').replaceAll('&','&amp;').replaceAll('"','&quot;').replaceAll('<','&lt;'),api:async()=>structuredClone(config),post:async(p,payload)=>{calls.push({p,payload});return structuredClone(config);}};
  const context={window:{dispatchEvent:e=>calls.push({event:e.type})},document,Event:class{constructor(type){this.type=type;}}};
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/js/workspace_settings.js'),'utf8'),context);
  context.window.MANJU_SETTINGS.init({hasActiveProject:false},ui);
  const target=dataset=>({dataset,disabled:false,type:'text',hasAttribute:name=>Object.hasOwn(dataset,name.replace(/^data-/,'').replace(/-([a-z])/g,(_,c)=>c.toUpperCase()))});
  async function click(dataset){const t=target(dataset);t.closest=()=>t;for(const fn of handlers.click||[])await fn({target:t});}
  async function input(field,value){const t=target({profileField:field});t.value=value;for(const fn of handlers.input||[])await fn({target:t});}
  return{config,ui,calls,click,input,elements,context,open:()=>context.window.MANJU_SETTINGS.open(),html:()=>context.window.MANJU_SETTINGS.render()};
}

test('chosen Responses protocol is included in connection tests and saves',async()=>{
  const f=fixture();await f.open();await f.click({settingsSection:'providers'});
  await f.input('apiType','responses');
  assert.match(f.html(),/value="responses" selected/);
  await f.click({providerTest:''});
  assert.equal(f.calls[0].payload.apiType,'responses');
  await f.click({saveWorkspaceSettings:''});
  assert.equal(f.calls.find(c=>c.p==='/api/ai/config').payload.profiles[0].apiType,'responses');
});

test('settings saved response cannot replace edits typed while saving',async()=>{
  const f=fixture();await f.open();await f.click({settingsSection:'providers'});await f.input('name','Submitted');
  let finish;f.ui.post=async(p,payload)=>{f.calls.push({p,payload});return new Promise(r=>{finish=r;});};
  const save=f.click({saveWorkspaceSettings:''});await f.input('name','Typed later');
  const result=structuredClone(f.config);result.profiles[0].name='Submitted';finish(result);await save;
  assert.match(f.html(),/value="Typed later"/);assert.match(f.elements.get('settings-feedback').textContent,/未保存/);
  assert.equal(f.calls[0].payload.profiles[0].name,'Submitted');
});

test('settings navigation cannot start a second concurrent save',async()=>{
  const f=fixture();await f.open();let finish;let count=0;
  f.ui.post=()=>{count++;return new Promise(r=>{finish=r;});};
  const save=f.click({saveWorkspaceSettings:''});await f.click({settingsSection:'providers'});await f.click({saveWorkspaceSettings:''});
  assert.equal(count,1);finish(structuredClone(f.config));await save;
});

test('a successful save clears only the submitted key and retains newer key input',async()=>{
  const f=fixture();await f.open();await f.click({settingsSection:'providers'});await f.input('apiKey','fixture-key-one');
  let finish;f.ui.post=()=>new Promise(r=>{finish=r;});const save=f.click({saveWorkspaceSettings:''});
  await f.input('apiKey','fixture-key-two');finish(structuredClone(f.config));await save;
  assert.match(f.html(),/value="fixture-key-two"/);
});

test('removing a profile during save is preserved and reopening retains the draft',async()=>{
  const f=fixture();await f.open();await f.click({settingsSection:'providers'});let finish;f.ui.post=()=>new Promise(r=>{finish=r;});
  const save=f.click({saveWorkspaceSettings:''});await f.click({profileRemove:''});finish(structuredClone(f.config));await save;
  await f.open();assert.doesNotMatch(f.html(),/data-profile-select="p1"/);
});

test('failed settings save keeps pending edits and permits a retry',async()=>{
  const f=fixture();await f.open();await f.click({settingsSection:'providers'});await f.input('name','Retained after failure');
  f.ui.post=async()=>{throw new Error('offline');};await f.click({saveWorkspaceSettings:''});
  assert.match(f.html(),/Retained after failure/);
  let retried=false;f.ui.post=async()=>{retried=true;return structuredClone(f.config);};await f.click({saveWorkspaceSettings:''});assert.equal(retried,true);
});

test('a saved key is consumed even when other settings were edited during the request',async()=>{
  const f=fixture();await f.open();await f.click({settingsSection:'providers'});await f.input('apiKey','fixture-key-sent');
  let finish;f.ui.post=()=>new Promise(r=>{finish=r;});const pending=f.click({saveWorkspaceSettings:''});
  await f.input('name','Pending name');finish(structuredClone(f.config));await pending;
  assert.doesNotMatch(f.html(),/fixture-key-sent/);assert.match(f.html(),/Pending name/);
});

test('a model list response for a previous profile does not populate the current editor',async()=>{
  const f=fixture();await f.open();await f.click({settingsSection:'providers'});let finish;f.ui.post=()=>new Promise(r=>{finish=r;});
  const request=f.click({providerModels:''});await f.click({profileSelect:'p2'});finish({models:['first-model-only']});await request;
  assert.doesNotMatch(f.elements.get('provider-model-list').innerHTML,/first-model-only/);
});
