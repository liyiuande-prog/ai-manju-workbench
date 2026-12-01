import base64
import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
import threading
import http.client as http_client
from unittest.mock import Mock, patch

from backend import ai_service
from backend import production
from backend.project_store import ProjectStore, StateConflict
from backend.workspace_store import create_project
from backend.workflow_adapter import compile_workflow
from backend import server


class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.id = create_project(self.root, {"title":"分集测试"})
        self.store = ProjectStore(self.root / "projects" / self.id)
        self.source("第一章。青年在雨夜车站发现一封信。第二章。他决定放弃乘坐末班车。")

    def tearDown(self):
        self.temp.cleanup()

    def source(self, text):
        return production.import_source(self.store, {"revision":self.store.load()["_revision"], "text":text})

    def analysis(self):
        return {"reasoning":"短故事适合1集", "episodes":[{"title":"雨夜来信", "synopsis":"青年发现信件并改变乘车计划", "startSegment":1, "endSegment":1, "cliffhanger":"信从何来"}]}

    def planned(self):
        state = self.store.load()
        with patch.object(ai_service, "complete", return_value=json.dumps(self.analysis())):
            production.analyze(self.root, state, {"durationSeconds":30}, lambda text:None)
        state = self.store.save(state)
        return production.confirm(self.store, {"revision":state["_revision"]})

    def shots(self):
        return {"characters":[{"name":"青年", "prompt":"young adult man in dark blue coat"}],
                "scenes":[{"name":"车站", "prompt":"empty rainy train station"}], "props":[],
                "shots":[{"title":f"镜头{i}","summary":"青年读信","prompt":"<Picture 1> character at <Picture 2>, close-up, one action, continuous shot",
                          "refs":[{"group":"characters","name":"青年"},{"group":"scenes","name":"车站"}],"chainPrevious":True} for i in range(6)]}

    def test_source_upload_decodes_gb18030_without_truncation(self):
        text="上传的中文小说"*100
        value=production.import_source(self.store,{"revision":self.store.load()["_revision"],"filename":"novel.txt","base64":base64.b64encode(text.encode("gb18030")).decode()})
        self.assertEqual(value["script"],text)
        self.assertEqual(value["production"]["source"]["characters"],len(text))
        self.assertTrue((self.store.root/"source"/value["production"]["source"]["originalFile"]).is_file())

    def test_analysis_proposal_needs_confirmation_and_covers_source(self):
        state=self.store.load()
        with patch.object(ai_service,"complete",return_value=json.dumps(self.analysis())):
            production.analyze(self.root,state,{"durationSeconds":30},lambda value:None)
        self.assertFalse(state["production"]["confirmed"])
        self.assertEqual(state["production"]["stage"],"review")
        self.assertEqual(state["production"]["coveredCharacters"],len(state["script"]))

    def test_analysis_cannot_silently_drop_source_segments(self):
        state=self.source("中文故事。"*2000)
        with patch.object(ai_service,"complete",return_value=json.dumps(self.analysis())):
            with self.assertRaisesRegex(ValueError,"遗漏"):
                production.analyze(self.root,state,{"durationSeconds":30},lambda value:None)

    def test_prepare_is_blocked_before_confirmation(self):
        with self.assertRaisesRegex(ValueError,"确认"):
            production.prepare(self.root,self.store.load(),{},lambda value:None)

    def test_prepare_binds_every_shot_and_gates_video_on_all_assets(self):
        state=self.planned()
        ep=state["production"]["episodes"][0]
        with patch.object(ai_service,"complete",return_value=json.dumps(self.shots())):
            production.prepare(self.root,state,{"episodeId":ep["id"]},lambda value:None)
        self.assertEqual(len(ep["videoIds"]),6)
        self.assertFalse(state["catalog"]["videos"][0]["defaultChainPrev"])
        self.assertTrue(state["catalog"]["videos"][1]["defaultChainPrev"])
        self.assertFalse(production.readiness(state,ep["id"])["ready"])
        for id in ep["assetIds"]:
            state["items"][id]={"versions":[{"localUrl":"/media/test.png"}]}
        self.assertTrue(production.readiness(state,ep["id"])["ready"])
        self.assertEqual(len(state["catalog"]["videos"][0]["defaultRefs"]),2)

    def test_invalid_reference_or_shot_count_rejected(self):
        state=self.planned();ep=state["production"]["episodes"][0]
        for wrong in (True,False):
            response=self.shots()
            if wrong:response["shots"][0]["refs"][0]["name"]="不存在的角色"
            else:response["shots"]=[]
            with patch.object(ai_service,"complete",return_value=json.dumps(response)):
                with self.assertRaises(ValueError):
                    production.prepare(self.root,copy.deepcopy(state),{"episodeId":ep["id"]},lambda value:None)

    def test_background_analysis_saves_results_and_clears_task(self):
        ai_service.save_config(self.root,{"baseUrl":"https://test.invalid/v1","model":"test"})
        with patch.object(ai_service,"complete",return_value=json.dumps(self.analysis())):
            job=production.start(self.root,self.store,{"revision":self.store.load()["_revision"],"action":"analyze","durationSeconds":30})
            for _ in range(100):
                result=production.status(self.store,job["jobId"])
                if result["status"]!="running":break
                time.sleep(.01)
        self.assertEqual(result["status"],"complete")
        self.assertIsNone(self.store.load()["productionTask"])
        self.assertEqual(len(self.store.load()["production"]["episodes"]),1)

    def test_model_fetch_and_connection_test_can_use_unsaved_settings(self):
        model_response=Mock(ok=True)
        model_response.json.return_value={"data":[{"id":"model-b"},{"id":"model-a"}]}
        payload={"baseUrl":"https://test.invalid/v1","model":"model-b","apiKey":"test-only-key"}
        with patch.object(ai_service.requests,"get",return_value=model_response) as call:
            result=ai_service.models(self.root,payload)
        self.assertEqual(result["models"],["model-a","model-b"])
        self.assertEqual(call.call_args.kwargs["headers"]["Authorization"],"Bearer test-only-key")
        with patch.object(ai_service,"complete",return_value="OK"):
            self.assertEqual(ai_service.test_connection(self.root,payload)["model"],"model-b")
        self.assertFalse((self.root/"ai-config.json").exists())

    def test_qwen_graph_preserves_all_executable_nodes_and_links(self):
        root=Path(__file__).resolve().parent.parent
        source=json.loads((root/"workflows/qwenimage2k.json").read_text(encoding="utf-8"))
        graph=compile_workflow(source)
        executable=[n for n in source["nodes"] if n["type"] not in ("MarkdownNote","Note")]
        self.assertEqual(len(graph),len(executable))
        links={link[0]:link for link in source["links"]}
        for node in executable:
            self.assertEqual(graph[str(node["id"])]["class_type"],node["type"])
            for field in node.get("inputs",[]):
                if field.get("link") is not None:
                    link=links[field["link"]]
                    self.assertEqual(graph[str(node["id"])]["inputs"][field["name"]],[str(link[1]),link[2]])
        self.assertEqual(graph["16"]["inputs"]["steps"],18)
        self.assertEqual(graph["14"]["inputs"]["sampler_name"],"res_multistep")
        self.assertTrue(graph["24"]["inputs"]["value"])
        self.assertEqual(graph["33"]["inputs"]["resolution"],2048)

    def test_http_video_submission_is_blocked_until_episode_assets_complete(self):
        state=self.planned()
        ep=state["production"]["episodes"][0]
        with patch.object(ai_service,"complete",return_value=json.dumps(self.shots())):
            production.prepare(self.root,state,{"episodeId":ep["id"]},lambda value:None)
        state=self.store.save(state)
        forwarded=[]
        def proxy(handler,*args):
            forwarded.append(args)
            handler._read_json_body()
            handler._send_json(200,{"prompt_id":"test-only"})
        with patch.multiple(server,DATA_DIR=self.root,STORE=ProjectStore(self.root)),patch.object(server.WorkbenchHandler,"_proxy_to_comfy",proxy):
            http=server.ThreadingHTTPServer(("127.0.0.1",0),server.WorkbenchHandler)
            thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
            def submit():
                conn=http_client.HTTPConnection("127.0.0.1",http.server_port)
                conn.request("POST","/comfy/prompt",'{}',{"Content-Type":"application/json","X-Manju-Kind":"video","X-Manju-Project":self.id,"X-Manju-Episode":ep["id"]})
                response=conn.getresponse();result=response.status;response.read();conn.close();return result
            try:
                self.assertEqual(submit(),409)
                self.assertFalse(forwarded)
                for id in ep["assetIds"]:state["items"][id]={"versions":[{"localUrl":"/media/test.png"}]}
                self.store.save(state)
                self.assertEqual(submit(),200)
                self.assertEqual(len(forwarded),1)
            finally:http.shutdown();http.server_close();thread.join()

    def test_prepare_120s_episode_uses_two_phase_batching_and_preserves_order(self):
        state = self.store.load()
        with patch.object(ai_service, "complete", return_value=json.dumps(self.analysis())):
            production.analyze(self.root, state, {"durationSeconds": 120}, lambda _: None)
        state = self.store.save(state)
        state = production.confirm(self.store, {"revision": state["_revision"]})
        ep = state["production"]["episodes"][0]

        calls = []
        messages = []
        def fake_complete(root, system, text, settings=None, max_tokens=16000):
            payload = json.loads(text)
            calls.append(payload)
            if "shotCount" in payload:
                self.assertIsNone(payload["shotCount"])  # Number of clips is decided by dramatic beats, not target / 5.
                return json.dumps({
                    "characters": [{"name": "林予安", "prompt": "16:9横版角色四视图制作设定。", "identityEn": "Lin Yuan, 20yo student"}],
                    "scenes": [{"name": "教学楼屋檐下", "prompt": "16:9横版影视环境设定图。", "identityEn": "rainy university eaves"}],
                    "props": [{"name": "黑色雨伞", "prompt": "16:9横版影视道具设定图。", "identityEn": "solid black umbrella"}],
                    "shotPlan": [{
                        "title": f"镜{i+1:02d}",
                        "summary": f"动作{i+1}",
                        "dialogue": "去图书馆？" if i == 0 else "",
                        "speaker": "林予安" if i == 0 else "",
                        "entryState": f"entry {i+1}",
                        "exitState": f"exit {i+1}",
                        "refs": [{"group": "characters", "name": "林予安"}, {"group": "scenes", "name": "教学楼屋檐下"}],
                        "chainPrevious": i > 0,
                    } for i in range(24)],
                }, ensure_ascii=False)
            batch = payload["batch"]
            return json.dumps({
                "shots": [{
                    "index": item["index"],
                    "prompt": f"subject_definitions:\n<Subject 1> is Lin Yuan from <Picture 1>.\nsummary:\n[reference generation] shot {item['index']}\nretention_analysis:\n<Subject 1> (appears in [Shot 1]): fully_preserved - keep.\ndetailed_description:\n[Shot 1] shot {item['index']}\noverall_soundscape:\nrain\nnon_diegetic_music:\nN/A",
                } for item in batch]
            }, ensure_ascii=False)

        with patch.object(ai_service, "complete", side_effect=fake_complete):
            production.prepare(self.root, state, {"episodeId": ep["id"]}, messages.append)

        # 1 plan call + 5 shot batches (5 + 5 + 5 + 5 + 4 = 24)
        self.assertEqual(len(calls), 6)
        self.assertEqual(len(ep["videoIds"]), 24)
        self.assertTrue(ep["prepared"])
        self.assertEqual(state["catalog"]["characters"][0]["identityEn"], "Lin Yuan, 20yo student")
        for idx, vid in enumerate(state["catalog"]["videos"], start=1):
            self.assertIn(f"shot {idx}", vid["prompt"])
        self.assertTrue(any("第 1–5/24 镜" in m for m in messages))
        self.assertTrue(any("第 21–24/24 镜" in m for m in messages))

    def test_prepare_auto_bisects_batch_when_model_hits_output_length_limit(self):
        state = self.planned()
        ep = state["production"]["episodes"][0]  # 30s -> 6 shots

        def fake_complete(root, system, text, settings=None, max_tokens=16000):
            payload = json.loads(text)
            if "shotCount" in payload:
                if "第1阶段工作" not in system:
                    raise ValueError("AI 输出超出上限，请减少集数、单集时长或单次内容后重试；未写入不完整结果")
                return json.dumps({
                    "characters": [{"name": "青年", "prompt": "16:9横版角色四视图制作设定。", "identityEn": "young man"}],
                    "scenes": [{"name": "车站", "prompt": "16:9横版影视环境设定图。", "identityEn": "rainy station"}],
                    "props": [],
                    "shotPlan": [{
                        "title": f"镜{i+1}", "summary": "读信", "dialogue": "", "speaker": "",
                        "refs": [{"group": "characters", "name": "青年"}, {"group": "scenes", "name": "车站"}],
                        "chainPrevious": i > 0,
                    } for i in range(6)],
                }, ensure_ascii=False)
            batch = payload["batch"]
            if len(batch) > 2:
                raise ValueError("AI 输出超出上限，请减少集数、单集时长或单次内容后重试；未写入不完整结果")
            return json.dumps({
                "shots": [{"index": item["index"], "prompt": f"detailed prompt for shot {item['index']}"} for item in batch]
            }, ensure_ascii=False)

        with patch.object(ai_service, "complete", side_effect=fake_complete):
            production.prepare(self.root, state, {"episodeId": ep["id"]}, lambda _: None)

        self.assertEqual(len(ep["videoIds"]), 6)
        self.assertEqual([v["prompt"] for v in state["catalog"]["videos"]], [f"detailed prompt for shot {i}" for i in range(1, 7)])

    def test_analyze_auto_duration_lets_ai_recommend_per_episode_seconds(self):
        state = self.store.load()
        captured = {}
        def fake_analyze(root, system, text, settings=None, max_tokens=12000):
            captured["system"] = system
            captured["text"] = text
            return json.dumps({
                "reasoning": "原文已有18镜，适合单集90秒",
                "recommendedDurationSeconds": 90,
                "episodes": [{"title": "雨夜来信", "synopsis": "雨夜共伞", "startSegment": 1, "endSegment": 1, "durationSeconds": 88, "cliffhanger": "别再忘了"}],
            }, ensure_ascii=False)
        with patch.object(ai_service, "complete", side_effect=fake_analyze):
            production.analyze(self.root, state, {"durationSeconds": 0}, lambda _: None)
        self.assertIn("自动推荐", captured["text"])
        self.assertEqual(state["production"]["durationMode"], "auto")
        # 88s is snapped cleanly to nearest 5s multiple -> 90s (18 shots)
        self.assertEqual(state["production"]["episodes"][0]["durationSeconds"], 90)
        from backend import project_agent
        state["production"]["episodes"] = []
        project_agent.validate(state, [{"type": "production.analyze", "durationSeconds": 0, "episodeCount": 0}])
