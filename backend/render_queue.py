"""Durable, single-GPU generation queue. Restarts reconnect accepted Comfy prompts."""
from datetime import datetime,timezone
from contextlib import contextmanager
from pathlib import Path
import json
import sqlite3
import subprocess
import threading
import time
import uuid
import re
import requests

from . import media_store
from . import production
from . import model_config
from . import ai_service
from . import production_quality as quality
from . import media_runtime
from .comfy_progress import ProgressObserver
from .project_store import StateConflict
from .workspace_store import project_store, legacy_catalog, legacy_project_id, list_projects


class GenerationFailed(ValueError):
    """ComfyUI explicitly finished unsuccessfully; a user retry may render again."""


class RenderQueue:
    def __init__(self,root,base,legacy_store,extract_frame,poll_seconds=2):
        self.root,self.base,self.legacy_store,self.extract_frame=root,base,legacy_store,extract_frame
        self.poll_seconds=poll_seconds
        self.stop_event=threading.Event()
        root.mkdir(parents=True,exist_ok=True)
        self.db_path=root/'render-tasks.sqlite3'
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,project_id TEXT,card_id TEXT,kind TEXT,status TEXT,prompt_id TEXT,client_id TEXT,payload TEXT,result TEXT,error TEXT,created REAL,updated REAL)')
            db.execute('CREATE TABLE IF NOT EXISTS telemetry(job_id TEXT PRIMARY KEY,data TEXT)')

    @contextmanager
    def db(self):
        connection=sqlite3.connect(self.db_path,timeout=20)
        connection.row_factory=sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def store(self,id):return project_store(self.root,id,legacy_project_id(self.base),self.legacy_store)

    def jobs(self,id,brief=False,active_only=False):
        columns = 'jobs.*' if not brief else 'jobs.id,jobs.project_id,jobs.card_id,jobs.kind,jobs.status,jobs.prompt_id,jobs.client_id,jobs.error,jobs.created,jobs.updated'
        active = " AND status NOT IN ('complete','cancelled')" if active_only else ''
        with self.db() as db:
            rows=db.execute('SELECT '+columns+',telemetry.data AS telemetry FROM jobs LEFT JOIN telemetry ON telemetry.job_id=jobs.id WHERE project_id=?'+active+' ORDER BY created',(id,)).fetchall()
        result=[]
        for row in rows:
            value=dict(row);value.update(json.loads(value.pop('telemetry') or '{}'))
            end=value['updated'] if value['status'] in ('complete','cancelled','error','stalled','review') else time.time()
            value['elapsedSeconds']=round(max(0,end-value.get('startedAt',value['created'])),1)
            result.append(value)
        return result

    def progress(self,id,**data):
        with self.db() as db:
            row=db.execute('SELECT data FROM telemetry WHERE job_id=?',(id,)).fetchone()
            value=json.loads(row[0]) if row else {};value.update(data)
            db.execute('INSERT OR REPLACE INTO telemetry VALUES(?,?)',(id,json.dumps(value,ensure_ascii=False)))

    def update(self,id,**fields):
        fields['updated']=time.time()
        with self.db() as db:db.execute('UPDATE jobs SET '+','.join(key+'=?' for key in fields)+' WHERE id=?',list(fields.values())+[id])

    def transition(self,id,expected,**fields):
        """Claim a phase only if cancellation has not already changed its status."""
        fields['updated']=time.time()
        with self.db() as db:
            return bool(db.execute('UPDATE jobs SET '+','.join(key+'=?' for key in fields)+' WHERE id=? AND status=?',
                                   list(fields.values())+[id,expected]).rowcount)

    def runtime(self,project_id):
        """Small live view; sampling progress never needs a full project write."""
        rows=self.jobs(project_id,brief=True,active_only=True)
        return {
            'batchQueue':[{'cardId':r['card_id'],'kind':r['kind'],'failed':r['status'] in ('error','review','stalled'),'jobId':r['id'],'status':r['status'],'error':r.get('error')} for r in rows if r['status'] in ('queued','error','review','stalled','blocked')],
            'runningJobs':{r['card_id']:{'promptId':r['prompt_id'] or 'pending','clientId':r['client_id'],'kind':r['kind'],'startedAt':r.get('startedAt',r['created'])*1000,'progressPct':r.get('progressPct',0),'node':r.get('node'),'nodeName':r.get('nodeName'),'step':r.get('step'),'steps':r.get('steps'),'queuePosition':r.get('queuePosition'),'elapsedSeconds':r.get('elapsedSeconds'),'statusText':r.get('statusText') or {'preparing':'正在准备参考素材','submitting':'正在提交工作流','running':'ComfyUI 正在生成，关闭网页也会继续','archiving':'正在归档结果'}.get(r['status'],r['status']),'ownerId':'server','fromBatch':True,'jobId':r['id']} for r in rows if r['status'] in ('preparing','submitting','running','archiving')}
        }

    def mirror(self,project_id):
        with self.legacy_store.workspace_lock:
            store=self.store(project_id);state=store.load()
            state['queueEngine']='server'
            state.update(self.runtime(project_id))
            store.save(state,background=True)

    def enqueue(self,project_id,card_ids):
        with self.legacy_store.workspace_lock:
            store=self.store(project_id);state=store.load();catalog=state.get('catalog') or legacy_catalog(self.base)
            cards={c['id']:(group,c) for group in ('characters','scenes','props','videos') for c in catalog[group]}
            if not isinstance(card_ids,list) or not 1<=len(card_ids)<=500:raise ValueError('请选择1–500项素材或镜头')
            created=[]
            with self.db() as db:
                for cid in card_ids:
                    if cid not in cards:raise ValueError('排队项不属于当前项目')
                    group,card=cards[cid]
                    if group=='videos':
                        from .director import ensure_compatible, previous_shot
                        ensure_compatible(card,state.get('items',{}).get(cid),previous_shot(catalog,card))
                    if group=='videos' and state.get('production'):
                        ep=production.episode(state,card.get('episodeId'))
                        if not state['production'].get('confirmed') or not ep.get('prepared'):raise ValueError('请先完成本集分镜准备')
                    exists=db.execute("SELECT id FROM jobs WHERE project_id=? AND card_id=? AND status NOT IN ('complete','cancelled')",(project_id,cid)).fetchone()
                    if exists:continue
                    id='render_'+uuid.uuid4().hex;now=time.time()
                    db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(id,project_id,cid,'video' if group=='videos' else 'image','queued',None,id,'{}',None,None,now,now));created.append(id)
            state['queuePaused']=False;store.save(state,background=True)
            self.mirror(project_id)
            return {'added':len(created),'jobs':created}

    def command(self,project_id,action,card_id=None):
        with self.legacy_store.workspace_lock:
            store=self.store(project_id);state=store.load()
            if action=='pause':state['queuePaused']=True
            elif action in ('resume','retry'):
                state['queuePaused']=False
                with self.db() as db:
                    # Unknown submissions must be reconciled, never silently duplicated.
                    if db.execute("SELECT id FROM jobs WHERE project_id=? AND status='review'",(project_id,)).fetchone():raise ValueError('存在未确认提交，请先在任务记录中核对 ComfyUI，再选择确认重试')
                    # Accepted prompts resume tracking/archival. Only an explicit
                    # generation failure permits a fresh render on user retry.
                    for row in self.jobs(project_id,brief=True):
                        if row['status']!='error':continue
                        fresh=row.get('retryMode')=='generate'
                        status='running' if row['prompt_id'] and not fresh else 'queued'
                        db.execute('UPDATE jobs SET status=?,prompt_id=?,client_id=?,error=NULL WHERE id=?',
                                   (status,None if fresh else row['prompt_id'],
                                    'render_'+uuid.uuid4().hex if fresh else row['client_id'],row['id']))
                    db.execute("UPDATE jobs SET status=CASE WHEN prompt_id IS NULL THEN 'review' ELSE 'running' END,error=NULL WHERE project_id=? AND status='stalled'",(project_id,))
            elif action in ('reconcile','confirm-retry'):
                rows=[r for r in self.jobs(project_id) if r['status'] in ('review','stalled') and (not card_id or r['card_id']==card_id)]
                for row in rows:
                    found=self.reconcile(row)
                    if found:self.update(row['id'],status='running',prompt_id=found,error=None)
                    elif action=='confirm-retry':self.update(row['id'],status='queued',prompt_id=None,payload='{}',error=None)
                    else:raise ValueError('未找到此任务，请核对 ComfyUI 后再选择确认重试')
                state['queuePaused']=False
            elif action in ('clear','remove'):
                with self.db() as db:db.execute("UPDATE jobs SET status='cancelled' WHERE project_id=? AND status IN ('queued','error','review','stalled','blocked')"+(' AND card_id=?' if action=='remove' else ''),[project_id]+([card_id] if action=='remove' else []))
            elif action=='move':
                rows=[r for r in self.jobs(project_id) if r['status']=='queued'];index=next((i for i,r in enumerate(rows) if r['card_id']==card_id),-1)
                if index>0:
                    a,b=rows[index-1],rows[index]
                    self.update(a['id'],created=b['created']);self.update(b['id'],created=a['created'])
            elif action=='cancel':
                rows=[r for r in self.jobs(project_id) if r['status'] in ('preparing','running','submitting','archiving') and (not card_id or r['card_id']==card_id)]
                if any(r['status']=='submitting' and not r['prompt_id'] for r in rows):
                    raise ValueError('工作流正在提交，尚未返回任务标识，请稍后再次取消；当前继续追踪，避免遗留未确认任务')
                for row in rows:
                    if row['status']=='preparing':
                        if self.transition(row['id'],'preparing',status='cancelled'):continue
                        raise ValueError('任务已进入提交阶段，请稍后再次取消')
                    payload=json.loads(row['payload']);url=payload.get('comfyUrl',state.get('settings',{}).get('comfyUrl','http://127.0.0.1:8188'))
                    if row['prompt_id']:
                        response=requests.get(url+'/queue',timeout=8);response.raise_for_status();queue=response.json()
                        endpoint='/interrupt' if any(q[1]==row['prompt_id'] for q in queue.get('queue_running',[])) else '/queue'
                        kwargs={} if endpoint=='/interrupt' else {'json':{'delete':[row['prompt_id']]}}
                        response=requests.post(url+endpoint,timeout=8,**kwargs);response.raise_for_status()
                    with self.db() as db:
                        db.execute("UPDATE jobs SET status='cancelled',updated=? WHERE id=? AND status NOT IN ('complete','cancelled')",(time.time(),row['id']))
                state['queuePaused']=True
            else:raise ValueError('未知队列操作')
            store.save(state,background=True);self.mirror(project_id)
            return {'ok':True}

    @staticmethod
    def active(item):
        versions=(item or {}).get('versions',[])
        if not versions:return None
        index=item.get('activeIndex',len(versions)-1)
        return versions[index] if 0<=index<len(versions) else versions[-1]

    def upload(self,url,local):
        path=media_store.resolve(self.root,local)
        if not path.is_file():raise ValueError('参考素材文件缺失，请重新生成或导入')
        with path.open('rb') as file:
            response=requests.post(url+'/upload/image',files={'image':(path.name,file,'image/png')},data={'type':'input','overwrite':'true'},timeout=(10,120));response.raise_for_status()
        data=response.json()
        if not data.get('name'):raise ValueError('ComfyUI 未返回参考图名称')
        return (data.get('subfolder','').strip('/')+'/' if data.get('subfolder') else '')+data['name']

    def prepare(self,row):
        store=self.store(row['project_id']);state=store.load();catalog=state.get('catalog') or legacy_catalog(self.base)
        cards={c['id']:c for group in ('characters','scenes','props','videos') for c in catalog[group]}
        card=cards[row['card_id']];item=state.get('items',{}).get(row['card_id'],{})
        if not item.get('prompt'):item={**item,'prompt':card.get('prompt','')}
        if row['kind']=='video':
            from .director import ensure_compatible, previous_shot
            ensure_compatible(card,item,previous_shot(catalog,card))
        config = ai_service._read(self.root)
        url=config.get('comfyUrl') or state.get('settings',{}).get('comfyUrl','http://127.0.0.1:8188').rstrip('/')
        payload={'comfyUrl':url,'references':[],'pins':[],'previous':None,'previousFrame':None,'catalog':catalog,'items':state.get('items',{}),'settings':state.get('settings',{}),'cardId':row['card_id']}
        payload['items']={**payload['items'],row['card_id']:item}
        payload['inputFingerprint']=quality.fingerprint(state,row['card_id'])
        if row['kind']=='video':
            if not production.readiness(state,card.get('episodeId'))['ready']:raise ValueError('本集素材尚未完成')
            refs=item.get('refs', [{'type':'asset','assetId':id} for id in card.get('defaultRefs',[])])
            if len(refs)>9:raise ValueError('参考图最多9张')
            numbers=[int(n) for n in re.findall(r'<Picture\s+(\d+)>',item['prompt'],re.I)]
            if any(n<1 or n>len(refs) for n in numbers):raise ValueError('提示词与参考图槽位不一致')
            for index,ref in enumerate(refs):
                version=self.active(state.get('items',{}).get((ref or {}).get('assetId'))) if (ref or {}).get('type')=='asset' else ref
                if not version or not version.get('localUrl'):raise ValueError(f'参考图 Picture {index+1} 未就绪')
                if (ref or {}).get('type')=='asset' and not quality.usable(state.get('items',{}).get(ref.get('assetId'),{})):
                    raise ValueError(f'参考图 Picture {index+1} 需要审核通过')
                payload['references'].append(self.upload(url,version['localUrl']))
                payload['pins'].append({'slot':index+1,'localUrl':version['localUrl'],'assetId':ref.get('assetId'),'versionCreatedAt':version.get('createdAt')})
            videos=[v for v in catalog['videos'] if v.get('episodeId')==card.get('episodeId')]
            index=next(i for i,v in enumerate(videos) if v['id']==card['id'])
            if index>0 and item.get('autoUsePrevLastFrame',card.get('defaultChainPrev',False)):
                previous=videos[index-1];version=self.active(state.get('items',{}).get(previous['id']))
                if not version:raise ValueError('上一镜尚未完成，队列已暂停')
                if not quality.usable(state.get('items',{}).get(previous['id'],{})):raise ValueError('上一镜需要审核通过，才能使用其尾帧')
                last=version.get('lastFrameUrl')
                trim=version.get('trim')
                if trim:
                    last=media_runtime.selected_tail(self.root,row['project_id'],previous['id'],version,self.extract_frame)
                if not last:
                    video=media_store.resolve(self.root,version['localUrl']);name='lastframe_'+video.stem+'.png'
                    folder=media_store.owner_dir(self.root,row['project_id']);self.extract_frame(video,folder/name);last=media_store.url_for(row['project_id'],name)
                payload['previousFrame']=self.upload(url,last)
                payload['previous']={'id':previous['id'],'code':previous['code'],'localUrl':version['localUrl'],'lastFrameUrl':last}
        selected = model_config.resolve(self.root, row['kind'])
        if selected:
            built = model_config.build(selected, item, payload['references'], payload['previousFrame'], payload['settings'])
            built['snapshot'].update(references=payload['pins'], previousVideo=payload['previous'])
            return {'comfyUrl':url,'inputFingerprint':payload['inputFingerprint'], **built}
        result=subprocess.run(['node',str(self.base/'tools/workflow_bridge.cjs')],input=json.dumps(payload,ensure_ascii=False),capture_output=True,text=True,encoding='utf-8',timeout=30,cwd=self.base)
        if result.returncode:raise ValueError('工作流构建失败：'+result.stderr.splitlines()[0][:180])
        graph=json.loads(result.stdout)
        return {'comfyUrl':url,'inputFingerprint':payload['inputFingerprint'],**graph}

    def blocked_reason(self,row):
        state=self.store(row['project_id']).load()
        cards=quality.catalog(state)
        if row['card_id'] not in cards:return '素材已移出项目目录'
        if row['kind']!='video':return None
        group,card=cards[row['card_id']]
        if not production.readiness(state,card.get('episodeId'))['ready']:return '本集参考图尚未全部审核通过'
        for id in quality.dependencies(state,row['card_id']):
            if not quality.usable(state.get('items',{}).get(id,{})):return '等待依赖素材或上一镜审核通过'
        if state.get('settings',{}).get('reviewMode','manual')=='manual':
            siblings=[c for c in state['catalog']['videos'] if c.get('episodeId')==card.get('episodeId')]
            index=next(i for i,c in enumerate(siblings) if c['id']==row['card_id'])
            if index and not quality.usable(state.get('items',{}).get(siblings[index-1]['id'],{})):return '逐镜审核：请先审核上一镜'
        return None

    def reconcile(self,row):
        payload=json.loads(row['payload']);url=payload.get('comfyUrl','http://127.0.0.1:8188')
        queue=requests.get(url+'/queue',timeout=8).json()
        for q in queue.get('queue_running',[])+queue.get('queue_pending',[]):
            if len(q)>3 and (q[3] or {}).get('client_id')==row['client_id']:return q[1]
        history=requests.get(url+'/history?max_items=100',timeout=15).json()
        for id,record in history.items():
            prompt=record.get('prompt',[])
            if len(prompt)>3 and (prompt[3] or {}).get('client_id')==row['client_id']:return id
        return None

    def run_one(self,row):
        id,project_id=row['id'],row['project_id']
        observer=None
        try:
            if row['status']=='queued' and not row.get('prompt_id'):
                if not self.transition(id,'queued',status='preparing'):return
                self.mirror(project_id)
                payload=self.prepare(row)
                if not self.transition(id,'preparing',payload=json.dumps(payload,ensure_ascii=False),status='submitting'):return
                self.mirror(project_id)
                self.progress(id,startedAt=time.time(),lastEventAt=time.time(),statusText='正在向 ComfyUI 提交任务')
                observer=self.observe(row,payload)
                response=requests.post(payload['comfyUrl']+'/prompt',json={'prompt':payload['graph'],'client_id':row['client_id']},timeout=(10,60))
                if not response.ok:raise ValueError('ComfyUI 拒绝工作流，请检查节点与模型')
                prompt_id=response.json().get('prompt_id')
                if not prompt_id:raise ValueError('ComfyUI 未返回任务标识')
                self.update(id,status='running',prompt_id=prompt_id);self.mirror(project_id)
            else:
                payload=json.loads(row['payload']);prompt_id=row['prompt_id']
                if not prompt_id:
                    prompt_id=self.reconcile(row)
                    if not prompt_id:
                        if self.transition(id,row['status'],status='review',error='提交状态待核对；确认 ComfyUI 没有此任务后，清除此项再重新排队'):self.pause_error(project_id)
                        return
                if not self.transition(id,row['status'],status='running',prompt_id=prompt_id):return
                self.mirror(project_id)
                self.progress(id,lastEventAt=time.time())
                observer=self.observe(row,payload)
            last_seen=time.monotonic();last_queue_check=0
            stall_limit=max(30,float(self.store(project_id).load().get('settings',{}).get('queueStallSeconds',1800)))
            while not self.stop_event.is_set():
                current=next(r for r in self.jobs(project_id,brief=True) if r['id']==id)
                if current['status']=='cancelled':return
                try:
                    response=requests.get(payload['comfyUrl']+'/history/'+prompt_id,timeout=(8,30));response.raise_for_status();record=response.json().get(prompt_id)
                except requests.RequestException:
                    if time.monotonic()-last_seen>min(stall_limit,180):
                        if self.transition(id,'running',status='stalled',error='连接中断；任务可能仍在 ComfyUI 执行。恢复连接后继续追踪，不会重复提交'):self.pause_error(project_id)
                        return
                    self.stop_event.wait(self.poll_seconds);continue
                if time.monotonic()-last_queue_check>5:
                    last_queue_check=time.monotonic()
                    try:
                        q=requests.get(payload['comfyUrl']+'/queue',timeout=(5,8)).json()
                        pending=q.get('queue_pending',[]);running=q.get('queue_running',[])
                        position=next((i+1 for i,r in enumerate(pending) if r[1]==prompt_id),0)
                        known=position or any(r[1]==prompt_id for r in running)
                        if known:last_seen=time.monotonic()
                        self.progress(id,queuePosition=position,statusText=f'ComfyUI 排队第 {position} 位' if position else 'ComfyUI 正在执行，节点进度以实时事件为准')
                    except (requests.RequestException,ValueError,KeyError,IndexError):pass
                if not record and time.monotonic()-last_seen>stall_limit:
                    if self.transition(id,'running',status='stalled',error='长时间未找到任务历史或队列记录，请核对 ComfyUI 后恢复追踪'):self.pause_error(project_id)
                    return
                if time.monotonic()-last_seen<=stall_limit:
                    with self.db() as db:metric=db.execute('SELECT data FROM telemetry WHERE job_id=?',(id,)).fetchone()
                    observed=json.loads(metric[0]) if metric else {}
                    if observed.get('lastEventAt') and time.time()-observed['lastEventAt']>stall_limit and not observed.get('queuePosition'):
                        if self.transition(id,'running',status='stalled',error='执行长时间未报告节点活动，已暂停追踪；核对 ComfyUI 后恢复，保留原任务标识'):self.pause_error(project_id)
                        return
                if record:
                    if record.get('status',{}).get('status_str')=='error':raise GenerationFailed('ComfyUI 生成失败，请查看节点执行信息后重试')
                    output=record.get('outputs',{}).get(payload.get('outputNode') or ('34' if row['kind']=='video' else '20'),{})
                    files=output.get('images') or output.get('videos') or output.get('gifs') or []
                    if files:
                        if not self.transition(id,'running',status='archiving'):return
                        self.mirror(project_id)
                        self.archive(row,payload,files[0]);return
                    if record.get('status',{}).get('completed'):raise GenerationFailed('任务完成但没有媒体输出')
                self.stop_event.wait(self.poll_seconds)
        except Exception as exc:
            with self.db() as db:current=db.execute('SELECT status FROM jobs WHERE id=?',(id,)).fetchone()
            if not current or current['status']=='cancelled':return
            if current['status']=='submitting':
                changed=self.transition(id,current['status'],status='review',error='请求结果不确定，先核对 ComfyUI 任务记录，避免重复生成')
            else:
                self.progress(id,retryMode='generate' if isinstance(exc,GenerationFailed) else 'track')
                message='结果归档失败，重试将继续读取原任务，不会重新生成' if current and current['status']=='archiving' else '任务处理失败，请检查本地服务'
                changed=self.transition(id,current['status'],status='error',error=str(exc) if isinstance(exc,ValueError) else message)
            if changed:self.pause_error(project_id)
        finally:
            if observer:observer.close()

    def observe(self,row,payload):
        done=set();last=[0.0];current=[''];graph=payload.get('graph',{})
        def callback(event):
            if 'observerConnected' in event:return
            data=event.get('data') or {};kind=event.get('type');node=str(data.get('node') or data.get('node_id') or '')
            if kind=='executing':
                if current[0] and current[0]!=node:done.add(current[0])
                current[0]=node
            if kind=='execution_cached':done.update(map(str,data.get('nodes',[])))
            if kind=='executed' and node:done.add(node)
            if kind not in ('executing','progress','executed','execution_cached'):return
            maximum=data.get('max',0);value=data.get('value',0)
            fraction=value/maximum if maximum else 0
            percent=round(min(95,100*(len(done)+fraction)/max(1,len(graph))),1)
            if time.monotonic()-last[0]<0.8 and kind=='progress':return
            last[0]=time.monotonic()
            name=graph.get(node,{}).get('class_type',node)
            self.progress(row['id'],node=node,nodeName=name,step=value,steps=maximum,progressPct=percent,progressKind='node-estimate',lastEventAt=time.time(),statusText=f'{name}'+(f' · {value}/{maximum} 步' if maximum else ''))
        return ProgressObserver(payload['comfyUrl'],row['client_id'],callback).start()

    def archive(self,row,payload,file):
        response=requests.get(payload['comfyUrl']+'/view',params=file,timeout=(10,300));response.raise_for_status()
        if not response.content:raise ValueError('生成结果为空')
        ext=Path(file['filename']).suffix or ('.mp4' if row['kind']=='video' else '.png')
        name=row['id']+ext
        url,path=media_store.write(self.root,row['project_id'],name,response.content)
        version={'jobId':row['id'],'localUrl':url,'comfyFile':file,'createdAt':datetime.now(timezone.utc).isoformat(),'snapshot':payload.get('snapshot'),'ratio':(payload.get('snapshot') or {}).get('ratio','16:9'),'meta':'后台生成 · '+row['kind']}
        version['review']={'status':'pending','method':'manual','at':quality.now()}
        try:
            version['media']=media_runtime.inspect(path,row['kind'])
            if row['kind']=='video':version['analysis']=media_runtime.analyze(path,version['media'])
        except (ValueError,OSError,subprocess.TimeoutExpired) as exc:
            version['analysisError']=str(exc) if isinstance(exc,ValueError) else '媒体检测未完成，请人工审核'
        if row['kind']=='video':
            name='lastframe_'+row['id']+'.png';target=path.parent/name
            try:self.extract_frame(path,target);version['lastFrameUrl']=media_store.url_for(row['project_id'],name)
            except Exception:version['lastFrameError']='尾帧提取失败，请检查 PyAV 环境'
        with self.legacy_store.workspace_lock:
            with self.db() as db:current=db.execute('SELECT status FROM jobs WHERE id=?',(row['id'],)).fetchone()
            if current and current['status']=='cancelled':return
            store=self.store(row['project_id']);state=store.load();item=state.setdefault('items',{}).setdefault(row['card_id'],{'versions':[]})
            stale=bool(payload.get('inputFingerprint') and payload['inputFingerprint']!=quality.fingerprint(state,row['card_id']))
            if state.get('settings',{}).get('reviewMode','manual')=='auto' and version.get('media') and not version.get('analysisError') and not stale:
                black=sum(b['duration'] for b in version.get('analysis',{}).get('blackIntervals',[]))
                valid=not (version.get('media',{}).get('duration') and black>version['media']['duration']*0.8)
                version['review']={'status':'approved' if valid else 'needs_redo','method':'technical','at':quality.now(),'note':'仅文件解码、时长与黑场检查；人脸、接戏和剧情仍需人工判断'}
            item.pop('needsReview',None);item.pop('impactReasons',None)
            if stale:item.update(needsReview=True,impactReasons=['生成期间输入发生变化，请复核此结果'])
            if not any(v.get('jobId')==row['id'] for v in item.setdefault('versions',[])):item['versions'].append(version);item['activeIndex']=len(item['versions'])-1;item['lastError']=None
            store.save(state,background=True)
            self.progress(row['id'],progressPct=100,statusText='媒体已归档，等待审核' if version['review']['status']=='pending' else '媒体已归档')
            self.update(row['id'],status='complete',result=json.dumps(version,ensure_ascii=False));self.mirror(row['project_id'])

    def pause_error(self,project_id):
        try:
            store=self.store(project_id);state=store.load();state['queuePaused']=True;store.save(state,background=True);self.mirror(project_id)
        except (ValueError,StateConflict):pass

    def tick(self):
        with self.db() as db:rows=[dict(r) for r in db.execute("SELECT * FROM jobs WHERE status IN ('queued','blocked','running','submitting','archiving','preparing') ORDER BY CASE WHEN status='queued' THEN 1 ELSE 0 END,created")]
        for row in rows:
            try:
                state=self.store(row['project_id']).load()
                if row['card_id'] not in quality.catalog(state):
                    self.update(row['id'],status='cancelled',error='素材已移出当前项目目录');self.mirror(row['project_id']);continue
                if row['status'] in ('queued','blocked') and state.get('queuePaused'):continue
                if row['status'] in ('queued','blocked'):
                    reason=self.blocked_reason(row)
                    if reason:
                        if row['status']!='blocked' or row.get('error')!=reason:self.update(row['id'],status='blocked',error=reason);self.mirror(row['project_id'])
                        continue
                    if row['status']=='blocked':self.update(row['id'],status='queued',error=None);row['status']='queued'
                if row['status']=='preparing':self.update(row['id'],status='queued');row['status']='queued'
                self.run_one(row);return True
            except (ValueError,StateConflict):self.update(row['id'],status='cancelled')
        return False

    def start(self):
        for project in list_projects(self.root,self.base,self.legacy_store):
            try:
                state=self.store(project['id']).load()
                if state.get('queueEngine')=='server':continue
                with self.db() as db:
                    for cid,job in state.get('runningJobs',{}).items():
                        id='render_'+uuid.uuid4().hex;known=job.get('promptId') not in (None,'pending')
                        payload={'comfyUrl':job.get('comfyUrl',state.get('settings',{}).get('comfyUrl','http://127.0.0.1:8188')),'snapshot':job.get('snapshot')}
                        db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(id,project['id'],cid,job.get('kind','image'),'running' if known else 'review',job.get('promptId') if known else None,job.get('clientId',id),json.dumps(payload,ensure_ascii=False),None,None,time.time(),time.time()))
                if state.get('batchQueue'):self.enqueue(project['id'],[q['cardId'] for q in state['batchQueue']])
                if state.get('runningJobs') or state.get('batchQueue'):self.mirror(project['id'])
            except (ValueError,StateConflict):continue
        def loop():
            while not self.stop_event.is_set():
                try:worked=self.tick()
                except Exception:worked=False
                if not worked:self.stop_event.wait(1)
        threading.Thread(target=loop,name='manju-render-worker',daemon=True).start()
