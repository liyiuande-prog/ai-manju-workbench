"""Project constraints, bounded retrieval, safe undo, and HTTP byte ranges."""
import copy
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend import agent_context, agent_undo, ai_service, creative_context, production, project_agent, server, shot_ops, task_store
from backend.project_store import ProjectStore, StateConflict
from backend.workspace_store import create_project
import test_project_agent as agent_fixtures
import test_production as production_fixtures


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.fixture = agent_fixtures.AgentTests();self.fixture.setUp()
        self.root, self.store = self.fixture.root, self.fixture.store
        state = self.store.load()
        state['agentMemory'] = {'requirements': ['Keep the blue coat in every shot']}
        self.store.save(state)

    def tearDown(self):
        project_agent.PLANS.clear();self.fixture.tearDown()

    def plan(self, actions, **result):
        with patch.object(ai_service, 'complete', return_value=json.dumps({'content': 'Preview edits', 'actions': actions, **result})):
            return project_agent.plan(self.root, self.store, {'input': 'Update the project', 'revision': self.store.load()['_revision']})

    def execute(self, plan):
        return project_agent.execute(self.root, self.store, {'planId': plan['result']['planId']}, None)

    def test_requirements_are_thread_scoped_and_change_checkpoint_identity(self):
        state = self.store.load();task_store.write(self.store, 'job_probe', {'status': 'running'})
        production.TASK_CONTEXT.store, production.TASK_CONTEXT.id = self.store, 'job_probe'
        try:
            with patch.object(ai_service, 'complete', return_value='{"ok":true}') as model:
                with creative_context.using(state):
                    production._cached_complete(self.root, 'Return JSON', 'same request')
                    production._cached_complete(self.root, 'Return JSON', 'same request')
                self.assertEqual(model.call_count, 1)
                self.assertIn('Keep the blue coat', model.call_args.args[1])
                state['agentMemory']['requirements'] = ['Keep the green coat']
                with creative_context.using(state):production._cached_complete(self.root, 'Return JSON', 'same request')
                self.assertEqual(model.call_count, 2)
                self.assertIn('green coat', model.call_args.args[1])
            self.assertNotIn('green coat', creative_context.system('Outside the project'))
        finally:
            del production.TASK_CONTEXT.store;del production.TASK_CONTEXT.id

    def test_direct_shot_rewrite_receives_confirmed_requirements(self):
        state = self.store.load();state['catalog']['videos'] = [{'id': 'v1', 'title': 'First shot', 'prompt': 'Original'}]
        state['items']['v1'] = {'prompt': 'Original', 'versions': []};self.store.save(state)
        with patch.object(ai_service, 'complete', return_value='{"prompt":"Updated shot"}') as model:
            shot_ops.rewrite(self.root, self.store, {'cardId': 'v1'})
        self.assertIn('Keep the blue coat', model.call_args.args[1])

    def test_large_project_loads_current_episode_and_supports_project_wide_search(self):
        state = self.store.load();state['production']['episodes'] = [{'id': f'ep{i}', 'number': i+1, 'title': f'Episode {i}'} for i in range(40)]
        state['catalog']['videos'] = [{'id': f'v{i}', 'episodeId': f'ep{i//25}', 'title': f'Shot {i}',
                                       'prompt': 'Long prompt '*500, 'summary': 'A person enters'} for i in range(1000)]
        value = project_agent.context(state, {'page': 'storyboard', 'episodeId': 'ep0'})
        index = json.loads(value)
        self.assertLess(len(value), 100000)
        self.assertEqual(index['indexSummary']['total'], 1000)
        self.assertTrue(all(v['episodeId'] == 'ep0' for v in index['project']['videos']))
        found = agent_context.index(state, {'group': 'videos', 'query': 'v999'})
        self.assertEqual(found['cards'][0]['id'], 'v999')
        pages = [agent_context.index(state, {'group': 'videos', 'start': n, 'limit': 100}) for n in range(0, 1000, 100)]
        self.assertEqual(len({c['id'] for page in pages for c in page['cards']}), 1000)
        with self.assertRaises(ValueError):agent_context.index(state, {'episodeId': 'foreign'})

    def test_model_can_retrieve_an_omitted_card_before_proposing_a_change(self):
        state = self.store.load();state['catalog']['characters'] = [{'id': f'c{i}', 'name': f'Character {i}', 'summary': 'Original'} for i in range(120)];self.store.save(state)
        replies = [{'content': 'Search', 'actions': [{'type': 'read.index', 'group': 'characters', 'query': 'c119'}]},
                   {'content': 'Update', 'actions': [{'type': 'card.update', 'id': 'c119', 'fields': {'summary': 'Changed'}}]}]
        with patch.object(ai_service, 'complete', side_effect=[json.dumps(r) for r in replies]) as model:
            plan = project_agent.plan(self.root, self.store, {'input': 'Change character 119', 'revision': self.store.load()['_revision']})
        self.assertIn('project_index', model.call_args.args[2])
        self.assertEqual(plan['result']['actions'][0]['id'], 'c119')

    def test_history_versions_are_paged_with_their_actual_indexes(self):
        state = self.store.load();state['catalog']['characters'] = [{'id': 'c1', 'name': 'Character'}]
        state['items']['c1'] = {'versions': [{'localUrl': f'/media/{i}.png'} for i in range(1000)], 'activeIndex': 999}
        value = json.loads(project_agent.context(state, {'page': 'characters', 'selectedObject': {'id': 'c1', 'versionIndex': 7}}))
        self.assertEqual([v['index'] for v in value['items']['c1']['versions']], [7, 999])
        result = agent_context.versions(state, 'c1', 20, 20)
        self.assertEqual(result['versions'][0]['index'], 20);self.assertEqual(result['nextStart'], 40)

    def test_undo_preserves_unrelated_edits_and_new_generated_versions_after_restart(self):
        plan = self.plan([{'type': 'project.update', 'fields': {'title': 'Agent title'}}, {'type': 'script.append', 'text': 'New opening'}])
        saved = self.execute(plan)['state'];self.assertTrue(saved['agentHistory'][0]['undoAvailable'])
        saved['catalog']['project']['summary'] = 'Manual later edit'
        saved['items']['unrelated'] = {'versions': [{'localUrl': '/media/later.png'}]};self.store.save(saved)
        project_agent.PLANS.clear();preview = agent_undo.preview(self.store, {'planId': plan['result']['planId']})
        self.assertEqual(self.store.load()['script'].strip(), 'New opening')
        undone = agent_undo.undo(self.store, {'planId': plan['result']['planId'], 'revision': preview['revision']})['state']
        self.assertEqual(undone['script'], '')
        self.assertEqual(undone['catalog']['project']['summary'], 'Manual later edit')
        self.assertEqual(undone['items']['unrelated']['versions'][0]['localUrl'], '/media/later.png')
        self.assertEqual(undone['agentHistory'][0]['status'], 'undone')
        self.assertEqual(self.execute(plan)['status'], 'undone')

    def test_undo_rejects_later_changes_to_same_field_and_stale_confirmation(self):
        plan = self.plan([{'type': 'project.update', 'fields': {'title': 'Agent title'}}]);self.execute(plan)
        preview = agent_undo.preview(self.store, {'planId': plan['result']['planId']})
        state = self.store.load();state['catalog']['project']['summary'] = 'Later';self.store.save(state)
        with self.assertRaises(StateConflict):agent_undo.undo(self.store, {'planId': plan['result']['planId'], 'revision': preview['revision']})
        state = self.store.load();state['catalog']['project']['title'] = 'Manual title';self.store.save(state)
        with self.assertRaises(StateConflict):agent_undo.preview(self.store, {'planId': plan['result']['planId']})
        self.assertEqual(self.store.load()['catalog']['project']['title'], 'Manual title')

    def test_undo_includes_card_alias_fields_and_reference_catalog_bindings(self):
        state = self.store.load();state['catalog']['characters'] = [{'id': 'c1', 'name': 'Old'}]
        state['catalog']['videos'] = [{'id': 'v1', 'title': 'Shot', 'summary': 'Old', 'storyQuote': 'Old', 'defaultRefs': [], 'defaultChainPrev': False}]
        state['items'] = {'c1': {'versions': []}, 'v1': {'versions': [], 'refs': []}};self.store.save(state)
        before = copy.deepcopy(state)
        plan = self.plan([{'type': 'card.update', 'id': 'c1', 'fields': {'name': 'New'}},
                          {'type': 'card.update', 'id': 'v1', 'fields': {'summary': 'New'}},
                          {'type': 'refs.set', 'id': 'v1', 'assetIds': ['c1'], 'chainPrevious': False}])
        self.execute(plan);preview = agent_undo.preview(self.store, {'planId': plan['result']['planId']})
        after = agent_undo.undo(self.store, {'planId': plan['result']['planId'], 'revision': preview['revision']})['state']
        self.assertEqual(after['catalog'], before['catalog'])
        self.assertEqual(after['items']['v1'].get('refs'), [])

    def test_undo_of_batch_content_reopens_only_its_completed_targets(self):
        state = self.store.load();state['catalog']['characters'] = [{'id': 'c1', 'name': 'One'}, {'id': 'c2', 'name': 'Two'}];self.store.save(state)
        plan = self.plan([{'type': 'card.update', 'id': 'c1', 'fields': {'summary': 'New'}}], batch={'title': 'Change characters', 'cardIds': ['c1', 'c2']})
        saved = self.execute(plan)['state'];version = saved['agentWork']['version']
        preview = agent_undo.preview(self.store, {'planId': plan['result']['planId']})
        state = agent_undo.undo(self.store, {'planId': plan['result']['planId'], 'revision': preview['revision']})['state']
        self.assertEqual(state['agentWork']['completed'], []);self.assertGreater(state['agentWork']['version'], version)


    def test_undo_keeps_later_versions_of_the_same_edited_asset(self):
        state=self.store.load();state['catalog']['characters']=[{'id':'c1','name':'One','summary':'Before'}]
        state['items']['c1']={'versions':[]};self.store.save(state)
        plan=self.plan([{'type':'card.update','id':'c1','fields':{'summary':'After'}}]);self.execute(plan)
        state=self.store.load();state['items']['c1'].update(versions=[{'localUrl':'/media/new.png'}],activeIndex=0);self.store.save(state,background=True)
        preview=agent_undo.preview(self.store,{'planId':plan['result']['planId']})
        state=agent_undo.undo(self.store,{'planId':plan['result']['planId'],'revision':preview['revision']})['state']
        self.assertEqual(state['catalog']['characters'][0]['summary'],'Before')
        self.assertEqual(state['items']['c1']['versions'][0]['localUrl'],'/media/new.png')


