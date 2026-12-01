"""Review/impact gates, durable stages and actual local media exports. No model/GPU calls."""
import copy
import base64
import hashlib
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import tempfile
import socket
import threading
import time
import unittest
from unittest.mock import Mock,patch
import zipfile

from PIL import Image

from backend import ai_service
from backend import delivery
from backend import media_runtime
from backend import media_store
from backend import production
from backend import production_quality as q
from backend import project_agent
from backend import render_queue
from backend import task_store
from backend import server
from backend.comfy_progress import ProgressObserver
from backend.project_store import ProjectStore, StateConflict
from backend.workspace_store import create_project, project_store, legacy_catalog


class StudioCase(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.base=Path(__file__).resolve().parent.parent;self.legacy=ProjectStore(self.root)
        self.id=create_project(self.root,{'title':'升级验收'})
        self.store=project_store(self.root,self.id,legacy_catalog(self.base)['project']['id'],self.legacy)
        image=media_store.owner_dir(self.root,self.id)/'portrait.png';Image.new('RGB',(32,32),'blue').save(image)
        self.image_url=media_store.url_for(self.id,image.name)
        state=self.store.load()
        state['production'].update(confirmed=True,episodes=[{'id':'ep1','number':1,'title':'雨夜','synopsis':'校园相遇','prepared':True,'assetIds':['a'],'videoIds':['v1','v2','v3'],'durationSeconds':15}])
        state['catalog']['characters']=[{'id':'a','name':'女主','prompt':'a young adult woman','code':'CHAR-1'}]
        state['items']['a']={'prompt':'a young adult woman','versions':[{'localUrl':self.image_url}],'activeIndex':0,'refs':[]}
        for i in range(1,4):
            id=f'v{i}';url,path=media_store.write(self.root,self.id,id+'.mp4',b'test-only-placeholder')
            state['catalog']['videos'].append({'id':id,'title':f'第{i}镜','code':f'S{i}','episodeId':'ep1','prompt':'<Picture 1> portrait, one action','duration':5,'dialogue':'你好。','defaultRefs':['a'],'defaultChainPrev':i>1})
            state['items'][id]={'prompt':'<Picture 1> portrait, one action','versions':[{'localUrl':url,'lastFrameUrl':self.image_url,'media':{'duration':5}}], 'activeIndex':0,'refs':[{'type':'asset','assetId':'a'}],'autoUsePrevLastFrame':i>1}
        self.store.save(state)
        ai_service.save_config(self.root,{'baseUrl':'https://example.invalid/v1','model':'test-only'})

    def tearDown(self):self.temp.cleanup()

    def update(self,**payload):return q.update(self.store,{'revision':self.store.load()['_revision'],**payload})['state']

    def plan(self,actions):
        with patch.object(ai_service,'complete',return_value=json.dumps({'content':'分阶段执行计划','actions':actions})):
            return project_agent.plan(self.root,self.store,{'input':'执行这些操作','revision':self.store.load()['_revision']})['result']['planId']

    def test_pending_asset_blocks_video_until_reviewed(self):
        self.update(action='review',cardId='a',status='pending')
        self.assertFalse(production.readiness(self.store.load(),'ep1')['ready'])
        self.update(action='review',cardId='a',status='approved',note='确认外观')
        self.assertTrue(production.readiness(self.store.load(),'ep1')['ready'])

    def test_reference_change_marks_transitive_dependents(self):
        state=self.store.load();item=state['items']['a']
        item['versions'].append({'localUrl':'/media/new.png','review':{'status':'approved'}});item['activeIndex']=1
        saved=self.store.save(state)
        for id in ['v1','v2','v3']:self.assertTrue(saved['items'][id]['needsReview'],id)
        saved=self.update(action='review',cardId='v1',status='approved')
        self.assertFalse(saved['items']['v1'].get('needsReview',False))
        self.assertTrue(saved['items']['v2']['needsReview'])

    def test_reference_binding_and_prompt_edits_mark_current_output(self):
        state=self.store.load();state['items']['v2']['prompt']='a new camera composition'
        saved=self.store.save(state);self.assertTrue(saved['items']['v2']['needsReview'])
        self.assertTrue(saved['items']['v3']['needsReview'])

    def test_legacy_approval_does_not_invalidate_identical_pixels(self):
        saved=self.update(action='review',cardId='a',status='approved')
        self.assertFalse(saved['items']['v1'].get('needsReview',False))

    def test_trim_marks_version_pending_and_changes_downstream(self):
        saved=self.update(action='trim',cardId='v1',**{'in':.5,'out':4})
        self.assertEqual(saved['items']['v1']['versions'][0]['trim'],{'in':.5,'out':4})
        self.assertEqual(q.review_status(q.active(saved['items']['v1'])),'pending')
        self.assertTrue(saved['items']['v2']['needsReview'])
        with self.assertRaises(ValueError):self.update(action='trim',cardId='v1',**{'in':4,'out':3})

    def test_variant_has_independent_versions_and_explicit_base(self):
        before=self.store.load()
        saved=self.update(action='variant',cardId='a',name='女主 · 雨中校服',prompt='same woman, wet school uniform')
        variant=saved['catalog']['characters'][-1]
        self.assertEqual(variant['baseAssetId'],'a')
        self.assertEqual(saved['items'][variant['id']]['versions'],[])
        self.assertEqual(saved['items']['a']['versions'],before['items']['a']['versions'])

    def test_review_rejects_stale_revision_and_foreign_card(self):
        with self.assertRaises(StateConflict):q.update(self.store,{'revision':0,'action':'review','cardId':'a','status':'approved'})
        with self.assertRaises(ValueError):self.update(action='review',cardId='foreign',status='approved')

    def test_blocked_queue_waits_and_unblocks_after_review(self):
        self.update(action='review',cardId='v1',status='pending')
        queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock())
        queue.enqueue(self.id,['v2'])
        self.assertFalse(queue.tick())
        self.assertEqual(queue.jobs(self.id)[0]['status'],'blocked')
        self.update(action='review',cardId='v1',status='approved')
        self.assertIsNone(queue.blocked_reason(queue.jobs(self.id)[0]))

    def test_telemetry_keeps_real_nodes_steps_and_elapsed(self):
        queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock());ids=queue.enqueue(self.id,['a'])['jobs']
        queue.progress(ids[0],node='18',nodeName='KSampler',step=3,steps=18,progressPct=12,startedAt=time.time()-4)
        row=queue.jobs(self.id)[0];self.assertEqual(row['step'],3);self.assertGreater(row['elapsedSeconds'],3)
        queue.update(ids[0],status='running');queue.mirror(self.id)
        self.assertEqual(self.store.load()['runningJobs']['a']['nodeName'],'KSampler')

    def test_node_transitions_advance_the_estimate_using_real_progress_events(self):
        queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock());id=queue.enqueue(self.id,['a'])['jobs'][0]
        row=queue.jobs(self.id)[0]
        with patch.object(render_queue,'ProgressObserver') as observer:
            queue.observe(row,{'comfyUrl':'http://example.invalid','graph':{'1':{'class_type':'Loader'},'2':{'class_type':'Sampler'},'3':{'class_type':'SaveImage'}}})
            callback=observer.call_args.args[2]
            with patch.object(render_queue.time,'monotonic',side_effect=[1,2,3,4,5,6]):
                callback({'type':'executing','data':{'node':'1'}})
                callback({'type':'executing','data':{'node':'2'}})
                callback({'type':'progress','data':{'node':'2','value':2,'max':4}})
        job=queue.jobs(self.id)[0];self.assertEqual(job['nodeName'],'Sampler');self.assertEqual(job['progressPct'],50)

    def test_pause_cannot_hide_an_uncertain_prior_execution(self):
        id=self.plan([{'type':'script.append','text':'不得重复'}]);record=task_store.read(self.store,'agent_'+id)
        record.update(status='executing',owner='old-process');task_store.write(self.store,'agent_'+id,record)
        result=project_agent.task_command(self.root,self.store,{'taskId':'agent_'+id,'action':'pause'},None)
        self.assertEqual(task_store.read(self.store,'agent_'+id)['status'],'uncertain')
        with self.assertRaises(ValueError):project_agent.task_command(self.root,self.store,{'taskId':'agent_'+id,'action':'resume'},None)
        self.assertNotIn('不得重复',self.store.load().get('script',''))

    def test_stalled_resume_preserves_original_prompt(self):
        queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock());id=queue.enqueue(self.id,['a'])['jobs'][0]
        queue.update(id,status='stalled',prompt_id='accepted-comfy-id')
        queue.command(self.id,'resume')
        row=queue.jobs(self.id)[0];self.assertEqual(row['prompt_id'],'accepted-comfy-id');self.assertEqual(row['status'],'running')

    def test_unknown_submission_is_not_silently_retried(self):
        queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock());id=queue.enqueue(self.id,['a'])['jobs'][0]
        queue.update(id,status='review')
        with self.assertRaises(ValueError):queue.command(self.id,'resume')
        with patch.object(queue,'reconcile',return_value=None):queue.command(self.id,'confirm-retry','a')
        self.assertEqual(queue.jobs(self.id)[0]['status'],'queued')

    def test_missing_remote_history_becomes_recoverable_without_resubmission(self):
        state=self.store.load();state['settings']['queueStallSeconds']=30;self.store.save(state)
        queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock());id=queue.enqueue(self.id,['a'])['jobs'][0]
        queue.update(id,status='running',prompt_id='keep-this-id',payload=json.dumps({'comfyUrl':'https://example.invalid'}))
        clock=[0]
        def monotonic():clock[0]+=15;return clock[0]
        response=Mock();response.json.return_value={}
        with patch.object(queue,'observe',return_value=Mock()),patch.object(render_queue.requests,'get',return_value=response),patch.object(render_queue.time,'monotonic',side_effect=monotonic),patch.object(render_queue.requests,'post') as post:
            queue.run_one(queue.jobs(self.id)[0])
        row=queue.jobs(self.id)[0];self.assertEqual(row['status'],'stalled');self.assertEqual(row['prompt_id'],'keep-this-id');post.assert_not_called()

    def test_archive_review_policy_defaults_to_pending_and_auto_checks_image(self):
        queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock());blob=io.BytesIO();Image.new('RGB',(32,32),'blue').save(blob,format='PNG')
        response=Mock(content=blob.getvalue())
        def archive():
            id=queue.enqueue(self.id,['a'])['jobs'][0];row=queue.jobs(self.id)[-1]
            with patch.object(render_queue.requests,'get',return_value=response):queue.archive(row,{'snapshot':{},'comfyUrl':'https://example.invalid'},{'filename':'result.png','type':'output'})
            return q.active(self.store.load()['items']['a'])
        self.assertEqual(archive()['review']['status'],'pending')
        self.update(action='mode',mode='auto')
        result=archive();self.assertEqual(result['review']['status'],'approved');self.assertEqual(result['review']['method'],'technical')

    def test_progress_observer_reads_a_real_local_websocket_frame(self):
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(1);events=[];received=threading.Event()
        def serve():
            conn,_=listener.accept()
            with conn:
                header=b''
                while b'\r\n\r\n' not in header:header+=conn.recv(4096)
                key=next(line.split(':',1)[1].strip() for line in header.decode().split('\r\n') if line.lower().startswith('sec-websocket-key:'))
                accept=base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
                conn.sendall(f'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n'.encode())
                message=json.dumps({'type':'progress','data':{'node':'18','value':2,'max':8}}).encode();conn.sendall(bytes([0x81,len(message)])+message+b'\x88\x00')
        def callback(event):
            events.append(event)
            if event.get('type')=='progress':received.set()
        thread=threading.Thread(target=serve,daemon=True);thread.start()
        observer=ProgressObserver(f'http://127.0.0.1:{listener.getsockname()[1]}','test-client',callback).start()
        try:self.assertTrue(received.wait(3));self.assertEqual(events[-1]['data']['value'],2)
        finally:observer.close();thread.join(3);observer.thread.join(3);listener.close()

    def test_http_review_and_delivery_are_project_scoped(self):
        queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock())
        with patch.multiple(server,DATA_DIR=self.root,STORE=self.legacy,RENDER_QUEUE=queue):
            http=server.ThreadingHTTPServer(('127.0.0.1',0),server.WorkbenchHandler)
            thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
            def request(method,path,payload=None,origin=None):
                conn=HTTPConnection('127.0.0.1',http.server_port)
                headers={'Content-Type':'application/json'}
                if origin:headers['Origin']=origin
                conn.request(method,path,json.dumps(payload) if payload else None,headers);response=conn.getresponse();body=response.read();status=response.status;conn.close();return status,body
            try:
                status,body=request('GET',f'/api/studio/status?projectId={self.id}');self.assertEqual(status,200);self.assertIn('quality',json.loads(body))
                payload={'action':'review','cardId':'a','status':'approved','revision':self.store.load()['_revision']}
                self.assertEqual(request('POST',f'/api/studio/update?projectId={self.id}',payload,'https://foreign.invalid')[0],403)
                self.assertEqual(request('POST',f'/api/studio/update?projectId={self.id}',payload)[0],200)
                self.assertEqual(request('GET',f'/api/delivery/file?projectId={self.id}&taskId=../../state')[0],400)
            finally:http.shutdown();http.server_close();thread.join()

    def test_agent_plan_survives_memory_reset_and_execution_is_idempotent(self):
        id=self.plan([{'type':'script.append','text':'新剧情'}])
        project_agent.PLANS.clear()
        result=project_agent.execute(self.root,self.store,{'planId':id},None)
        self.assertEqual(result['status'],'complete');project_agent.PLANS.clear()
        project_agent.execute(self.root,self.store,{'planId':id},None)
        self.assertEqual(self.store.load()['script'].count('新剧情'),1)

    def test_agent_stages_pause_resume_and_wait_for_generation(self):
        id=self.plan([{'type':'render.enqueue','cardIds':['a']},{'type':'script.append','text':'下一阶段'}])
        queue=Mock();queue.enqueue.return_value={'jobs':['j1'],'added':1};queue.jobs.return_value=[{'id':'j1','status':'running'}]
        result=project_agent.execute(self.root,self.store,{'planId':id},queue)
        self.assertEqual(result['status'],'waiting');self.assertNotIn('下一阶段',self.store.load().get('script',''))
        project_agent.task_command(self.root,self.store,{'taskId':'agent_'+id,'action':'pause'},queue)
        self.assertEqual(task_store.read(self.store,'agent_'+id)['status'],'paused')
        queue.jobs.return_value=[{'id':'j1','status':'complete'}]
        project_agent.PLANS.clear()
        result=project_agent.task_command(self.root,self.store,{'taskId':'agent_'+id,'action':'resume'},queue)
        self.assertEqual(result['status'],'complete');self.assertIn('下一阶段',self.store.load()['script'])
        queue.enqueue.assert_called_once()

    def test_checkpoint_reuses_only_matching_model_requests(self):
        id='job_checkpoint';task_store.write(self.store,id,{'status':'running'})
        production.TASK_CONTEXT.store=self.store;production.TASK_CONTEXT.id=id
        try:
            with patch.object(ai_service,'complete',return_value='cached answer') as complete:
                self.assertEqual(production._cached_complete(self.root,'summarize','same'),'cached answer')
                production._cached_complete(self.root,'summarize','same');self.assertEqual(complete.call_count,1)
                production._cached_complete(self.root,'summarize','changed');self.assertEqual(complete.call_count,2)
            record=task_store.read(self.store,id);record['pauseRequested']=True;task_store.write(self.store,id,record)
            with self.assertRaises(production.TaskPaused):production._cached_complete(self.root,'summarize','new')
        finally:production.TASK_CONTEXT.store=None;production.TASK_CONTEXT.id=None

    def test_pacing_flags_overlong_dialogue_and_dense_actions(self):
        result=q.pacing({'dialogue':'我现在有很多很多的话想要告诉你可是你为什么总是不愿意认真听我说完呢'*2,'duration':5,'summary':'先跑过去，然后转身，接着拿起伞，再把书包打开'})
        self.assertGreater(result['estimatedSpeechSeconds'],5);self.assertGreaterEqual(len(result['warnings']),2)

    def test_package_contains_media_and_source_but_no_service_config(self):
        folder=self.store.root/'source';folder.mkdir(exist_ok=True);(folder/'story.txt').write_text('校园故事',encoding='utf-8')
        target=self.root/'test.zip';delivery.package(self.root,self.store,self.store.load(),target)
        with zipfile.ZipFile(target) as archive:
            names=archive.namelist();self.assertIn('project.json',names);self.assertIn('source/story.txt',names)
            self.assertNotIn('ai-config.json',names)
            data=json.loads(archive.read('project.json'));self.assertTrue(data['items']['a']['versions'][0]['localUrl'].startswith('media/'))
            manifest=json.loads(archive.read('manifest.json'));self.assertEqual(len(manifest['files']),4)

    def test_subtitles_use_actual_trimmed_timeline(self):
        rows=delivery.selected(self.store.load(),'ep1');rows[0]['duration']=3.25
        text=delivery.subtitles(rows);self.assertIn('00:00:03,250 --> 00:00:08,250',text)

    def test_selected_export_rejects_pending_or_missing_shots(self):
        self.update(action='review',cardId='v1',status='pending')
        with self.assertRaises(ValueError):delivery.selected(self.store.load(),'ep1')

    def test_real_local_media_inspection_and_roughcut(self):
        folder=media_store.owner_dir(self.root,self.id);clip=folder/'synthetic.mp4'
        media_runtime.run(['-y','-f','lavfi','-i','color=c=blue:s=160x96:r=24','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','0.7','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',clip],timeout=30)
        media=media_runtime.inspect(clip,'video');self.assertGreater(media['duration'],.6);self.assertTrue(media['hasAudio'])
        width,height=server.extract_last_frame_png(clip,folder/'tail.png');self.assertEqual((width,height),(160,96))
        silent=folder/'silent.mp4';media_runtime.run(['-y','-i',clip,'-an','-c:v','copy',silent],timeout=30)
        info=media_runtime.inspect(silent,'video');self.assertFalse(info['hasAudio'])
        self.assertIn('blackIntervals',media_runtime.analyze(silent,info))
        state=self.store.load()
        for id in ['v1','v2','v3']:
            state['items'][id]['versions']=[{'localUrl':media_store.url_for(self.id,clip.name),'media':media,'review':{'status':'approved'}}]
        state=self.store.save(state)
        # New clips invalidate dependents until their new inputs are explicitly accepted.
        for id in ['v1','v2','v3']:self.update(action='review',cardId=id,status='approved')
        state=self.store.load();task=delivery.start(self.root,self.store,{'revision':state['_revision'],'kind':'roughcut','episodeId':'ep1'})
        for _ in range(600):
            result=delivery.status(self.store,task['taskId'])
            if result['status']!='running':break
            time.sleep(.05)
        self.assertEqual(result['status'],'complete',result)
        output=delivery.file(self.store,task['taskId']);self.assertGreater(media_runtime.inspect(output,'video')['duration'],1.8)
        self.assertTrue((output.parent/'subtitles.srt').is_file())


if __name__=='__main__':unittest.main()
