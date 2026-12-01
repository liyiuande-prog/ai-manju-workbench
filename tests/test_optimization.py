"""Failure recovery, lightweight polling and version-bound subtitle timing."""
import json
from http.client import HTTPConnection
import threading
import unittest
from unittest.mock import Mock, patch

import test_studio_upgrade as fixtures
from backend import delivery
from backend import media_runtime
from backend import production_quality as quality
from backend import render_queue
from backend import server
from backend import subtitle_timing
from backend import workspace_store
from backend.project_store import StateConflict


class OptimizationCase(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.StudioCase()
        self.fixture.setUp()
        for key in ('root','base','legacy','id','store'):
            setattr(self,key,getattr(self.fixture,key))
        self.queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock(),poll_seconds=0)

    def tearDown(self):
        self.fixture.tearDown()

    def accepted(self,card='a',status='running'):
        id=self.queue.enqueue(self.id,[card])['jobs'][0]
        self.queue.update(id,status=status,prompt_id='accepted-once',payload=json.dumps({'comfyUrl':'https://example.invalid','outputNode':'20'}))
        return id

    def remote(self,status=None):
        def get(url,**kwargs):
            response=Mock()
            response.json.return_value=({'accepted-once':{'outputs':{'20':{'images':[{'filename':'ready.png'}]}},'status':status or {'completed':True}}}
                                        if '/history/' in url else {'queue_running':[],'queue_pending':[]})
            return response
        return get

    def test_archival_retry_reuses_accepted_prompt_without_gpu_submission(self):
        id=self.accepted()
        with patch.object(self.queue,'observe',return_value=Mock()),patch.object(render_queue.requests,'get',side_effect=self.remote()),patch.object(self.queue,'archive',side_effect=OSError('disk full')):
            self.queue.run_one(self.queue.jobs(self.id)[0])
        failed=self.queue.jobs(self.id)[0]
        self.assertEqual(failed['status'],'error')
        self.assertEqual(failed['retryMode'],'track')
        # The checkpoint survives a new queue instance, as after a restart.
        self.queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock(),poll_seconds=0)
        self.queue.command(self.id,'retry')
        row=self.queue.jobs(self.id)[0]
        self.assertEqual((row['status'],row['prompt_id']),('running','accepted-once'))
        with patch.object(self.queue,'observe',return_value=Mock()),patch.object(render_queue.requests,'get',side_effect=self.remote()),patch.object(self.queue,'archive') as archive,patch.object(render_queue.requests,'post') as post:
            self.queue.run_one(row)
        post.assert_not_called()
        archive.assert_called_once()
        self.assertEqual(archive.call_args.args[0]['id'],id)

    def test_explicit_generation_failure_can_be_regenerated_on_user_retry(self):
        self.accepted()
        old_client=self.queue.jobs(self.id)[0]['client_id']
        with patch.object(self.queue,'observe',return_value=Mock()),patch.object(render_queue.requests,'get',side_effect=self.remote({'status_str':'error'})):
            self.queue.run_one(self.queue.jobs(self.id)[0])
        self.assertEqual(self.queue.jobs(self.id)[0]['retryMode'],'generate')
        self.queue.command(self.id,'retry')
        row=self.queue.jobs(self.id)[0]
        self.assertEqual(row['status'],'queued')
        self.assertIsNone(row['prompt_id'])
        self.assertNotEqual(row['client_id'],old_client)

    def test_legacy_error_with_known_prompt_resumes_instead_of_resubmitting(self):
        self.accepted(status='error')
        self.queue.command(self.id,'resume')
        self.assertEqual(self.queue.jobs(self.id)[0]['status'],'running')

    def test_queued_record_with_known_prompt_never_resubmits(self):
        self.accepted(status='queued')
        self.queue.stop_event.set()
        with patch.object(self.queue,'prepare') as prepare,patch.object(self.queue,'observe',return_value=Mock()),patch.object(render_queue.requests,'post') as post:
            self.queue.run_one(self.queue.jobs(self.id)[0])
        prepare.assert_not_called();post.assert_not_called()

    def test_failed_video_analysis_cannot_auto_approve(self):
        state=self.store.load();state['settings']['reviewMode']='auto';self.store.save(state)
        id=self.queue.enqueue(self.id,['v1'])['jobs'][0]
        row=self.queue.jobs(self.id)[0]
        with patch.object(render_queue.requests,'get',return_value=Mock(content=b'video')),patch.object(media_runtime,'inspect',return_value={'duration':5,'width':1280,'height':720}),patch.object(media_runtime,'analyze',side_effect=ValueError('detector unavailable')):
            self.queue.archive(row,{'comfyUrl':'https://example.invalid'},{'filename':'result.mp4'})
        v=quality.active(self.store.load()['items']['v1'])
        self.assertEqual(v['review']['status'],'pending')
        self.assertIn('detector unavailable',v['analysisError'])

    def test_complete_video_checks_allow_auto_approval(self):
        state=self.store.load();state['settings']['reviewMode']='auto';self.store.save(state)
        self.queue.enqueue(self.id,['v1'])
        with patch.object(render_queue.requests,'get',return_value=Mock(content=b'video')),patch.object(media_runtime,'inspect',return_value={'duration':5}),patch.object(media_runtime,'analyze',return_value={'blackIntervals':[]}):
            self.queue.archive(self.queue.jobs(self.id)[0],{'comfyUrl':'https://example.invalid'},{'filename':'result.mp4'})
        self.assertEqual(quality.active(self.store.load()['items']['v1'])['review']['status'],'approved')

    def test_node_progress_does_not_write_or_revise_project(self):
        self.accepted()
        before=self.store.state_file.read_bytes()
        with patch.object(render_queue,'ProgressObserver') as observer,patch.object(self.store,'_write') as write:
            self.queue.observe(self.queue.jobs(self.id)[0],{'comfyUrl':'https://example.invalid','graph':{'18':{'class_type':'Sampler'}}})
            callback=observer.call_args.args[2]
            callback({'type':'progress','data':{'node':'18','value':2,'max':8}})
            callback({'type':'executed','data':{'node':'18'}})
        write.assert_not_called()
        self.assertEqual(self.store.state_file.read_bytes(),before)
        self.assertEqual(self.queue.runtime(self.id)['runningJobs']['a']['nodeName'],'Sampler')

    def test_unchanged_poll_uses_file_stamp_without_reloading_json(self):
        revision=self.store.load()['_revision']
        with patch.object(self.store,'load',side_effect=AssertionError('unexpected full JSON read')):
            self.assertTrue(self.store.unchanged_since(revision))
        external=self.store.load();external['_revision']+=1
        self.store.state_file.write_text(json.dumps(external),encoding='utf-8')
        self.assertFalse(self.store.unchanged_since(revision))
        self.assertTrue(self.store.unchanged_since(external['_revision']))

    def test_corrupt_external_update_is_not_reported_unchanged(self):
        revision=self.store.load()['_revision']
        self.store.state_file.write_text('{broken',encoding='utf-8')
        with self.assertRaises(RuntimeError):self.store.unchanged_since(revision)

    def test_legacy_routing_caches_only_id_and_detects_source_replacement(self):
        base=self.root/'bundled';base.mkdir()
        source=base/'frontend/js/story_data.js';source.parent.mkdir(parents=True)
        source.write_text('window.MANJU_STORY_DATA = {"project":{"id":"old"}};',encoding='utf-8')
        with patch.object(workspace_store,'legacy_catalog',wraps=workspace_store.legacy_catalog) as read:
            self.assertEqual(workspace_store.legacy_project_id(base),'old')
            self.assertEqual(workspace_store.legacy_project_id(base),'old')
            self.assertEqual(read.call_count,1)
            source.write_text('window.MANJU_STORY_DATA = {"project":{"id":"replacement"}};',encoding='utf-8')
            self.assertEqual(workspace_store.legacy_project_id(base),'replacement')

    def test_poll_transfers_state_only_after_revision_changes_and_no_graph(self):
        id=self.accepted()
        self.queue.mirror(self.id)
        revision=self.store.load()['_revision']
        with patch.multiple(server,DATA_DIR=self.root,STORE=self.legacy,RENDER_QUEUE=self.queue):
            http=server.ThreadingHTTPServer(('127.0.0.1',0),server.WorkbenchHandler)
            thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
            def get(rev):
                conn=HTTPConnection('127.0.0.1',http.server_port)
                conn.request('GET',f'/api/render/poll?projectId={self.id}&revision={rev}')
                response=conn.getresponse();data=json.loads(response.read());conn.close()
                self.assertEqual(response.status,200);return data
            try:
                self.queue.progress(id,nodeName='Sampler',step=3,steps=8)
                data=get(revision)
                self.assertNotIn('state',data)
                self.assertEqual(data['runningJobs']['a']['step'],3)
                self.assertNotIn('payload',json.dumps(data))
                changed=self.store.load();changed['script']='new script';self.store.save(changed)
                self.assertEqual(get(revision)['state']['script'],'new script')
            finally:http.shutdown();http.server_close();thread.join(2)

    def test_subtitles_bind_to_version_and_do_not_invalidate_video_review(self):
        state=self.store.load();url=state['items']['v1']['versions'][0]['localUrl']
        result=quality.update(self.store,{'action':'subtitles','cardId':'v1','revision':state['_revision'],'versionUrl':url,
                                       'srt':'1\n00:00:00,500 --> 00:00:02,000\n你好。'})
        v=quality.active(result['state']['items']['v1'])
        self.assertEqual(v['subtitleCues'],[{'start':.5,'end':2,'text':'你好。'}])
        self.assertEqual(quality.review_status(v),'legacy')
        self.assertFalse(result['state']['items']['v1'].get('needsReview',False))
        with self.assertRaises(StateConflict):
            quality.update(self.store,{'action':'subtitles','cardId':'v1','revision':result['state']['_revision'],'versionUrl':'/media/other.mp4','srt':''})

    def test_invalid_subtitle_edit_does_not_change_saved_project(self):
        state=self.store.load();before=self.store.state_file.read_bytes()
        with self.assertRaises(ValueError):
            quality.update(self.store,{'action':'subtitles','cardId':'v1','revision':state['_revision'],
                                       'srt':'1\n00:00:04,000 --> 00:00:06,000\n越界'})
        self.assertEqual(self.store.state_file.read_bytes(),before)

    def test_export_clips_calibrated_cues_and_offsets_following_shots(self):
        rows=delivery.selected(self.store.load(),'ep1')
        rows[0]['trim']={'in':1,'out':4};rows[0]['duration']=3
        rows[0]['version']['subtitleCues']=[{'start':0,'end':.8,'text':'裁掉'},
                                                        {'start':.8,'end':2,'text':'保留前半'},
                                                        {'start':3,'end':4.5,'text':'保留后半'}]
        rows[1]['version']['subtitleCues']=[]
        rows[2]['version']['subtitleCues']=[{'start':.5,'end':1.5,'text':'第三镜'}]
        text=delivery.subtitles(rows)
        self.assertNotIn('裁掉',text)
        self.assertIn('00:00:00,000 --> 00:00:01,000\n保留前半',text)
        self.assertIn('00:00:02,000 --> 00:00:03,000\n保留后半',text)
        self.assertIn('00:00:08,500 --> 00:00:09,500\n第三镜',text)

    def test_srt_validation_rejects_invalid_overlap_nonfinite_and_out_of_bounds(self):
        self.assertEqual(subtitle_timing.parse_srt('\ufeff1\r\n00:00:00,100 --> 00:00:01,200\r\n第一行\r\n第二行',5)[0]['text'],'第一行\n第二行')
        self.assertEqual(subtitle_timing.parse_srt('',5),[])
        for text in ['broken','1\n00:00:05,000 --> 00:00:06,000\n越界',
                     '1\n00:00:00,000 --> 00:00:03,000\n甲\n\n2\n00:00:02,000 --> 00:00:04,000\n乙']:
            with self.assertRaises(ValueError):subtitle_timing.parse_srt(text,5)
        with self.assertRaises(ValueError):subtitle_timing.validate([{'start':0,'end':float('nan'),'text':'x'}],5)


if __name__=='__main__':unittest.main()
