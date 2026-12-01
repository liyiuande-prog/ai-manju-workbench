"""Existing workflow fixes: duplicate exports, compact status and clear blockers."""
import unittest
import json
import os
import threading
from http.client import HTTPConnection
from unittest.mock import Mock,patch

import test_studio_upgrade as fixtures
from backend import delivery,task_store,server,media_store,render_queue


class WorkflowRound2Tests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.StudioCase();self.fixture.setUp()
        self.store,self.root=self.fixture.store,self.fixture.root
        self.live=set(delivery.LIVE);self.inflight=dict(delivery.INFLIGHT)

    def tearDown(self):
        delivery.LIVE.clear();delivery.LIVE.update(self.live)
        delivery.INFLIGHT.clear();delivery.INFLIGHT.update(self.inflight)
        self.fixture.tearDown()

    def start(self,kind='subtitles',episode='ep1'):
        return delivery.start(self.root,self.store,{'revision':self.store.load()['_revision'],'kind':kind,'episodeId':episode})

    def test_same_revision_and_scope_reuse_one_running_export(self):
        with patch.object(delivery.threading,'Thread') as thread:
            first=self.start();second=self.start()
        self.assertEqual(first['taskId'],second['taskId']);self.assertTrue(second['reused'])
        self.assertEqual(thread.call_count,1)

    def test_changed_content_or_export_type_starts_a_separate_job(self):
        with patch.object(delivery.threading,'Thread'):
            first=self.start();other=self.start('package')
            state=self.store.load();state['script']='New text';self.store.save(state);newer=self.start()
        self.assertEqual(len({first['taskId'],other['taskId'],newer['taskId']}),3)

    def test_full_project_package_ignores_episode_filter_when_deduplicating(self):
        with patch.object(delivery.threading,'Thread'):
            first=self.start('package','ep1');second=self.start('package',None)
        self.assertEqual(first['taskId'],second['taskId'])
        self.assertIsNone(task_store.read(self.store,first['taskId'])['episodeId'])

    def test_completed_export_releases_slot_for_another_request(self):
        with patch.object(delivery.threading,'Thread') as thread:
            first=self.start();thread.call_args.kwargs['target']()
            second=self.start()
        self.assertNotEqual(first['taskId'],second['taskId'])
        self.assertEqual(delivery.status(self.store,first['taskId'])['status'],'complete')

    def test_thread_start_failure_does_not_leave_a_running_export(self):
        with patch.object(delivery.threading,'Thread',return_value=Mock(start=Mock(side_effect=RuntimeError('no thread')))):
            with self.assertRaises(ValueError):self.start()
        self.assertEqual(delivery.LIVE,self.live)
        self.assertEqual(delivery.INFLIGHT,self.inflight)

    def test_export_collects_all_blocking_shots_in_one_response(self):
        state=self.store.load();state['items']['v1']['versions']=[]
        state['items']['v2']['versions'][0]['review']={'status':'needs_redo'}
        state['items']['v3']['versions'][0]['trim']={'in':4,'out':2}
        with self.assertRaises(delivery.DeliveryBlocked) as blocked:delivery.selected(state,'ep1')
        self.assertEqual([r['cardId'] for r in blocked.exception.issues],['v1','v2','v3'])
        self.assertIn('裁切',blocked.exception.issues[2]['reason'])

    def test_export_reports_missing_files_before_starting_the_worker(self):
        state=self.store.load();media_store.resolve(self.root,state['items']['v2']['versions'][0]['localUrl']).unlink()
        with patch.object(delivery.threading,'Thread') as thread:
            with self.assertRaises(delivery.DeliveryBlocked) as blocked:self.start()
        self.assertEqual(blocked.exception.issues[0]['cardId'],'v2');thread.assert_not_called()

    def test_summary_reads_are_bounded_and_unchanged_records_are_cached(self):
        folder=self.store.root/'tasks';folder.mkdir(exist_ok=True)
        for i in range(90):
            path=folder/f'delivery_{i:03}.json'
            path.write_text(json.dumps({'id':path.stem,'projectId':self.fixture.id,'status':'complete','message':str(i),'payload':'x'*10000}),encoding='utf-8')
            stamp=1700000000000000000+i*1000000;os.utime(path,ns=(stamp,stamp))
        with patch.object(task_store,'_read_record',wraps=task_store._read_record) as read,patch.object(self.store,'load',wraps=self.store.load) as load:
            first=task_store.summaries(self.store,limit=3);second=task_store.summaries(self.store,limit=3)
        self.assertEqual([r['id'] for r in first],['delivery_089','delivery_088','delivery_087'])
        self.assertEqual(first,second);self.assertEqual(read.call_count,3);self.assertEqual(load.call_count,2)
        self.assertTrue(all('payload' not in r for r in first))
        task_store.write(self.store,'delivery_089',{'status':'error','message':'Updated'})
        self.assertEqual(task_store.summaries(self.store,limit=1)[0]['message'],'Updated')

    def test_summary_cache_does_not_bypass_project_ownership(self):
        path=self.store.root/'tasks'/'delivery_foreign.json';path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({'id':path.stem,'projectId':'foreign','status':'complete'}),encoding='utf-8')
        with self.assertRaises(ValueError):task_store.summaries(self.store)

    def request(self,http,method,path,payload=None):
        connection=HTTPConnection('127.0.0.1',http.server_port,timeout=5)
        try:
            connection.request(method,path,None if payload is None else json.dumps(payload),{'Content-Type':'application/json'})
            response=connection.getresponse();return response.status,json.loads(response.read())
        finally:connection.close()

    def test_status_endpoint_uses_compact_jobs_and_resolves_interrupted_tasks(self):
        queue=render_queue.RenderQueue(self.root,self.fixture.base,self.fixture.legacy,Mock())
        job=queue.enqueue(self.fixture.id,['a'])['jobs'][0];queue.update(job,payload=json.dumps({'graph':'x'*10000}))
        task_store.write(self.store,'delivery_old',{'status':'running','kind':'package'})
        task_store.write(self.store,'agent_plan_old',{'status':'executing','owner':'old-process','actions':['large data']})
        with patch.multiple(server,DATA_DIR=self.root,STORE=self.fixture.legacy,RENDER_QUEUE=queue),patch.object(queue,'jobs',wraps=queue.jobs) as jobs:
            http=server.ThreadingHTTPServer(('127.0.0.1',0),server.WorkbenchHandler);threading.Thread(target=http.serve_forever,daemon=True).start()
            try:code,result=self.request(http,'GET',f'/api/studio/status?projectId={self.fixture.id}')
            finally:http.shutdown();http.server_close()
        self.assertEqual(code,200);jobs.assert_called_with(self.fixture.id,brief=True)
        tasks={t['id']:t for t in result['tasks']}
        self.assertEqual(tasks['delivery_old']['status'],'interrupted');self.assertEqual(tasks['agent_plan_old']['status'],'uncertain')
        self.assertNotIn('actions',tasks['agent_plan_old']);self.assertNotIn('graph',json.dumps(result))

    def test_export_endpoint_returns_a_structured_list_of_blockers(self):
        state=self.store.load();state['items']['v1']['versions']=[];state['items']['v2']['versions']=[];self.store.save(state)
        with patch.multiple(server,DATA_DIR=self.root,STORE=self.fixture.legacy,RENDER_QUEUE=None):
            http=server.ThreadingHTTPServer(('127.0.0.1',0),server.WorkbenchHandler);threading.Thread(target=http.serve_forever,daemon=True).start()
            try:code,result=self.request(http,'POST',f'/api/delivery/start?projectId={self.fixture.id}',{'revision':self.store.load()['_revision'],'kind':'subtitles','episodeId':'ep1'})
            finally:http.shutdown();http.server_close()
        self.assertEqual(code,400);self.assertGreaterEqual(len(result['issues']),2)
