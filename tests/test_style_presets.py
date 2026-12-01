"""Tests for universal visual-style presets, Agent integration, production prompts, and HTTP endpoints."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend import ai_service
from backend import media_store
from backend import production
from backend import project_agent
from backend import server
from backend import shot_ops
from backend import style_presets
from backend.project_store import ProjectStore
from backend.workspace_store import create_project, delete_project, legacy_catalog, preview_deletion, project_store


class StylePresetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.base = Path(__file__).resolve().parent.parent
        self.legacy = ProjectStore(self.root)
        ai_service.save_config(self.root, {"baseUrl": "https://example.invalid/v1", "model": "test-model", "apiKey": "test-only"})

    def tearDown(self):
        self.temp.cleanup()

    def test_all_six_styles_have_complete_image_and_h3_video_templates(self):
        presets = style_presets.list_presets("16:9")
        names = [p["name"] for p in presets]
        self.assertEqual(names, ["3D 半写实国漫", "日式二维动画", "电影写实", "水墨国风", "MV 视觉风格", "自定义风格"])
        h3_sections = [
            "subject_definitions:",
            "summary:",
            "retention_analysis:",
            "detailed_description:",
            "overall_soundscape:",
            "non_diegetic_music:",
        ]
        for p in presets:
            for key in ("character", "scene", "propMultiView", "propSingleView", "video"):
                self.assertTrue(p["templates"][key].strip(), f"{p['id']} missing {key}")
            for group in ("characters", "scenes", "props"):
                self.assertTrue(p["negativeTemplates"][group].strip(), f"{p['id']} missing neg {group}")
            video = p["templates"]["video"]
            prev = -1
            for section in h3_sections:
                pos = video.find(section)
                self.assertGreater(pos, prev, f"{p['id']} missing or misordered {section}")
                prev = pos
            self.assertIn("N/A", video.split("non_diegetic_music:")[1])
            self.assertIn("The opening composition is anchored to the preceding clip's final frame at 0.00 seconds.", video)

    def test_mv_style_preset_aliases_and_html_dropdowns(self):
        for alias in ("MV 视觉风格", "MV", "音乐MV"):
            p = style_presets.resolve_preset(alias, ratio="16:9")
            self.assertEqual(p["id"], "music-video")
            self.assertIn("音乐录影带", p["styleZh"])
            self.assertIn("music video", p["styleEn"].lower())
            self.assertIn("卡拉OK字幕", p["negativeTemplates"]["characters"])
        html_files = sorted((self.base/"frontend/pages").glob("*.html"))
        self.assertGreaterEqual(len(html_files), 14)
        for page in html_files:
            self.assertIn("<option>MV 视觉风格</option>", page.read_text(encoding="utf-8"), page.name)

    def test_3d_donghua_is_generalized_from_chenmo_without_story_leaks(self):
        p = style_presets.resolve_preset("3D半写实国漫 · BJD骨相 · 近景人物戏")
        self.assertEqual(p["id"], "3d-donghua")
        self.assertIn("BJD", p["styleZh"])
        self.assertIn("柔润瓷肌", p["styleZh"])
        self.assertIn("【角色与时代】", p["templates"]["character"])
        self.assertIn("【四视图布局】", p["templates"]["character"])
        self.assertIn("【身份锁定】", p["templates"]["character"])
        self.assertIn("【材质与灯光】", p["templates"]["character"])
        self.assertIn("严禁分屏或多视角重复陈列道具", p["templates"]["propSingleView"])
        for preset in style_presets.list_presets("16:9"):
            self.assertIn("严禁分屏、多视图", preset["templates"]["propMultiView"], preset["id"])
            self.assertNotIn("右侧为侧面", preset["templates"]["propMultiView"], preset["id"])
        blob = json.dumps(p, ensure_ascii=False)
        for leak in ("陈默", "苏清颜", "王浩", "魏山", "县一中", "乞力马扎罗", "三个亿", "二十元"):
            self.assertNotIn(leak, blob)

    def test_ratio_9_16_updates_scene_and_prop_while_keeping_character_16_9(self):
        p = style_presets.resolve_preset("水墨国风", ratio="9:16")
        self.assertTrue(p["templates"]["character"].startswith("16:9横版"))
        self.assertTrue(p["templates"]["scene"].startswith("9:16竖版"))
        self.assertTrue(p["templates"]["propMultiView"].startswith("9:16竖版"))
        self.assertTrue(p["templates"]["propSingleView"].startswith("9:16竖版"))

    def test_custom_style_creation_and_agent_style_injection(self):
        pid = create_project(self.root, {
            "title": "水墨武侠测试",
            "style": "水墨国风",
            "ratio": "16:9",
        })
        store = project_store(self.root, pid, legacy_catalog(self.base)["project"]["id"], self.legacy)
        state = store.load()
        self.assertEqual(state["catalog"]["project"]["stylePresetId"], "ink-guofeng")

        captured = {}
        def fake_complete(root, system, text, settings=None, max_tokens=12000):
            captured["system"] = system
            captured["text"] = text
            return json.dumps({
                "content": "已按水墨国风模板新增角色",
                "actions": [{
                    "type": "card.add",
                    "group": "characters",
                    "id": "char_hero",
                    "fields": {"name": "沈清秋", "prompt": "16:9横版水墨国风角色四视图制作设定。"},
                }],
            }, ensure_ascii=False)

        with patch.object(ai_service, "complete", side_effect=fake_complete):
            plan = project_agent.plan(self.root, store, {"input": "按当前风格新建主角", "revision": state["_revision"]})

        self.assertIn("水墨国风", captured["system"])
        self.assertIn("subject_definitions:", captured["system"])
        self.assertIn("read.style_guide", captured["system"])
        executed = project_agent.execute(self.root, store, {"planId": plan["result"]["planId"]}, None)
        self.assertEqual(executed["status"], "complete")
        added_card = executed["state"]["catalog"]["characters"][0]
        self.assertIn("红色印章", added_card["negativePrompt"])
        self.assertEqual(added_card["defaultRatio"], "16:9")

    def test_agent_can_read_style_guide_for_all_or_specific_styles(self):
        pid = create_project(self.root, {"title": "自定义测试", "style": "自定义风格", "customStyleName": "复古港风胶片", "customStyleNote": "王家卫式霓虹雨夜胶片颗粒"})
        store = project_store(self.root, pid, legacy_catalog(self.base)["project"]["id"], self.legacy)
        state = store.load()
        self.assertEqual(state["catalog"]["project"]["styleName"], "复古港风胶片")
        self.assertEqual(state["catalog"]["project"]["stylePresetId"], "custom")
        self.assertEqual(state["catalog"]["project"]["customStyleNote"], "王家卫式霓虹雨夜胶片颗粒")

        responses = [
            json.dumps({"content": "先读取全部风格模板", "actions": [{"type": "read.style_guide", "style": "all"}]}),
            json.dumps({"content": "已为你汇总5套视觉风格的提示词模板", "actions": []}),
        ]
        with patch.object(ai_service, "complete", side_effect=responses) as complete:
            result = project_agent.plan(self.root, store, {"input": "列出全部视觉风格提示词", "revision": state["_revision"]})
        self.assertEqual(complete.call_count, 2)
        second_request = complete.call_args.args[2]
        for style_name in ("3D 半写实国漫", "日式二维动画", "电影写实", "水墨国风", "MV 视觉风格", "自定义风格"):
            self.assertIn(style_name, second_request)
        self.assertEqual(result["result"]["status"], "answered")

    def test_production_prepare_and_shot_rewrite_use_active_style_preset(self):
        pid = create_project(self.root, {"title": "日漫项目", "style": "日式二维动画", "ratio": "16:9"})
        store = project_store(self.root, pid, legacy_catalog(self.base)["project"]["id"], self.legacy)
        production.import_source(store, {"revision": store.load()["_revision"], "text": "第一章。少女在海边车站捡到一封信。"})
        state = store.load()
        with patch.object(ai_service, "complete", return_value=json.dumps({
            "reasoning": "短故事",
            "episodes": [{"title": "海边来信", "synopsis": "捡到信", "startSegment": 1, "endSegment": 1, "cliffhanger": "信封署名"}],
        })):
            production.analyze(self.root, state, {"durationSeconds": 30}, lambda _: None)
        state = store.save(state)
        state = production.confirm(store, {"revision": state["_revision"]})
        ep = state["production"]["episodes"][0]

        prep_system = {}
        def fake_prepare(root, system, text, settings=None, max_tokens=16000):
            prep_system["value"] = system
            return json.dumps({
                "characters": [{"name": "少女", "prompt": "16:9横版日式二维动画角色四视图制作设定。"}],
                "scenes": [{"name": "海边车站", "prompt": "16:9横版日式二维动画背景美术设定图。"}],
                "props": [],
                "shots": [{
                    "title": f"镜{i}", "summary": "捡信",
                    "prompt": "subject_definitions:\n<Subject 1> is girl from <Picture 1>.\n<Subject 2> is station from <Picture 2>.\nsummary:\n[reference generation] shot\nretention_analysis:\n<Subject 1> (appears in [Shot 1]): fully_preserved - keep.\ndetailed_description:\n[Shot 1] act\noverall_soundscape:\nwind\nnon_diegetic_music:\nN/A",
                    "refs": [{"group": "characters", "name": "少女"}, {"group": "scenes", "name": "海边车站"}],
                    "chainPrevious": i > 0,
                } for i in range(6)],
            }, ensure_ascii=False)

        with patch.object(ai_service, "complete", side_effect=fake_prepare):
            production.prepare(self.root, state, {"episodeId": ep["id"]}, lambda _: None)
        self.assertIn("日式二维动画", prep_system["value"])
        self.assertIn("赛璐璐", prep_system["value"])
        self.assertIn("directorAssessment", prep_system["value"])
        self.assertIn("色卡块", state["catalog"]["characters"][0]["negativePrompt"])

        state["items"] = {v["id"]: {"prompt": v["prompt"], "refs": [{"type": "asset", "assetId": r} for r in v["defaultRefs"]], "versions": []} for v in state["catalog"]["videos"]}
        store.save(state)
        rewrite_system = {}
        def fake_rewrite(root, system, text, settings=None, max_tokens=4000):
            rewrite_system["value"] = system
            return json.dumps({"prompt": "subject_definitions:\n<Subject 1> is girl from <Picture 1>."})
        with patch.object(ai_service, "complete", side_effect=fake_rewrite):
            shot_ops.rewrite(self.root, store, {"cardId": state["catalog"]["videos"][0]["id"], "instruction": "强化光影"})
        self.assertIn("日式二维动画", rewrite_system["value"])
        self.assertIn("2D cel animation", rewrite_system["value"])

    def test_http_style_presets_and_markdown_guide_endpoints(self):
        with patch.multiple(server, DATA_DIR=self.root, MEDIA_DIR=self.root / "media", STORE=ProjectStore(self.root)):
            http_server = server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler)
            thread = threading.Thread(target=http_server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", http_server.server_port, timeout=4)
                conn.request("GET", "/api/style-presets?ratio=9:16&style=%E7%94%B5%E5%BD%B1%E5%86%99%E5%AE%9E")
                resp = conn.getresponse()
                body = json.loads(resp.read())
                self.assertEqual(resp.status, 200)
                self.assertTrue(body["ok"])
                self.assertEqual(len(body["presets"]), 6)
                self.assertEqual(body["active"]["id"], "cinematic-live")
                self.assertTrue(body["active"]["templates"]["scene"].startswith("9:16竖版"))
                conn.close()

                conn2 = http.client.HTTPConnection("127.0.0.1", http_server.server_port, timeout=4)
                conn2.request("GET", "/docs/style-prompt-guide.md")
                resp2 = conn2.getresponse()
                md = resp2.read().decode("utf-8")
                self.assertEqual(resp2.status, 200)
                self.assertIn("3D 半写实国漫", md)
                self.assertIn("MV 视觉风格", md)
                self.assertIn("水墨国风", md)
                self.assertIn("subject_definitions:", md)
                conn2.close()
            finally:
                http_server.shutdown()
                http_server.server_close()
                thread.join()

    def test_project_scoped_media_http_serving_restore_and_deletion(self):
        pid = create_project(self.root, {"title": "隔离媒体测试", "style": "MV 视觉风格"})
        store = project_store(self.root, pid, legacy_catalog(self.base)["project"]["id"], self.legacy)
        png_bytes = b"\x89PNG\r\n\x1a\nFAKE_PNG_DATA"
        local_url, written_path = media_store.write(self.root, pid, "render_abc123.png", png_bytes)
        self.assertEqual(local_url, f"/media/{pid}/render_abc123.png")
        self.assertTrue(written_path.is_file())

        state = store.load()
        state["catalog"]["characters"] = [{"id": "char_1", "name": "主唱", "prompt": "mv portrait"}]
        state["items"]["char_1"] = {"prompt": "mv portrait", "versions": [{"localUrl": local_url}], "activeIndex": 0, "refs": []}
        store.save(state)

        (self.root / "media").mkdir(exist_ok=True)
        with patch.multiple(server, DATA_DIR=self.root, MEDIA_DIR=self.root / "media", STORE=self.legacy):
            http_server = server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler)
            thread = threading.Thread(target=http_server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", http_server.server_port, timeout=4)
                conn.request("GET", local_url)
                resp = conn.getresponse()
                data = resp.read()
                self.assertEqual(resp.status, 200)
                self.assertEqual(data, png_bytes)
                conn.close()

                conn_bad = http.client.HTTPConnection("127.0.0.1", http_server.server_port, timeout=4)
                conn_bad.request("GET", f"/media/{pid}/../state.json")
                resp_bad = conn_bad.getresponse()
                resp_bad.read()
                self.assertEqual(resp_bad.status, 400)
                conn_bad.close()

                # Test remove_media + backup restore with project-scoped URL
                state = store.load()
                state["items"]["char_1"]["versions"] = []
                state["items"]["char_1"]["activeIndex"] = -1
                saved = store.save(state)
                deleted = store.remove_media([local_url], saved["_revision"])
                self.assertEqual(deleted, ["render_abc123.png"])
                self.assertFalse(written_path.exists())
                backup_id = store.list_backups()[0]["id"]
                restored = store.restore(backup_id, store.load()["_revision"])
                self.assertEqual(restored["items"]["char_1"]["versions"][0]["localUrl"], local_url)
                self.assertTrue(written_path.is_file())

                # Test project deletion preview + delete with project-scoped URL
                plan = preview_deletion(self.root, self.base, self.legacy, pid)
                self.assertGreaterEqual(plan["mediaCount"], 1)
                delete_project(self.root, self.base, self.legacy, {"projectId": pid, "token": plan["token"], "confirmation": plan["title"]})
                self.assertFalse(written_path.exists())
            finally:
                http_server.shutdown()
                http_server.server_close()
                thread.join()


if __name__ == "__main__":
    unittest.main()
