(function(){
  "use strict";
  window.MANJU_BACKGROUND_ENABLED=true;
  let E,polling=false,acting=false,timer=null;
  async function request(path,payload){
    const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    const result=await response.json();if(!response.ok)throw new Error(result.error || '后台任务操作失败');return result;
  }
  async function refresh(){
    if(!E || !E.hasActiveProject || polling || acting || E.dirty || window.MANJU_PROJECT_AGENT?.busy || window.MANJU_PRODUCTION?.busy)return;
    polling=true;
    const projectId=E.data.project.id,revision=E.revision;
    try{
      const path=E.projectApi('/api/render/poll');
      const response=await fetch(path+(path.includes('?')?'&':'?')+'revision='+encodeURIComponent(revision),{cache:'no-store'}),result=await response.json();
      if(!response.ok || E.dirty || E.data.project.id!==projectId || E.revision!==revision || window.MANJU_PROJECT_AGENT?.busy || window.MANJU_PRODUCTION?.busy)return;
      if(result.state)E.applyServerState(result.state);
      E.applyServerProgress?.(result);
    }catch{}finally{polling=false;}
  }
  window.MANJU_BACKGROUND={
    connect(engine){E=engine;if(timer!==null)clearInterval(timer);timer=setInterval(refresh,1800);refresh();},
    async enqueue(ids){
      if(!E?.hasActiveProject){E?.showToast('请先选择项目','error');return;}
      if(acting)return;acting=true;
      try{if(E.dirty)await E.persistStateNow();const result=await request('/api/render/enqueue',{projectId:E.data.project.id,cardIds:ids});E.showToast(`已加入后台队列 ${result.added} 项，关闭网页也会继续`,'success');return result;}
      catch(error){E.showToast(error.message,'error');return null;}finally{acting=false;await refresh();}
    },
    async action(action,cardId){
      if(acting)return;acting=true;
      try{if(E.dirty)await E.persistStateNow();return await request('/api/render/command',{projectId:E.data.project.id,action,cardId});}
      catch(error){E.showToast(error.message,'error');}finally{acting=false;await refresh();}
    }
  };
})();
