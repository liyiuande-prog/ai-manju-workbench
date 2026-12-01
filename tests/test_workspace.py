"""Project isolation and the real AI request boundary, without paid API calls."""
import json
from pathlib import Path
import tempfile
import http.client
import threading
import unittest
from unittest.mock import Mock, patch

from backend import ai_service
from backend.project_store import ProjectStore, StateConflict
from backend.workspace_store import create_project, legacy_catalog, list_projects, project_store
from backend import server


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.original = ProjectStore(self.root)
        self.base = self.root/'bundled';(self.base/'frontend/js').mkdir(parents=True)
        catalog={'project': {'id': 'fixture-legacy', 'title': 'Synthetic workbench fixture', 'dataVersion': 10, 'era': 'Modern', 'styleName': '3D 半写实国漫', 'defaultRatio': '16:9', 'speakers': [], 'notes': []}, 'characters': [{'id': 'char_one', 'code': 'C1', 'name': 'Test character', 'prompt': 'an adult wearing a blue coat'}], 'scenes': [{'id': 'scene_one', 'code': 'S1', 'name': 'Test shop', 'prompt': 'an empty bookshop'}], 'props': [{'id': 'prop_one', 'code': 'P1', 'name': 'Test book', 'prompt': 'a closed book'}], 'videos': [{'id': 'vid_01', 'code': 'V1', 'title': 'First test shot', 'prompt': 'A person enters the bookshop.', 'duration': 5, 'defaultRefs': ['char_one', 'scene_one'], 'defaultChainPrev': False}, {'id': 'vid_02', 'code': 'V2', 'title': 'Second test shot', 'prompt': 'The person opens a book.', 'duration': 5, 'defaultRefs': ['char_one', 'scene_one'], 'defaultChainPrev': True}]}
        (self.base/'frontend/js/story_data.js').write_text('window.MANJU_STORY_DATA = '+json.dumps(catalog)+';',encoding='utf-8')
        self.legacy_id = legacy_catalog(self.base)["project"]["id"]

    def tearDown(self):
        self.temp.cleanup()

    def store(self, id):
        return project_store(self.root, id, self.legacy_id, self.original)

    def create(self, title="测试漫剧"):
        return create_project(self.root, {"title": title, "ratio": "9:16"})

    def test_new_projects_have_separate_scripts_settings_and_revisions(self):
        first, second = self.create("第一部"), self.create("第二部")
        state = self.store(first).load()
        state["script"] = "只属于第一部的剧本"
        self.store(first).save(state)
        self.assertEqual(self.store(second).load()["script"], "")
        self.assertEqual(self.store(second).load()["settings"]["globalRatio"], "9:16")
        self.assertFalse(self.original.state_file.exists())
        self.assertIs(self.store(first), self.store(first))
        self.assertEqual(len(list_projects(self.root, self.base, self.original)), 3)

    def test_project_traversal_is_rejected(self):
        for value in ("../media", "projects/test", "project_../../state", "unknown"):
            with self.assertRaises(ValueError):
                self.store(value)

    def test_legacy_null_pipeline_is_listed_as_legacy(self):
        catalog=legacy_catalog(self.base)
        self.original.save({"initialized":True,"_revision":0,"projectId":self.legacy_id,"catalog":catalog,
                            "items":{},"production":None})
        result=list_projects(self.root,self.base,self.original)
        self.assertEqual(result[0]["productionStage"],"legacy")

    def test_cross_project_and_stale_saves_are_rejected(self):
        first, second = self.create(), self.create()
        state = self.store(first).load()
        self.store(first).save(state)
        with self.assertRaises(StateConflict):
            self.store(first).save(state)
        with self.assertRaises(StateConflict):
            self.store(first).save(self.store(second).load())

    def test_catalog_and_backup_restore_stay_in_their_project(self):
        first = self.create()
        store = self.store(first)
        state = store.load()
        state["catalog"]["characters"].append({"id":"char_one", "name":"测试角色", "prompt":"a portrait"})
        store.save(state)
        state = store.load()
        state["script"] = "新剧本"
        store.save(state)
        restored = store.restore(store.list_backups()[0]["id"], store.load()["_revision"])
        self.assertEqual(restored["catalog"]["characters"][0]["id"], "char_one")

    def test_duplicate_catalog_ids_are_rejected(self):
        store = self.store(self.create())
        state = store.load()
        state["catalog"]["characters"] = [{"id":"a"}, {"id":"a"}]
        with self.assertRaises(ValueError):
            store.save(state)

    def test_blank_title_and_bad_ratio_are_rejected(self):
        for value in ({"title":"  "}, {"title":"x", "ratio":"1:1"}):
            with self.assertRaises(ValueError):
                create_project(self.root, value)

    def test_api_config_never_returns_the_secret_and_empty_preserves_it(self):
        secret = "test-only-not-a-real-key"
        result = ai_service.save_config(self.root, {"baseUrl":"http://localhost:11434/v1", "model":"local", "apiKey":secret})
        self.assertNotIn(secret, json.dumps(result))
        self.assertTrue(result["hasKey"])
        ai_service.save_config(self.root, {"baseUrl":"http://localhost:11434/v1", "model":"local", "apiKey":""})
        self.assertTrue(ai_service.config(self.root)["hasKey"])
        ai_service.save_config(self.root, {"baseUrl":"http://localhost:11434/v1", "model":"local", "clearKey":True})
        self.assertFalse(ai_service.config(self.root)["hasKey"])

    def test_agent_sends_correct_model_and_returns_reviewable_cards(self):
        ai_service.save_config(self.root, {"baseUrl":"https://example.invalid/v1", "model":"test-model", "apiKey":"test-only"})
        result = {"cards":[{"name":"角色一", "prompt":"a person"}]}
        response = Mock(ok=True)
        response.json.return_value = {"choices":[{"message":{"content":json.dumps(result)}}]}
        with patch.object(ai_service.requests, "post", return_value=response) as call:
            value = ai_service.run(self.root, {"task":"characters", "input":"提取角色", "context":"测试剧本"})
        self.assertEqual(value["cards"], result["cards"])
        self.assertEqual(call.call_args.args[0], "https://example.invalid/v1/chat/completions")
        self.assertEqual(call.call_args.kwargs["json"]["model"], "test-model")
        self.assertEqual(call.call_args.kwargs["headers"]["Authorization"], "Bearer test-only")
        self.assertFalse((self.root / "state.json").exists())

    def test_changing_api_destination_does_not_reuse_a_secret_silently(self):
        ai_service.save_config(self.root, {"baseUrl":"https://first.invalid/v1", "model":"test", "apiKey":"test-only"})
        with self.assertRaises(ValueError):
            ai_service.save_config(self.root, {"baseUrl":"https://second.invalid/v1", "model":"test", "apiKey":""})
        self.assertEqual(ai_service.config(self.root)["baseUrl"], "https://first.invalid/v1")

    def test_api_error_does_not_expose_upstream_payload(self):
        ai_service.save_config(self.root, {"baseUrl":"https://example.invalid/v1", "model":"test", "apiKey":"test-only"})
        response = Mock(ok=False, status_code=401, text="secret provider diagnostic")
        with patch.object(ai_service.requests, "post", return_value=response):
            with self.assertRaises(ValueError) as raised:
                ai_service.run(self.root, {"task":"chat", "input":"你好"})
        self.assertNotIn("secret", str(raised.exception))

    def test_unstructured_agent_response_cannot_be_applied_as_cards(self):
        ai_service.save_config(self.root, {"baseUrl":"https://example.invalid/v1", "model":"test"})
        response = Mock(ok=True)
        response.json.return_value = {"choices":[{"message":{"content":"请先完善剧本"}}]}
        with patch.object(ai_service.requests, "post", return_value=response):
            result = ai_service.run(self.root, {"task":"storyboard", "input":"分镜"})
        self.assertIsNone(result["cards"])


