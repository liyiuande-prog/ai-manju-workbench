"""Regression coverage for existing generation controls and cancellation."""
import copy
import json
import unittest
from unittest.mock import Mock, patch

import test_studio_upgrade as fixtures
from backend import model_config, render_queue, media_runtime, production_quality as quality


class ExistingBehaviorTests(unittest.TestCase):
    def config(self):
        return model_config.workflow({'id':'fixed_seed','name':'Seed test','kind':'image',
            'graph':{'1':{'class_type':'TestSampler','inputs':{'text':'','seed':-1}}},
            'bindings':[{'node':'1','input':'text','source':'prompt'},
                        {'node':'1','input':'seed','source':'seed'}],'outputNode':'1'})

    def test_custom_workflow_honors_fixed_seed_including_zero(self):
        for seed in (0, 42, '12345', 9007199254740991):
            with self.subTest(seed=seed), patch('secrets.randbelow',return_value=999) as random:
                result=model_config.build(self.config(),{'prompt':'portrait','seed':seed},[],None,{})
                self.assertEqual(result['graph']['1']['inputs']['seed'],int(seed))
                self.assertEqual(result['snapshot']['seed'],int(seed))
                random.assert_not_called()

    def test_random_and_invalid_seeds_still_generate_a_safe_random_seed(self):
        for seed in (-1,None,'invalid',float('nan'),9007199254740992):
            with self.subTest(seed=seed),patch('secrets.randbelow',return_value=321):
                result=model_config.build(self.config(),{'prompt':'portrait','seed':seed},[],None,{})
                self.assertEqual(result['graph']['1']['inputs']['seed'],321)


class CancellationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.StudioCase();self.fixture.setUp()
        self.queue=render_queue.RenderQueue(self.fixture.root,self.fixture.base,self.fixture.legacy,Mock(),poll_seconds=0)
        self.project=self.fixture.id
        self.job=self.queue.enqueue(self.project,['a'])['jobs'][0]

    def tearDown(self):self.fixture.tearDown()

    def test_cancel_during_preparation_does_not_submit_or_revive_job(self):
        def prepare(row):
            self.queue.command(self.project,'cancel','a')
            return {'comfyUrl':'https://example.invalid','graph':{}}
        self.queue.stop_event.set()
        with patch.object(self.queue,'prepare',side_effect=prepare),patch.object(self.queue,'observe',return_value=Mock()),patch.object(render_queue.requests,'get') as get,patch.object(render_queue.requests,'post') as post:
            self.queue.run_one(self.queue.jobs(self.project)[0])
        get.assert_not_called();post.assert_not_called()
        self.assertEqual(self.queue.jobs(self.project)[0]['status'],'cancelled')

    def test_cancelled_preparation_error_keeps_cancelled_status(self):
        def prepare(row):
            self.queue.command(self.project,'cancel','a')
            raise ValueError('preparation aborted')
        with patch.object(self.queue,'prepare',side_effect=prepare),patch.object(render_queue.requests,'get'):
            self.queue.run_one(self.queue.jobs(self.project)[0])
        self.assertEqual(self.queue.jobs(self.project)[0]['status'],'cancelled')

    def test_unacknowledged_submission_cannot_be_silently_cancelled(self):
        self.queue.update(self.job,status='submitting',payload=json.dumps({'comfyUrl':'https://example.invalid'}))
        with patch.object(render_queue.requests,'get') as get:
            with self.assertRaisesRegex(ValueError,'提交'):
                self.queue.command(self.project,'cancel','a')
        get.assert_not_called()
        self.assertEqual(self.queue.jobs(self.project)[0]['status'],'submitting')

    def test_cancelled_archival_does_not_add_a_version(self):
        self.queue.update(self.job,status='archiving',prompt_id='accepted')
        before=self.fixture.store.load()['items']['a']['versions']
        def inspect(*args):
            self.queue.update(self.job,status='cancelled')
            return {'width':32,'height':32}
        with patch.object(render_queue.requests,'get',return_value=Mock(content=b'fake image')),patch.object(media_runtime,'inspect',side_effect=inspect):
            self.queue.archive(self.queue.jobs(self.project)[0],{'comfyUrl':'https://example.invalid'},{'filename':'new.png'})
        self.assertEqual(self.queue.jobs(self.project)[0]['status'],'cancelled')
        self.assertEqual(self.fixture.store.load()['items']['a']['versions'],before)

    def test_remote_cancellation_failure_keeps_the_job_tracked(self):
        self.queue.update(self.job,status='running',prompt_id='accepted',payload=json.dumps({'comfyUrl':'https://example.invalid'}))
        import requests
        with patch.object(render_queue.requests,'get',return_value=Mock(json=lambda:{'queue_running':[['n','accepted']]})),patch.object(render_queue.requests,'post',return_value=Mock(raise_for_status=Mock(side_effect=requests.HTTPError('unavailable')))):
            with self.assertRaises(requests.HTTPError):self.queue.command(self.project,'cancel','a')
        self.assertEqual(self.queue.jobs(self.project)[0]['status'],'running')

    def test_cancelled_queue_snapshot_cannot_start_preparing(self):
        row=self.queue.jobs(self.project)[0];self.queue.update(self.job,status='cancelled')
        with patch.object(self.queue,'prepare') as prepare:
            self.queue.run_one(row)
        prepare.assert_not_called()

    def test_restart_resumes_accepted_prompt_from_each_interrupted_phase(self):
        for status in ('archiving','queued','submitting'):
            with self.subTest(status=status):
                self.queue.update(self.job,status=status,prompt_id='accepted',payload=json.dumps({'comfyUrl':'https://example.invalid','outputNode':'20'}))
                response=Mock(json=lambda:{'accepted':{'outputs':{'20':{'images':[{'filename':'ready.png'}]}}}})
                with patch.object(render_queue.requests,'get',return_value=response),patch.object(render_queue.requests,'post') as post,patch.object(self.queue,'observe',return_value=Mock()),patch.object(self.queue,'archive') as archive:
                    self.queue.run_one(self.queue.jobs(self.project)[0])
                archive.assert_called_once();post.assert_not_called()

    def test_cancellation_wins_if_it_arrives_during_error_handling(self):
        def progress(id,**fields):self.queue.update(id,status='cancelled')
        with patch.object(self.queue,'prepare',side_effect=ValueError('cannot prepare')),patch.object(self.queue,'progress',side_effect=progress):
            self.queue.run_one(self.queue.jobs(self.project)[0])
        self.assertEqual(self.queue.jobs(self.project)[0]['status'],'cancelled')


