import copy
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend import ai_service
from backend import production
from backend import project_agent
from backend import server
from backend import story_sections
from backend.project_store import ProjectStore, StateConflict
from backend.workspace_store import create_project


class StoryDocumentsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.pid=create_project(self.root,{'title':'我的原创故事'})
        self.store=ProjectStore(self.root/'projects'/self.pid)
        self.docs={'settings':'现代都市。主角想重开书店。','outline':'第1集：拒绝出售，留下来。','body':'场1 日 内 书店\n她把钥匙收回口袋。\n她：这里不卖。'}

    def tearDown(self):self.temp.cleanup()

    def test_new_project_starts_empty_without_copying_an_example(self):
        state=self.store.load();reference=story_sections.template(self.store)
        self.assertFalse((self.store.root/'source'/'剧本.txt').exists())
        self.assertEqual(story_sections.values(state),{'settings':'','outline':'','body':''})
        self.assertFalse(state['production']['episodes'])
        self.assertNotIn('storyTemplate',state)
        self.assertEqual(reference['id'],'screenplay-structure-v1')
        self.assertEqual(set(reference['sections']),set(self.docs))
        second=create_project(self.root,{'title':'另一部'})
        story_sections.update(state,self.docs);self.store.save(state)
        self.assertEqual(ProjectStore(self.root/'projects'/second).load()['script'],'')

    def test_template_is_pinned_to_the_project_copy(self):
        folder=self.store.root/'source';folder.mkdir()
        (folder/'剧本.txt').write_text('故事设定：\n旧项目自有设定\n分集大纲：\n旧项目自有大纲\n剧本正文：\n旧项目自有参考',encoding='utf-8')
        reference=story_sections.template(self.store)
        with patch.object(story_sections,'TEMPLATE_PATH',self.root/'not-present.txt'):
            self.assertEqual(story_sections.template(self.store)['text'],reference['text'])

    def test_import_splits_three_documents_and_only_body_is_the_shooting_source(self):
        text='剧本\n'+'\n'.join(story_sections.LABELS[k]+'：\n'+v for k,v in self.docs.items())
        state=production.import_source(self.store,{'revision':self.store.load()['_revision'],'text':text})
        self.assertEqual(story_sections.values(state),self.docs)
        self.assertEqual(state['production']['source']['characters'],len(self.docs['body']))
        self.assertNotIn('人物小传',state['script'])
        with patch.object(ai_service,'complete',return_value=json.dumps({'reasoning':'一集','episodes':[{'title':'书店','synopsis':'留住书店','startSegment':1,'endSegment':1}]})) as call:
            production.analyze(self.root,state,{'durationSeconds':30},lambda _:None)
        prompt=call.call_args.args[2]
        self.assertIn(self.docs['settings'],prompt);self.assertIn(self.docs['outline'],prompt)
        self.assertIn('[原文段1]\n'+self.docs['body'],prompt)
        self.assertEqual(state['production']['coveredCharacters'],len(self.docs['body']))

    def test_plain_body_save_can_preserve_settings_and_outline(self):
        state=self.store.load();story_sections.update(state,self.docs);self.store.save(state)
        state=production.import_source(self.store,{'revision':self.store.load()['_revision'],'text':'新正文','preserveStoryContext':True})
        self.assertEqual(state['storySections'],{k:self.docs[k] for k in ('settings','outline')})
        self.assertEqual(state['script'],'新正文')
        state=production.import_source(self.store,{'revision':state['_revision'],'text':'另一本小说'})
        self.assertEqual(state['storySections'],{'settings':'','outline':''})

    def test_episode_headings_inside_body_do_not_break_section_detection(self):
        body='第1集\n剧本正文：\n她留下。\n第2集\n剧本正文：\n他回来。'
        result=story_sections.split('故事设定：\n都市\n分集大纲：\n两集\n剧本正文：\n'+body)
        self.assertEqual(result,{'settings':'都市','outline':'两集','body':body})

    def test_section_edits_invalidate_unprepared_analysis_but_retain_existing_media(self):
        state=self.store.load();state['production'].update(confirmed=True,episodes=[{'id':'ep1','prepared':False}])
        state=self.store.save(state);story_sections.update(state,{'settings':'新的设定'})
        self.assertFalse(state['production']['episodes']);self.assertFalse(state['production']['confirmed'])
        state['production'].update(confirmed=True,episodes=[{'id':'ep2','prepared':True}]);state['script']='现有正文'
        state['items']['v']={'versions':[{'localUrl':'/media/keep.mp4'}]}
        original=copy.deepcopy(state)
        with self.assertRaisesRegex(ValueError,'整篇替换'):story_sections.update(state,{'settings':'不能部分写入','body':'替换正文'})
        self.assertEqual(state,original)
        story_sections.update(state,{'outline':'只更新大纲'})
        self.assertEqual(state['items'],original['items']);self.assertTrue(state['production']['storyContextNeedsReview'])

    def test_old_clients_cannot_drop_story_documents_during_save(self):
        state=self.store.load();state['storyTemplate']={'filename':'剧本.txt','id':'legacy-reference'}
        story_sections.update(state,self.docs);state=self.store.save(state)
        state.pop('storySections');state.pop('storyTemplate');state['catalog']['project']['summary']='旧页面编辑'
        saved=self.store.save(state)
        self.assertEqual(saved['storySections']['outline'],self.docs['outline'])
        self.assertEqual(saved['storyTemplate']['filename'],'剧本.txt')

    def test_agent_reads_reference_and_previews_then_writes_all_three_documents(self):
        ai_service.save_config(self.root,{'baseUrl':'https://example.invalid/v1','model':'writer'})
        replies=[{'content':'先读取格式','actions':[{'type':'read.template'},{'type':'read.story','part':'settings'}]},
                 {'content':'原创书店故事，下面为三部分修改内容。','actions':[{'type':'story.update','fields':self.docs}]}]
        with patch.object(ai_service,'complete',side_effect=[json.dumps(r,ensure_ascii=False) for r in replies]) as call:
            result=project_agent.plan(self.root,self.store,{'input':'参考默认模板创作书店故事','revision':self.store.load()['_revision']})
        self.assertIn('story_template',call.call_args.args[2]);self.assertIn('不默认照搬',call.call_args.args[1])
        self.assertEqual(self.store.load()['script'],'')
        saved=project_agent.execute(self.root,self.store,{'planId':result['result']['planId']},None)['state']
        self.assertEqual(story_sections.values(saved),self.docs)
        self.assertEqual(saved['production']['stage'],'source')

    def test_settings_edit_invalidates_an_existing_agent_plan_hash(self):
        state=self.store.load();before=project_agent.content_hash(state)
        story_sections.update(state,{'settings':'人物目标改变'})
        self.assertNotEqual(before,project_agent.content_hash(state))

    def test_invalid_document_shape_is_rejected(self):
        state=self.store.load()
        for fields in ({'unknown':'x'},{'body':[]},{'settings':'x'*50001}):
            with self.assertRaises(ValueError):story_sections.update(state,fields)
        state['storySections']={'body':'wrong location'}
        with self.assertRaises(ValueError):self.store.save(state)

    def test_reference_api_serves_project_scoped_three_part_template(self):
        with patch.multiple(server,DATA_DIR=self.root,STORE=ProjectStore(self.root)):
            http=server.ThreadingHTTPServer(('127.0.0.1',0),server.WorkbenchHandler)
            thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
            try:
                conn=HTTPConnection('127.0.0.1',http.server_port,timeout=5)
                conn.request('GET','/api/story/template?projectId='+self.pid)
                resp=conn.getresponse();body=json.loads(resp.read());conn.close()
                self.assertEqual(resp.status,200);self.assertEqual(body['filename'],'创作结构说明.txt')
                self.assertEqual(set(body['sections']),set(self.docs))
            finally:http.shutdown();http.server_close();thread.join(2)


if __name__=='__main__':unittest.main()
