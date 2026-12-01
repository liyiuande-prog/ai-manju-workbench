const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');

// Small DOM fixture for module behavior; this does not replace browser layout QA.
function fixture(){
  const elements=new Map(),handlers={},calls=[],timers=[];
  class Element{
    constructor(id=''){this.id=id;this.value='';this.textContent='';this.open=false;this.checked=false;this.disabled=false;this.currentTime=0;this.duration=4;this.src='';this.listeners={};}
    set innerHTML(value){this.html=value;for(const match of value.matchAll(/<([a-z]+)[^>]*\bid="([^"]+)"[^>]*>/g)){const el=new Element(match[2]);elements.set(match[2],el);}}
    get innerHTML(){return this.html||'';}
    insertAdjacentHTML(_,value){for(const match of value.matchAll(/\bid="([^"]+)"/g))elements.set(match[1],new Element(match[1]));}
    addEventListener(type,fn){this.listeners[type]=fn;}
    showModal(){this.open=true;}
    close(){this.open=false;}
    pause(){this.paused=true;}
    play(){this.paused=false;return Promise.resolve();}
    load(){this.onloadedmetadata?.();}
  }
  const body=new Element('body'),tools=new Element('tools');
  const document={body,getElementById:id=>elements.get(id)||null,querySelector:selector=>selector==='.project-tools'?tools:null,
    addEventListener:(type,fn)=>(handlers[type]??=[]).push(fn)};
  const state={settings:{},production:{confirmed:true,episodes:[{id:'ep1',number:1,title:'校园',prepared:true,assetIds:['a'],videoIds:['v1','v2']} ]},items:{a:{versions:[{localUrl:'/media/a.png',review:{status:'pending'}}],activeIndex:0},v1:{versions:[{localUrl:'/media/v1.mp4',media:{duration:4},review:{status:'approved'}}],activeIndex:0},v2:{versions:[{localUrl:'/media/v2.mp4',media:{duration:4},review:{status:'approved'}}],activeIndex:0}},runningJobs:{},batchQueue:[]};
  const data={project:{id:'project_fixture',title:'验收'},characters:[{id:'a',name:'女主',prompt:'portrait',code:'A1'}],scenes:[],props:[],videos:[{id:'v1',title:'屋檐',code:'V1',episodeId:'ep1',duration:5},{id:'v2',title:'雨中',code:'V2',episodeId:'ep1',duration:5}]};
  const quality={reviewMode:'manual',items:[{id:'a',title:'女主',group:'characters',reviewStatus:'pending',needsReview:false,impactReasons:[]},...data.videos.map(c=>({id:c.id,title:c.title,group:'videos',reviewStatus:'approved',pacing:{duration:5,estimatedSpeechSeconds:1,warnings:[]}}))]};
  const engine={data,state,hasActiveProject:true,dirty:false,revision:3,getActiveVersion:item=>item.versions?.[item.activeIndex??0],projectApi:p=>p+'?projectId=project_fixture',applyServerState(){},acceptServerState(s){this.state=s;Object.assign(state,s);},persistStateNow:async()=>calls.push('save')};
  const ui={e:s=>String(s??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),api:async p=>p.includes('/api/studio/status')?{quality,jobs:[],tasks:[]}:state,
    post:async(p,payload)=>{calls.push({p,payload});return{state,quality};}};
  const context={window:{MANJU_PROJECT_AGENT:{show:input=>calls.push({agentInput:input})},MANJU_BACKGROUND:{enqueue:async ids=>{calls.push({ids});return{added:ids.length};},action:async(action,id)=>calls.push({action,id})}},document,location:{href:'http://localhost/storyboard.html?project=project_fixture&episode=ep1'},URL,console,setInterval(fn){timers.push(fn);},FormData:class{constructor(form){return Object.entries(form.values||{});}}};
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/js/studio_ui.js'),'utf8'),context);
  context.window.MANJU_STUDIO.init(engine,ui);
  async function click(dataset){const target={dataset,closest:()=>target,hasAttribute:name=>Object.hasOwn(dataset,name.replace(/^data-/,'').replace(/-([a-z])/g,(_,c)=>c.toUpperCase()))};for(const fn of handlers.click||[])await fn({target});}
  return{context,engine,state,data,quality,elements,calls,click,handlers,ui,timers};
}

test('stopping playback disables queued transitions and delayed autoplay',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('player');await f.click({studioPlay:''});
  const video=f.elements.get('studio-player'),metadata=video.onloadedmetadata,tick=video.ontimeupdate,ended=video.onended;
  await f.click({studioPlayerStop:''});
  video.currentTime=4;tick();ended();metadata();
  assert.equal(video.src,'/media/v1.mp4');assert.equal(video.paused,true);
});

test('affected selection respects the displayed episode',async()=>{
  const f=fixture();f.data.videos.push({id:'other',title:'另一集',episodeId:'ep2'});
  f.quality.items.find(r=>r.id==='v1').needsReview=true;
  f.quality.items.push({id:'other',title:'另一集',group:'videos',needsReview:true,reviewStatus:'approved'});
  await f.context.window.MANJU_STUDIO.show('review');await f.click({studioSelectAffected:''});await f.click({studioRegenerate:''});
  assert.deepEqual(Array.from(f.calls.find(c=>c.ids).ids),['v1']);
});

test('switching episode clears hidden review selections',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('review');
  for(const fn of f.handlers.change)await fn({target:{id:'',dataset:{studioCheck:'v1'},checked:true}});
  for(const fn of f.handlers.change)await fn({target:{id:'studio-episode',value:'ep2',dataset:{}}});
  assert.match(f.elements.get('studio-content').innerHTML,/已选择 0 项/);
});

