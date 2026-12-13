"""Offline adoption, original-link continuation and preservation; no model calls."""
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from unittest.mock import patch

from study.main.import_participants import adopt
from study.main.serve import App, Handler
from study.main.storage import StudyError


class ParticipantImportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ', {'STUDY_SECRET': 'import-unit-test-secret-' * 3, 'MUSIC_GEN_LLM': 'none'}))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='/dev/shm')))
        self.main_root, self.test_root = self.root / 'main', self.root / 'test'
        self.open_apps()
        self.requests = {}
        for ident, group, done in [('P909', 8, False), ('P910', 9, True), ('P911', 7, True)]:
            s = self.test.store.create_participant(ident, group)
            self.requests[ident] = uuid.uuid4().hex
            s.update(testing=True, tester='jaehwi', testRequest=self.requests[ident],
                     step='done' if done else 'intro', trialIndex=3 if done else 1)
            s['guide']['completedAt'] = 100
            for index, t in enumerate(s['trials'][:4 if done else 1]):
                opid = uuid.uuid4().hex
                t.update(final='v1', resultId=uuid.uuid4().hex, versions=[{'id':'v1', 'operationId':opid}],
                         intentions={'I1':'warm'}, ratings={'P1':5}, startedAt=200,
                         deadline=None if t['condition']=='C1' else 620)
                audio = self.test.store.artifact(ident, index, 'v1')
                audio.parent.mkdir(parents=True, exist_ok=True)
                audio.write_bytes(b'\0' * 100)
                self.test.operations.save({'id':opid, 'participant':ident, 'trial':index, 'version':'v1', 'kind':'generate', 'status':'saved', 'createdAt':200})
                self.test.operations.path(opid).with_suffix('.bin').write_bytes(b'saved-response')
            if done:
                s['finalSurvey'] = {'F1':'C4', 'F2':'example'}
            self.test.store.write(self.test.store.path('participant', ident), s)
            self.test.store.audit('original_test_event', ident)
        self.test.store.create_participant('P912', 1)
        self.before = self.snapshot(self.test_root)
        self.tokens = {p:self.test.token('participant', p) for p in self.requests}

    def open_apps(self):
        self.main = App(self.main_root, upstream='http://127.0.0.1:1')
        self.test = App(self.test_root, upstream='http://127.0.0.1:1', testing=True)
        self.main.attach_team_test(self.test)
        self.addCleanup(self.main.lease.close)
        self.addCleanup(self.test.lease.close)

    def close_apps(self):
        self.main.lease.close(); self.test.lease.close()

    def snapshot(self, root):
        return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file() and p.name != '.server.lock'}

    def import_rows(self):
        self.close_apps()
        return adopt(self.main_root, self.test_root, list(self.requests), 'jaehwi')

    def start_http(self):
        handler = type('TestHandler', (Handler,), {'app':self.main, 'test_app':self.test})
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        self.origin = 'http://127.0.0.1:' + str(server.server_port)

    def call(self, path, token=None, body=None, admin=False, raw=False):
        headers = {'Authorization':'Bearer '+token} if token else {}
        if admin:
            headers['Cookie'] = self.main.admin_cookie_name + '=' + self.main.admin_cookie(9999999999)
        req = urllib.request.Request(self.origin+path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
        with urllib.request.urlopen(req) as response:
            data = response.read()
            return data if raw else json.loads(data)

    def test_original_bytes_counts_audio_and_idempotent_import(self):
        records = self.import_rows()
        self.assertEqual(self.snapshot(self.test_root), self.before)
        for ident, record in records.items():
            for rel in record['files']:
                self.assertEqual((self.main_root/rel).read_bytes(), self.before[rel])
        before_main = self.snapshot(self.main_root)
        self.assertEqual(adopt(self.main_root, self.test_root, list(self.requests), 'jaehwi'), records)
        self.assertEqual(self.snapshot(self.main_root), before_main)
        self.open_apps()
        row = next(r for r in self.main.recruitment.overview() if r['id']=='jaehwi')
        self.assertEqual((row['assigned'],row['completed'],row['completedGroups'],row['availableGroups']), (3,2,[7,9],[]))
        self.assertEqual([s['id'] for s in self.test.store.all('participant')], ['P912'])
        self.assertEqual(len(self.main.store.results()),9)
        self.assertEqual(len(self.main.store.results(complete_only=True)),8)
        self.assertEqual(self.test.store.results(),[])
        self.assertEqual(self.test.operations.all(),[])
        self.assertEqual(len(self.main.operations.all()),9)
        # A retried old test-entry request resumes, never allocates another ID.
        old = self.test.test_access.claim({'requestId':self.requests['P909'],'group':8,'tester':'jaehwi'})
        self.assertEqual(old['id'],'P909')
        new = self.test.test_access.claim({'requestId':uuid.uuid4().hex,'group':8,'tester':'jaehwi'})
        self.assertNotIn(new['id'],self.requests)

    def test_original_link_and_already_open_tab_save_only_main(self):
        self.import_rows(); self.open_apps(); self.start_http()
        token = self.tokens['P909']
        with urllib.request.urlopen(self.origin+'/try/study/join/'+token) as response:
            self.assertEqual(response.geturl(),self.origin+'/study/join/'+token)
            self.assertNotIn(b'name="study-base"',response.read())
        old = self.call('/try/study/api/session',token)['session']
        canonical = self.call('/study/api/session',self.main.token('participant','P909'))['session']
        self.assertEqual(old,canonical)
        self.assertEqual(self.call('/try/study/api/audio/0/v1',token,raw=True), b'\0'*100)
        op = old['trials'][0]['versions'][0]['operationId']
        self.assertEqual(self.call('/try/study/api/operations/'+op+'/result',token,raw=True),b'saved-response')
        body = {'action':'condition_guide','revision':old['revision'],'requestId':uuid.uuid4().hex}
        saved = self.call('/try/study/api/session',token,body)['session']
        self.assertEqual(saved['step'],'condition_guide')
        self.assertEqual(self.call('/study/api/session',token)['session'],saved)
        self.assertEqual(self.call('/try/study/api/session',token,body)['session'],saved)
        self.assertEqual((self.test_root/'participant/P909.json').read_bytes(),self.before['participant/P909.json'])
        self.assertIn(b'editor-bridge.js',self.call('/try/editor/?guide=1&access='+token,raw=True))
        self.assertTrue(self.call('/try/health',token)['studyGuide'])
        data = self.call('/study/api/admin/export.json',admin=True)
        self.assertEqual(len(data['participants']),3)
        self.assertEqual(set(data['participantImports']),set(self.requests))
        for bad in [self.test.token('participant','P912'), token[:-1] + ('0' if token[-1]!='0' else '1')]:
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.call('/study/api/session',bad)
            self.assertEqual(err.exception.code,401)

    def test_refuses_running_store_and_occupied_slot_without_changes(self):
        before = self.snapshot(self.main_root)
        with self.assertRaises(RuntimeError):
            adopt(self.main_root,self.test_root,list(self.requests),'jaehwi')
        self.assertEqual(self.snapshot(self.main_root),before)
        self.main.store.create_participant('P01',8)
        before = self.snapshot(self.main_root)
        with self.assertRaises(StudyError): self.import_rows()
        self.assertEqual(self.snapshot(self.main_root),before)
        self.assertEqual(self.snapshot(self.test_root),self.before)

    def test_replacement_uses_only_remaining_slot_and_preserves_old_resume(self):
        self.import_rows(); self.open_apps()
        self.main.store.write(self.main_root/'recruitment-capacity.json',{'additionalPerResearcher':2})
        original = self.main.store.path('participant','P909').read_bytes()
        self.main.store.set_recruitment_stop('P909',True)
        token = self.main.recruitment.token('jaehwi')
        owner = self.main.recruitment.resolve(token)
        self.assertEqual(self.main.recruitment.available(owner),[8])
        from concurrent.futures import ThreadPoolExecutor
        def attempt(_):
            try: return self.main.recruitment.claim(token,uuid.uuid4().hex)
            except StudyError: return None
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = [s for s in pool.map(attempt,range(4)) if s]
        self.assertEqual(len(results),1)
        new = results[0]
        self.assertEqual((new['group'],new['step'],new['trialIndex']),(8,'consent',0))
        self.assertEqual([[t['condition'],t['clip']] for t in new['trials']],self.main.protocol['groups'][7])
        self.assertTrue(all(not t['versions'] and t['startedAt'] is None and t['deadline'] is None for t in new['trials']))
        self.assertFalse(self.main.recruitment.info(token)['available'])
        self.assertEqual(self.main.store.path('participant','P909').read_bytes(),original)
        self.assertEqual(self.main.resolve(self.tokens['P909']),('participant','P909'))

    def test_copy_failure_rolls_back_only_new_files(self):
        self.close_apps()
        before = self.snapshot(self.main_root)
        import os
        original = os.replace
        def fail(source, target):
            if str(target).endswith('events.jsonl'): raise OSError('injected failure')
            return original(source,target)
        with patch('study.main.import_participants.os.replace',side_effect=fail), self.assertRaises(OSError):
            adopt(self.main_root,self.test_root,list(self.requests),'jaehwi')
        self.assertEqual(self.snapshot(self.main_root),before)
        self.assertEqual(self.snapshot(self.test_root),self.before)