class DependencyPropagationTests(unittest.TestCase):
    def state(self,count):
        state={'initialized':True,'catalog':{'characters':[],'scenes':[],'props':[],'videos':[]},'items':{}}
        for index in range(count):
            id=f'v{index}'
            state['catalog']['videos'].append({'id':id,'episodeId':'one','defaultChainPrev':index>0,'prompt':'one action'})
            state['items'][id]={'prompt':'one action','versions':[{'localUrl':f'/media/{id}.mp4'}],'activeIndex':0}
        return state

    def test_thousand_shot_chain_is_complete_without_rebuilding_the_catalog(self):
        before=self.state(1000);after=copy.deepcopy(before);after['items']['v0']['prompt']='new action'
        with patch.object(quality,'catalog',wraps=quality.catalog) as catalog:
            quality.mark_impacts(before,after)
        self.assertEqual(catalog.call_count,2)
        self.assertTrue(all(item.get('needsReview') for item in after['items'].values()))
        self.assertFalse(any(item.get('needsReview') for item in before['items'].values()))

    def test_shared_references_and_cycles_receive_all_changed_dependency_reasons(self):
        before=self.state(4)
        before['items']['v0']['refs']=[{'type':'asset','assetId':'v3'}]
        before['items']['v3']['refs']=[{'type':'asset','assetId':'v0'},{'type':'asset','assetId':'v1'}]
        after=copy.deepcopy(before);after['items']['v0']['prompt']='new action'
        quality.mark_impacts(before,after)
        self.assertTrue(all(item.get('needsReview') for item in after['items'].values()))
        reasons=after['items']['v3']['impactReasons']
        for source in ('v0','v1','v2'):self.assertIn(f'依赖 {source} 已变更',reasons)

    def test_new_generation_acknowledges_its_inputs_while_later_shots_still_need_review(self):
        before=self.state(3);after=copy.deepcopy(before);after['items']['v0']['prompt']='new action'
        after['items']['v1']['versions'].append({'localUrl':'/media/v1-new.mp4'});after['items']['v1']['activeIndex']=1
        quality.mark_impacts(before,after)
        self.assertFalse(after['items']['v1'].get('needsReview',False))
        self.assertTrue(after['items']['v2']['needsReview'])
