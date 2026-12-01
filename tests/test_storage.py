"""Exercise the actual HTTP API against disposable project files."""
import copy
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from backend import server


class StorageAPI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.original = {key: getattr(server, key) for key in ("DATA_DIR", "MEDIA_DIR", "STATE_FILE")}
        server.DATA_DIR, server.MEDIA_DIR, server.STATE_FILE = root, root / "media", root / "state.json"
        server.MEDIA_DIR.mkdir()
        if hasattr(server, "STORE"):
            self.original["STORE"] = server.STORE
            server.STORE = type(server.STORE)(root)
        self.http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.state = {"initialized": True, "_revision": 0, "dataVersion": 6, "settings": {},
                      "items": {}, "batchQueue": [], "queuePaused": False, "runningJobs": {}}

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
        for key, value in self.original.items():
            setattr(server, key, value)
        self.temp.cleanup()

    def request(self, method, path, payload=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=4)
        body = json.dumps(payload) if payload is not None else None
        conn.request(method, path, body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        status, result = response.status, json.loads(response.read())
        conn.close()
        return status, result

    def save(self, state=None):
        payload = copy.deepcopy(state or self.state)
        status, result = self.request("POST", "/api/state", payload)
        self.assertEqual(status, 200, result)
        self.state["_revision"] = result.get("revision", 0)
        return result

    def test_stale_tab_cannot_overwrite_newer_state(self):
        self.save()
        status, result = self.request("POST", "/api/state", {**self.state, "_revision": 0})
        self.assertEqual(status, 409, result)
        self.assertEqual(self.request("GET", "/api/state")[1]["_revision"], 1)

    def test_invalid_or_corrupt_state_is_not_overwritten(self):
        self.assertEqual(self.request("POST", "/api/state", {**self.state, "items": []})[0], 400)
        server.STATE_FILE.write_text("{broken", encoding="utf-8")
        self.assertEqual(self.request("POST", "/api/state", self.state)[0], 500)
        self.assertEqual(server.STATE_FILE.read_text(), "{broken")

    def test_referenced_media_cannot_be_deleted(self):
        (server.MEDIA_DIR / "keep.mp4").write_bytes(b"video")
        self.state["items"] = {"vid_01": {"versions": [{"localUrl": "/media/keep.mp4"}]}}
        self.save()
        status, result = self.request("POST", "/api/media/delete", {"urls": ["/media/keep.mp4"], "revision": self.state["_revision"]})
        self.assertEqual(status, 200, result)
        self.assertTrue((server.MEDIA_DIR / "keep.mp4").exists())
        self.assertEqual(result["deleted"], [])

    def test_restore_backup_recovers_deleted_media_and_pauses_queue(self):
        (server.MEDIA_DIR / "old.mp4").write_bytes(b"video")
        self.state["items"] = {"vid_01": {"versions": [{"localUrl": "/media/old.mp4"}]}}
        self.state["batchQueue"] = [{"cardId": "vid_02", "kind": "video"}]
        self.save()
        self.state["items"] = {}
        self.save()
        status, result = self.request("POST", "/api/media/delete", {"urls": ["/media/old.mp4"], "revision": self.state["_revision"]})
        self.assertEqual(status, 200, result)
        self.assertFalse((server.MEDIA_DIR / "old.mp4").exists())
        status, result = self.request("GET", "/api/backups")
        self.assertEqual(status, 200, result)
        backup_id = result["backups"][0]["id"]
        status, result = self.request("POST", "/api/backups/restore", {"backupId": backup_id, "revision": self.state["_revision"]})
        self.assertEqual(status, 200, result)
        restored = self.request("GET", "/api/state")[1]
        self.assertTrue(restored["queuePaused"])
        self.assertIn("vid_01", restored["items"])
        self.assertEqual((server.MEDIA_DIR / "old.mp4").read_bytes(), b"video")

    def test_backup_retention_and_stale_restore(self):
        for _ in range(33):
            self.save()
        status, result = self.request("GET", "/api/backups")
        self.assertEqual(status, 200, result)
        self.assertLessEqual(len(result["backups"]), 30)
        status, _ = self.request("POST", "/api/backups/restore", {"backupId": result["backups"][0]["id"], "revision": 0})
        self.assertEqual(status, 409)

    def test_snapshot_inputs_remain_protected_from_cleanup(self):
        (server.MEDIA_DIR / "input.png").write_bytes(b"input")
        self.state["items"] = {"vid_01": {"refs": [None], "versions": [{"localUrl": "/media/output.mp4", "snapshot": {"references": [{"localUrl": "/media/input.png"}]}}]}}
        self.save()
        status, result = self.request("POST", "/api/media/delete", {"urls": ["/media/input.png"], "revision": self.state["_revision"]})
        self.assertEqual(status, 200, result)
        self.assertEqual(result["deleted"], [])
        self.assertTrue((server.MEDIA_DIR / "input.png").exists())

    def test_failed_atomic_write_keeps_previous_state(self):
        self.save()
        old = server.STATE_FILE.read_bytes()
        with patch("backend.project_store.os.replace", side_effect=OSError("disk full")):
            status, _ = self.request("POST", "/api/state", self.state)
        self.assertEqual(status, 500)
        self.assertEqual(server.STATE_FILE.read_bytes(), old)

    def test_simultaneous_tabs_only_one_save_wins(self):
        self.save()
        payload = copy.deepcopy(self.state)
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda _: self.request("POST", "/api/state", payload)[0], range(2)))
        self.assertEqual(sorted(statuses), [200, 409])

    def test_corrupt_state_can_be_explicitly_restored(self):
        self.save()
        self.save()
        backup = self.request("GET", "/api/backups")[1]["backups"][0]["id"]
        server.STATE_FILE.write_text("{broken", encoding="utf-8")
        status, result = self.request("POST", "/api/backups/restore", {"backupId": backup, "revision": None})
        self.assertEqual(status, 200, result)
        self.assertTrue(self.request("GET", "/api/state")[1]["queuePaused"])

    def test_missing_media_in_backup_does_not_replace_current_project(self):
        self.state["items"] = {"vid_01": {"versions": [{"localUrl": "/media/missing.mp4"}]}}
        self.save()
        self.state["items"] = {}
        self.save()
        backup = self.request("GET", "/api/backups")[1]["backups"][0]["id"]
        old = server.STATE_FILE.read_bytes()
        status, _ = self.request("POST", "/api/backups/restore", {"backupId": backup, "revision": self.state["_revision"]})
        self.assertEqual(status, 400)
        self.assertEqual(server.STATE_FILE.read_bytes(), old)

    def test_corrupt_restore_invalidates_pre_corruption_tabs(self):
        self.save()
        self.save()
        stale = copy.deepcopy(self.state)
        backup = self.request("GET", "/api/backups")[1]["backups"][0]["id"]
        server.STATE_FILE.write_text("{broken", encoding="utf-8")
        self.assertEqual(self.request("POST", "/api/backups/restore", {"backupId": backup, "revision": None})[0], 200)
        self.assertEqual(self.request("POST", "/api/state", stale)[0], 409)

    def test_running_generation_pins_source_media(self):
        (server.MEDIA_DIR / "source.mp4").write_bytes(b"source")
        self.state["runningJobs"] = {"vid_02": {"inputPins": {"previousVideo": {"localUrl": "/media/source.mp4"}}}}
        self.save()
        self.request("POST", "/api/media/delete", {"urls": ["/media/source.mp4"], "revision": self.state["_revision"]})
        self.assertTrue((server.MEDIA_DIR / "source.mp4").exists())

    def test_initialized_state_requires_items_structure(self):
        server.STATE_FILE.write_text('{"initialized":true}', encoding="utf-8")
        self.assertEqual(self.request("GET", "/api/state")[0], 500)
        self.assertEqual(self.request("POST", "/api/state", self.state)[0], 500)

    def test_cross_project_save_and_restore_are_rejected(self):
        self.state['projectId']='story-one'
        self.save()
        self.save()
        backup=self.request('GET','/api/backups')[1]['backups'][0]['id']
        other={**self.state,'projectId':'story-two'}
        self.assertEqual(self.request('POST','/api/state',other)[0],409)
        value=json.loads(server.STATE_FILE.read_text(encoding='utf-8'))
        value['projectId']='story-two'
        server.STATE_FILE.write_text(json.dumps(value),encoding='utf-8')
        self.assertEqual(self.request('POST','/api/backups/restore',{'backupId':backup,'revision':value['_revision']})[0],400)

    def test_corrupt_project_cannot_restore_anonymous_old_story_backup(self):
        self.save()
        self.save()
        backup=self.request('GET','/api/backups')[1]['backups'][0]['id']
        (server.DATA_DIR/'project.json').write_text('{"id":"new-story"}',encoding='utf-8')
        server.STATE_FILE.write_text('{broken',encoding='utf-8')
        status,_=self.request('POST','/api/backups/restore',{'backupId':backup,'revision':None})
        self.assertEqual(status,400)
        self.assertEqual(server.STATE_FILE.read_text(),'{broken')


if __name__ == "__main__":
    unittest.main()