test('trim submission carries the version shown when the form was rendered',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('pacing');
  const html=f.elements.get('studio-content').innerHTML;
  assert.match(html,/<form data-studio-trim="v1" data-version-url="\/media\/v1.mp4"/);
  for(const fn of f.handlers.submit)await fn({target:{dataset:{studioTrim:'v1',versionUrl:'/media/v1.mp4'},values:{in:'1',out:'3'}},preventDefault(){}});
  assert.equal(f.calls.find(c=>c.payload?.action==='trim').payload.versionUrl,'/media/v1.mp4');
});

test('a delayed refresh preserves text entered while the request was pending',async()=>{
  const f=fixture();let finish;f.ui.api=path=>path.includes('/api/studio/status')?new Promise(resolve=>{finish=resolve;}):Promise.resolve(f.state);
  const opening=f.context.window.MANJU_STUDIO.show('review','a');
  const note=f.elements.get('studio-review-note');note.value='正在填写的备注';
  for(const fn of f.handlers.input||[])fn({target:{closest:selector=>selector==='#studio-content'?{}:null}});
  finish({quality:f.quality,jobs:[],tasks:[]});await opening;
  assert.equal(f.elements.get('studio-review-note'),note);assert.equal(note.value,'正在填写的备注');
});

test('a late response cannot replace the result of a newer review operation',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('review','a');
  let finish;f.ui.api=path=>path.includes('/api/studio/status')?new Promise(resolve=>{finish=resolve;}):Promise.resolve(f.state);
  const refreshing=f.click({studioRefresh:''});
  f.ui.post=async()=>{f.engine.revision++;return{state:f.state,quality:{...f.quality,items:f.quality.items.map(r=>r.id==='a'?{...r,reviewStatus:'approved'}:r)}};};
  f.elements.get('studio-version-select').value='0';await f.click({studioReview:'approved'});
  finish({quality:f.quality,jobs:[],tasks:[]});await refreshing;
  assert.match(f.elements.get('studio-content').innerHTML,/女主<\/strong><small class="review-approved">已通过/);
});

test('review panel shows the current project and sends the selected version for approval',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('review','a');
  assert.match(f.elements.get('studio-content').innerHTML,/待审核/);
  f.elements.get('studio-version-select').value='0';f.elements.get('studio-review-note').value='外观通过';
  await f.click({studioReview:'approved'});
  const call=f.calls.find(c=>c.payload?.action==='review');assert.equal(call.payload.cardId,'a');assert.equal(call.payload.versionUrl,'/media/a.png');assert.equal(call.payload.revision,3);
});

