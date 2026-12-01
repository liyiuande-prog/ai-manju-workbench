"""Exercise relocated files through the real launcher and HTTP routes."""
from html.parser import HTMLParser
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script' and attrs.get('src'):
            self.paths.add(attrs['src'])
        if tag == 'link' and attrs.get('rel') == 'stylesheet':
            self.paths.add(attrs['href'])


class InstallationLayoutTests(unittest.TestCase):
    def test_real_launcher_static_files_and_save_work_from_unrelated_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            with socket.socket() as probe:
                probe.bind(('127.0.0.1', 0))
                port = probe.getsockname()[1]
            env = {**os.environ, 'PORT': str(port), 'MANJU_DATA_DIR': str(work / 'state'),
                   'COMFY_URL': 'http://127.0.0.1:1', 'PYTHONDONTWRITEBYTECODE': '1'}
            with (work / 'server.log').open('w', encoding='utf-8') as log:
                process = subprocess.Popen([sys.executable, str(ROOT / 'server.py')], cwd=work,
                                           env=env, stdout=log, stderr=log)
                def request(method, path, payload=None):
                    connection = HTTPConnection('127.0.0.1', port, timeout=5)
                    body = json.dumps(payload).encode() if payload is not None else None
                    try:
                        connection.request(method, path, body, {'Content-Type': 'application/json'})
                        response = connection.getresponse()
                        return response.status, response.read(), response.getheader('Content-Type', '')
                    finally:
                        connection.close()
                try:
                    deadline = time.monotonic() + 15
                    while True:
                        try:
                            self.assertEqual(request('GET', '/')[0], 200)
                            break
                        except OSError:
                            if process.poll() is not None or time.monotonic() >= deadline:
                                self.fail('The relocated launcher did not start successfully')
                            time.sleep(.1)
                    self.assertEqual(json.loads(request('GET', '/api/projects')[1])['projects'], [])
                    assets = set()
                    pages = list((ROOT / 'frontend/pages').glob('*.html'))
                    self.assertGreaterEqual(len(pages), 15)
                    for page in pages:
                        with self.subTest(page=page.name):
                            status, body, mime = request('GET', '/' + page.name)
                            self.assertEqual(status, 302 if page.name == 'settings.html' else 200)
                            parser = Assets()
                            parser.feed(page.read_text(encoding='utf-8'))
                            assets.update(parser.paths)
                            if status == 200:
                                self.assertIn('text/html', mime)
                                self.assertEqual(body, page.read_bytes())
                    for path in assets:
                        with self.subTest(asset=path):
                            self.assertTrue(path.startswith('/assets/'))
                            status, body, mime = request('GET', path)
                            self.assertEqual(status, 200)
                            self.assertTrue(body)
                            alias = '/' + path.rsplit('/', 1)[-1]
                            self.assertEqual(request('GET', alias)[1], body)
                    for private in ('/backend/server.py', '/data/state.json', '/resources/templates/default-script.txt',
                                    '/dev/archive/agent_ui_server.py', '/assets/js/../../server.py'):
                        self.assertEqual(request('GET', private)[0], 404)
                    status, body, _ = request('POST', '/api/projects', {'title': 'Layout acceptance'})
                    self.assertEqual(status, 201)
                    project_id = json.loads(body)['projectId']
                    route = '?projectId=' + project_id
                    state = json.loads(request('GET', '/api/state' + route)[1])
                    self.assertEqual(state['script'], '')
                    state['script'] = 'A bookshop story saved after relocating the source.'
                    status, body, _ = request('POST', '/api/state' + route, state)
                    self.assertEqual(status, 200)
                    saved = json.loads(body)['state']
                    self.assertEqual(json.loads(request('GET', '/api/state' + route)[1])['script'], state['script'])
                    status, body, _ = request('POST', '/api/agent/memory' + route,
                                              {'revision': saved['_revision'], 'requirements': ['Keep the costumes consistent']})
                    self.assertEqual(status, 200)
                    self.assertEqual(json.loads(body)['state']['agentMemory']['requirements'], ['Keep the costumes consistent'])
                    self.assertEqual(request('GET', '/api/style-presets')[0], 200)
                    self.assertEqual(request('GET', '/api/studio/status' + route)[0], 200)
                    self.assertTrue((work / 'state/projects' / project_id / 'state.json').is_file())
                    self.assertFalse((work / 'data').exists())
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
