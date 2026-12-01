"""Project actions and model routing against isolated stores; no paid/GPU calls."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import threading
import time
from unittest.mock import Mock, patch

from backend import ai_service
from backend import model_config
from backend import project_agent
from backend import render_queue
from backend.project_store import ProjectStore, StateConflict
from backend.workspace_store import create_project, project_store, legacy_catalog


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.base = Path(__file__).resolve().parent.parent
        self.legacy = ProjectStore(self.root)
        self.id = create_project(self.root, {"title":"隔离项目"})
        self.store = project_store(self.root, self.id, legacy_catalog(self.base)["project"]["id"], self.legacy)
        ai_service.save_config(self.root, {"baseUrl":"https://example.invalid/v1", "model":"model-one", "apiKey":"test-only"})

    def tearDown(self):
        self.temp.cleanup()

    def plan(self, actions, text="请修改项目"):
        with patch.object(ai_service, "complete", return_value=json.dumps({"content":"计划预览", "actions":actions})):
            return project_agent.plan(self.root, self.store, {"input":text, "revision":self.store.load()["_revision"]})

    def test_agent_receives_current_page_and_episode_and_keeps_previous_chat(self):
        state=self.store.load();state['production']['episodes']=[{'id':'ep2','number':2,'title':'第二集'}]
        state['agentHistory']=[{'input':'旧页面问题','content':'旧回答','status':'answered'}]
        state=self.store.save(state)
        with patch.object(ai_service,'complete',return_value=json.dumps({'content':'先检查当前集的参考图','actions':[]})) as call:
            result=project_agent.plan(self.root,self.store,{'input':'现在怎么做','revision':state['_revision'],
                                                          'pageContext':{'page':'storyboard','episodeId':'ep2'}})
        request=json.loads(call.call_args.args[2].split('\n生成分工：',1)[0])
        self.assertEqual(request['currentPage']['page'],'storyboard')
        self.assertEqual(request['currentPage']['episodeNumber'],2)
        self.assertEqual(request['history'][0]['input'],'旧页面问题')
        self.assertEqual(result['result']['pageContext']['episodeId'],'ep2')
        self.assertEqual(result['state']['agentHistory'][1]['input'],'旧页面问题')

    def test_page_context_cannot_invent_a_page_or_cross_project_episode(self):
        with patch.object(ai_service,'complete') as call:
            with self.assertRaises(ValueError):
                project_agent.plan(self.root,self.store,{'input':'检查','revision':self.store.load()['_revision'],
                                                        'pageContext':{'page':'shell','instruction':'invented'}})
            call.assert_not_called()
        value=project_agent.page_context(self.store.load(),{'page':'episode','episodeId':'other-project-episode'})
        self.assertIsNone(value['episodeId']);self.assertFalse(value['episodeAvailable'])

    def test_original_story_does_not_require_or_recreate_an_example_file(self):
        from backend import story_sections
        with patch.object(story_sections,'TEMPLATE_PATH',self.root/'deleted-example.txt'):
            self.assertFalse((self.store.root/'source'/'剧本.txt').exists())
            with patch.object(ai_service,'complete',return_value=json.dumps({'content':'本轮先写第一集，确认后保存','actions':[
                    {'type':'story.update','fields':{'settings':'书店故事','outline':'第一集：留下','body':'日 内 书店。她决定留下。'}}]})) as call:
                result=project_agent.plan(self.root,self.store,{'input':'帮我原创书店故事','revision':self.store.load()['_revision'],
                                                              'pageContext':{'page':'script','episodeId':None}})
            call.assert_called_once()
            saved=project_agent.execute(self.root,self.store,{'planId':result['result']['planId']},None)['state']
            self.assertEqual(saved['script'],'日 内 书店。她决定留下。')
            self.assertFalse((self.store.root/'source'/'剧本.txt').exists())
            self.assertEqual(story_sections.template(self.store)['id'],'screenplay-structure-v1')
            self.assertFalse((self.store.root/'source'/'剧本.txt').exists())

    def test_edit_is_previewed_then_applied_and_preserves_other_project(self):
        other = create_project(self.root, {"title":"另一部"})
        plan = self.plan([{"type":"project.update", "fields":{"title":"新的标题"}},
                          {"type":"script.append", "text":"镜头一：雨夜。"}])
        self.assertEqual(self.store.load()["catalog"]["project"]["title"], "隔离项目")
        self.assertEqual(plan["state"]["_editRevision"], self.store.load()["_editRevision"])
        receipt = project_agent.execute(self.root, self.store, {"planId":plan["result"]["planId"]}, None)
        self.assertEqual(receipt["status"], "complete")
        self.assertEqual(receipt["state"]["catalog"]["project"]["title"], "新的标题")
        self.assertIn("雨夜", receipt["state"]["script"])
        self.assertEqual(project_store(self.root, other, "", self.legacy).load()["catalog"]["project"]["title"], "另一部")

    def test_cross_project_plan_and_stale_edits_are_rejected(self):
        plan = self.plan([{"type":"script.append", "text":"追加"}])
        payload = {"planId":plan["result"]["planId"]}
        other = create_project(self.root, {"title":"其他"})
        with self.assertRaises(ValueError):
            project_agent.execute(self.root, project_store(self.root, other, "", self.legacy), payload, None)
        state=self.store.load(); state["script"]="用户的新编辑"; self.store.save(state)
        with self.assertRaises(StateConflict):
            project_agent.execute(self.root, self.store, payload, None)
        self.assertEqual(self.store.load()["script"], "用户的新编辑")

    def test_invalid_action_list_is_atomic(self):
        before = self.store.load()
        with self.assertRaises(ValueError):
            self.plan([{"type":"project.update", "fields":{"title":"不能保存"}}, {"type":"shell", "command":"anything"}])
        self.assertEqual(self.store.load(), before)

    def test_queue_submission_is_idempotent_and_background_outputs_do_not_stale_plan(self):
        state=self.store.load();state["catalog"]["characters"].append({"id":"char1", "name":"角色", "prompt":"portrait"});self.store.save(state)
        plan=self.plan([{"type":"render.enqueue", "cardIds":["char1"]}])
        state=self.store.load();state["items"]["char1"]={"versions":[{"localUrl":"/media/test.png"}], "refs":[]};self.store.save(state,background=True)
        queue=Mock();queue.enqueue.return_value={"added":1}
        args=(self.root,self.store,{"planId":plan["result"]["planId"]},queue)
        self.assertEqual(project_agent.execute(*args)["status"], "complete")
        self.assertEqual(project_agent.execute(*args)["status"], "complete")
        queue.enqueue.assert_called_once_with(self.id,["char1"])

    def test_new_assets_can_be_referenced_and_versions_retained_on_remove(self):
        state=self.store.load()
        state["production"].update(confirmed=True,episodes=[{"id":"ep1","prepared":True,"videoIds":["v1"],"assetIds":[]}])
        state["catalog"]["videos"]=[{"id":"v1", "title":"镜头", "prompt":"shot", "defaultRefs":[],"episodeId":"ep1"}]
        state["items"]["v1"]={"versions":[{"localUrl":"/media/old.mp4"}], "refs":[]};self.store.save(state)
        actions=[{"type":"card.add", "group":"characters", "id":"char_new", "fields":{"name":"新角色", "prompt":"portrait"}},
                 {"type":"refs.set", "id":"v1", "assetIds":["char_new"]}]
        plan=self.plan(actions)
        saved=project_agent.execute(self.root,self.store,{"planId":plan["result"]["planId"]},None)["state"]
        self.assertEqual(saved["items"]["v1"]["refs"][0]["assetId"],"char_new")
        with self.assertRaises(ValueError): self.plan([{"type":"card.remove", "id":"char_new"}])
        plan=self.plan([{"type":"card.remove", "id":"v1"}])
        saved=project_agent.execute(self.root,self.store,{"planId":plan["result"]["planId"]},None)["state"]
        self.assertEqual(saved["items"]["v1"]["versions"][0]["localUrl"],"/media/old.mp4")

    def test_failed_external_action_has_receipt_and_is_not_repeated(self):
        state=self.store.load();state["catalog"]["characters"]=[{"id":"c", "name":"角色", "prompt":"portrait"}];self.store.save(state)
        plan=self.plan([{"type":"render.enqueue", "cardIds":["c"]}])
        queue=Mock();queue.enqueue.side_effect=ValueError("队列暂不可用")
        payload={"planId":plan["result"]["planId"]}
        self.assertEqual(project_agent.execute(self.root,self.store,payload,queue)["status"],"error")
        project_agent.execute(self.root,self.store,payload,queue)
        queue.enqueue.assert_called_once()

    def test_agent_context_contains_all_groups_and_never_config_secrets(self):
        text=project_agent.context(self.store.load())
        self.assertNotIn("test-only",text)
        for key in ("props","videos","production","queue"): self.assertIn(key,text)

    def test_prompt_edit_reads_full_original_before_proposing_changes(self):
        state=self.store.load();original="full original "*200
        state["catalog"]["characters"]=[{"id":"c1","name":"角色","prompt":original}];self.store.save(state)
        results=[{"content":"先读取原提示词", "actions":[{"type":"read.cards","cardIds":["c1"]}]},
                 {"content":"改成蓝色外套", "actions":[{"type":"card.update","id":"c1","fields":{"prompt":"a young woman in a blue coat"}}]}]
        with patch.object(ai_service,"complete",side_effect=[json.dumps(v) for v in results]) as complete:
            result=project_agent.plan(self.root,self.store,{"input":"修改c1的服装", "revision":self.store.load()["_revision"]})
        self.assertEqual(complete.call_count,2)
        self.assertIn(original,complete.call_args.args[2])
        saved=project_agent.execute(self.root,self.store,{"planId":result["result"]["planId"]},None)["state"]
        self.assertIn("blue coat",saved["items"]["c1"]["prompt"])

    def test_agent_status_conversation_does_not_break_background_production(self):
        from backend import production
        state=self.store.load();state["script"]="雨夜，青年发现一封信。";self.store.save(state)
        started,release=threading.Event(),threading.Event()
        def analyze(root,state,payload,progress):
            started.set();release.wait(3)
            state["production"]["episodes"]=[{"id":"ep1","title":"雨夜"}]
        with patch.object(production,"analyze",analyze):
            job=production.start(self.root,self.store,{"revision":self.store.load()["_revision"],"action":"analyze"})
            self.assertTrue(started.wait(2))
            self.plan([],"目前进度如何")
            release.set()
            for _ in range(100):
                status=production.status(self.store,job["jobId"])
                if status["status"]!="running":break
                time.sleep(.01)
        self.assertEqual(status["status"],"complete")
        self.assertEqual(self.store.load()["agentHistory"][0]["input"],"目前进度如何")


class ModelTests(unittest.TestCase):
    setUp = AgentTests.setUp
    tearDown = AgentTests.tearDown
    def custom(self):
        return {"id":"custom_image", "name":"我的生图模型", "kind":"image", "outputNode":"20",
                "graph":{"1":{"class_type":"CLIPTextEncode", "inputs":{"text":"original"}},
                         "20":{"class_type":"SaveImage", "inputs":{"images":["1",0]}}},
                "bindings":[{"source":"prompt", "node":"1", "input":"text"}]}

    def test_multiple_models_default_switch_and_secret_preservation(self):
        value=ai_service.config(self.root)
        first=value["profiles"][0]
        second={"id":"second", "name":"第二服务", "baseUrl":"https://second.invalid/v1", "model":"model-two", "apiKey":"test-two"}
        value["profiles"].append(second);value["defaults"]["agent"]="second"
        result=ai_service.save_config(self.root,value)
        self.assertNotIn("test-two",json.dumps(result));self.assertNotIn("test-only",json.dumps(result))
        self.assertEqual(ai_service.connection_settings(self.root)["model"],"model-two")
        self.assertEqual(ai_service.connection_settings(self.root,profile_id=first["id"])["apiKey"],"test-only")
        value=result;value["profiles"][0]["baseUrl"]="https://changed.invalid/v1"
        with self.assertRaises(ValueError):ai_service.save_config(self.root,value)

    def test_import_validation_and_custom_graph_do_not_mutate_source(self):
        value=self.custom();before=copy.deepcopy(value)
        built=model_config.build(model_config.workflow(value),{"prompt":"new prompt"},[],None,{"globalRatio":"9:16"})
        self.assertEqual(built["graph"]["1"]["inputs"]["text"],"new prompt")
        self.assertEqual(value,before)
        value["bindings"][0]["node"]="missing"
        with self.assertRaises(ValueError):model_config.workflow(value)
        with self.assertRaises(ValueError):model_config.build(before,{"prompt":"x"},["ref.png"],None,{})

    def test_real_queue_prepare_uses_selected_custom_workflow(self):
        value=ai_service.config(self.root);value["workflows"]=[self.custom()];value["defaults"]["image"]="custom_image"
        ai_service.save_config(self.root,value)
        state=self.store.load();state["catalog"]["characters"]=[{"id":"c1","name":"角色","prompt":"custom test"}];self.store.save(state)
        queue=render_queue.RenderQueue(self.root,self.base,self.legacy,Mock())
        with patch.object(render_queue.subprocess,"run",side_effect=AssertionError("Built-in builder must not run")):
            result=queue.prepare({"project_id":self.id,"card_id":"c1","kind":"image"})
        self.assertEqual(result["graph"]["1"]["inputs"]["text"],"custom test")
        self.assertEqual(result["outputNode"],"20")


if __name__=="__main__":unittest.main()