test('historical review synchronizes status, analysis and notes without current-version impacts',async()=>{
  const f=fixture();f.state.items.a.versions=[{localUrl:'/media/old.png',review:{status:'needs_redo',note:'Old note'},analysisError:'Old analysis'},
    {localUrl:'/media/new.png',review:{status:'approved',note:'New note'},analysisError:'New analysis'}];
  f.state.items.a.activeIndex=1;f.state.items.a.needsReview=true;f.state.items.a.impactReasons=['Current impact only'];
  await f.context.window.MANJU_STUDIO.show('review','a');
  for(const fn of f.handlers.change)await fn({target:{id:'studio-version-select',value:'0',dataset:{}}});
  const html=f.elements.get('studio-content').innerHTML;
  assert.match(html,/需重做 · 历史版本/);assert.match(html,/Old analysis/);assert.match(html,/Old note/);
  assert.doesNotMatch(html,/New analysis|Current impact only/);
  f.elements.get('studio-version-select').value='0';await f.click({studioReview:'approved'});
  assert.equal(f.calls.find(c=>c.payload?.action==='review').payload.versionUrl,'/media/old.png');
  assert.equal(f.state.items.a.activeIndex,1);
});

test('review notes survive switching cards and sections and remain version specific',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('review','a');
  const note=f.elements.get('studio-review-note');note.value='Unsubmitted review note';note.closest=selector=>selector==='#studio-content'?{}:null;
  for(const fn of f.handlers.input)await fn({target:note});
  await f.click({studioInspect:'v1'});await f.click({studioSection:'tasks'});await f.click({studioSection:'review'});await f.click({studioInspect:'a'});
  assert.match(f.elements.get('studio-content').innerHTML,/Unsubmitted review note/);
});

test('trim and subtitle input survive section switches without being saved',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('pacing');
  const trim={dataset:{studioTrim:'v1',versionUrl:'/media/v1.mp4'},querySelector:s=>({value:s==='[name="in"]'?'0.8':'2.6'})};
  const subs={dataset:{studioSubtitles:'v1',versionUrl:'/media/v1.mp4'},querySelector:()=>({value:'Draft subtitle text'})};
  for(const form of [trim,subs])for(const fn of f.handlers.input)await fn({target:{closest:selector=>selector==='#studio-content'?{}:form}});
  await f.click({studioSection:'tasks'});await f.click({studioSection:'pacing'});
  const html=f.elements.get('studio-content').innerHTML;
  assert.match(html,/value="0.8"/);assert.match(html,/value="2.6"/);assert.match(html,/Draft subtitle text/);
  assert.equal(f.calls.filter(c=>c.payload).length,0);
});

test('failed review keeps the draft and successful review consumes it',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('review','a');
  const note=f.elements.get('studio-review-note');note.value='Keep until saved';note.closest=s=>s==='#studio-content'?{}:null;
  for(const fn of f.handlers.input)await fn({target:note});
  f.ui.post=async()=>{throw new Error('offline');};f.elements.get('studio-version-select').value='0';await f.click({studioReview:'approved'});
  await f.click({studioInspect:'a'});assert.match(f.elements.get('studio-content').innerHTML,/Keep until saved/);
  f.ui.post=async()=>({state:f.state,quality:f.quality});f.elements.get('studio-version-select').value='0';await f.click({studioReview:'approved'});
  assert.doesNotMatch(f.elements.get('studio-content').innerHTML,/Keep until saved/);
});

test('a successful review cannot clear newer notes typed while the request was pending',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('review','a');
  const note=f.elements.get('studio-review-note');note.value='Submitted note';note.closest=s=>s==='#studio-content'?{}:null;
  for(const fn of f.handlers.input)await fn({target:note});
  let finish;f.ui.post=()=>new Promise(r=>{finish=r;});f.elements.get('studio-version-select').value='0';const saving=f.click({studioReview:'approved'});
  note.value='Typed later';for(const fn of f.handlers.input)await fn({target:note});
  finish({state:f.state,quality:f.quality});await saving;
  assert.match(f.elements.get('studio-content').innerHTML,/Typed later/);
});

test('episode player advances at the selected trim endpoint',async()=>{
  const f=fixture();f.state.items.v1.versions[0].trim={in:.5,out:3};await f.context.window.MANJU_STUDIO.show('player');
  await f.click({studioPlay:''});const video=f.elements.get('studio-player');assert.equal(video.src,'/media/v1.mp4');assert.equal(video.currentTime,.5);
  video.currentTime=3;video.ontimeupdate();assert.equal(video.src,'/media/v2.mp4');assert.equal(video.currentTime,0);
});

test('seam review loops the preceding tail and following opening',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('player');await f.click({studioPlaymode:'seam'});await f.click({studioPlay:''});
  const video=f.elements.get('studio-player');assert.equal(video.src,'/media/v1.mp4');assert.equal(video.currentTime,2);
  video.currentTime=4;video.ontimeupdate();assert.equal(video.src,'/media/v2.mp4');assert.equal(video.currentTime,0);
  video.currentTime=2;video.ontimeupdate();assert.equal(video.src,'/media/v1.mp4');assert.equal(video.currentTime,2);
});