class SharedCreationRequirementsTests(unittest.TestCase):
    def test_episode_analysis_and_preparation_receive_requirements(self):
        fixture = production_fixtures.ProductionTests();fixture.setUp()
        try:
            state = fixture.store.load();state['agentMemory'] = {'requirements': ['Always use the blue coat']}
            with patch.object(ai_service, 'complete', return_value=json.dumps(fixture.analysis())) as model:
                production.analyze(fixture.root, state, {'durationSeconds': 30}, lambda _: None)
            self.assertIn('Always use the blue coat', model.call_args.args[1])
            state['production']['confirmed'] = True
            with patch.object(ai_service, 'complete', return_value=json.dumps(fixture.shots())) as model:
                production.prepare(fixture.root, state, {'episodeId': state['production']['episodes'][0]['id']}, lambda _: None)
            self.assertIn('Always use the blue coat', model.call_args.args[1])
        finally:fixture.tearDown()


    def test_changing_requirements_invalidates_an_older_direction_draft(self):
        fixture=production_fixtures.ProductionTests();fixture.setUp()
        try:
            state=fixture.planned();episode=state['production']['episodes'][0]
            episode['directionDraft']={'signature':production.direction_signature(state,episode),'plan':fixture.shots()}
            state['agentMemory']={'requirements':['A newly confirmed costume rule']}
            with patch.object(ai_service,'complete') as model:
                with self.assertRaisesRegex(ValueError,'重新规划'):
                    production.prepare(fixture.root,state,{'episodeId':episode['id']},lambda _:None)
            model.assert_not_called()
        finally:fixture.tearDown()


class MediaRangeTests(unittest.TestCase):
    def test_suffix_open_ended_and_invalid_ranges_are_served_correctly(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder);(root/'media').mkdir();content = bytes(range(256))*4;(root/'media/probe.bin').write_bytes(content)
            with patch.object(server, 'DATA_DIR', root):
                http = server.ThreadingHTTPServer(('127.0.0.1', 0), server.WorkbenchHandler)
                thread = threading.Thread(target=http.serve_forever, daemon=True);thread.start()
                try:
                    for spec, status, expected in [('bytes=-10', 206, content[-10:]), ('bytes=-9999', 206, content), ('bytes=1000-', 206, content[1000:]), ('bytes=10-20', 206, content[10:21]), ('bytes=-0', 416, b''), ('bytes=1024-', 416, b'')]:
                        with self.subTest(spec=spec):
                            connection = HTTPConnection('127.0.0.1', http.server_port)
                            connection.request('GET', '/media/probe.bin', headers={'Range': spec});response = connection.getresponse()
                            self.assertEqual(response.status, status);self.assertEqual(response.read(), expected);connection.close()
                finally:http.shutdown();http.server_close();thread.join()
