const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

function boot(fetchImpl){
  const calls=[],timers=[];
  const engine={data:{project:{id:'project_a'}},hasActiveProject:true,dirty:false,revision:3,
    projectApi:p=>p+'?projectId='+engine.data.project.id,
    applyServerState(s){calls.push({state:s});this.revision=s._revision;},
    applyServerProgress(p){calls.push({progress:p});}};
  const context={window:{},fetch:fetchImpl,setInterval(fn){timers.push(fn);return timers.length;},clearInterval(id){calls.push({cleared:id});},encodeURIComponent,JSON};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/js/background_ui.js'),'utf8'),context);
  return {engine,calls,timers,window:context.window,api:context.window.MANJU_BACKGROUND};
}
const flush=()=>new Promise(resolve=>setImmediate(resolve));

test('background polls lightweight progress with the current revision',async()=>{
  const requests=[];
  const f=boot(async url=>{requests.push(url);return{ok:true,json:async()=>({projectId:'project_a',revision:3,runningJobs:{a:{step:2}}})};});
  f.api.connect(f.engine);await flush();
  assert.match(requests[0],/\/api\/render\/poll\?projectId=project_a&revision=3/);
  assert.equal(f.calls.filter(c=>c.state).length,0);
  assert.equal(f.calls[0].progress.runningJobs.a.step,2);
});

test('changed state is applied before its live progress',async()=>{
  const f=boot(async()=>({ok:true,json:async()=>({projectId:'project_a',revision:4,state:{_revision:4}})}));
  f.api.connect(f.engine);await flush();
  assert.deepEqual(f.calls.map(c=>Object.keys(c)[0]),['state','progress']);
});

test('poll response cannot overwrite edits or a save completed during the request',async()=>{
  for(const change of [e=>{e.dirty=true;},e=>{e.revision=4;},e=>{e.data.project.id='project_b';}]){
    let resolve;
    const f=boot(()=>new Promise(r=>{resolve=r;}));
    f.api.connect(f.engine);change(f.engine);
    resolve({ok:true,json:async()=>({projectId:'project_a',revision:5,state:{_revision:5}})});
    await flush();assert.equal(f.calls.length,0);
  }
});

test('reconnecting replaces the polling timer',async()=>{
  const f=boot(async()=>({ok:true,json:async()=>({revision:3,projectId:'project_a'})}));
  f.api.connect(f.engine);await flush();f.api.connect(f.engine);await flush();
  assert.equal(f.calls.filter(c=>c.cleared===1).length,1);
});

test('an in-flight queue poll cannot treat the current production task as another tab edit',async()=>{
  let resolve;
  const f=boot(()=>new Promise(r=>{resolve=r;}));
  f.api.connect(f.engine);
  f.window.MANJU_PRODUCTION={busy:true};
  resolve({ok:true,json:async()=>({projectId:'project_a',revision:4,state:{_revision:4,_editRevision:4}})});
  await flush();assert.equal(f.calls.length,0);
});