test('roughcut export starts a project-scoped background job with the selected episode',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('delivery');await f.click({studioDelivery:'roughcut'});
  const call=f.calls.find(c=>c.p?.includes('/api/delivery/start'));assert.match(call.p,/projectId=project_fixture/);assert.equal(call.payload.episodeId,'ep1');assert.equal(call.payload.revision,3);
});

test('export shows every returned blocker and escapes its text',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('delivery');
  f.ui.post=async()=>{const error=new Error('Three shots blocked');error.issues=[{code:'V1',title:'<unsafe>',reason:'Missing'},{code:'V2',title:'Second',reason:'Pending'},{code:'V3',title:'Third',reason:'Bad trim'}];throw error;};
  await f.click({studioDelivery:'roughcut'});
  const html=f.elements.get('studio-content').innerHTML;
  assert.match(html,/V1/);assert.match(html,/V2/);assert.match(html,/V3/);assert.match(html,/&lt;unsafe/);assert.doesNotMatch(html,/<unsafe>/);
});

test('a reused export gives clear feedback and rapid clicks start only one request',async()=>{
  const f=fixture();await f.context.window.MANJU_STUDIO.show('delivery');let finish,count=0;
  f.ui.post=()=>{count++;return new Promise(r=>{finish=r;});};const pending=f.click({studioDelivery:'roughcut'});
  await f.click({studioDelivery:'roughcut'});assert.equal(count,1);finish({taskId:'delivery_one',reused:true});await pending;
  assert.match(f.elements.get('studio-feedback').textContent,/已有导出任务/);
});

test('director panel shows specific conflicts and prepares a scoped Agent task without sending it',async()=>{
  const f=fixture();f.quality.direction={shots:[{id:'v1',code:'V1',title:'屋檐',episodeId:'ep1',directorNote:'表现决定',shotSize:'近景',performance:'视线看向对方',editSeconds:2.5,findings:[{severity:'error',message:'切镜与续拍冲突'}]}],longContinuousRuns:[]};
  await f.context.window.MANJU_STUDIO.show('direction');
  assert.match(f.elements.get('studio-content').innerHTML,/切镜与续拍冲突/);
  assert.match(f.elements.get('studio-content').innerHTML,/建议成片使用 2.5 秒/);
  await f.click({studioDirectorAgent:''});
  const call=f.calls.find(c=>c.agentInput);assert.match(call.agentInput,/ep1/);assert.match(call.agentInput,/read.video/);assert.match(call.agentInput,/v1、v2/);
  assert.equal(f.elements.get('studio-dialog').open,false);
  assert.equal(f.calls.some(c=>c.p?.includes('/api/agent/plan')),false);
});

test('episode preparation exposes the saved dramatic outline before expanding video prompts',()=>{
  const f=fixture();f.context.document.body.dataset={page:'episode'};f.context.window.location=f.context.location;
  const ep=f.state.production.episodes[0];ep.prepared=false;ep.durationSeconds=35;ep.directionDraft={plan:{directorAssessment:{intent:'决定是否离开',relationships:'旅客与售票员',issues:['结尾需要反应'],beats:[{id:'b1',sourceText:'青年摇头',purpose:'做出决定',action:'收票',reaction:'对方等待',change:'不走了'}],ending:'摇头后切出'},shotPlan:[{title:'收票',shotSize:'手部特写',directorNote:'用动作表达决定',performance:'先停手再收票',dialogue:'',editSeconds:1.5,chainPrevious:false}]}};
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/js/production_ui.js'),'utf8'),f.context);
  f.context.window.MANJU_PRODUCTION.connect(f.engine,{...f.ui,heading:()=>'',empty:()=>'',arrow:'',spark:''});
  const panel={innerHTML:''};f.context.window.MANJU_PRODUCTION.render(panel,'episode');
  assert.match(panel.innerHTML,/青年摇头/);assert.match(panel.innerHTML,/用动作表达决定/);assert.match(panel.innerHTML,/建议成片约 1.5 秒/);assert.match(panel.innerHTML,/采用方案并展开分镜提示词/);
  assert.equal(f.state.production.episodes[0].prepared,false);
});

