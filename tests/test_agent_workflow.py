"""Grounded object selection, review versions, diff previews, memory and batch continuation."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from PIL import Image

import test_project_agent as fixtures
from backend import ai_service
from backend import agent_workflow
from backend import project_agent
from backend import media_store
from backend.project_store import StateConflict


class AgentWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.AgentTests();self.fixture.setUp()
        for key in ('root','id','store','base','legacy'):setattr(self,key,getattr(self.fixture,key))
        state=self.store.load()
        state['catalog']['characters']=[{'id':id,'name':'角色'+id,'prompt':'catalog '+id,'summary':'old '+id} for id in ('a','b','c')]
        state['items']={id:{'prompt':'edited '+id,'versions':[],'activeIndex':-1,'refs':[]} for id in ('a','b','c')}
        self.store.save(state)

    def tearDown(self):
        project_agent.PLANS.clear();self.fixture.tearDown()

    def plan(self,actions,**kwargs):
        result={'content':'本批修改计划','actions':actions}
        result.update(kwargs.pop('result',{}))
        replies=[]
        ids=[a['id'] for a in actions if a['type']=='card.update' and 'prompt' in a.get('fields',{})]
        if ids:replies.append(json.dumps({'content':'先读全文','actions':[{'type':'read.cards','cardIds':ids}]}))
        replies.append(json.dumps(result,ensure_ascii=False))
        with patch.object(ai_service,'complete',side_effect=replies) as call:
            output=project_agent.plan(self.root,self.store,{'input':kwargs.pop('input','修改角色'),'revision':self.store.load()['_revision'],**kwargs})
        return output,call

    def execute(self,plan):
        return project_agent.execute(self.root,self.store,{'planId':plan['result']['planId']},None)

    def batch_plan(self,id,continuation=None):
        payload={'continuationId':continuation} if continuation else {'result':{'batch':{'title':'统一角色梗概','cardIds':['a','b','c']}}}
        return self.plan([{'type':'card.update','id':id,'fields':{'summary':'new '+id}}],**payload)[0]

    def test_diff_uses_current_override_and_never_mutates_project_before_execute(self):
        before=self.store.load()
        plan,_=self.plan([{'type':'card.update','id':'a','fields':{'prompt':'new full prompt'}}])
        f=plan['result']['preview'][0]['fields'][0]
        self.assertEqual(f['before'],'edited a');self.assertEqual(f['after'],'new full prompt')
        self.assertIn('-edited a',f['diff'])
        self.assertEqual(self.store.load()['items'],before['items'])
        self.assertEqual(self.execute(plan)['state']['items']['a']['prompt'],'new full prompt')

    def test_selection_is_project_scoped_and_stale_version_is_rejected_before_model_call(self):
        state=self.store.load();state['items']['a']['versions']=[{'localUrl':'/media/old.png'}];state=self.store.save(state)
        value=project_agent.page_context(state,{'page':'characters','cardId':'a','versionIndex':0,'versionUrl':'/media/old.png'})
        self.assertEqual(value['selectedObject']['title'],'角色a')
        for ctx in [{'page':'characters','cardId':'foreign'},{'page':'characters','cardId':'a','versionIndex':2},
                    {'page':'characters','cardId':'a','versionIndex':0,'versionUrl':'/media/wrong.png'}]:
            with patch.object(ai_service,'complete') as call:
                with self.assertRaises((ValueError,StateConflict)):
                    project_agent.plan(self.root,self.store,{'input':'改这个','revision':state['_revision'],'pageContext':ctx})
                call.assert_not_called()

    def test_selected_historical_version_is_the_one_read_and_reviewed(self):
        folder=media_store.owner_dir(self.root,self.id)
        for name,color in [('old.png','red'),('new.png','blue')]:Image.new('RGB',(16,16),color).save(folder/name)
        old=media_store.url_for(self.id,'old.png');new=media_store.url_for(self.id,'new.png')
        state=self.store.load();state['items']['a'].update(versions=[{'localUrl':old,'review':{'status':'pending'}},{'localUrl':new,'review':{'status':'pending'}}],activeIndex=1,needsReview=True)
        state=self.store.save(state)
        replies=[{'content':'查看选中版本','actions':[{'type':'read.frame','cardIds':['a']}]},
                 {'content':'仅审核历史版本','actions':[{'type':'review.set','id':'a','status':'approved'}]}]
        with patch.object(ai_service,'complete',side_effect=[json.dumps(r) for r in replies]) as call:
            plan=project_agent.plan(self.root,self.store,{'input':'通过这个版本','revision':state['_revision'],
                'pageContext':{'page':'characters','cardId':'a','versionIndex':0,'versionUrl':old}})
        self.assertIn('old.png',str(call.call_args.kwargs['images']))
        saved=self.execute(plan)['state']['items']['a']
        self.assertEqual(saved['versions'][0]['review']['status'],'approved')
        self.assertEqual(saved['versions'][1]['review']['status'],'pending')
        self.assertTrue(saved['needsReview'])

    def test_memory_requires_actual_execution_survives_old_client_save_and_remains_in_context(self):
        plan,_=self.plan([{'type':'memory.add','text':'人物服装保持一致'}],input='记住：人物服装保持一致')
        self.assertEqual(agent_workflow.memory(self.store.load()),[])
        saved=self.execute(plan)['state'];self.assertEqual(agent_workflow.memory(saved),['人物服装保持一致'])
        old_client=copy.deepcopy(saved);old_client.pop('agentMemory');old_client['agentHistory']=[]
        self.store.save(old_client)
        self.assertIn('人物服装保持一致',json.loads(project_agent.context(self.store.load()))['confirmedRequirements'])
        state=self.store.load();saved=agent_workflow.save_memory(self.store,{'revision':state['_revision'],'requirements':[]})['state']
        self.assertEqual(agent_workflow.memory(saved),[])

    def test_memory_conflict_and_invalid_requirements_do_not_overwrite_saved_data(self):
        before=self.store.state_file.read_bytes()
        for payload in [{'revision':0,'requirements':['x']},{'revision':self.store.load()['_revision'],'requirements':['x'*501]}]:
            with self.assertRaises((ValueError,StateConflict)):agent_workflow.save_memory(self.store,payload)
        self.assertEqual(self.store.state_file.read_bytes(),before)

    def test_batches_advance_only_after_execution_continue_after_restart_and_never_repeat(self):
        first=self.batch_plan('a')
        self.assertNotIn('agentWork',self.store.load())
        state=self.execute(first)['state'];work=state['agentWork']
        self.assertEqual(work['completed'],['card:a']);self.assertEqual(work['status'],'ready')
        revision=work['version'];self.execute(first)
        self.assertEqual(self.store.load()['agentWork']['version'],revision)
        project_agent.PLANS.clear()
        second=self.batch_plan('b',work['id']);self.assertEqual(len(second['result']['batch']['completed']),1)
        saved=self.execute(second)['state'];self.assertEqual(saved['agentWork']['completed'],['card:a','card:b'])
        third=self.batch_plan('c',work['id']);saved=self.execute(third)['state']
        self.assertEqual(saved['agentWork']['status'],'complete')
        self.assertEqual(saved['agentWork']['completed'],['card:a','card:b','card:c'])
        self.assertEqual(saved['catalog']['characters'][0]['summary'],'new a')

    def test_continuation_rejects_completed_targets_and_parallel_stale_plans(self):
        work=self.execute(self.batch_plan('a'))['state']['agentWork']
        with self.assertRaisesRegex(ValueError,'已完成'):self.batch_plan('a',work['id'])
        left=self.batch_plan('b',work['id']);right=self.batch_plan('c',work['id'])
        self.execute(left)
        with self.assertRaises(StateConflict):self.execute(right)

    def test_old_browser_cannot_reset_server_owned_batch_progress(self):
        work=self.execute(self.batch_plan('a'))['state']['agentWork']
        state=self.store.load();state['agentWork']=None;self.store.save(state)
        self.assertEqual(self.store.load()['agentWork'],work)

    def test_plain_continue_binds_to_saved_remaining_manifest(self):
        work=self.execute(self.batch_plan('a'))['state']['agentWork']
        plan,_=self.plan([{'type':'card.update','id':'b','fields':{'summary':'new b'}}],input='继续')
        self.assertEqual(plan['result']['batch']['id'],work['id'])

    def test_changed_selected_version_blocks_execution_even_if_prompt_hash_is_unchanged(self):
        state=self.store.load();state['items']['a'].update(versions=[{'localUrl':'/media/first.png'}],activeIndex=0);self.store.save(state)
        plan,_=self.plan([{'type':'card.update','id':'a','fields':{'summary':'new'}}],
                         pageContext={'page':'characters','cardId':'a','versionIndex':0,'versionUrl':'/media/first.png'})
        state=self.store.load();state['items']['a']['versions'][0]['localUrl']='/media/replaced.png';self.store.save(state,background=True)
        with self.assertRaises(StateConflict):self.execute(plan)
        self.assertEqual(self.store.load()['catalog']['characters'][0]['summary'],'old a')

    def test_batch_manifest_rejects_foreign_ids_and_continuation_scope_expansion(self):
        before=self.store.load()
        with self.assertRaises(ValueError):
            self.plan([{'type':'card.update','id':'a','fields':{'summary':'new'}}],result={'batch':{'title':'改角色','cardIds':['foreign']}})
        self.assertEqual(self.store.load(),before)
        work=self.execute(self.batch_plan('a'))['state']['agentWork']
        with self.assertRaisesRegex(ValueError,'范围'):
            self.plan([{'type':'card.update','id':'b','fields':{'summary':'new'}}],continuationId=work['id'],
                      result={'batch':{'title':'扩大范围','cardIds':['b','c']}})


    def test_review_preview_normalizes_legacy_active_index_like_the_executor(self):
        state=self.store.load();state['items']['a'].update(versions=[{'localUrl':'/media/a.png','review':{'status':'pending'}}],activeIndex=-1)
        rows=agent_workflow.preview(state,[{'type':'review.set','id':'a','status':'needs_redo','note':'Need revision'}],project_agent.edit)
        before=json.loads(rows[0]['fields'][0]['before']);after=json.loads(rows[0]['fields'][0]['after'])
        self.assertEqual(before['status'],'pending');self.assertEqual(after['status'],'needs_redo')


if __name__=='__main__':unittest.main()

