"""Researcher-link authentication and isolation; no external services or real credentials."""
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from study.main.admin_access import access_url
from study.main.serve import App, Handler


class AdminAccessTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ', {'STUDY_SECRET': 'test-admin-link-secret-' * 3}))
        self.out = self.enterContext(tempfile.TemporaryDirectory())
        self.app = self.new_app(self.out)
        self.app.store.create_participant('P01', 1)
        self.token = self.app.admin_url().split('#access=')[1]
        handler = type('AdminTestHandler', (Handler,), {'app': self.app})
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.http.server_port}'

    def new_app(self, out):
        app = App(out, upstream='http://127.0.0.1:1', connect_only=True)
        self.addCleanup(app.lease.close)
        return app

    def request(self, path, body=None, cookie=None, bearer=None, **headers):
        if cookie:
            headers['Cookie'] = cookie
        if bearer:
            headers['Authorization'] = 'Bearer ' + bearer
        return urllib.request.urlopen(urllib.request.Request(self.base + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={'Content-Type': 'application/json', **headers}), timeout=5)

    def test_link_opens_admin_and_exports_without_password(self):
        with self.request('/study/api/admin/access', {'token': self.token}, **{'X-Forwarded-Proto': 'https'}) as r:
            header = r.headers['Set-Cookie']
            self.assertIn('HttpOnly', header)
            self.assertIn('SameSite=Strict', header)
            self.assertIn('Secure', header)
            self.assertNotIn(self.token, header)
            cookie = header.split(';')[0]
        for path in ('overview', 'participants.csv', 'export.json', 'backup.zip'):
            with self.request('/study/api/admin/' + path, cookie=cookie) as r:
                self.assertEqual(r.status, 200)
        with self.request('/study/api/admin/access-link', cookie=cookie) as r:
            self.assertEqual(json.load(r)['url'], self.app.admin_url())
        with self.request('/study/api/admin/logout', {}, cookie=cookie) as r:
            self.assertIn('Max-Age=0', r.headers['Set-Cookie'])
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request('/study/api/admin/overview')
        self.assertEqual(error.exception.code, 401)

    def test_invites_and_malformed_tokens_cannot_authenticate(self):
        invalid = ['', '0' * 64, self.token[:-1], '한' * 64, None, [], 123,
                   self.app.token('participant', 'P01'), self.app.recruitment.token('gyubin')]
        for token in invalid:
            with self.subTest(token_type=type(token).__name__):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.request('/study/api/admin/access', {'token': token})
                self.assertEqual(error.exception.code, 401)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request('/study/api/admin/access', [])
        self.assertEqual(error.exception.code, 401)

    def test_direct_access_and_query_or_bearer_tokens_do_not_bypass_session(self):
        for path in ('overview', 'access-link', 'participants.csv', 'export.json', 'backup.zip'):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.request('/study/api/admin/' + path + '?access=' + self.token, bearer=self.token)
            self.assertEqual(error.exception.code, 401)
        with self.assertRaises(urllib.error.HTTPError):
            self.request('/study/api/admin/login', {'password': 'legacy-password'})
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request('/study/api/admin/access', {'token': self.token}, Origin='https://unrelated.example')
        self.assertEqual(error.exception.code, 403)

    def test_link_and_session_are_bound_to_study_and_survive_restart(self):
        cookie = 'study_admin=' + self.app.admin_cookie(int(time.time()) + 600)
        self.app.lease.close()
        restarted = self.new_app(self.out)
        self.assertEqual(restarted.admin_url(), self.app.admin_url())
        self.assertTrue(restarted.check_admin_link(self.token))
        self.assertTrue(restarted.check_admin(cookie))
        other = self.new_app(self.enterContext(tempfile.TemporaryDirectory()))
        self.assertFalse(other.check_admin_link(self.token))
        self.assertFalse(other.check_admin(cookie))
        expired = 'study_admin=' + restarted.admin_cookie(int(time.time()) - 1)
        self.assertFalse(restarted.check_admin(expired))
        self.assertFalse(restarted.check_admin('study_admin=invalid'))

    def test_credentials_absent_from_public_config_logs_and_exports(self):
        with self.request('/study/config') as r:
            self.assertNotIn(self.token, r.read().decode())
        with self.request('/study/api/admin/access', {'token': self.token}) as r:
            cookie = r.headers['Set-Cookie'].split(';')[0]
        for path in ('overview', 'export.json', 'events.jsonl'):
            with self.request('/study/api/admin/' + path, cookie=cookie) as r:
                self.assertNotIn(self.token, r.read().decode())
        for path in Path(self.out).rglob('*'):
            if path.is_file():
                self.assertNotIn(self.token.encode(), path.read_bytes())
        manifest_id = hashlib.sha256(self.app.store.manifest.read_bytes()).hexdigest()[:20]
        self.assertEqual(access_url('https://study.example/', self.app.secret, manifest_id),
                         'https://study.example' + self.app.admin_url())


if __name__ == '__main__':
    unittest.main()