function productionFixture(requestedEpisode=null,setup=()=>{},pageName='storyboard'){
  const f=fixture();setup(f);
  f.context.document.body.dataset={page:pageName};
  f.context.window.location={href:`http://localhost/${pageName}.html?project=project_fixture`+(requestedEpisode?`&episode=${requestedEpisode}`:'')};
  f.context.window.history={replaceState:(_state,_title,url)=>{f.context.window.location.href=url;f.calls.push({replaceUrl:url});}};
  f.engine.renderVideoCardHtml=c=>`<article data-current-video="${c.id}">${c.title}</article>`;
  f.engine.showToast=(message,type)=>f.calls.push({message,type});
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/js/production_ui.js'),'utf8'),f.context);
  f.context.window.MANJU_PRODUCTION.connect(f.engine,{...f.ui,heading:(_eyebrow,title,subtitle,actions='')=>`<h2>${title}</h2><p>${subtitle}</p>${actions}`,empty:(title,text,action='')=>`<h3>${title}</h3>${text}${action}`,arrow:'',spark:''});
  f.panel={innerHTML:'',querySelector:()=>null};
  f.render=()=>{f.context.window.MANJU_PRODUCTION.render(f.panel,'videos');return f.panel.innerHTML;};
  return f;
}

test('production start and failure acknowledge their own revisions before another attempt',async()=>{
  const f=productionFixture('ep1',f=>{f.state.production.episodes[0].prepared=false;},'episode');
  const accepted=[];
  f.engine.persistStateNow=async()=>{};
  f.engine.acceptServerState=s=>accepted.push(s._revision);
  f.engine.renderMainContent=()=>f.context.window.MANJU_PRODUCTION.render(f.panel,'episode');
  f.context.document.querySelectorAll=()=>[];f.context.document.body.classList={add(){}};
  f.context.window.addEventListener=()=>{};f.context.sessionStorage={getItem:()=>null};
  f.context.window.MANJU_PRODUCTION.connect(f.engine,{...f.ui,heading:()=>'',empty:()=>'',
    post:async()=>({jobId:'job_local',state:{...f.state,_revision:11}}),
    api:async()=>({status:'error',message:'本次读取超时',state:{...f.state,_revision:12}})});
  f.context.window.MANJU_PRODUCTION.init();
  const target={closest:selector=>selector==='[data-plan-direction]'?{}:null};
  for(const handler of f.handlers.click||[])await handler({target});
  assert.deepEqual(accepted,[11,12]);
  assert.match(f.panel.innerHTML,/本次读取超时/);
});

test('first video navigation selects the sole episode and preserves it in the URL',()=>{
  const f=productionFixture(null,f=>{f.state.items.a.versions[0].review.status='approved';});
  const html=f.render();
  assert.match(html,/data-current-video="v1"/);assert.doesNotMatch(html,/先完成本集素材准备/);
  assert.equal(new URL(f.context.window.location.href).searchParams.get('episode'),'ep1');
  assert.equal(f.context.window.MANJU_PRODUCTION.canGenerate(f.data.videos[0]),true);
});

test('pending references allow viewing existing videos while generation stays gated',()=>{
  const f=productionFixture();const html=f.render();
  assert.match(html,/data-current-video="v1"/);assert.match(html,/已有视频可以查看/);
  assert.match(html,/data-generate-episode disabled/);
  assert.equal(f.context.window.MANJU_PRODUCTION.canGenerate(f.data.videos[0]),false);
});

test('multiple episodes without an episode parameter show choices instead of a preparation error',()=>{
  const f=productionFixture(null,f=>{f.state.production.episodes.push({id:'ep2',number:2,title:'重逢',prepared:false,assetIds:[],videoIds:[]});});
  const html=f.render();assert.match(html,/选择要创作的一集/);
  assert.match(html,/storyboard.html\?project=project_fixture&episode=ep1/);
  assert.match(html,/episode.html\?project=project_fixture&episode=ep2/);
  assert.doesNotMatch(html,/data-current-video=/);assert.equal(f.calls.some(c=>c.replaceUrl),false);
});

test('an explicitly invalid episode never silently falls back to another episode',()=>{
  const f=productionFixture('missing');const html=f.render();
  assert.match(html,/未找到指定集数/);assert.doesNotMatch(html,/data-current-video=/);
  assert.equal(new URL(f.context.window.location.href).searchParams.get('episode'),'missing');
});