class WorkspaceHTTPTests(unittest.TestCase):
    def test_separate_pages_project_api_and_ai_config_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.multiple(server, DATA_DIR=root, MEDIA_DIR=root / "media", STORE=ProjectStore(root)):
                http_server = server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler)
                thread = threading.Thread(target=http_server.serve_forever, daemon=True)
                thread.start()
                def request(method, path, body=None):
                    conn = http.client.HTTPConnection("127.0.0.1", http_server.server_port)
                    conn.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type":"application/json"})
                    response = conn.getresponse()
                    result = response.read()
                    status = response.status
                    conn.close()
                    return status, result
                try:
                    for page in ("projects", "project", "script", "characters", "scenes", "props", "storyboard", "library", "agent", "exports"):
                        status, html = request("GET", f"/{page}.html")
                        self.assertEqual(status, 200)
                        self.assertIn(f'data-page="{page}"'.encode(), html)
                    self.assertEqual(request("GET", "/settings.html")[0], 302)
                    status, raw = request("POST", "/api/projects", {"title":"HTTP 测试项目"})
                    self.assertEqual(status, 201)
                    id = json.loads(raw)["projectId"]
                    state = json.loads(request("GET", f"/api/state?projectId={id}")[1])
                    self.assertEqual(state["catalog"]["project"]["title"], "HTTP 测试项目")
                    state["script"] = "独立剧本"
                    self.assertEqual(request("POST", f"/api/state?projectId={id}", state)[0], 200)
                    self.assertFalse(json.loads(request("GET", "/api/state")[1])["initialized"])
                    status, config = request("POST", "/api/ai/config", {"baseUrl":"https://test.invalid/v1", "model":"test", "apiKey":"test-only-secret"})
                    self.assertEqual(status, 200)
                    self.assertNotIn(b"test-only-secret", config)
                    self.assertNotIn(b"test-only-secret", request("GET", "/api/ai/config")[1])
                    self.assertEqual(request("GET", "/data/ai-config.json")[0], 404)
                finally:
                    http_server.shutdown()
                    http_server.server_close()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
