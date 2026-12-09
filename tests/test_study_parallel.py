"""Concurrent study requests through the real adapter, with a loopback-only provider."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import uuid

import numpy as np
import server
from study.main.music_server import configure
from study.main.serve import App, Handler
from study.main.storage import StudyError


class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        prompt = re.search(rb'name="prompt"\r\n\r\n([^\r]*)', body)[1].decode()
        duration = float(re.search(rb'name="duration"\r\n\r\n([\d.]+)', body)[1])
        with self.server.lock:
            ident = str(len(self.server.jobs) + 1)
            self.server.jobs[ident] = (prompt, duration)
            self.server.active += 1
            self.server.peak = max(self.server.peak, self.server.active)
        self.reply(202, json.dumps({'id': ident}).encode(), 'application/json')

    def do_GET(self):
        ident = self.path.rsplit('/', 1)[1]
        self.server.release.wait(8)
        with self.server.lock:
            prompt, duration = self.server.jobs[ident]
            self.server.active -= 1
        if prompt == 'fail':
            return self.reply(500, b'{"error":"test failure"}', 'application/json')
        value = int(ident) / 100
        self.reply(200, server.write_wav(np.full((1, round(duration * 44100)), value, np.float32), 44100), 'audio/wav')

    def reply(self, status, body, ctype):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class ParallelStudyTests(unittest.TestCase):
    def start(self, handler):
        http = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        return http

    def setUp(self):
        connect = socket.socket.connect
        def local_only(sock, address):
            if address[0] not in ('127.0.0.1', '::1'):
                raise AssertionError('Only loopback connections are allowed.')
            return connect(sock, address)
        self.enterContext(patch.object(socket.socket, 'connect', local_only))
        self.enterContext(patch.dict('os.environ', {'MUSIC_GEN_LLM': 'none', 'STUDY_SECRET': 'test-only-' * 5}))
        self.enterContext(patch.object(server, 'LOCK', server.LOCK))
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.provider = self.start(Provider)
        self.provider.lock = threading.Lock()
        self.provider.release = threading.Event()
        self.addCleanup(self.provider.release.set)
        self.provider.jobs = {}
        self.provider.active = self.provider.peak = 0
        engine = server.StabilityAPI('local-test-key', f'http://127.0.0.1:{self.provider.server_port}')
        self.music = self.start(configure(engine, 8))
        upstream = f'http://127.0.0.1:{self.music.server_port}'
        self.main = App(Path(self.temp)/'main', upstream=upstream)
        self.test = App(Path(self.temp)/'test', upstream=upstream, testing=True)
        self.http = self.start(type('Study', (Handler,), {'app': self.main, 'test_app': self.test}))
        self.base = f'http://127.0.0.1:{self.http.server_port}'

    def request(self, app, participant, path, data=None, operation=None, ctype='application/json'):
        headers = {'Authorization': 'Bearer '+app.token('participant', participant),
                   'X-Study-Trial': '0', 'X-Study-Phase': 'task', 'Content-Type': ctype}
        if operation:
            headers['X-Study-Operation'] = operation
        return urllib.request.urlopen(urllib.request.Request(self.base+app.base_path+path,
                                      data=data, headers=headers), timeout=15)

    def participant(self, app, ident, group, kind='generate', prompt=None):
        store = app.store
        s = store.create_participant(ident, group)
        # Start with a timed range-edit condition, independent of assignment order.
        s['trials'][0]['condition'] = 'C4'
        s['step'] = 'task'
        s['trials'][0].update(startedAt=time.time(), deadline=time.time()+420)
        store.write(store.path('participant', ident), s)
        if kind == 'edit':
            store.save_audio(ident, 0, 'v1', np.full(25*44100, .2, '<f4').tobytes())
            s['trials'][0]['versions'] = [{'id': 'v1', 'parent': None, 'kind': 'generate'}]
        store.write(store.path('participant', ident), s)
        meta = {'kind': kind, 'parent': 0 if kind == 'edit' else None, 'prompt': prompt or ident}
        if kind == 'edit':
            meta['range'] = [5, 10]
        op = app.operations.create(ident, {'id': uuid.uuid4().hex, 'trial': 0, 'kind': kind, 'meta': meta})
        return app, ident, op

    def submit(self, item):
        app, ident, op = item
        if op['kind'] == 'edit':
            body = server.write_wav(np.full((1, 25*44100), .2, np.float32), 44100)
            path, ctype = '/edit?prompt=bright&start=5&end=10', 'audio/wav'
        else:
            body = json.dumps({'prompt': op['meta']['prompt'], 'duration': 25}).encode()
            path, ctype = '/generate', 'application/json'
        with self.request(app, ident, path, body, op['id'], ctype) as r:
            self.assertEqual(r.status, 202)
            return json.load(r)

    def until(self, predicate):
        end = time.monotonic()+12
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(.02)
        self.fail('Timed out waiting for local jobs.')

    def test_parallel_jobs_across_spaces_are_bounded_isolated_and_idempotent(self):
        jobs = [self.participant(app, f'P{i:02}', i, 'edit' if i % 2 == 0 else 'generate')
                for app in (self.main, self.test) for i in range(1, 5)]
        with ThreadPoolExecutor(max_workers=16) as pool:
            list(pool.map(self.submit, jobs + jobs))
        self.until(lambda: self.provider.active == 8)
        self.assertEqual(len(self.provider.jobs), 8)  # Concurrent retries never purchase a second job.
        ninth = self.participant(self.test, 'P05', 1)
        self.submit(ninth)
        time.sleep(.15)
        self.assertEqual(len(self.provider.jobs), 8)
        self.assertEqual(self.test.operations.get(ninth[2]['id'])['status'], 'running')
        # An accepted request may finish after the deadline, including its queue wait.
        s = self.test.store.get('participant', 'P05')
        s['trials'][0]['deadline'] = time.time()-1
        self.test.store.write(self.test.store.path('participant', 'P05'), s)
        with self.assertRaises(StudyError):
            self.test.operations.create('P05', {**ninth[2], 'id': uuid.uuid4().hex})
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request(self.main, 'P02', '/study/api/operations/'+jobs[0][2]['id']+'/result')
        self.assertEqual(error.exception.code, 403)
        self.provider.release.set()
        jobs.append(ninth)
        self.until(lambda: all(a.operations.get(o['id'])['status'] == 'ready' for a, _, o in jobs))
        self.assertEqual(self.provider.peak, 8)
        self.assertEqual(len(self.provider.jobs), 9)
        outputs = []
        for app, ident, op in jobs:
            with self.request(app, ident, '/study/api/operations/'+op['id']+'/result') as r:
                raw = r.read()
            outputs.append(raw)
            audio, sr = server.read_wav(raw)
            self.assertEqual((sr, audio.shape[1]), (44100, 25*44100))
            app.store.save_audio(ident, 0, op['version'], audio[0].astype('<f4').tobytes())
            s = app.store.get('participant', ident)
            s['trials'][0]['versions'].append({'id': op['version'], 'operationId': op['id']})
            app.store.write(app.store.path('participant', ident), s)
            app.operations.acknowledge(ident)
            self.assertEqual(app.operations.get(op['id'])['status'], 'saved')
            self.assertEqual(app.store.artifact(ident, 0, op['version']).read_bytes(), audio[0].astype('<f4').tobytes())
            events = [json.loads(line) for line in (app.store.root/'events.jsonl').read_text().splitlines()]
            events = [e for e in events if e.get('operation') == op['id']]
            self.assertEqual({e['event'] for e in events}, {'operation_created', 'operation_ready'})
            self.assertTrue(all(e['participant'] == ident and e['trial'] == 0 for e in events))
            self.submit((app, ident, op))
        self.assertEqual(len(set(outputs)), 9)
        self.assertEqual(len(self.provider.jobs), 9)
        last = self.test.operations.get(ninth[2]['id'])
        self.assertGreater(last['queueWaitSeconds'], .05)
        self.assertGreater(last['deadlineOverrunSeconds'], 0)
        self.assertFalse(self.main.active | self.test.active)

    def test_provider_failure_releases_capacity_without_retries_or_blocking_others(self):
        jobs = [self.participant(self.test, 'P01', 1, prompt='fail')]
        jobs += [self.participant(self.test, 'P'+str(i).zfill(2), 1) for i in range(2, 11)]
        with ThreadPoolExecutor(max_workers=10) as pool:
            list(pool.map(self.submit, jobs))
        self.until(lambda: self.provider.active == 8)
        self.provider.release.set()
        self.until(lambda: all(a.operations.get(o['id'])['status'] != 'running' for a, _, o in jobs))
        self.assertEqual(self.test.operations.get(jobs[0][2]['id'])['status'], 'failed')
        self.assertTrue(all(a.operations.get(o['id'])['status'] == 'ready' for a, _, o in jobs[1:]))
        self.assertEqual(len(self.provider.jobs), 10)
        self.assertEqual(self.provider.peak, 8)
        self.assertFalse(self.test.active)

    def test_launcher_reports_capacity_and_refuses_local_gpu_engines(self):
        with urllib.request.urlopen(f'http://127.0.0.1:{self.music.server_port}/health') as r:
            self.assertEqual(json.load(r)['musicConcurrency'], 8)
        with self.assertRaises(ValueError):
            configure(server.Fake(), 4)


if __name__ == '__main__':
    unittest.main()