test('an explicit episode scopes the shot list and offers an episode switcher',()=>{
  const f=productionFixture('ep2',f=>{
    f.state.items.a.versions[0].review.status='approved';
    f.state.production.episodes.push({id:'ep2',number:2,title:'重逢',prepared:true,assetIds:['a'],videoIds:['v3']});
    f.data.videos.push({id:'v3',title:'第2集镜头',code:'V3',episodeId:'ep2',duration:5});
  });
  const html=f.render();assert.match(html,/data-current-video="v3"/);assert.doesNotMatch(html,/data-current-video="v1"/);
  assert.match(html,/id="video-episode-select"/);assert.match(html,/value="ep2" selected/);
});

test('an explicit legacy approval remains eligible for generation',()=>{
  const f=productionFixture(null,f=>{f.state.items.a.versions[0].review={status:'legacy'};});
  f.render();assert.equal(f.context.window.MANJU_PRODUCTION.canGenerate(f.data.videos[0]),true);
});

test('legacy projects can browse videos without episode metadata',()=>{
  const f=productionFixture(null,f=>{f.state.production=null;});
  assert.match(f.render(),/data-current-video="v1"/);
});

test('an episode with no shots links directly to its own preparation page',()=>{
  const f=productionFixture(null,f=>{f.data.videos=[];f.state.production.episodes[0].videoIds=[];});
  const html=f.render();assert.match(html,/本集尚未建立分镜/);
  assert.match(html,/episode.html\?project=project_fixture&episode=ep1/);
});

function storyFixture(){
  const f=productionFixture(null,f=>{f.state.script='';f.state.storySections={settings:'',outline:''};f.state.production.episodes=[];},'import');
  f.context.document.querySelectorAll=()=>[];f.context.document.body.classList={add(){}};
  f.context.window.addEventListener=()=>{};f.context.sessionStorage={getItem:()=>null};
  f.engine.scheduleSaveState=()=>f.calls.push({scheduled:true});
  f.engine.renderMainContent=()=>f.context.window.MANJU_PRODUCTION.render(f.panel,'import');
  f.context.window.MANJU_PROJECT_AGENT.show=task=>f.calls.push({storyTask:task});
  f.context.window.MANJU_PROJECT_AGENT.ask=async()=>{throw new Error('Story entry must not send automatically');};
  f.context.window.MANJU_PRODUCTION.init();
  f.source=()=>{f.engine.renderMainContent();return f.panel.innerHTML;};
  f.storyClick=async dataset=>{
    const t={dataset,hasAttribute:name=>Object.hasOwn(dataset,name.replace(/^data-/,'').replace(/-([a-z])/g,(_,c)=>c.toUpperCase())),closest(selector){return selector.split(',').some(s=>s==='button'||(/^\[data-[a-z-]+\]$/.test(s)&&this.hasAttribute(s.slice(1,-1))))?this:null;}};
    for(const fn of f.handlers.click||[])await fn({target:t});
  };
  f.type=async(id,value)=>{for(const fn of f.handlers.input||[])await fn({target:{id,value}});};
  return f;
}

test('story creation page shows only the script body editor and auto-saves edits',async()=>{
  const f=storyFixture();
  const html=f.source();
  assert.doesNotMatch(html,/role="tablist"/);
  assert.doesNotMatch(html,/data-story-tab/);
  assert.doesNotMatch(html,/故事设定/);
  assert.doesNotMatch(html,/分集大纲/);
  assert.doesNotMatch(html,/data-story-example/);
  assert.doesNotMatch(html,/data-story-download/);
  assert.doesNotMatch(html,/查看示例|下载示例/);
  assert.match(html,/<h3>剧本正文<\/h3>/);
  await f.type('source-text','场1：剧本正文');
  assert.equal(f.state.script,'场1：剧本正文');
  assert.match(f.source(),/>场1：剧本正文<\/textarea>/);
  assert.equal(f.calls.filter(c=>c.scheduled).length,1);
});

test('story creation prepares an editable Agent draft without sending or saving',async()=>{
  const f=storyFixture();await f.type('story-idea','写一个温暖的书店故事，共3集');await f.storyClick({storyAgent:''});
  const task=f.calls.find(c=>c.storyTask)?.storyTask;
  assert.match(task,/温暖的书店故事/);assert.doesNotMatch(task,/示例|参考文件|story.update|read.template/);assert.match(task,/剧本正文/);assert.match(task,/预览/);
  assert.equal(f.calls.filter(c=>c.payload).length,0);assert.equal(f.calls.includes('save'),false);
  assert.equal(f.state.script,'');
});

