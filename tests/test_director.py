import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend import ai_service
from backend import director
from backend import media_runtime
from backend import media_store
from backend import production
from backend import production_quality
from backend import project_agent
from backend import style_presets
from backend import render_queue
from backend.project_store import ProjectStore
from backend.workspace_store import create_project


class DirectorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.pid=create_project(self.root,{'title':'独立题材测试'})
        self.store=ProjectStore(self.root/'projects'/self.pid)
        self.state=self.store.load();self.state['script']='青年读完信，把车票放回口袋。售票员等他回答。青年摇头。'
        self.state['production']={'confirmed':True,'shootingMode':'standard','episodes':[{'id':'ep1','number':1,'title':'车站','synopsis':'读信后放弃乘车','durationSeconds':35,'startSegment':1,'endSegment':1,'prepared':False,'assetIds':[],'videoIds':[]}]}
        self.ep=self.state['production']['episodes'][0]

    def tearDown(self):self.temp.cleanup()

    def outline(self):
        return {'characters':[{'name':'青年','prompt':'青年四视图'}],'scenes':[{'name':'车站','prompt':'纯空景'}],'props':[],
                'directorAssessment':{'intent':'是否乘车的决定','relationships':'售票员等待旅客决定','issues':[],
                                      'beats':[{'id':'b1','sourceText':'把车票放回口袋','purpose':'做出选择','action':'收票','reaction':'售票员等待','change':'决定不走'}],
                                      'ending':'摇头结束','soundIntent':'纸张声，青年低声且不拖慢'},
                'shotPlan':[{'title':f'镜{i}','summary':'读信后停住','dialogue':'青年：不走了。' if i==1 else '',
                             'directorNote':'动作改变决定','shotSize':['近景','特写','反应近景'][i],
                             'performance':'视线落在车票上','editSeconds':[2,1.5,3][i],'beatId':'b1',
                             'transition':'cut','chainPrevious':False,'refs':[{'group':'characters','name':'青年'},{'group':'scenes','name':'车站'}]} for i in range(3)]}

    def test_shared_policy_reaches_every_generation_entrypoint_and_style(self):
        for p in style_presets.list_presets():
            for fn in (style_presets.build_agent_style_instruction,style_presets.build_production_system_prompt,
                       style_presets.build_production_plan_system_prompt,style_presets.build_production_shots_batch_system_prompt,
                       style_presets.build_shot_rewrite_system_prompt,style_presets.build_lastframe_align_system_prompt):
                prompt=fn(p['name'],shooting_mode='standard')
                self.assertIn(director.RULES,prompt)
                self.assertNotIn('每 5 秒建议承载 16–24',prompt)
            self.assertNotIn('00:02.200',p['templates']['video'])
            self.assertIn('Only when the next clip truly continues',p['templates']['video'])

    def test_plan_preview_preserves_media_and_prepare_uses_variable_shot_count(self):
        before=copy.deepcopy(self.state['catalog'])
        with patch.object(ai_service,'complete',return_value=json.dumps(self.outline(),ensure_ascii=False)) as call:
            production.plan_direction(self.root,self.state,{'episodeId':'ep1'},lambda _:None)
        self.assertEqual(before,self.state['catalog']);self.assertFalse(self.ep['prepared'])
        self.assertIsNone(json.loads(call.call_args.args[2])['shotCount'])
        requests=[]
        def expand(root,system,text,**kwargs):
            request=json.loads(text);requests.append(request)
            return json.dumps({'shots':[{'index':e['index'],'prompt':f'subject_definitions:\nshot {e["index"]}'} for e in request['batch']]})
        with patch.object(ai_service,'complete',side_effect=expand):
            production.prepare(self.root,self.state,{'episodeId':'ep1'},lambda _:None)
        self.assertEqual(len(requests),1)
        self.assertEqual(len(self.ep['videoIds']),3)  # 35s must not force seven clips.
        self.assertTrue(requests[0]['batch'][-1]['isEnding'])
        self.assertFalse(requests[0]['batch'][-1]['nextChainPrevious'])
        self.assertEqual(self.state['catalog']['videos'][1]['editSeconds'],1.5)
        self.assertEqual(self.ep['directorAssessment']['ending'],'摇头结束')

    def test_stale_outline_cannot_be_applied_after_script_edit(self):
        with patch.object(ai_service,'complete',return_value=json.dumps(self.outline())):
            production.plan_direction(self.root,self.state,{'episodeId':'ep1'},lambda _:None)
        self.state['script']+='他终于开口。'
        with patch.object(ai_service,'complete') as call:
            with self.assertRaisesRegex(ValueError,'重新规划'):production.prepare(self.root,self.state,{'episodeId':'ep1'},lambda _:None)
        call.assert_not_called();self.assertFalse(self.state['catalog']['videos'])

    def test_directing_conflicts_and_ending_are_reported_without_modifying_state(self):
        card={'id':'v','title':'决定','episodeId':'ep1','transition':'cut','defaultChainPrev':True,
              'storyQuote':'切至青年反应特写','prompt':'The next clip continues from this state.'}
        self.state['catalog']['videos']=[card];before=copy.deepcopy(self.state)
        result=director.report(self.state,'ep1')
        codes={f['code'] for f in result['shots'][0]['findings']}
        self.assertTrue({'cut_chain_conflict','cut_intent_locked','ending_as_handoff'}<=codes)
        self.assertEqual(result['errors'],1);self.assertEqual(before,self.state)

    def test_speaker_names_are_not_counted_as_spoken_dialogue(self):
        a=production_quality.pacing({'dialogue':'林予安：你还好吗？ / 沈知夏：没事。','duration':5})
        b=production_quality.pacing({'dialogue':'你还好吗？\n没事。','duration':5})
        self.assertEqual(a['dialogueCharacters'],6)
        self.assertEqual(a['estimatedSpeechSeconds'],b['estimatedSpeechSeconds'])

    def test_invalid_metadata_is_rejected_before_preview_reaches_ui(self):
        for field,value in [('beats',{}),('issues','bad'),('relationships',[])]:
            wrong=self.outline();wrong['directorAssessment'][field]=value
            with patch.object(ai_service,'complete',return_value=json.dumps(wrong)):
                with self.assertRaises(ValueError):production.plan_direction(self.root,self.state,{'episodeId':'ep1'},lambda _:None)
        wrong=self.outline();wrong['shotPlan'][0]['editSeconds']='NaN'
        with patch.object(ai_service,'complete',return_value=json.dumps(wrong)):
            with self.assertRaisesRegex(ValueError,'使用时长'):production.plan_direction(self.root,self.state,{'episodeId':'ep1'},lambda _:None)

    def test_agent_reads_video_evidence_then_keeps_director_rationale_in_preview(self):
        ai_service.save_config(self.root,{'baseUrl':'https://example.invalid/v1','model':'vision'})
        self.state['catalog']['videos']=[{'id':'v','title':'决定','prompt':'old','episodeId':'ep1','defaultChainPrev':False}]
        self.ep.update(prepared=True,videoIds=['v']);self.state=self.store.save(self.state)
        replies=[{'content':'读取','actions':[{'type':'read.cards','cardIds':['v']},{'type':'read.video','cardIds':['v']},{'type':'read.direction','episodeId':'ep1'}]},
                 {'content':'抽帧只能核对姿态，运动仍需播放确认。','directorAssessment':{'intent':'表现犹豫后的决定','problems':['原镜用途不清'],'strategy':'明确看票再收票的因果','uncertainties':['未试听对白']},
                  'actions':[{'type':'card.update','id':'v','fields':{'directorNote':'从犹豫到决定','performance':'看票后摇头','shotSize':'单人近景'}}]}]
        img={'path':self.root/'sheet.jpg','label':'真实时点抽帧'}
        with patch.object(director,'video_evidence',return_value=({'id':'v','available':True,'timestamps':[.1,1,2,3,4,4.9],'coverage':'无音频'},img)),patch.object(ai_service,'complete',side_effect=[json.dumps(r,ensure_ascii=False) for r in replies]) as call:
            result=project_agent.plan(self.root,self.store,{'input':'检查可看性','revision':self.state['_revision']})
        self.assertEqual(call.call_args.kwargs['images'][0]['label'],'真实时点抽帧')
        self.assertIn('无音频',call.call_args.args[2])
        self.assertIn('directorAssessment',result['result'])
        self.assertNotIn('directorNote',self.store.load()['catalog']['videos'][0])  # Preview, not a hidden edit.

    def test_agent_director_phase_is_valid_and_indexes_do_not_copy_full_asset_prompts(self):
        self.ep['directionDraft']={'signature':'x','plan':self.outline()}
        self.ep['directionDraft']['plan']['characters'][0]['prompt']='UNIQUE_LARGE_ASSET_PROMPT'
        self.assertNotIn('UNIQUE_LARGE_ASSET_PROMPT',project_agent.context(self.state))
        project_agent.validate(self.state,[{'type':'production.direction','episodeId':'ep1'}])
        self.assertEqual(project_agent.phases([{'type':'production.direction','episodeId':'ep1'}])[0][0]['type'],'production.direction')

    def test_background_queue_rejects_contradictory_cut_and_chain_before_any_gpu_submission(self):
        self.ep.update(prepared=True,videoIds=['v'])
        self.state['catalog']['videos']=[{'id':'v','title':'决定','episodeId':'ep1','prompt':'single shot','transition':'cut','defaultChainPrev':True}]
        self.state['items']['v']={'versions':[],'autoUsePrevLastFrame':True}
        self.store.save(self.state)
        queue=render_queue.RenderQueue(self.root,Path(__file__).resolve().parent.parent,ProjectStore(self.root),lambda *args:None)
        with self.assertRaisesRegex(ValueError,'导演检查冲突'):queue.enqueue(self.pid,['v'])
        self.assertFalse(queue.jobs(self.pid))
        with self.assertRaisesRegex(ValueError,'导演检查冲突'):
            queue.prepare({'project_id':self.pid,'card_id':'v','kind':'video'})

    def test_real_video_samples_follow_selected_trim_and_cache(self):
        src=media_store.owner_dir(self.root,self.pid)/'sample.mp4'
        media_runtime.run(['-y','-f','lavfi','-i','testsrc2=size=160x90:rate=12','-t','2','-c:v','libx264','-pix_fmt','yuv420p',src])
        self.state['catalog']['videos']=[{'id':'v','title':'测试','code':'S1'}]
        self.state['items']['v']={'versions':[{'localUrl':media_store.url_for(self.pid,src.name),'trim':{'in':.5,'out':1.5}}]}
        evidence,img=director.video_evidence(self.root,self.state,'v')
        self.assertTrue(evidence['available']);self.assertEqual(len(evidence['timestamps']),6)
        self.assertGreaterEqual(min(evidence['timestamps']),.5);self.assertLess(max(evidence['timestamps']),1.5)
        self.assertTrue(img['path'].is_file())
        with patch.object(media_runtime,'run',side_effect=AssertionError('cache should be reused')):
            cached,_=director.video_evidence(self.root,self.state,'v')
        self.assertEqual(cached['sheetUrl'],evidence['sheetUrl'])
        with self.assertRaisesRegex(ValueError,'不属于'):director.video_evidence(self.root,self.state,'other-project-video')


if __name__=='__main__':unittest.main()
