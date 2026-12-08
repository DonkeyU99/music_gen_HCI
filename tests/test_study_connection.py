"""Full study -> shared music server -> Stability adapter, using loopback only."""
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import socket
import tempfile
import threading
import time
import uuid
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

import numpy as np
import server
from study.main.serve import App, Handler, PROXY_POST, ROOT
from study.main.storage import StudyError
from study.main import stability


class LocalStability(BaseHTTPRequestHandler):
    """Local job responses; never contacts a hosted service."""
    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        duration = re.search(rb'name="duration"\r\n\r\n([\d.]+)', body)
        self.server.jobs.append((self.path, float(duration[1])))
        self.reply(202, json.dumps({'id': str(len(self.server.jobs))}).encode(), 'application/json')

    def do_GET(self):
        _, duration = self.server.jobs[int(self.path.rsplit('/', 1)[1]) - 1]
        n = round(duration * 44100)
        x = (0.15 * np.sin(np.arange(n) * (0.03 + len(self.server.jobs) * 0.01)))[None].astype(np.float32)
        self.reply(200, server.write_wav(x, 44100), 'audio/wav')

    def reply(self, status, data, content_type):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class StudyConnectionTests(unittest.TestCase):
    def start(self, handler):
        http = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        return http

    def setUp(self):
        # A regression cannot accidentally call a real service, even if the host has API credentials.
        connect = socket.socket.connect
        def loopback_only(sock, address):
            if address[0] not in ('127.0.0.1', '::1'):
                raise AssertionError('This test permits loopback connections only.')
            return connect(sock, address)
        self.enterContext(patch.object(socket.socket, 'connect', loopback_only))
        self.enterContext(patch.dict('os.environ', {'MUSIC_GEN_LLM': 'none', 'STUDY_SECRET': 'x' * 40,
                                                  'STUDY_ADMIN_PASSWORD': 'local-test-password'}))
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.stub = self.start(LocalStability)
        self.stub.jobs = []
        engine = server.StabilityAPI('local-test-key', f'http://127.0.0.1:{self.stub.server_port}')
        self.calls = []
        calls = self.calls
        class MusicHandler(server.Handler):
            model = engine
            def do_POST(self):
                calls.append(self.path)
                super().do_POST()
            def log_message(self, *args):
                pass
        self.music = self.start(MusicHandler)
        self.app = App(self.temp, upstream=f'http://127.0.0.1:{self.music.server_port}',
                       expected_model=stability.MODEL, connect_only=True, public_url='https://study.example.test')
        self.app.store.create_participant('P01', 4)
        self.app.store.update_participant('P01', {'revision': 0, 'action': 'consent', 'data': {'agree': True}})
        self.app.store.update_participant('P01', {'revision': 1, 'action': 'guide_done', 'data': {'acknowledged': True}})
        self.app.store.update_participant('P01', {'revision': 2, 'action': 'condition_guide'})
        self.app.store.update_participant('P01', {'revision': 3, 'action': 'start', 'data': {'acknowledged': True}})
        self.app.store.update_participant('P01', {'revision': 4, 'action': 'task_ready'})
        self.http = self.start(type('StudyHandler', (Handler,), {'app': self.app}))
        self.base = f'http://127.0.0.1:{self.http.server_port}'

    def request(self, path, data=None, ctype='application/json', operation=None):
        req = urllib.request.Request(self.base + path, data=data, headers={
            'Authorization': 'Bearer ' + self.app.token('participant', 'P01'), 'Content-Type': ctype,
            'X-Study-Trial': '0', 'X-Study-Phase': 'task', **({'X-Study-Operation':operation} if operation else {})})
        return urllib.request.urlopen(req, timeout=10)

    def create_operation(self):
        self.app.connect_only = False
        body = {'id': uuid.uuid4().hex, 'trial': 0, 'kind': 'generate',
                'meta': {'parent': None, 'kind': 'generate', 'prompt': 'calm', 'label': 'full track'}}
        with self.request('/study/api/operations', json.dumps(body).encode()) as r:
            return json.load(r)

    def wait_operation(self, ident):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            op = self.app.operations.get(ident)
            if op['status'] != 'running':
                return op
            time.sleep(.02)
        self.fail('local operation did not finish')

    def test_durable_music_request_is_sent_once_and_survives_response_loss(self):
        op = self.create_operation()
        body = b'{"prompt":"calm","duration":5}'
        with self.request('/generate', body, operation=op['id']) as r:
            self.assertEqual(r.status, 202)
        done = self.wait_operation(op['id'])
        self.assertEqual(done['status'], 'ready')
        with self.request('/generate', body, operation=op['id']) as r:
            self.assertEqual(r.status, 202)
        self.assertEqual(len(self.stub.jobs), 1)
        with self.request('/study/api/operations/' + op['id'] + '/result') as r:
            raw = r.read()
        self.assertEqual(raw[:4], b'RIFF')
        from study.main.operations import Operations
        reloaded = Operations(self.app)
        self.assertEqual(reloaded.pending('P01', 0)['id'], op['id'])
        self.assertEqual(reloaded.path(op['id']).with_suffix('.bin').read_bytes(), raw)
        with self.assertRaises(urllib.error.HTTPError):
            self.request('/generate', b'{"prompt":"different","duration":5}', operation=op['id'])
        self.assertEqual(len(self.stub.jobs), 1)

    def test_in_flight_generation_finishes_after_deadline_without_resubmission(self):
        op = self.create_operation()
        s = self.app.store.get('participant', 'P01')
        s['trials'][0]['deadline'] = time.time() - 1
        self.app.store.write(self.app.store.path('participant', 'P01'), s)
        with self.request('/generate', b'{"prompt":"warm","duration":5}', operation=op['id']):
            pass
        result = self.wait_operation(op['id'])
        self.assertEqual(result['status'], 'ready')
        self.assertGreater(result['deadlineOverrunSeconds'], 0)
        self.assertEqual(len(self.stub.jobs), 1)
        with self.assertRaises(StudyError):
            self.app.operations.create('P01', {'id':uuid.uuid4().hex, 'trial':0, 'kind':'generate', 'meta':op['meta']})

    def test_no_suggestion_conditions_block_all_recommendation_routes(self):
        self.app.connect_only = False
        for condition in ('C1','C2'):
            s = self.app.store.get('participant','P01')
            s['trials'][0]['condition'] = condition
            self.app.store.write(self.app.store.path('participant','P01'),s)
            for route in ('/suggest','/suggest_edit','/chips'):
                with self.subTest(condition=condition,route=route), self.assertRaises(urllib.error.HTTPError) as error:
                    self.request(route,b'{}')
                self.assertIn(error.exception.code,(400,403))
        self.assertEqual(self.calls,[])
        self.assertEqual(self.stub.jobs,[])

    def test_completed_operation_is_acknowledged_only_after_audio_and_version_save(self):
        op = self.create_operation()
        with self.request('/generate', b'{"prompt":"calm","duration":5}', operation=op['id']):
            pass
        self.wait_operation(op['id'])
        store = self.app.store
        store.save_audio('P01', 0, 'v1', bytes(25 * 44100 * 4))
        s = store.get('participant', 'P01')
        with self.request('/study/api/session', json.dumps({'revision':s['revision'], 'action':'checkpoint',
            'data':{'versions':[{'id':'v1','parent':None,'operationId':op['id']}], 'snapshot':{}, 'initialHeard':False}}).encode()):
            pass
        self.assertEqual(self.app.operations.get(op['id'])['status'], 'saved')
        self.assertIsNone(self.app.operations.pending('P01', 0))

    def test_edit_requires_started_unexpired_timer_but_not_complete_playback(self):
        store = self.app.store
        store.save_audio('P01', 0, 'v1', bytes(25 * 44100 * 4))
        s = store.get('participant', 'P01')
        s = store.update_participant('P01', {'revision': s['revision'], 'action': 'checkpoint', 'data': {
            'versions': [{'id': 'v1', 'parent': None, 'kind': 'generate'}], 'initialHeard': False, 'snapshot': {}}})
        body = {'id': uuid.uuid4().hex, 'trial': 0, 'kind': 'edit',
                'meta': {'parent': 0, 'kind': 'edit', 'prompt': 'brighter', 'range': [1, 3]}}
        op = self.app.operations.create('P01', body)
        self.assertEqual(op['status'], 'new')
        self.assertFalse(s['trials'][0]['initialHeard'])
        self.app.operations.cancel(op['id'], 'P01', 'local test')
        with patch('study.main.operations.time.time', return_value=s['trials'][0]['deadline'] + 1):
            with self.assertRaises(StudyError):
                self.app.operations.create('P01', {**body, 'id': uuid.uuid4().hex})

    def test_request_check_is_proxied_without_music_generation(self):
        self.app.connect_only = False
        with self.request('/classify_edit', json.dumps({'instruction': '음악을 무음으로'}).encode()) as r:
            result = json.load(r)
        self.assertIn('silence', [n['kind'] for n in result['cannot']])
        self.assertEqual(len(self.stub.jobs), 0)

    def test_running_operation_restart_never_silently_submits_again(self):
        from study.main.operations import Operations
        op = self.create_operation()
        op['status'] = 'running'
        self.app.operations.save(op)
        restarted = Operations(self.app)
        self.assertEqual(restarted.get(op['id'])['status'], 'interrupted')
        self.assertEqual(self.stub.jobs, [])
        with self.assertRaises(Exception):
            restarted.cancel(op['id'], 'P01')
        restarted.cancel(op['id'], 'P01', 'checked with operator', admin=True)
        self.assertIsNone(restarted.pending('P01', 0))

    def test_preview_templates_refuse_a_server_with_a_music_model(self):
        from study.main.storage import StudyError
        preview = App(Path(self.temp)/'preview', preview=True, upstream=self.base, preview_templates=True)
        preview.upstream = f'http://127.0.0.1:{self.music.server_port}'
        with self.assertRaises(StudyError):
            preview.preview_health()
        self.music.RequestHandlerClass.model = None
        self.assertTrue(preview.preview_health()['studyPreview'])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.stub.jobs, [])

    def test_connect_only_checks_health_but_never_forwards_any_post(self):
        with self.request('/health') as r:
            health = json.load(r)
        self.assertEqual(health['model'], stability.MODEL)
        self.assertTrue(health['studyConnectOnly'])
        self.assertFalse(health['analyze'])
        for route in PROXY_POST:
            with self.subTest(route=route), self.assertRaises(urllib.error.HTTPError) as error:
                self.request(route, b'{}')
            self.assertEqual(error.exception.code, 503)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.stub.jobs, [])

    def test_wrong_or_restarted_model_is_rejected_before_generation(self):
        self.app.connect_only = False
        with self.request('/health') as r:
            self.assertEqual(json.load(r)['model'], stability.MODEL)
        self.music.RequestHandlerClass.model = type('OtherEngine', (), {'name': 'ace-step-1.5/turbo'})()
        for path, data in [('/health', None), ('/generate', b'{"prompt":"x","duration":5}')]:
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.request(path, data)
            self.assertEqual(error.exception.code, 503)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.stub.jobs, [])

    def test_shared_editor_response_is_original_plus_only_the_two_bridge_scripts(self):
        original = (ROOT / 'index.html').read_bytes()
        with self.request('/editor/') as r:
            html = r.read()
        for name in ('editor-bootstrap.js', 'editor-bridge.js'):
            html = html.replace(f'<script src="/assets/{name}"></script>'.encode(), b'')
        self.assertEqual(html, original)
        self.assertEqual(self.app.editor, original)
        self.assertEqual(self.stub.jobs, [])

    def test_real_adapter_and_shared_server_generate_and_edit_through_study_proxy(self):
        self.app.connect_only = False
        with self.request('/generate', b'{"prompt":"calm music","duration":5}') as r:
            first = r.read()
            self.assertEqual(r.headers['X-Model'], stability.MODEL)
        audio, sr = server.read_wav(first)
        self.assertEqual(audio.shape[1], 5 * sr)
        with self.request('/edit?prompt=brighter&start=1&end=3&change=0.5', first, 'audio/wav') as r:
            edited, edit_sr = server.read_wav(r.read())
            self.assertEqual(r.headers['X-Model'], stability.MODEL)
        self.assertEqual((edited.shape, edit_sr), (audio.shape, sr))
        self.assertEqual([p for p, _ in self.stub.jobs],
                         ['/v2beta/audio/stable-audio/text-to-audio', '/v2beta/audio/stable-audio/audio-to-audio'])

    def test_preparation_and_probe_do_not_start_servers_or_submit_jobs(self):
        with patch.object(stability.os, 'execv') as execute, redirect_stdout(io.StringIO()):
            stability.check()
            stability.probe(self.music.server_port)
            execute.assert_not_called()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.stub.jobs, [])
        music, study = stability.commands('/python', 8772, 8871, '/results')
        self.assertEqual(music[-4:], ['--engine', 'stability', '--port', '8772'])
        self.assertIn('--connect-only', study)
        self.assertIn('http://127.0.0.1:8772', study)

    def test_invites_use_public_address_and_resolve_to_the_same_participant(self):
        url = self.app.invite_url('participant', 'P01')
        self.assertTrue(url.startswith('https://study.example.test/study/join/'))
        self.assertEqual(self.app.resolve(url.rsplit('/', 1)[1]), ('participant', 'P01'))
        self.assertTrue(self.app.invite_url('listener', 'L01').startswith('https://study.example.test/listen/'))
        self.app.public_url = ''
        self.assertTrue(self.app.invite_url('participant', 'P01').startswith('/study/join/'))


if __name__ == '__main__':
    unittest.main()