test('interrupted production task stops polling without triggering a reload loop',async()=>{
  const assigned=[];
  const f=productionFixture(null,f=>{
    f.state.productionTask={id:'job_dead',action:'direction',episodeId:'ep1'};
  },'episodes');
  f.context.window.location.assign=url=>assigned.push(url);
  f.context.setTimeout=fn=>fn();
  f.context.document.querySelectorAll=()=>[];
  f.context.document.body.classList={add(){}};
  f.context.window.addEventListener=()=>{};
  f.context.sessionStorage={getItem:()=>null};
  f.engine.renderMainContent=()=>f.context.window.MANJU_PRODUCTION.render(f.panel,'episodes');
  f.context.window.MANJU_PRODUCTION.connect(f.engine,{...f.ui,heading:()=>'',empty:()=>'',api:async()=>({status:'interrupted',message:'服务重启中断了任务，可从已完成的模型请求检查点继续'})});
  f.context.window.MANJU_PRODUCTION.init();
  await new Promise(r=>setImmediate(r));
  assert.deepEqual(assigned,[]);
  assert.equal(f.state.productionTask,null);
  assert.match(f.panel.innerHTML,/服务重启中断了任务/);
  assert.match(f.panel.innerHTML,/data-studio-open="tasks"/);
});

test('episodes page supports appending continuation text or adding a manual episode',async()=>{
  const posts=[];
  const f=productionFixture(null,f=>{
    f.state.production.episodes=[{id:'ep1',number:1,title:'初遇',synopsis:'第一集',durationSeconds:60,prepared:true,assetIds:[],videoIds:['v1']}];
  },'episodes');
  f.context.document.querySelectorAll=()=>[];
  f.context.document.body.classList={add(){}};
  f.context.window.addEventListener=()=>{};
  f.context.sessionStorage={getItem:()=>null};
  f.engine.acceptServerState=next=>{Object.assign(f.state,next);};
  f.engine.renderMainContent=()=>f.context.window.MANJU_PRODUCTION.render(f.panel,'episodes');
  f.context.window.MANJU_PRODUCTION.connect(f.engine,{...f.ui,heading:(a,b,c,d)=>String(d||''),empty:()=>'',post:async(url,body)=>{
    posts.push({url,body});
    if(url.includes('/append-episode'))return {ok:true,episode:{id:'ep2',number:2,title:body.title},state:{...f.state,production:{...f.state.production,episodes:[...f.state.production.episodes,{id:'ep2',number:2,title:body.title,synopsis:body.synopsis||'第二集',durationSeconds:body.durationSeconds,prepared:false,assetIds:[],videoIds:[]}]}}};
    return {ok:true,jobId:'job_append'};
  },api:async()=>({status:'running',message:'分析中'})});
  f.context.window.MANJU_PRODUCTION.init();
  const click=async dataset=>{
    const t={dataset,hasAttribute:n=>Object.hasOwn(dataset,n.replace(/^data-/,'').replace(/-([a-z])/g,(_,c)=>c.toUpperCase())),closest(sel){return sel.split(',').some(s=>/^\[data-[a-z-]+\]$/.test(s)&&this.hasAttribute(s.slice(1,-1)))?this:null;}};
    for(const fn of f.handlers.click||[])await fn({target:t});
  };
  const type=async(id,value)=>{for(const fn of f.handlers.input||[])await fn({target:{id,value}});};

  f.engine.renderMainContent();
  assert.match(f.panel.innerHTML,/data-toggle-append-episode/);
  await click({toggleAppendEpisode:''});
  assert.match(f.panel.innerHTML,/id="append-episode-panel"/);
  await click({appendMode:'manual'});
  await type('append-manual-title','续集二');
  await type('append-episode-text','第二集完整正文');
  await click({submitAppendManual:''});
  assert.equal(posts.length,1);
  assert.match(posts[0].url,/\/api\/production\/append-episode/);
  assert.equal(posts[0].body.title,'续集二');
  assert.equal(f.state.production.episodes.length,2);
});

