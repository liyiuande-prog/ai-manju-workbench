import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from backend import ai_service
from backend.project_store import ProjectStore
from backend.workspace_store import create_project


class AIActivityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ProjectStore(self.root / 'projects' / create_project(self.root, {'title': '执行记录测试'}))
        self.settings = {'baseUrl': 'https://example.invalid/v1', 'model': 'test-model', 'apiKey': 'private-test-key'}

    def test_read_timeout_is_distinguished_without_exposing_request_secrets(self):
        with patch.object(ai_service.requests, 'post', side_effect=requests.ReadTimeout('Bearer private-test-key')):
            with self.assertRaisesRegex(ValueError, '读取超时') as raised:
                ai_service.complete(self.root, 'system', 'task', settings=self.settings)
        self.assertNotIn('private-test-key', str(raised.exception))

    def test_stream_collects_content_without_returning_reasoning(self):
        response = Mock(ok=True, headers={'Content-Type': 'text/event-stream'})
        chunks = [
            {'choices': [{'delta': {'reasoning_content': 'INTERNAL-PRIVATE-REASONING'}}]},
            {'choices': [{'delta': {'content': '完成'}}]},
            {'choices': [{'delta': {'content': '方案'}, 'finish_reason': 'stop'}]},
            {'choices': [], 'usage': {'completion_tokens': 20}},
        ]
        response.iter_lines.return_value = iter([('data: ' + json.dumps(c)).encode() for c in chunks] + [b'data: [DONE]'])
        with patch.object(ai_service.requests, 'post', return_value=response):
            self.assertEqual(ai_service.complete(self.root, 'system', 'task', settings=self.settings), '完成方案')
        response.close.assert_called_once()

    def test_incomplete_stream_is_rejected_instead_of_saving_partial_output(self):
        response = Mock(ok=True, headers={'Content-Type': 'text/event-stream'})
        response.iter_lines.return_value = iter([b'data: {"choices":[{"delta":{"content":"partial"}}]}'])
        with patch.object(ai_service.requests, 'post', return_value=response):
            with self.assertRaisesRegex(ValueError, '中断'):
                ai_service.complete(self.root, 'system', 'task', settings=self.settings)

    def test_invalid_json_has_format_error_instead_of_connection_error(self):
        response = Mock(ok=True, headers={'Content-Type': 'text/html'})
        response.json.side_effect = requests.exceptions.JSONDecodeError('bad json', 'html', 0)
        with patch.object(ai_service.requests, 'post', return_value=response):
            with self.assertRaisesRegex(ValueError, 'JSON'):
                ai_service.complete(self.root, 'system', 'task', settings=self.settings)

    def test_activity_is_persisted_and_isolated_from_other_project(self):
        from backend import execution_trace
        with execution_trace.scope(self.store, '测试规划') as trace:
            execution_trace.emit('tool.start', '读取剧本', tool='read.script', inputCharacters=42)
            trace_id = trace['id']
        records = execution_trace.recent(self.store)
        self.assertEqual(records[0]['id'], trace_id)
        self.assertEqual(records[0]['status'], 'complete')
        self.assertEqual(records[0]['events'][1]['tool'], 'read.script')
        other = ProjectStore(self.root / 'projects' / create_project(self.root, {'title': '另一个项目'}))
        self.assertEqual(execution_trace.recent(other), [])

    def test_activity_does_not_log_prompts_keys_or_reasoning(self):
        from backend import execution_trace
        with execution_trace.scope(self.store, '测试'):
            execution_trace.emit('model.progress', '接收中', apiKey='secret', prompt='private script', reasoning_content='private thought', outputCharacters=12)
        serialized = json.dumps(execution_trace.recent(self.store))
        for secret in ('secret', 'private script', 'private thought'):
            self.assertNotIn(secret, serialized)

    def test_agent_read_tools_are_visible_in_order_before_final_answer(self):
        from backend import execution_trace, project_agent
        ai_service.save_config(self.root, self.settings)
        responses = [
            json.dumps({'content': '先读正文', 'actions': [{'type': 'read.script', 'start': 0, 'length': 100}]}),
            json.dumps({'content': '尚未录入正文', 'actions': []}),
        ]
        with patch.object(ai_service, 'complete', side_effect=responses):
            result = project_agent.plan(self.root, self.store, {'input': '检查正文', 'revision': self.store.load()['_revision']})
        self.assertEqual(result['result']['content'], '尚未录入正文')
        activity = execution_trace.recent(self.store)[0]
        tools = [(e['kind'], e['tool']) for e in activity['events'] if e.get('tool')]
        self.assertEqual(tools, [('tool.start', 'read.script'), ('tool.complete', 'read.script')])
        self.assertEqual(activity['status'], 'complete')

    def test_agent_failure_is_retained_after_request_ends(self):
        from backend import execution_trace, project_agent
        ai_service.save_config(self.root, self.settings)
        with patch.object(ai_service, 'complete', side_effect=ValueError('AI 读取超时')):
            with self.assertRaises(ValueError):
                project_agent.plan(self.root, self.store, {'input': '检查正文', 'revision': self.store.load()['_revision']})
        activity = execution_trace.recent(self.store)[0]
        self.assertEqual(activity['status'], 'error')
        self.assertIn('读取超时', activity['events'][-1]['message'])

    def test_stream_progress_updates_live_without_burying_tools_in_repeated_rows(self):
        from backend import execution_trace
        with execution_trace.scope(self.store, '测试'):
            execution_trace.emit('model.progress', '接收中', outputCharacters=10)
            execution_trace.emit('model.progress', '接收中', outputCharacters=20)
        progress = [e for e in execution_trace.recent(self.store)[0]['events'] if e['kind'] == 'model.progress']
        self.assertEqual(len(progress), 1)
        self.assertEqual(progress[0]['outputCharacters'], 20)

    def test_activity_files_do_not_hide_recoverable_tasks(self):
        from backend import execution_trace, task_store
        task_store.write(self.store, 'job_old', {'status': 'paused', 'message': '待继续'})
        for _ in range(3):
            with execution_trace.scope(self.store, '新请求'):
                pass
        tasks = task_store.summaries(self.store, limit=1)
        self.assertEqual(tasks[0]['id'], 'job_old')

    def test_paused_work_is_not_reported_as_completed(self):
        from backend import execution_trace
        with execution_trace.scope(self.store, '测试暂停'):
            execution_trace.emit('task.paused', '已暂停')
        activity = execution_trace.recent(self.store)[0]
        self.assertEqual(activity['status'], 'paused')
        self.assertEqual(activity['events'][-1]['kind'], 'task.paused')


if __name__ == '__main__':
    unittest.main()
