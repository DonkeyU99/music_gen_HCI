"""Result links expose only the curated snapshot and never mutate study records."""
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from study.main.serve import App, Handler


class ReviewHostingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ', {'STUDY_SECRET': 'review-hosting-test-'*3, 'MUSIC_GEN_LLM':'none'}))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        report = self.root / 'report'
        (report / 'audio').mkdir(parents=True)
        (report / 'index.html').write_text('<h1>Private answers</h1>"video": "../../samples/demo/spring_forest_to_dawn.mp4"')
        (report / 'results.json').write_text(json.dumps({'participants':[{'id':'P01','trials':[
            {'audio':'audio/final.mp3','video':'../../samples/demo/spring_forest_to_dawn.mp4'}]}]}))
        (report / 'audio/final.mp3').write_bytes(b'ID3-test-audio')
        (report / 'secret.txt').write_text('not part of the shared snapshot')
        self.app = App(self.root / 'store', upstream='http://127.0.0.1:1', review_dir=report)
        self.addCleanup(self.app.lease.close)
        handler = type('ReviewHandler', (Handler,), {'app':self.app})
        self.server = ThreadingHTTPServer(('127.0.0.1',0),handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.origin = 'http://127.0.0.1:'+str(self.server.server_port)
        self.token = self.app.review.signature(self.app,'link')

    def request(self, path, body=None, cookie='', headers=None):
        request = urllib.request.Request(self.origin+path, data=json.dumps(body).encode() if body is not None else None,
                                         headers={'Cookie':cookie, **(headers or {})})
        with urllib.request.urlopen(request) as response:
            return response.status, dict(response.headers), response.read()

    def access(self):
        status, headers, _ = self.request('/results/access', {'token':self.token})
        self.assertEqual(status,200)
        self.assertIn('HttpOnly', headers['Set-Cookie'])
        self.assertIn('Path=/results/', headers['Set-Cookie'])
        return headers['Set-Cookie'].split(';')[0]

    def test_unauthenticated_landing_does_not_include_answers(self):
        status, _, body = self.request('/results/')
        self.assertEqual(status,200)
        self.assertNotIn(b'Private answers',body)
        for path in ['/results/results.json','/results/share-link','/results/audio/final.mp3','/results/clips/spring_forest_to_dawn.mp4']:
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.request(path)
            self.assertEqual(error.exception.code,401)

    def test_share_cookie_serves_view_and_range_media(self):
        cookie = self.access()
        status, headers, body = self.request('/results/view.html',cookie=cookie)
        self.assertEqual(status,200)
        self.assertIn(b'Private answers',body)
        self.assertIn(b'"video": "clips/',body)
        self.assertEqual(headers['Cache-Control'],'no-store')
        self.assertEqual(json.loads(self.request('/results/share-link',cookie=cookie)[2])['url'],self.app.review.share_url(self.app))
        status, headers, body = self.request('/results/audio/final.mp3',cookie=cookie,headers={'Range':'bytes=0-3'})
        self.assertEqual((status,body),(206,b'ID3-'))
        self.assertEqual(headers['Content-Range'],'bytes 0-3/14')

    def test_results_cookie_cannot_access_admin_or_modify_records(self):
        cookie = self.access()
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request('/study/api/admin/overview',cookie=cookie)
        self.assertEqual(error.exception.code,401)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request('/results/results.json',{},cookie=cookie)
        self.assertEqual(error.exception.code,405)
        with self.assertRaises(urllib.error.HTTPError):
            self.request('/study/api/session',headers={'Authorization':'Bearer '+self.token})

    def test_unknown_files_and_traversal_are_blocked(self):
        cookie = self.access()
        for path in ['/results/secret.txt','/results/../report/secret.txt','/results/%2e%2e/secret.txt']:
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.request(path,cookie=cookie)
            self.assertEqual(error.exception.code,404)

    def test_bad_tokens_expired_cookie_and_cross_origin_requests(self):
        for token in ['bad', self.app.admin_url().split('=')[-1]]:
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.request('/results/access',{'token':token})
            self.assertEqual(error.exception.code,401)
        expired = 'study_results='+self.app.review.cookie(self.app,1)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request('/results/results.json',cookie=expired)
        self.assertEqual(error.exception.code,401)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request('/results/access',{'token':self.token},headers={'Origin':'https://outside.test'})
        self.assertEqual(error.exception.code,403)

    def test_existing_admin_cookie_can_view_without_another_login(self):
        cookie = 'study_admin='+self.app.admin_cookie(9999999999)
        self.assertIn(b'Private answers',self.request('/results/view.html',cookie=cookie)[2])

    def test_reading_and_authentication_leave_all_files_unchanged(self):
        before = {str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        cookie = self.access()
        self.request('/results/view.html',cookie=cookie)
        self.request('/results/results.json',cookie=cookie)
        self.request('/results/audio/final.mp3',cookie=cookie)
        after = {str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(before,after)


if __name__ == '__main__':
    unittest.main()