function workspaceEntryFixture(pageName,href){
  const handlers={},calls=[],elements=new Map(['delete-project-dialog','main-panel','project-title','btn-save-project','btn-project-backups','btn-export-project'].map(id=>[id,{addEventListener(){},classList:{add(){}}}]));
  const document={body:{dataset:{page:pageName},insertAdjacentHTML(){}},title:'',getElementById:id=>elements.get(id)||null,querySelector:()=>null,querySelectorAll:()=>[],addEventListener:(type,fn)=>(handlers[type]??=[]).push(fn)};
  const window={location:{href,assign(url){this.href=url;calls.push({navigate:url});}},history:{replaceState(_s,_t,url){window.location.href=url;}},MANJU_SETTINGS:{init(){}},MANJU_PROJECT_AGENT:{init(){},show(){calls.push({agentOpened:true});}},MANJU_STUDIO:{init(){}},MANJU_PRODUCTION:{init(){},connect(){},busy:false}};
  const engine={data:{project:{id:'project_fixture',title:'测试'},characters:[],scenes:[],props:[],videos:[]},state:{settings:{globalRatio:'16:9'},runningJobs:{},batchQueue:[]},hasActiveProject:pageName!=='projects',escapeHtml:v=>String(v??''),renderMainContent(){},persistStateNow:async()=>calls.push({save:true}),showToast(){}};
  const context={window,document,URL,console,FormData:class{constructor(form){return Object.entries(form.values);}},fetch:async(path,options)=>({ok:true,json:async()=>path==='/api/projects'?(options?.method==='POST'?{projectId:'project_new'}:{projects:[]}):{presets:[]}})};
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/js/workspace.js'),'utf8'),context);
  window.MANJU_WORKSPACE.connect(engine);window.MANJU_WORKSPACE.init();
  return {window,calls,handlers};
}

test('successful project creation opens the project Agent on the destination page once',async()=>{
  const home=workspaceEntryFixture('projects','http://localhost/');
  const form={id:'create-project-form',values:{title:'新的故事'},querySelector:()=>({disabled:false})};
  for(const fn of home.handlers.submit)await fn({target:form,preventDefault(){}});
  const target=home.calls.find(c=>c.navigate).navigate;
  assert.equal(new URL(target).searchParams.get('project'),'project_new');assert.equal(new URL(target).searchParams.get('assistant'),'1');
  const destination=workspaceEntryFixture('import',target);
  assert.equal(destination.calls.filter(c=>c.agentOpened).length,1);
  assert.equal(new URL(destination.window.location.href).searchParams.has('assistant'),false);
  const reload=workspaceEntryFixture('import',destination.window.location.href);
  assert.equal(reload.calls.filter(c=>c.agentOpened).length,0);
});

test('subtitle calibration uses original clip time and saves against the displayed version',async()=>{
  const f=fixture();
  f.state.items.v1.versions[0].trim={in:1,out:3};
  f.state.items.v1.versions[0].subtitleCues=[{start:.5,end:2,text:'实际对白'}];
  await f.context.window.MANJU_STUDIO.show('pacing','v1');
  const html=f.elements.get('studio-content').innerHTML;
  assert.match(html,/字幕时间校准/);
  assert.match(html,/00:00:00,500 --&gt; 00:00:02,000|00:00:00,500 --> 00:00:02,000/);
  assert.match(html,/data-version-url="\/media\/v1.mp4"/);
  const form={dataset:{studioSubtitles:'v1',versionUrl:'/media/v1.mp4'},values:{srt:'1\n00:00:00,500 --> 00:00:02,000\n实际对白'}};
  for(const fn of f.handlers.submit)await fn({target:form,preventDefault(){}});
  const saved=f.calls.find(c=>c.payload?.action==='subtitles');
  assert.equal(saved.payload.versionUrl,'/media/v1.mp4');
  assert.equal(saved.payload.cardId,'v1');
  assert.match(saved.payload.srt,/实际对白/);
});

test('importing a per-clip SRT loads the editor without saving prematurely',async()=>{
  const f=fixture(),textarea={value:''},input={dataset:{},value:'selected',files:[{size:100,text:async()=> '1\n00:00:01,000 --> 00:00:02,000\n你好'}],
    hasAttribute:name=>name==='data-studio-subtitle-file',closest:()=>({querySelector:()=>textarea})};
  for(const fn of f.handlers.change)await fn({target:input});
  assert.match(textarea.value,/00:00:01,000/);
  assert.equal(f.calls.filter(c=>c.payload).length,0);
  assert.equal(input.value,'');
});
