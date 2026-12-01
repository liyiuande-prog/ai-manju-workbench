import json
from pathlib import Path
import tempfile
import unittest
import threading
import http.client
from unittest.mock import patch
from types import SimpleNamespace

from backend.project_store import ProjectStore, StateConflict
from backend.workspace_store import create_project, project_store, preview_deletion, delete_project, list_projects, legacy_catalog
from backend import server


class ProjectDeletionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        self.root=self.base/"data";self.root.mkdir()
        catalog={"project":{"id":"chenmo-2014-ep01","title":"原始项目"},"characters":[],"scenes":[],"props":[],"videos":[]}
        (self.base/"frontend/js").mkdir(parents=True)
        (self.base/"frontend/js/story_data.js").write_text("window.MANJU_STORY_DATA = "+json.dumps(catalog)+";",encoding="utf-8")
        self.original=ProjectStore(self.root)
        self.original.save({"initialized":True,"_revision":0,"projectId":"chenmo-2014-ep01","catalog":catalog,"items":{}})
        (self.root/"media").mkdir();(self.root/"trash").mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def new(self,title="待删除项目"):
        id=create_project(self.root,{"title":title})
        return id,project_store(self.root,id,"chenmo-2014-ep01",self.original)

    def preview(self,id):return preview_deletion(self.root,self.base,self.original,id)

    def remove(self,plan):
        return delete_project(self.root,self.base,self.original,{"projectId":plan["projectId"],"token":plan["token"],"confirmation":plan["title"]})

    def pin(self,store,name):
        state=store.load();state["items"]["asset"]={"versions":[{"localUrl":"/media/"+name}]};return store.save(state)

    def test_removes_folder_sources_backups_and_exclusive_historical_media(self):
        id,store=self.new()
        (store.root/"source").mkdir(exist_ok=True);(store.root/"source/novel.txt").write_text("小说",encoding="utf-8")
        (self.root/"media/exclusive.png").write_bytes(b"image")
        (self.root/"trash/old.png").write_bytes(b"old")
        self.pin(store,"old.png");self.pin(store,"exclusive.png")
        plan=self.preview(id)
        self.assertGreater(plan["fileCount"],3)
        self.remove(plan)
        self.assertFalse(store.root.exists())
        self.assertFalse((self.root/"media/exclusive.png").exists())
        self.assertFalse((self.root/"trash/old.png").exists())
        self.assertTrue(self.original.state_file.exists())
        with self.assertRaises(StateConflict):store.save({"initialized":True,"_revision":0,"items":{}})

    def test_other_project_current_and_backup_references_are_preserved(self):
        first,a=self.new();second,b=self.new("保留项目")
        self.pin(a,"shared.png");self.pin(b,"shared.png")
        state=b.load();state["items"]={};b.save(state) # Shared input is still pinned by b's backup.
        path=self.root/"media/shared.png";path.write_bytes(b"shared")
        config=self.root/"ai-config.json";config.write_text('{"model":"test"}',encoding="utf-8")
        plan=self.preview(first)
        self.assertEqual(plan["sharedMediaCount"],1)
        self.remove(plan)
        self.assertTrue(path.exists());self.assertTrue(b.state_file.exists());self.assertTrue(config.exists())
        self.assertEqual(len(list_projects(self.root,self.base,self.original)),2)

    def test_stale_preview_and_wrong_confirmation_never_delete_files(self):
        id,store=self.new();plan=self.preview(id)
        with self.assertRaises(ValueError):
            delete_project(self.root,self.base,self.original,{"projectId":id,"token":plan["token"],"confirmation":"错误名称"})
        self.assertTrue(store.root.exists())
        state=store.load();state["script"]="新编辑";store.save(state)
        with self.assertRaises(StateConflict):self.remove(plan)
        self.assertTrue(store.root.exists())

    def test_new_external_shared_reference_invalidates_preview(self):
        id,store=self.new();other,b=self.new("另一个项目")
        self.pin(store,"became-shared.png")
        (self.root/"media/became-shared.png").write_bytes(b"image")
        plan=self.preview(id);self.pin(b,"became-shared.png")
        with self.assertRaises(StateConflict):self.remove(plan)
        self.assertTrue((self.root/"media/became-shared.png").exists())

    def test_busy_projects_cannot_be_deleted(self):
        for field,value in (("runningJobs",{"a":{"promptId":"pending"}}),("batchQueue",[{"cardId":"a"}]),("productionTask",{"id":"interrupted-task"})):
            id,store=self.new();state=store.load();state[field]=value;store.save(state)
            with self.assertRaises(StateConflict):self.preview(id)
            self.assertTrue(store.root.exists())

    def test_legacy_cleanup_does_not_remove_workspace_or_other_projects(self):
        id,other=self.new("另一个项目")
        folder=self.base/"resources/production/chenmo-2014";folder.mkdir(parents=True);(folder/"prompts.txt").write_text("legacy")
        self.pin(self.original,"legacy.png");(self.root/"media/legacy.png").write_bytes(b"legacy")
        self.remove(self.preview("chenmo-2014-ep01"))
        self.assertFalse(self.original.state_file.exists());self.assertFalse(folder.exists())
        self.assertTrue(other.state_file.exists());self.assertTrue((self.base/"frontend/js/story_data.js").exists())
        self.assertEqual([p["id"] for p in list_projects(self.root,self.base,self.original)],[id])
        fresh=ProjectStore(self.root)
        with self.assertRaises(StateConflict):project_store(self.root,None,"chenmo-2014-ep01",fresh)
        self.remove(preview_deletion(self.root,self.base,fresh,id))
        self.assertEqual(list_projects(self.root,self.base,fresh),[])
        created=create_project(self.root,{"title":"重新开始"})
        self.assertTrue((self.root/"projects"/created/"state.json").exists())

    def test_invalid_project_ids_and_linked_media_are_rejected(self):
        for id in (None,"", "../media","project_../../"):
            with self.assertRaises((ValueError,StateConflict)):self.preview(id)
        id,store=self.new();self.pin(store,"linked.png")
        outside=self.base/"keep.txt";outside.write_text("keep")
        link=self.root/"media/linked.png"
        try:
            link.symlink_to(outside)
        except OSError:
            # Windows may deny creating symlinks; still exercise junction detection.
            link.write_bytes(b"placeholder")
            original_lstat=Path.lstat
            def attributes(path,*args,**kwargs):
                value=original_lstat(path,*args,**kwargs)
                return SimpleNamespace(st_mode=value.st_mode,st_file_attributes=1024) if path==link else value
            with patch.object(Path,"lstat",attributes):
                with self.assertRaises(ValueError):self.preview(id)
        else:
            with self.assertRaises(ValueError):self.preview(id)
        self.assertEqual(outside.read_text(),"keep")

    def test_unreadable_other_project_history_fails_closed(self):
        id,store=self.new();other,b=self.new("其他项目")
        b.backups.mkdir();(b.backups/"state-broken.json").write_text("{broken")
        with self.assertRaises(ValueError):self.preview(id)
        self.assertTrue(store.state_file.exists())

    def test_http_preview_and_confirm_delete_the_target_folder(self):
        id,store=self.new()
        with patch.multiple(server,DATA_DIR=self.root,BASE_DIR=self.base,STORE=self.original):
            service=server.ThreadingHTTPServer(("127.0.0.1",0),server.WorkbenchHandler)
            thread=threading.Thread(target=service.serve_forever,daemon=True);thread.start()
            def post(path,payload):
                connection=http.client.HTTPConnection("127.0.0.1",service.server_port)
                connection.request("POST",path,json.dumps(payload),{"Content-Type":"application/json"})
                response=connection.getresponse();status=response.status;body=json.loads(response.read());connection.close();return status,body
            try:
                status,plan=post("/api/projects/delete-preview",{"projectId":id})
                self.assertEqual(status,200)
                self.assertTrue(store.root.exists())
                self.assertFalse(any(key.startswith("_") for key in plan))
                status,result=post("/api/projects/delete",{"projectId":id,"token":plan["token"],"confirmation":plan["title"]})
                self.assertEqual(status,200,result)
                self.assertFalse(store.root.exists())
            finally:service.shutdown();service.server_close();thread.join()
