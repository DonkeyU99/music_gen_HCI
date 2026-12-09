"""Isolated mounted team testing, repeated admission and feedback; no model calls."""
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
import uuid
import zipfile
from unittest.mock import patch
from study.main.serve import App, Handler
from study.main.storage import StudyError


class TeamTestingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ', {'STUDY_SECRET':'test-secret-'*5, 'MUSIC_GEN_LLM':'none'}))
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.main = App(self.temp/'main', upstream='http://127.0.0.1:1', public_url='https://study.test')
        self.test = App(self.temp/'test', upstream='http://127.0.0.1:1', public_url='https://study.test', testing=True)
        self.main.team_test = self.test
        self.addCleanup(self.main.lease.close);self.addCleanup(self.test.lease.close)
        class H(Handler): pass
        H.app, H.test_app = self.main, self.test
        self.http = ThreadingHTTPServer(('127.0.0.1',0),H)
        self.addCleanup(self.http.server_close);self.addCleanup(self.http.shutdown)
        threading.Thread(target=self.http.serve_forever,daemon=True).start()
        self.base = 'http://127.0.0.1:'+str(self.http.server_port)

    def req(self, path, data=None, token=None, cookie=None):
        h={'Content-Type':'application/json'}
        if token:h['Authorization']='Bearer '+token
        if cookie:h['Cookie']=cookie
        return urllib.request.urlopen(urllib.request.Request(self.base+path,headers=h,data=None if data is None else json.dumps(data).encode()),timeout=5)

    def cookie(self, testing=True, admin=False):
        app=self.test if testing else self.main
        token=app.admin_url().split('#access=')[1] if admin else app.test_access.signature('team-entry')
        path=app.base_path+'/study/api/'+('admin/access' if admin else 'testing/access')
        with self.req(path,{'token':token}) as r:
            cookie=r.headers['Set-Cookie'];self.assertIn('HttpOnly',cookie);self.assertIn('Secure',cookie)
            return cookie.split(';')[0]

    def body(self, **more):
        return {'requestId':uuid.uuid4().hex,'group':1,'tester':'gyubin',**more}

    def test_repeat_and_parallel_trials_never_use_main_slots(self):
        def claim(_):return self.test.test_access.claim(self.body())['id']
        with ThreadPoolExecutor(max_workers=6) as pool: ids=list(pool.map(claim,range(10)))
        self.assertEqual(len(set(ids)),10)
        self.assertEqual(len(self.test.store.all('participant')),10)
        self.assertEqual(self.main.store.all('participant'),[])
        self.assertEqual([r['remaining'] for r in self.main.recruitment.overview()],[3,3,3,3])
        body=self.body(group=4);first=self.test.test_access.claim(body);again=self.test.test_access.claim(body)
        self.assertEqual(first['id'],again['id']);self.assertTrue(first['testing'])
        self.assertEqual(first['testerName'],'R4')
        self.assertEqual([t['condition'] for t in first['trials']],['C4','C3','C1','C2'])

    def test_mount_and_capabilities_are_separate(self):
        with self.req('/try/') as r: html=r.read().decode()
        self.assertIn('content="/try"',html);self.assertIn('/try/assets/app.js',html)
        with self.req('/try/study/config') as r:d=json.load(r)
        self.assertTrue(d['testing']);self.assertFalse(d['preview'])
        with self.assertRaises(urllib.error.HTTPError) as e:self.req('/try/study/api/testing',self.body())
        self.assertEqual(e.exception.code,401)
        cookie=self.cookie()
        with self.req('/try/study/api/testing',self.body(),cookie=cookie) as r:d=json.load(r)
        self.assertIn('/try/study/join/P900.',d['url'])
        token=d['url'].rsplit('/',1)[1]
        with self.req('/try/study/api/session',token=token) as r:self.assertEqual(json.load(r)['session']['id'],'P900')
        self.main.store.create_participant('P900',1)
        for path,c in [('/study/api/session',None),('/try/study/api/admin/overview',cookie),('/study/api/admin/overview',cookie)]:
            with self.assertRaises(urllib.error.HTTPError):self.req(path,token=token,cookie=c)
        self.assertFalse(self.main.check_admin_link(self.test.admin_url().split('#access=')[1]))
        for target,wrong in [(self.main,self.test),(self.test,self.main)]:
            with self.assertRaises(StudyError):target.resolve(wrong.token('participant','P900'))
        s=self.test.store.get('participant','P900');s['step']='condition_guide';self.test.store.write(self.test.store.path('participant','P900'),s)
        with self.req('/try/editor/?access='+token+'&trial=0&guide=1') as r: html=r.read().decode()
        self.assertIn('/try/assets/editor-bootstrap.js',html);self.assertIn('content="/try"',html)
        with self.req('/try/health',token=token) as r:self.assertTrue(json.load(r)['studyGuide'])

    def test_feedback_retry_is_independent_of_session_revision_and_in_backup(self):
        s=self.test.test_access.claim(self.body());token=self.test.token('participant',s['id'])
        data={'requestId':uuid.uuid4().hex,'message':'버튼의 설명을 더 분명하게','guidePage':2}
        for _ in range(2):
            with self.req('/try/study/api/testing/feedback',data,token) as r:self.assertTrue(json.load(r)['ok'])
        self.assertEqual(len(self.test.test_access.feedback()),1)
        self.assertEqual(self.test.store.get('participant',s['id'])['revision'],s['revision'])
        self.assertFalse((self.main.store.root/'feedback.json').exists())
        cookie=self.cookie(admin=True)
        with self.req('/try/study/api/admin/overview',cookie=cookie) as r:
            d=json.load(r);self.assertEqual(d['feedback'][0]['testerName'],'R4')
        with self.req('/try/study/api/admin/backup.zip',cookie=cookie) as r:
            with zipfile.ZipFile(io.BytesIO(r.read())) as z:self.assertIn('feedback.json',z.namelist())
        with self.assertRaises(urllib.error.HTTPError):self.req('/study/api/admin/overview',cookie=cookie)
        with self.req('/study/api/admin/overview',cookie=self.cookie(testing=False,admin=True)) as r:
            d=json.load(r);self.assertEqual(d['participants'],[]);self.assertIn('/try/#access=',d['teamTestUrl'])

    def test_pending_main_enrollment_and_simultaneous_distinct_people(self):
        self.main.recruitment_closed=True
        token=self.main.recruitment.token('gyubin')
        with self.req('/study/api/recruit',token=token) as r:self.assertTrue(json.load(r)['pending'])
        with self.assertRaises(urllib.error.HTTPError) as e:self.req('/study/api/recruit',{'requestId':uuid.uuid4().hex},token)
        self.assertEqual(e.exception.code,503)
        self.main.recruitment_closed=False
        def join(_):
            with self.req('/study/api/recruit',{'requestId':uuid.uuid4().hex},token) as r:return json.load(r)['url']
        with ThreadPoolExecutor(max_workers=3) as pool:links=list(pool.map(join,range(3)))
        self.assertEqual(len(set(links)),3)
        self.assertEqual({s['group'] for s in self.main.store.all('participant')},{10,11,12})
        self.assertEqual(self.test.store.all('participant'),[])

if __name__=='__main__':unittest.main()
