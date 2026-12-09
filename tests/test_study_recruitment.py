"""Team enrollment, retry safety and role separation; no music requests."""
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from unittest.mock import patch

from study.main.serve import App, Handler
from study.main.storage import StudyError


class RecruitmentTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ', {
            'STUDY_SECRET': 'test-only-secret-' * 3,
            'MUSIC_GEN_LLM': 'none'}))
        self.out = self.enterContext(tempfile.TemporaryDirectory())
        self.app = self.new_app()
        self.recruit = self.app.recruitment

    def new_app(self):
        app = App(self.out, upstream='http://127.0.0.1:1', public_url='https://study.example.test')
        self.addCleanup(app.lease.close)
        return app

    def claim(self, owner, request=None):
        return self.recruit.claim(self.recruit.token(owner), request or uuid.uuid4().hex)

    def test_fixed_team_orders_use_all_twelve_unique_slots(self):
        for owner in self.app.protocol['researchers']:
            expected = [c for c, _ in self.app.protocol['groups'][owner['groups'][0] - 1]]
            sessions = [self.claim(owner['id']) for _ in range(3)]
            self.assertEqual({p['group'] for p in sessions}, set(owner['groups']))
            for p in sessions:
                self.assertEqual(p['researcherName'], owner['name'])
                self.assertEqual([t['condition'] for t in p['trials']], expected)
                self.assertEqual({t['clip'] for t in p['trials']}, {'A', 'B', 'C', 'D'})
            with self.assertRaises(StudyError) as error:
                self.claim(owner['id'])
            self.assertEqual(error.exception.status, 409)
        self.assertEqual(len(self.app.store.all('participant')), 12)

    def test_parallel_claims_do_not_oversubscribe(self):
        def attempt(_):
            try:
                return self.claim('gyubin')['group']
            except StudyError as e:
                self.assertEqual(e.status, 409)
                return None
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(16)))
        self.assertEqual(sorted(x for x in results if x), [10, 11, 12])

    def test_response_loss_and_restart_resume_the_same_assignment(self):
        request = uuid.uuid4().hex
        with ThreadPoolExecutor(max_workers=5) as pool:
            replies = list(pool.map(lambda _: self.claim('jian', request), range(5)))
        self.assertEqual(len({p['id'] for p in replies}), 1)
        first = replies[0]
        invitation = self.app.invite_url('participant', first['id'])
        self.claim('jian'); self.claim('jian')
        self.app.lease.close()
        self.app = self.new_app()
        self.recruit = self.app.recruitment
        resumed = self.claim('jian', request)
        self.assertEqual((resumed['id'], resumed['group']), (first['id'], first['group']))
        self.assertEqual(self.app.invite_url('participant', resumed['id']), invitation)
        self.assertFalse(self.recruit.info(self.recruit.token('jian'))['available'])
        self.assertEqual(len(self.app.store.all('participant')), 3)

    def test_recruiting_tokens_cannot_be_used_as_personal_tokens(self):
        token = self.recruit.token('dongkyu')
        with self.assertRaises(StudyError): self.app.resolve(token)
        with self.assertRaises(StudyError): self.recruit.resolve(token.replace('dongkyu', 'jian'))
        with self.assertRaises(StudyError): self.recruit.resolve(self.app.token('participant', 'P01'))
        info = self.recruit.info(token)
        self.assertEqual(set(info), {'id', 'name', 'available'})
        self.assertEqual(self.app.store.all('participant'), [])  # Viewing an invitation does not reserve a slot.

    def start_http(self):
        class QuietHandler(Handler):
            def log_message(self, *args): pass
        QuietHandler.app = self.app
        http = ThreadingHTTPServer(('127.0.0.1', 0), QuietHandler)
        self.addCleanup(http.server_close); self.addCleanup(http.shutdown)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{http.server_port}'
        def request(path, data=None, token=None, cookie=None):
            headers = {'Content-Type': 'application/json'}
            if token: headers['Authorization'] = 'Bearer ' + token
            if cookie: headers['Cookie'] = cookie
            req = urllib.request.Request(base + path, headers=headers,
                data=json.dumps(data).encode() if data is not None else None)
            return urllib.request.urlopen(req, timeout=5)
        return request

    def test_http_admin_protection_exports_and_logout(self):
        request = self.start_http()
        invite = self.recruit.token('jaehwi')
        with request('/study/api/recruit', {'requestId': uuid.uuid4().hex, 'group': 1}, invite) as r:
            url = json.load(r)['url']
        self.assertTrue(url.startswith('https://study.example.test/study/join/'))
        token = url.rsplit('/', 1)[1]
        with request('/study/api/session', token=token) as r:
            s = json.load(r)['session']
        self.assertIn(s['group'], [7, 8, 9])  # Client cannot select another team's assignment.
        for path in ('/study/api/admin/overview', '/study/api/admin/participants.csv',
                     '/study/api/admin/export.json', '/study/api/admin/backup.zip'):
            with self.assertRaises(urllib.error.HTTPError) as error: request(path, token=token)
            self.assertEqual(error.exception.code, 401)
        with self.assertRaises(urllib.error.HTTPError): request('/study/api/session', token=invite)
        with request('/study/api/admin/access', {'token': self.app.admin_url().split('#access=')[1]}) as r:
            cookie = r.headers['Set-Cookie'].split(';')[0]
            self.assertIn('HttpOnly', r.headers['Set-Cookie'])
        with request('/study/api/admin/overview', cookie=cookie) as r:
            overview = json.load(r)
        owner = next(r for r in overview['researchers'] if r['id'] == 'jaehwi')
        self.assertEqual((owner['assigned'], owner['remaining']), (1, 2))
        self.assertIn('/study/recruit/jaehwi.', owner['url'])
        with request('/study/api/admin/participants.csv', cookie=cookie) as r:
            csv = r.read().decode('utf-8-sig')
        self.assertIn('researcherName', csv); self.assertIn('R3', csv)
        with request('/study/api/admin/logout', {}, cookie=cookie) as r:
            self.assertIn('Max-Age=0', r.headers['Set-Cookie'])
        with self.assertRaises(urllib.error.HTTPError): request('/study/api/admin/overview')

    def test_connect_only_does_not_admit_participants(self):
        self.app.connect_only = True
        request = self.start_http()
        with self.assertRaises(urllib.error.HTTPError) as error:
            request('/study/api/recruit', {'requestId': uuid.uuid4().hex}, self.recruit.token('jian'))
        self.assertEqual(error.exception.code, 503)
        self.assertEqual(self.app.store.all('participant'), [])


if __name__ == '__main__':
    unittest.main()
