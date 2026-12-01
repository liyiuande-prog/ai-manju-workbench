"""Tests for multimodal vision support, fast-paced one-take presets, last-frame alignment, and Agent read.frame."""
import base64
import http.client
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from backend import ai_service
from backend import media_store
from backend import production
from backend import project_agent
from backend import server
from backend import shot_ops
from backend import style_presets
from backend.project_store import ProjectStore
from backend.workspace_store import create_project, legacy_catalog, project_store


def _make_png_bytes(width=64, height=36, color=(80, 120, 200)):
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


class VisionAndPacingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.base = Path(__file__).resolve().parent.parent
        self.legacy = ProjectStore(self.root)
        ai_service.save_config(
            self.root,
            {"baseUrl": "https://example.invalid/v1", "model": "vision-model", "apiKey": "test-only"},
        )

    def tearDown(self):
        self.temp.cleanup()

    # 1. Multimodal vision support in ai_service.py
    def test_encode_image_data_url_compresses_and_resizes_large_png(self):
        big_png = self.root / "big.png"
        big_png.write_bytes(_make_png_bytes(2400, 1350, (30, 60, 90)))
        data_url = ai_service.encode_image_data_url(big_png, max_side=1280)
        self.assertTrue(data_url.startswith("data:image/jpeg;base64,"))
        raw = base64.b64decode(data_url.split(",", 1)[1])
        with Image.open(io.BytesIO(raw)) as img:
            self.assertLessEqual(max(img.width, img.height), 1280)
            self.assertEqual(img.width, 1280)
            self.assertEqual(img.height, 720)

    def test_complete_sends_multipart_with_images_and_plain_text_without(self):
        sample = self.root / "frame.png"
        sample.write_bytes(_make_png_bytes(160, 90))
        ok_resp = Mock(ok=True, status_code=200)
        ok_resp.json.return_value = {"choices": [{"finish_reason": "stop", "message": {"content": "OK"}}]}

        with patch.object(ai_service.requests, "post", return_value=ok_resp) as post:
            ai_service.complete(self.root, "sys", "plain text")
        sent_plain = post.call_args.kwargs["json"]["messages"][1]["content"]
        self.assertEqual(sent_plain, "plain text")

        with patch.object(ai_service.requests, "post", return_value=ok_resp) as post:
            ai_service.complete(
                self.root,
                "sys",
                "check this frame",
                images=[{"label": "上一镜尾帧", "path": sample}],
            )
        sent_multi = post.call_args.kwargs["json"]["messages"][1]["content"]
        self.assertIsInstance(sent_multi, list)
        self.assertEqual(sent_multi[0], {"type": "text", "text": "check this frame"})
        self.assertEqual(sent_multi[1], {"type": "text", "text": "上一镜尾帧"})
        self.assertEqual(sent_multi[2]["type"], "image_url")
        self.assertTrue(sent_multi[2]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

        bad_resp = Mock(ok=False, status_code=400)
        with patch.object(ai_service.requests, "post", return_value=bad_resp):
            with self.assertRaisesRegex(ValueError, "不支持图片多模态输入"):
                ai_service.complete(
                    self.root,
                    "sys",
                    "check",
                    images=[{"label": "尾帧", "path": sample}],
                )

    # 2. Fast-paced short drama & one-take rules in style_presets.py
    def test_style_presets_fast_pacing_and_shooting_modes(self):
        row5 = next(r for r in style_presets.H3_TIMECODE_TABLE if r["nominalSeconds"] == 5)
        self.assertEqual(row5["vocalStart"], "00:00.350")
        self.assertEqual(row5["vocalEndMax"], "00:04.700")
        self.assertEqual(row5["maxChineseChars"], 24)

        self.assertIn("dialogue_exchange", style_presets.VIDEO_VOCAL_MODES)
        self.assertIn("(S1)", style_presets.VIDEO_VOCAL_MODES["dialogue_exchange"])
        self.assertIn("(S2)", style_presets.VIDEO_VOCAL_MODES["dialogue_exchange"])

        onetake_sys = style_presets.build_production_system_prompt("3D 半写实国漫", shooting_mode="onetake")
        standard_sys = style_presets.build_production_system_prompt("3D 半写实国漫", shooting_mode="standard")
        self.assertIn("一镜到底", onetake_sys)
        self.assertIn("物理入画", onetake_sys)
        self.assertIn("常规影视切镜", standard_sys)

        align_sys = style_presets.build_lastframe_align_system_prompt("3D 半写实国漫", shooting_mode="onetake")
        for key in ("observedPrevLastFrame", "continuityIssuesFixed", "recommendedChainPrevious", "chainReason", "prompt"):
            self.assertIn(key, align_sys)
        self.assertIn("00:00.350", align_sys)

        guide = style_presets.export_markdown_guide()
        self.assertIn("00:00.350", guide)
        self.assertIn("dialogue_exchange", guide)
        self.assertIn("看尾帧对齐改写", guide)
        self.assertIn("read.frame", guide)

    # 3. shootingMode persistence & validation in production.py and project_agent.py
    def test_production_analyze_persists_shooting_mode_and_passes_to_prepare(self):
        pid = create_project(self.root, {"title": "快节奏测试", "style": "3D 半写实国漫"})
        store = project_store(self.root, pid, legacy_catalog(self.base)["project"]["id"], self.legacy)
        production.import_source(store, {"revision": store.load()["_revision"], "text": "第一章。雨夜屋檐下两人对话。"})

        # New projects default to standard coverage; explicitly selected one-take remains supported.
        state = store.load()
        analysis_resp = json.dumps({
            "reasoning": "紧凑单集",
            "episodes": [{"title": "雨夜屋檐", "synopsis": "屋檐相遇", "startSegment": 1, "endSegment": 1, "cliffhanger": "撑伞"}],
        }, ensure_ascii=False)
        with patch.object(ai_service, "complete", return_value=analysis_resp):
            production.analyze(self.root, state, {"durationSeconds": 30}, lambda _: None)
        self.assertEqual(state["production"]["shootingMode"], "standard")

        # Explicit standard shootingMode persists and propagates to prepare()
        with patch.object(ai_service, "complete", return_value=analysis_resp):
            production.analyze(self.root, state, {"durationSeconds": 30, "shootingMode": "standard"}, lambda _: None)
        self.assertEqual(state["production"]["shootingMode"], "standard")
        state = store.save(state)
        state = production.confirm(store, {"revision": state["_revision"]})
        ep = state["production"]["episodes"][0]

        captured_sys = {}
        def fake_prepare(root, system, text, settings=None, max_tokens=16000):
            captured_sys["system"] = system
            captured_sys["payload"] = json.loads(text)
            return json.dumps({
                "characters": [{"name": "女主", "prompt": "16:9横版角色四视图。"}],
                "scenes": [{"name": "屋檐", "prompt": "16:9横版纯空景。"}],
                "props": [],
                "shots": [{
                    "title": f"镜{i+1}", "summary": "动作", "prompt": f"shot {i+1}",
                    "refs": [{"group": "characters", "name": "女主"}, {"group": "scenes", "name": "屋檐"}],
                    "chainPrevious": False,
                } for i in range(6)],
            }, ensure_ascii=False)

        with patch.object(ai_service, "complete", side_effect=fake_prepare):
            production.prepare(self.root, state, {"episodeId": ep["id"]}, lambda _: None)
        self.assertIn("常规影视切镜", captured_sys["system"])
        self.assertEqual(captured_sys["payload"]["shootingMode"], "standard")

        # Agent action validation for shootingMode
        state["production"]["episodes"] = []
        project_agent.validate(state, [{"type": "production.analyze", "durationSeconds": 0, "episodeCount": 0, "shootingMode": "standard"}])
        with self.assertRaises(ValueError):
            project_agent.validate(state, [{"type": "production.analyze", "durationSeconds": 30, "episodeCount": 1, "shootingMode": "invalid"}])

    # 4. shot_ops.align_with_prev_frame & HTTP POST /api/shots/align-last-frame
    def _setup_episode_with_shots(self):
        pid = create_project(self.root, {"title": "尾帧对齐测试", "style": "3D 半写实国漫"})
        store = project_store(self.root, pid, legacy_catalog(self.base)["project"]["id"], self.legacy)
        state = store.load()
        state["production"] = {
            "stage": "prepared",
            "confirmed": True,
            "shootingMode": "onetake",
            "episodes": [{"id": "ep_1", "number": 1, "title": "屋檐雨", "prepared": True, "videoIds": ["vid_1", "vid_2", "vid_3"], "assetIds": ["char_girl", "char_boy", "scene_eaves"]}],
        }
        state["catalog"]["characters"] = [
            {"id": "char_girl", "name": "林予安", "prompt": "girl", "identityEn": "Lin Yuan, girl in beige trench coat"},
            {"id": "char_boy", "name": "沈知夏", "prompt": "boy", "identityEn": "Shen Zhixia, boy in dark jacket"},
        ]
        state["catalog"]["scenes"] = [
            {"id": "scene_eaves", "name": "教学楼屋檐", "prompt": "eaves", "identityEn": "rainy campus building eaves"},
        ]
        state["catalog"]["videos"] = [
            {"id": "vid_1", "code": "S01", "title": "独自躲雨", "storyQuote": "林予安独自站在屋檐下", "prompt": "shot 1", "defaultRefs": ["char_girl", "scene_eaves"], "defaultChainPrev": False, "episodeId": "ep_1"},
            {"id": "vid_2", "code": "S02", "title": "撑伞入画", "storyQuote": "沈知夏走过来撑伞并开口", "dialogue": "顺路吗？一起走吧。", "speaker": "沈知夏", "prompt": "old shot 2", "defaultRefs": ["char_girl", "char_boy", "scene_eaves"], "defaultChainPrev": True, "episodeId": "ep_1"},
            {"id": "vid_3", "code": "S03", "title": "步入雨幕", "storyQuote": "两人并肩走入雨中", "prompt": "shot 3", "defaultRefs": ["char_girl", "char_boy", "scene_eaves"], "defaultChainPrev": True, "episodeId": "ep_1"},
        ]
        state["items"] = {
            "vid_1": {"prompt": "shot 1", "refs": [{"type": "asset", "assetId": "char_girl"}, {"type": "asset", "assetId": "scene_eaves"}], "versions": [], "activeIndex": -1},
            "vid_2": {"prompt": "old shot 2", "refs": [{"type": "asset", "assetId": "char_girl"}, {"type": "asset", "assetId": "char_boy"}, {"type": "asset", "assetId": "scene_eaves"}], "versions": [], "activeIndex": -1, "autoUsePrevLastFrame": True},
            "vid_3": {"prompt": "shot 3", "refs": [{"type": "asset", "assetId": "char_girl"}, {"type": "asset", "assetId": "char_boy"}, {"type": "asset", "assetId": "scene_eaves"}], "versions": [], "activeIndex": -1, "autoUsePrevLastFrame": True},
        }
        store.save(state)
        return pid, store

    def test_align_with_prev_frame_validation_auto_extract_and_http_endpoint(self):
        pid, store = self._setup_episode_with_shots()

        # Shot 1 has no previous shot
        with self.assertRaisesRegex(ValueError, "没有上一镜尾帧"):
            shot_ops.align_with_prev_frame(self.root, store, {"cardId": "vid_1"})

        # Shot 2 fails when Shot 1 has no rendered video yet
        with self.assertRaisesRegex(ValueError, "请先生成上一镜"):
            shot_ops.align_with_prev_frame(self.root, store, {"cardId": "vid_2"})

        # Add a rendered video for Shot 1 WITHOUT lastFrameUrl -> test auto-extraction
        vid_url, vid_path = media_store.write(self.root, pid, "vid_1_v1.mp4", b"FAKE_MP4")
        state = store.load()
        state["items"]["vid_1"]["versions"] = [{"localUrl": vid_url}]
        state["items"]["vid_1"]["activeIndex"] = 0
        store.save(state)

        def fake_extract(video_file, target_png):
            self.assertEqual(video_file, vid_path)
            target_png.parent.mkdir(parents=True, exist_ok=True)
            target_png.write_bytes(_make_png_bytes(320, 180, (40, 90, 140)))

        # Reject out-of-range <Picture 9>
        bad_ai = json.dumps({
            "observedPrevLastFrame": "画面只有女主一人",
            "continuityIssuesFixed": "补全入画",
            "recommendedChainPrevious": True,
            "chainReason": "无缝接力",
            "prompt": "subject_definitions:\n<Subject 9> from <Picture 9>.",
        }, ensure_ascii=False)
        with patch.object(ai_service, "complete", return_value=bad_ai):
            with self.assertRaisesRegex(ValueError, "超出当前参考图数量"):
                shot_ops.align_with_prev_frame(self.root, store, {"cardId": "vid_2"}, extract_frame=fake_extract)

        # Verify lastFrameUrl was persisted automatically on Shot 1
        saved_ver = store.load()["items"]["vid_1"]["versions"][0]
        self.assertTrue(saved_ver["lastFrameUrl"].startswith(f"/media/{pid}/lastframe_"))
        self.assertTrue(media_store.resolve(self.root, saved_ver["lastFrameUrl"]).is_file())

        # Valid alignment checks that real PNG path is sent in images kwarg
        captured = {}
        good_ai = json.dumps({
            "observedPrevLastFrame": "林予安独自站在画面左侧屋檐下看向右前方，右侧台阶空无一人。",
            "continuityIssuesFixed": "移除了 0.00s 假装男主已在场及 Keep subject count unchanged 的冲突描写，改为 00:00.350 沈知夏从右侧玻璃门快步走入画撑伞。",
            "recommendedChainPrevious": True,
            "chainReason": "可保留首帧锁，让男主从右侧自然入画实现真·一镜到底。",
            "prompt": "subject_definitions:\n<Subject 1> is girl from <Picture 1>.\n<Subject 2> is boy from <Picture 2>.\n<Subject 3> is eaves from <Picture 3>.\nsummary:\n[reference generation + keyframe completion] one-take entrance.\nretention_analysis:\n<Subject 1> (appears in [Shot 1]): fully_preserved - keep.\ndetailed_description:\n[Shot 1] The opening composition is anchored to the preceding clip's final frame at 0.00 seconds. From 00:00.350 <Subject 2> steps in from frame right.\noverall_soundscape:\nSteady rain.\nnon_diegetic_music:\nN/A",
        }, ensure_ascii=False)

        def fake_complete(root, system, text, settings=None, max_tokens=8000, images=None):
            captured["system"] = system
            captured["payload"] = json.loads(text)
            captured["images"] = images
            return good_ai

        with patch.object(ai_service, "complete", side_effect=fake_complete):
            aligned = shot_ops.align_with_prev_frame(self.root, store, {"cardId": "vid_2", "instruction": "加快双人接话"})

        self.assertEqual(aligned["cardId"], "vid_2")
        self.assertEqual(aligned["prevCardId"], "vid_1")
        self.assertTrue(aligned["recommendedChainPrevious"])
        self.assertIn("右侧台阶空无一人", aligned["observedPrevLastFrame"])
        self.assertIn("加快双人接话", captured["payload"]["userInstruction"])
        self.assertEqual(len(captured["images"]), 1)
        self.assertEqual(captured["images"][0]["path"], media_store.resolve(self.root, saved_ver["lastFrameUrl"]))

        # Test HTTP endpoint POST /api/shots/align-last-frame + Origin guard
        (self.root / "media").mkdir(exist_ok=True)
        with patch.multiple(server, DATA_DIR=self.root, MEDIA_DIR=self.root / "media", STORE=self.legacy):
            http_srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler)
            thread = threading.Thread(target=http_srv.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.object(ai_service, "complete", return_value=good_ai):
                    conn = http.client.HTTPConnection("127.0.0.1", http_srv.server_port, timeout=4)
                    conn.request(
                        "POST",
                        f"/api/shots/align-last-frame?projectId={pid}",
                        json.dumps({"cardId": "vid_2"}),
                        {"Content-Type": "application/json"},
                    )
                    resp = conn.getresponse()
                    body = json.loads(resp.read())
                    self.assertEqual(resp.status, 200)
                    self.assertTrue(body["ok"])
                    self.assertEqual(body["cardId"], "vid_2")
                    self.assertTrue(body["recommendedChainPrevious"])
                    conn.close()

                    conn_bad = http.client.HTTPConnection("127.0.0.1", http_srv.server_port, timeout=4)
                    conn_bad.request(
                        "POST",
                        f"/api/shots/align-last-frame?projectId={pid}",
                        json.dumps({"cardId": "vid_2"}),
                        {"Content-Type": "application/json", "Origin": "https://evil.example"},
                    )
                    resp_bad = conn_bad.getresponse()
                    resp_bad.read()
                    self.assertEqual(resp_bad.status, 403)
                    conn_bad.close()
            finally:
                http_srv.shutdown()
                http_srv.server_close()
                thread.join()

    # 5. Project Agent read.frame multimodal vision tool
    def test_project_agent_read_frame_attaches_images_and_handles_missing(self):
        pid, store = self._setup_episode_with_shots()
        char_url, char_path = media_store.write(self.root, pid, "char_girl.png", _make_png_bytes(128, 72, (200, 100, 100)))
        lf_url, lf_path = media_store.write(self.root, pid, "lastframe_vid_1.png", _make_png_bytes(128, 72, (100, 200, 100)))

        state = store.load()
        state["items"]["char_girl"] = {"prompt": "girl", "versions": [{"localUrl": char_url}], "activeIndex": 0, "refs": []}
        state["items"]["vid_1"]["versions"] = [{"localUrl": f"/media/{pid}/v1.mp4", "lastFrameUrl": lf_url}]
        state["items"]["vid_1"]["activeIndex"] = 0
        store.save(state)

        calls = []
        turn_responses = [
            json.dumps({
                "content": "先查看第1镜尾帧、女主设定图，以及第2镜原提示词",
                "actions": [
                    {"type": "read.frame", "cardIds": ["vid_1", "char_girl", "vid_2"]},
                    {"type": "read.cards", "cardIds": ["vid_2"]},
                ],
            }, ensure_ascii=False),
            json.dumps({
                "content": "我已查看第1镜真实尾帧（画面仅有林予安一人），现已把第2镜改为沈知夏从右侧步入画。",
                "actions": [
                    {"type": "card.update", "id": "vid_2", "fields": {"prompt": "updated prompt with physical entrance"}},
                ],
            }, ensure_ascii=False),
        ]

        def fake_complete(root, system, text, settings=None, max_tokens=12000, images=None):
            calls.append({"text": text, "images": images})
            return turn_responses[len(calls) - 1]

        with patch.object(ai_service, "complete", side_effect=fake_complete):
            planned = project_agent.plan(
                self.root,
                store,
                {"input": "看第1镜尾帧帮我修正第2镜凭空刷人的问题", "revision": store.load()["_revision"]},
            )

        self.assertEqual(len(calls), 2)
        # Turn 1 had no attached images; Turn 2 received both real PNG paths (and skipped vid_2 gracefully)
        self.assertIsNone(calls[0]["images"])
        self.assertEqual([img["path"] for img in calls[1]["images"]], [lf_path, char_path])
        self.assertIn("尚未生成媒体或尚未提取尾帧", calls[1]["text"])

        executed = project_agent.execute(self.root, store, {"planId": planned["result"]["planId"]}, None)
        self.assertEqual(executed["status"], "complete")
        self.assertEqual(executed["state"]["items"]["vid_2"]["prompt"], "updated prompt with physical entrance")

    def test_complete_auto_escalates_and_downgrades_max_tokens(self):
        # 1. Escalates 32768 -> 65536 on finish_reason=length and succeeds
        len_resp = Mock(ok=True, status_code=200)
        len_resp.json.return_value = {
            "choices": [{"finish_reason": "length", "message": {"content": "{truncated"}}],
            "usage": {"completion_tokens": 32768},
        }
        ok_resp = Mock(ok=True, status_code=200)
        ok_resp.json.return_value = {"choices": [{"finish_reason": "stop", "message": {"content": "COMPLETE"}}]}
        with patch.object(ai_service.requests, "post", side_effect=[len_resp, ok_resp]) as post:
            out = ai_service.complete(self.root, "sys", "big task", max_tokens=32768)
        self.assertEqual(out, "COMPLETE")
        self.assertEqual([c.kwargs["json"]["max_tokens"] for c in post.call_args_list], [32768, 65536])

        # 2. If gateway rejects 32768 with HTTP 400 mentioning max_tokens, steps down cleanly to 16384
        bad_limit = Mock(ok=False, status_code=400, text="max_tokens must be <= 16384")
        with patch.object(ai_service.requests, "post", side_effect=[bad_limit, ok_resp]) as post:
            out = ai_service.complete(self.root, "sys", "task", max_tokens=32768)
        self.assertEqual(out, "COMPLETE")
        self.assertEqual([c.kwargs["json"]["max_tokens"] for c in post.call_args_list], [32768, 16384])

        # 3. If escalated 65536 is rejected by gateway, raises diagnostic length error (never leaks upstream body)
        bad_esc = Mock(ok=False, status_code=400, text="secret-gateway max_tokens too big")
        with patch.object(ai_service.requests, "post", side_effect=[len_resp, bad_esc]):
            with self.assertRaisesRegex(ValueError, "AI 输出超出上限.*32768"):
                ai_service.complete(self.root, "sys", "huge", max_tokens=32768)

    def test_project_agent_plan_auto_recovers_into_smaller_batch_on_length_limit(self):
        pid, store = self._setup_episode_with_shots()
        calls = []

        def fake_complete(root, system, text, settings=None, max_tokens=32768, images=None):
            calls.append({"text": text, "max_tokens": max_tokens})
            if len(calls) == 1:
                raise ValueError("AI 输出超出上限（模型 vision-model，上限 65536 tokens）；未写入不完整结果")
            return json.dumps({
                "content": "内容较多，本批先更新第1镜摘要；确认执行后回复「继续」处理后续镜头。",
                "actions": [{"type": "card.update", "id": "vid_1", "fields": {"summary": "分批更新第1镜"}}],
            }, ensure_ascii=False)

        with patch.object(ai_service, "complete", side_effect=fake_complete):
            planned = project_agent.plan(
                self.root,
                store,
                {"input": "帮我重写全集所有镜头", "revision": store.load()["_revision"]},
            )

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["max_tokens"], 32768)
        self.assertIn("缩小本轮输出体积", calls[1]["text"])
        self.assertEqual(planned["result"]["status"], "proposed")
        self.assertEqual(len(planned["result"]["actions"]), 1)

    def test_interrupted_status_clears_production_task_and_listing_skips_checkpoints(self):
        from backend import task_store
        pid, store = self._setup_episode_with_shots()
        job_id = "job_dead_after_restart"
        task_store.write(store, job_id, {"status": "running", "message": "规划中", "action": "direction", "payload": {"action": "direction", "episodeId": "ep_1"}})
        # Simulate a broken legacy checkpoint with projectId=None
        cp_path = store.root / "tasks" / f"checkpoint_{job_id}.json"
        cp_path.write_text(json.dumps({"responses": {"k": "v"}, "id": f"checkpoint_{job_id}", "projectId": None}), encoding="utf-8")
        state = store.load()
        state["productionTask"] = {"id": job_id, "action": "direction", "episodeId": "ep_1"}
        store.save(state)

        # Listing skips checkpoint_* files cleanly without raising
        listed = task_store.listing(store)
        self.assertEqual([t["id"] for t in listed], [job_id])
        # Reading legacy checkpoint recovers projectId cleanly
        cp = task_store.read(store, f"checkpoint_{job_id}")
        self.assertEqual(cp["projectId"], pid)

        # Checking status after restart marks interrupted AND clears stuck productionTask
        status = production.status(store, job_id)
        self.assertEqual(status["status"], "interrupted")
        self.assertIsNone(store.load()["productionTask"])
        self.assertEqual(task_store.read(store, job_id)["status"], "interrupted")

    def test_append_manual_and_ai_episodes_preserve_existing_bounds_and_reuse_assets(self):
        pid = create_project(self.root, {"title": "连载追加测试", "style": "3D 半写实国漫"})
        store = project_store(self.root, pid, legacy_catalog(self.base)["project"]["id"], self.legacy)
        production.import_source(store, {"revision": store.load()["_revision"], "text": "第一章。林远在雪夜醒来，决心护住三位嫂嫂。"})
        state = store.load()
        with patch.object(ai_service, "complete", return_value=json.dumps({
            "reasoning": "先出第1集",
            "episodes": [{"title": "重活护嫂", "synopsis": "醒来护家", "startSegment": 1, "endSegment": 1, "durationSeconds": 60, "cliffhanger": "进山"}],
        }, ensure_ascii=False)):
            production.analyze(self.root, state, {"durationSeconds": 60}, lambda _: None)
        state = store.save(state)
        state = production.confirm(store, {"revision": state["_revision"]})
        ep1 = state["production"]["episodes"][0]

        # Save a directionDraft on ep1 and verify appending ep2 does NOT invalidate ep1's source or draft signature!
        outline_ep1 = {
            "directorAssessment": {"intent": "立威", "relationships": "林远护嫂", "issues": [], "beats": [{"id": "b1", "sourceText": "雪夜醒来", "purpose": "开局", "action": "坐起", "reaction": "愣住", "change": "立威"}], "ending": "进山", "soundIntent": "雪风"},
            "characters": [{"name": "林远", "prompt": "16:9横版角色四视图。"}],
            "scenes": [{"name": "土坯屋", "prompt": "16:9横版纯空景。"}],
            "props": [],
            "shotPlan": [{"title": "苏醒", "summary": "坐起", "refs": [{"group": "characters", "name": "林远"}, {"group": "scenes", "name": "土坯屋"}], "chainPrevious": False, "directorNote": "开场", "shotSize": "近景", "performance": "睁眼", "editSeconds": 3.0, "beatId": "b1", "transition": "cut"}],
        }
        with patch.object(ai_service, "complete", return_value=json.dumps(outline_ep1, ensure_ascii=False)):
            production.plan_direction(self.root, state, {"episodeId": ep1["id"]}, lambda _: None)
        state = store.save(state)
        sig_before = state["production"]["episodes"][0]["directionDraft"]["signature"]

        # 1. Manual append via HTTP POST /api/production/append-episode
        (self.root / "media").mkdir(exist_ok=True)
        with patch.multiple(server, DATA_DIR=self.root, MEDIA_DIR=self.root / "media", STORE=self.legacy):
            http_srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler)
            thread = threading.Thread(target=http_srv.serve_forever, daemon=True)
            thread.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", http_srv.server_port, timeout=4)
                conn.request(
                    "POST",
                    f"/api/production/append-episode?projectId={pid}",
                    json.dumps({
                        "title": "深山采药",
                        "text": "第二章。林远提矛走入长白山深处，发现人参踪迹。",
                        "durationSeconds": 92,
                        "cliffhanger": "黑影窜出",
                        "revision": store.load()["_revision"],
                    }),
                    {"Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                body = json.loads(resp.read())
                self.assertEqual(resp.status, 200)
                self.assertTrue(body["ok"])
                self.assertEqual(body["episode"]["number"], 2)
                self.assertEqual(body["episode"]["durationSeconds"], 90)
                conn.close()
            finally:
                http_srv.shutdown()
                http_srv.server_close()
                thread.join()

        after_manual = store.load()
        self.assertTrue(after_manual["production"]["confirmed"])
        self.assertEqual(len(after_manual["production"]["episodes"]), 2)
        ep1_after = after_manual["production"]["episodes"][0]
        ep2 = after_manual["production"]["episodes"][1]
        # Existing Episode 1 slice & draft signature stayed 100% intact!
        self.assertEqual(production._episode_source(after_manual, ep1_after), "第一章。林远在雪夜醒来，决心护住三位嫂嫂。")
        self.assertEqual(production.direction_signature(after_manual, ep1_after), sig_before)
        self.assertEqual(production._episode_source(after_manual, ep2), "第二章。林远提矛走入长白山深处，发现人参踪迹。")

        # 2. AI append_analyze adds Episodes 3 & 4 from new continuation text without touching Episodes 1–2
        append_resp = {
            "reasoning": "新增续篇拆成1集",
            "recommendedDurationSeconds": 75,
            "episodes": [{"title": "归家立誓", "synopsis": "带着草药回到土坯屋", "startSegment": 1, "endSegment": 1, "durationSeconds": 75, "cliffhanger": "大伯上门"}],
        }
        with patch.object(ai_service, "complete", return_value=json.dumps(append_resp, ensure_ascii=False)) as call:
            production.append_analyze(self.root, after_manual, {"text": "第三章。林远满载而归，大嫂眼眶通红。", "durationSeconds": 0}, lambda _: None)
        self.assertIn("前情提要", call.call_args.args[2])
        saved_append = store.save(after_manual)
        self.assertEqual(len(saved_append["production"]["episodes"]), 3)
        self.assertEqual(saved_append["production"]["episodes"][2]["number"], 3)
        self.assertEqual(saved_append["production"]["episodes"][2]["title"], "归家立誓")
        self.assertEqual(production._episode_source(saved_append, saved_append["production"]["episodes"][2]), "第三章。林远满载而归，大嫂眼眶通红。")

        # 3. Prepare Ep1, then verify Ep2 plan_direction receives existingAssets from Ep1
        with patch.object(ai_service, "complete", return_value=json.dumps({"shots": [{"index": 1, "prompt": "subject_definitions:\nshot 1"}]})):
            production.prepare(self.root, saved_append, {"episodeId": ep1["id"]}, lambda _: None)
        saved_prep = store.save(saved_append)
        ep1_char_id = saved_prep["catalog"]["characters"][0]["id"]

        captured = {}
        def fake_ep2_plan(root, system, text, settings=None, max_tokens=65536):
            captured["payload"] = json.loads(text)
            return json.dumps(outline_ep1, ensure_ascii=False)
        with patch.object(ai_service, "complete", side_effect=fake_ep2_plan):
            production.plan_direction(self.root, saved_prep, {"episodeId": ep2["id"]}, lambda _: None)
        self.assertEqual(captured["payload"]["existingAssets"]["characters"][0]["name"], "林远")
        with patch.object(ai_service, "complete", return_value=json.dumps({"shots": [{"index": 1, "prompt": "subject_definitions:\nshot 1"}]})):
            production.prepare(self.root, saved_prep, {"episodeId": ep2["id"]}, lambda _: None)
        # Reused exact existing character ID instead of duplicating!
        self.assertEqual(len(saved_prep["catalog"]["characters"]), 1)
        self.assertIn(ep1_char_id, saved_prep["production"]["episodes"][1]["assetIds"])

        # 4. Agent validates production.append cleanly
        project_agent.validate(saved_prep, [{"type": "production.append", "text": "第四章。新的风波。", "durationSeconds": 0, "episodeCount": 0}])
        with self.assertRaises(ValueError):
            project_agent.validate(saved_prep, [{"type": "production.append", "text": "   ", "durationSeconds": 0}])


    def test_review_batch_approves_pending_assets_and_unblocks_video_readiness(self):
        from backend import production_quality
        pid, store = self._setup_episode_with_shots()
        state = store.load()
        for aid, status in (("char_girl", "pending"), ("char_boy", "pending"), ("scene_eaves", "needs_redo")):
            state["items"].setdefault(aid, {"prompt": aid, "refs": []})
            state["items"][aid]["versions"] = [{"localUrl": f"/media/{pid}/{aid}.png", "review": {"status": status, "method": "manual"}}]
            state["items"][aid]["activeIndex"] = 0
        saved = store.save(state)
        self.assertFalse(production.readiness(saved, "ep_1")["ready"])

        result = production_quality.update(store, {"action": "review-batch", "cardIds": ["char_girl", "char_boy", "scene_eaves", "vid_1"], "revision": saved["_revision"]})
        self.assertEqual(sorted(result["approved"]), ["char_boy", "char_girl"])
        reasons = {s["id"]: s["reason"] for s in result["skipped"]}
        self.assertIn("需重做", reasons["scene_eaves"])
        self.assertIn("尚未生成", reasons["vid_1"])
        after = store.load()
        self.assertEqual(after["items"]["char_girl"]["versions"][0]["review"]["status"], "approved")
        self.assertEqual(after["items"]["char_girl"]["versions"][0]["review"]["method"], "manual-batch")
        self.assertEqual(after["items"]["scene_eaves"]["versions"][0]["review"]["status"], "needs_redo")

        # Redo item gets re-reviewed individually, then the whole episode becomes ready
        production_quality.update(store, {"action": "review", "cardId": "scene_eaves", "status": "approved", "revision": after["_revision"]})
        self.assertTrue(production.readiness(store.load(), "ep_1")["ready"])

        with self.assertRaises(ValueError):
            production_quality.update(store, {"action": "review-batch", "cardIds": [], "revision": store.load()["_revision"]})
        with self.assertRaises(ValueError):
            production_quality.update(store, {"action": "review-batch", "cardIds": ["not_in_project"], "revision": store.load()["_revision"]})


if __name__ == "__main__":
    unittest.main()
