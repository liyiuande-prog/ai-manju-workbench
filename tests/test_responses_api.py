import json
from pathlib import Path
import tempfile
import unittest
import threading
from unittest.mock import Mock, patch

from backend import ai_service, execution_trace
from backend.project_store import ProjectStore
from backend.workspace_store import create_project


def response_document(text='完成', status='completed', **extra):
    return {'object': 'response', 'status': status, 'output': [
        {'type': 'reasoning', 'summary': [{'type': 'summary_text', 'text': 'PRIVATE'}]},
        {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]},
    ], **extra}


class ResponsesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = {'baseUrl': 'https://example.invalid/v1', 'model': 'test-model', 'apiType': 'responses'}

    def test_responses_request_uses_correct_endpoint_parameters_and_image_format(self):
        response = Mock(ok=True, status_code=200, headers={'Content-Type': 'application/json'})
        response.json.return_value = response_document()
        with patch.object(ai_service.requests, 'post', return_value=response) as post:
            result = ai_service.complete(self.root, '遵守要求', '分析此图', settings=self.settings,
                                         max_tokens=128, images=[{'dataUrl': 'data:image/png;base64,AA=='}])
        self.assertEqual(result, '完成')
        self.assertEqual(post.call_args.args[0], 'https://example.invalid/v1/responses')
        body = post.call_args.kwargs['json']
        self.assertEqual(body['max_output_tokens'], 128)
        self.assertNotIn('max_tokens', body)
        self.assertFalse(body['store'])
        self.assertEqual(body['input'][0]['content'][1], {'type': 'input_image', 'image_url': 'data:image/png;base64,AA=='})

    def test_stream_returns_only_text_and_requires_completed_event(self):
        events = [
            {'type': 'response.created', 'response': {'status': 'in_progress'}},
            {'type': 'response.reasoning_summary_text.delta', 'delta': 'PRIVATE'},
            {'type': 'response.output_text.delta', 'delta': '正文'},
            {'type': 'response.completed', 'response': response_document('正文')},
        ]
        response = Mock(ok=True, status_code=200, headers={'Content-Type': 'text/event-stream'})
        response.iter_lines.return_value = iter(('data: '+json.dumps(e)).encode() for e in events)
        with patch.object(ai_service.requests, 'post', return_value=response):
            self.assertEqual(ai_service.complete(self.root, 'sys', 'task', settings=self.settings), '正文')

    def test_partial_responses_stream_is_never_saved(self):
        response = Mock(ok=True, status_code=200, headers={'Content-Type': 'text/event-stream'})
        response.iter_lines.return_value = iter([b'data: {"type":"response.output_text.delta","delta":"partial"}', b'data: [DONE]'])
        with patch.object(ai_service.requests, 'post', return_value=response):
            with self.assertRaisesRegex(ValueError, '中断'):
                ai_service.complete(self.root, 'sys', 'task', settings=self.settings)

    def test_failed_response_does_not_return_partial_text_or_raw_service_error(self):
        response = Mock(ok=True, status_code=200, headers={'Content-Type': 'application/json'})
        response.json.return_value = response_document('partial', status='failed', error={'message': 'SECRET'})
        with patch.object(ai_service.requests, 'post', return_value=response):
            with self.assertRaisesRegex(ValueError, '失败') as caught:
                ai_service.complete(self.root, 'sys', 'task', settings=self.settings)
        self.assertNotIn('SECRET', str(caught.exception))

    def test_incomplete_response_obeys_existing_token_limit_retry(self):
        short = Mock(ok=True, status_code=200, headers={'Content-Type': 'application/json'})
        short.json.return_value = response_document('partial', status='incomplete', incomplete_details={'reason': 'max_output_tokens'})
        good = Mock(ok=True, status_code=200, headers={'Content-Type': 'application/json'})
        good.json.return_value = response_document('完整方案')
        with patch.object(ai_service.requests, 'post', side_effect=[short, good]) as post:
            self.assertEqual(ai_service.complete(self.root, 'sys', 'task', settings=self.settings, max_tokens=32768), '完整方案')
        self.assertEqual([c.kwargs['json']['max_output_tokens'] for c in post.call_args_list], [32768, 65536])

    def test_auto_falls_back_only_when_endpoint_is_unsupported(self):
        unsupported = Mock(ok=False, status_code=404, text='Not found')
        good = Mock(ok=True, status_code=200, headers={'Content-Type': 'application/json'})
        good.json.return_value = response_document()
        settings = {**self.settings, 'apiType': 'auto'}
        with patch.object(ai_service.requests, 'post', side_effect=[unsupported, good]) as post:
            self.assertEqual(ai_service.complete(self.root, 'sys', 'task', settings=settings), '完成')
        self.assertEqual([c.args[0] for c in post.call_args_list], ['https://example.invalid/v1/chat/completions', 'https://example.invalid/v1/responses'])
        for code in (401, 429, 500):
            with patch.object(ai_service.requests, 'post', return_value=Mock(ok=False, status_code=code, text='failure')) as post:
                with self.assertRaises(ValueError):
                    ai_service.complete(self.root, 'sys', 'task', settings=settings)
            self.assertEqual(post.call_count, 1)

    def test_full_responses_url_does_not_duplicate_endpoint(self):
        response = Mock(ok=True, status_code=200, headers={'Content-Type': 'application/json'})
        response.json.return_value = response_document()
        with patch.object(ai_service.requests, 'post', return_value=response) as post:
            ai_service.complete(self.root, 'sys', 'task', settings={**self.settings, 'apiType': 'auto', 'baseUrl': 'https://example.invalid/v1/responses'})
        self.assertEqual(post.call_args.args[0], 'https://example.invalid/v1/responses')

    def test_api_type_is_saved_and_used_by_connection_test(self):
        ai_service.save_config(self.root, self.settings)
        self.assertEqual(ai_service.connection_settings(self.root)['apiType'], 'responses')
        with self.assertRaises(ValueError):
            ai_service.save_config(self.root, {**self.settings, 'apiType': 'unknown'})

    def test_activity_filter_returns_only_current_request(self):
        store = ProjectStore(self.root/'projects'/create_project(self.root, {'title': '测试'}))
        with execution_trace.scope(store, '旧请求', request_id='request_old'):
            pass
        with execution_trace.scope(store, '当前请求', request_id='request_new'):
            pass
        records = execution_trace.recent(store, request_id='request_new')
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['title'], '当前请求')

    def test_production_status_embeds_only_its_own_execution_log(self):
        from backend import production, task_store
        store = ProjectStore(self.root/'projects'/create_project(self.root, {'title': '测试'}))
        with execution_trace.scope(store, '本集任务', job_id='job_inline') as trace:
            execution_trace.emit('phase', '分析本集')
            task_store.write(store, 'job_inline', {'status': 'error', 'message': '读取超时', 'traceId': trace['id']})
        with execution_trace.scope(store, '无关任务'):
            pass
        result = production.status(store, 'job_inline')
        self.assertEqual(result['activity']['title'], '本集任务')
        self.assertEqual(result['activity']['jobId'], 'job_inline')

    def test_http_failure_keeps_activity_attached_to_same_request(self):
        import requests
        from backend import server
        project_id = create_project(self.root, {'title': 'HTTP测试'})
        with patch.multiple(server, DATA_DIR=self.root, STORE=ProjectStore(self.root)):
            http = server.ThreadingHTTPServer(('127.0.0.1', 0), server.WorkbenchHandler)
            thread = threading.Thread(target=http.serve_forever, daemon=True)
            thread.start()
            try:
                base = f'http://127.0.0.1:{http.server_port}'
                params = {'projectId': project_id, 'requestId': 'req_current'}
                result = requests.post(base+'/api/agent/plan', params=params, json={'input': ''}, timeout=5)
                self.assertEqual(result.status_code, 400)
                self.assertEqual(result.json()['activity']['requestId'], 'req_current')
                self.assertEqual(result.json()['activity']['status'], 'error')
                logs = requests.get(base+'/api/agent/activity', params=params, timeout=5).json()['activities']
                self.assertEqual(len(logs), 1)
                self.assertEqual(logs[0]['status'], 'error')
            finally:
                http.shutdown();http.server_close();thread.join()


if __name__ == '__main__':
    unittest.main()
