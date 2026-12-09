"""Protocol, persistence and invitation isolation; no model/network service needed."""
from collections import Counter
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from study.main.storage import Store, StudyError
from study.main.serve import App, Handler

PROTOCOL = json.loads((Path(__file__).resolve().parents[1] / 'study/main/protocol.json').read_text())


class StudyStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name, PROTOCOL, 'editor-test', True)

    def update(self, s, action, data=None):
        if action == 'intent':
            data = {**(data or {}), 'hasTimingIntent': (data or {}).get('hasTimingIntent', False)}
        return self.store.update_participant(s['id'], {'revision': s['revision'], 'action': action, 'data': data or {}})

    def start(self, group=1):
        s = self.store.create_participant('P01', group)
        s = self.update(s, 'consent', {'agree': True})
        s = self.update(s, 'guide_done', {'acknowledged': True})
        s = self.update(s, 'condition_guide')
        return self.update(self.update(s, 'start', {'acknowledged': True}), 'task_ready')

    def checkpoint(self, s, heard=True):
        self.store.save_audio(s['id'], s['trialIndex'], 'v1', bytes(25 * 44100 * 4))
        return self.update(s, 'checkpoint', {'versions': [{'id': 'v1', 'parent': None, 'kind': 'generate'}],
                                             'initialHeard': heard, 'snapshot': {'busy': False}})

    def complete(self):
        s = self.start()
        for i in range(4):
            s = self.checkpoint(s)
            s = self.update(s, 'finish', {'version': 'v1'})
            s = self.update(s, 'intent', {'I1': '차분함', 'I2': '변화 의도 없음'})
            s = self.update(s, 'ratings', {f'P{n}': 'na' if n == 2 else 5 for n in range(1, 7)})
            if i < 3:
                s = self.update(s, 'condition_guide')
                s = self.update(s, 'start', {'acknowledged': True})
        return self.update(s, 'final', {'F1': 'C4', 'F2': '원하는 구간을 고칠 수 있음', 'F3_prompt':6,'F3_timeline':5})

    def test_common_and_assigned_condition_guides_before_all_tasks(self):
        for group, assignment in enumerate(PROTOCOL['groups'], 1):
            s = self.store.create_participant(f'P{group:02}', group)
            s = self.update(s, 'consent', {'agree': True})
            self.assertEqual(s['step'], 'guide')
            with self.assertRaises(StudyError):
                self.update(s, 'start')
            s = self.update(s, 'guide_done', {'acknowledged': True})
            guide = s['guide'].copy()
            for index, (condition, clip) in enumerate(assignment):
                with self.subTest(group=group, index=index, condition=condition):
                    self.assertEqual(s['step'], 'intro')
                    self.assertEqual(s['trialIndex'], index)
                    self.assertEqual(s['trials'][index]['condition'], condition)
                    self.assertEqual(s['trials'][index]['clip'], clip)
                    self.assertEqual(s['guide'], guide)
                    with self.assertRaises(StudyError):
                        self.update(s, 'guide_done', {'acknowledged': True})
                    with self.assertRaises(StudyError):
                        self.update(s, 'practice_start')
                    with self.assertRaises(StudyError):
                        self.update(s, 'start', {'acknowledged': True})
                    s = self.update(s, 'condition_guide')
                    self.assertEqual(s['step'], 'condition_guide')
                    self.assertIsNotNone(s['trials'][index]['guideStartedAt'])
                    self.assertIsNone(s['trials'][index]['startedAt'])
                    self.assertIsNone(s['trials'][index]['guideCompletedAt'])
                    with self.assertRaises(StudyError):
                        self.update(s, 'start')
                    s = self.update(s, 'start', {'acknowledged': True})
                    self.assertEqual(s['step'], 'task')
                    self.assertIsNotNone(s['trials'][index]['guideCompletedAt'])
                    self.assertIsNone(s['trials'][index]['startedAt'])
                    self.assertEqual(s['trials'][index]['versions'], [])
                    self.assertIsNone(s['trials'][index]['deadline'])
                    s = self.update(s, 'task_ready')
                    self.assertEqual(s['trials'][index]['deadline'] is None, condition == 'C1')
                    s = self.update(self.checkpoint(s), 'finish', {'version': 'v1'})
                    s = self.update(s, 'intent', {'I1': '차분함', 'I2': '변화 의도 없음'})
                    s = self.update(s, 'ratings', {f'P{n}': 5 for n in range(1, 7)})
            self.assertEqual(s['step'], 'final')

    def test_guide_and_condition_intro_do_not_consume_time_or_save_example_audio(self):
        s = self.store.create_participant('P01', 7)
        with patch('study.main.storage.time.time', return_value=1000):
            s = self.update(s, 'consent', {'agree': True})
        with self.assertRaises(StudyError):
            self.update(s, 'guide_done')
        for action in ('revision_start', 'checkpoint', 'finish'):
            with self.assertRaises(StudyError):
                self.update(s, action)
        with self.assertRaises(StudyError):
            self.store.save_audio('P01', 0, 'v1', bytes(25 * 44100 * 4))
        with patch('study.main.storage.time.time', return_value=5000):
            s = self.update(s, 'guide_done', {'acknowledged': True})
        self.assertEqual(s['guide'], {'startedAt': 1000, 'completedAt': 5000})
        self.assertIsNone(s['trials'][0]['startedAt'])
        self.assertIsNone(s['trials'][0]['deadline'])
        with patch('study.main.storage.time.time', return_value=5500):
            s = self.update(s, 'condition_guide')
        for action in ('revision_start', 'checkpoint', 'finish'):
            with self.assertRaises(StudyError):
                self.update(s, action)
        with self.assertRaises(StudyError):
            self.store.save_audio('P01', 0, 'v1', bytes(25 * 44100 * 4))
        s = Store(self.tmp.name, PROTOCOL, 'editor-test', True).get('participant', 'P01')
        self.assertEqual(s['step'], 'condition_guide')
        self.assertEqual(s['trials'][0]['guideStartedAt'], 5500)
        with patch('study.main.storage.time.time', return_value=6000):
            s = self.update(s, 'start', {'acknowledged': True})
        t = s['trials'][0]
        self.assertEqual(t['guideCompletedAt'], 6000)
        self.assertIsNone(t['startedAt'])
        self.assertIsNone(t['revisionStartedAt'])
        self.assertIsNone(t['deadline'])
        self.assertEqual(t['versions'], [])
        self.assertFalse(t['initialHeard'])
        s = self.checkpoint(s)
        with patch('study.main.storage.time.time', return_value=7000):
            s = self.update(s, 'task_ready')
        self.assertEqual(s['trials'][0]['deadline'], 7420)
        self.assertEqual(self.store.get('participant', 'P01')['guide']['completedAt'], 5000)

    def test_retried_save_after_lost_response_is_idempotent(self):
        s = self.store.create_participant('P01', 1)
        body = {'revision':0, 'requestId':'a'*32, 'action':'consent', 'data':{'agree':True}}
        saved = self.store.update_participant('P01', body)
        replay = self.store.update_participant('P01', body)
        self.assertEqual(saved, replay)
        self.assertEqual(replay['revision'], 1)
        with self.assertRaises(StudyError):
            self.store.update_participant('P01', {**body,'data':{'agree':False}})
        events = [json.loads(line) for line in (self.store.root/'events.jsonl').read_text().splitlines()]
        self.assertEqual(len([e for e in events if e['event']=='consent']), 1)

    def test_monitor_notes_do_not_conflict_with_participant_revision(self):
        s = self.store.create_participant('P01', 1)
        self.store.monitor('participant','P01',{'note':'지원 필요'})
        self.store.monitor('participant','P01',{'lastSeen':100})
        self.assertEqual(self.store.get('participant','P01')['revision'],s['revision'])
        self.assertEqual(self.store.monitor('participant','P01')['note'],'지원 필요')

    def test_all_twelve_assignments_survive_reload(self):
        for i, group in enumerate(PROTOCOL['groups'], 1):
            ident = f'P{i:02}'
            s = self.store.create_participant(ident, i)
            loaded = Store(self.tmp.name, PROTOCOL, 'editor-test', True).get('participant', ident)
            self.assertEqual([[t['condition'], t['clip']] for t in loaded['trials']], group)
            self.assertEqual(s, loaded)

    def test_twelve_participants_have_balanced_conditions_clips_and_positions(self):
        pairs, positions, clips, adjacent = Counter(), Counter(), Counter(), Counter()
        for group in PROTOCOL['groups']:
            self.assertEqual(len({c for c, _ in group}), 4)
            self.assertEqual(len({v for _, v in group}), 4)
            for position, (condition, clip) in enumerate(group):
                pairs[condition, clip] += 1
                positions[condition, position] += 1
                clips[clip, position] += 1
            adjacent.update((a[0], b[0]) for a, b in zip(group, group[1:]))
        for counts in (pairs, positions):
            self.assertEqual(len(counts), 16)
            self.assertEqual(set(counts.values()), {3})
        self.assertEqual(len(adjacent), 12)
        self.assertEqual(set(adjacent.values()), {3})
        self.assertEqual(set(clips.values()), {2,3,4})

    def test_conflicting_tabs_cannot_overwrite_answers(self):
        s = self.store.create_participant('P01', 1)
        self.update(s, 'consent', {'agree': True})
        with self.assertRaises(StudyError) as result:
            self.update(s, 'consent', {'agree': True})
        self.assertEqual(result.exception.status, 409)

    def test_assignment_cannot_be_changed_by_payload(self):
        s = self.start(7)
        s = self.update(s, 'checkpoint', {'versions': [], 'snapshot': {}, 'group': 1, 'condition': 'C1'})
        self.assertEqual(s['group'], 7)
        self.assertEqual(s['trials'][0]['condition'], 'C3')

    def test_final_requires_stored_audio_but_not_complete_playback(self):
        s = self.start()
        with self.assertRaises(StudyError):
            self.update(s, 'finish', {'version': 'v1'})
        with self.assertRaises(StudyError):
            self.update(s, 'checkpoint', {'versions': [{'id': 'v1'}]})
        s = self.checkpoint(s, heard=False)
        self.assertFalse(s['trials'][0]['initialHeard'])
        s = self.update(s, 'checkpoint', {'versions': s['trials'][0]['versions'], 'snapshot': {'busy': True}})
        with self.assertRaises(StudyError):
            self.update(s, 'finish', {'version': 'v1'})
        s = self.checkpoint(s, heard=False)
        final = self.update(s, 'finish', {'version': 'v1'})
        self.assertEqual(final['step'], 'intent')
        with self.assertRaises(StudyError):
            self.store.save_audio('P01', 0, 'v1', bytes(25 * 44100 * 4))

    def test_audio_and_version_history_immutable(self):
        s = self.checkpoint(self.start())
        self.store.save_audio('P01', 0, 'v1', bytes(25 * 44100 * 4))
        with self.assertRaises(StudyError):
            self.store.save_audio('P01', 0, 'v1', b'\x01' + bytes(25 * 44100 * 4 - 1))
        with self.assertRaises(StudyError):
            self.update(s, 'checkpoint', {'versions': [{'id': 'v1', 'parent': None, 'kind': 'edit'}]})

    def test_timer_starts_once_and_does_not_reset_on_reload(self):
        with patch('study.main.storage.time.time', return_value=1000):
            s = self.start(7)
        self.assertEqual(s['trials'][0]['deadline'], 1420)
        self.assertFalse(s['trials'][0]['versions'])
        self.assertFalse(s['trials'][0]['initialHeard'])
        with patch('study.main.storage.time.time', return_value=1300):
            loaded = self.update(self.store.get('participant', 'P01'), 'task_ready')
        self.assertEqual(loaded['trials'][0]['deadline'], 1420)
        self.assertEqual(loaded['trials'][0]['startedAt'], 1000)

    def test_no_listener_assignment_until_participant_completes(self):
        self.start()
        with self.assertRaises(StudyError):
            self.store.create_listener('L01')

    def test_listener_blindness_lock_and_stable_order(self):
        self.complete()
        s = self.store.create_listener('L01')
        order = s['order'].copy()
        view = self.store.update_listener('L01', {'revision': s['revision'], 'action': 'consent', 'data': {'agree': True}})
        self.assertEqual(view['step'], 'e1')
        self.assertNotIn('intentions', view)
        self.assertNotIn('condition', view)
        self.assertNotIn('participant', view)
        view = self.store.update_listener('L01', {'revision': view['revision'], 'action': 'e1', 'data': {'value': 5, 'heard': False, 'watchedSeconds': 2.5}})
        self.assertEqual(view['intentions']['I1'], '차분함')
        with self.assertRaises(StudyError):
            self.store.update_listener('L01', {'revision': view['revision'], 'action': 'e1', 'data': {'value': 2, 'heard': True}})
        self.store.update_listener('L01', {'revision': view['revision'], 'action': 'e2', 'data': {'value': 5}})
        loaded = self.store.get('listener', 'L01')
        self.assertEqual(loaded['order'], order)
        self.assertEqual(loaded['ratings'][order[0]]['E1'], 5)
        self.assertFalse(loaded['ratings'][order[0]]['heard'])
        self.assertEqual(loaded['ratings'][order[0]]['watchedSeconds'], 2.5)
        self.assertEqual(loaded['ratings'][order[0]]['E2'], 5)
        self.assertEqual(loaded['ratings'][order[0]]['E3'], 'na')

    def test_experiment_version_cannot_silently_change(self):
        with self.assertRaises(StudyError):
            Store(self.tmp.name, PROTOCOL, 'new-editor', True)

    def test_ratings_na_is_only_valid_for_p2(self):
        s = self.update(self.checkpoint(self.start()), 'finish', {'version': 'v1'})
        s = self.update(s, 'intent', {'I1': '밝게', 'I2': '변화 의도 없음'})
        with self.assertRaises(StudyError):
            self.update(s, 'ratings', {f'P{i}': 'na' for i in range(1, 7)})


class StudyHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        with patch.dict('os.environ', {'STUDY_SECRET': 'x' * 40}):
            self.app = App(self.tmp.name, upstream='http://127.0.0.1:1', connect_only=True)
        self.app.connect_only = False
        self.app.store.create_participant('P01', 1)
        self.app.store.create_participant('P02', 2)
        handler = type('TestHandler', (Handler,), {'app': self.app})
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.base = f'http://127.0.0.1:{self.http.server_port}'

    def get(self, path, token=None):
        req = urllib.request.Request(self.base + path, headers={'Authorization': 'Bearer ' + token} if token else {})
        return urllib.request.urlopen(req)

    def test_second_server_cannot_write_the_same_study_folder(self):
        with patch.dict('os.environ', {'STUDY_SECRET':'x'*40}):
            with self.assertRaises(StudyError) as error:
                App(self.tmp.name, upstream='http://127.0.0.1:1', connect_only=True)
        self.assertEqual(error.exception.status, 409)

    def test_private_invites_and_admin_access(self):
        for path in ('/study/api/session', '/study/api/admin/overview', '/study/api/admin/export.json'):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.get(path)
            self.assertEqual(error.exception.code, 401)
        token = self.app.token('participant', 'P01')
        with self.get('/study/api/session', token) as r:
            self.assertEqual(json.load(r)['session']['id'], 'P01')
        with self.assertRaises(urllib.error.HTTPError):
            self.get('/study/api/session', token.replace('P01', 'P02'))

    def test_editor_is_only_opened_during_task_or_guide(self):
        token = self.app.token('participant', 'P01')
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.get('/editor/?access=' + token)
        self.assertEqual(error.exception.code, 409)

    def test_foreign_origin_cannot_modify_session(self):
        token = self.app.token('participant', 'P01')
        req = urllib.request.Request(self.base + '/study/api/session', data=b'{}',
            headers={'Authorization': 'Bearer ' + token, 'Origin': 'https://unrelated.example'}, method='POST')
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req)
        self.assertEqual(error.exception.code, 403)

    def test_guide_is_available_without_music_server_and_rejects_model_requests(self):
        store = self.app.store
        s = store.update_participant('P01', {'revision': 0, 'action': 'consent', 'data': {'agree': True}})
        token = self.app.token('participant', 'P01')
        with self.get('/health', token) as response:
            health = json.load(response)
        self.assertTrue(health['studyGuide'])
        self.assertIsNone(health['model'])
        with self.get('/editor/?guide=1', token) as response:
            self.assertIn(b'editor-bridge.js', response.read())
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.get('/editor/', token)
        self.assertEqual(error.exception.code, 409)
        from study.main.serve import PROXY_POST
        for route in PROXY_POST:
            req = urllib.request.Request(self.base + route, data=b'{}', headers={
                'Authorization': 'Bearer ' + token, 'X-Study-Trial': '0', 'X-Study-Phase': 'guide'})
            with self.subTest(route=route), self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(req)
            self.assertEqual(error.exception.code, 409)
        s = store.update_participant('P01', {'revision': s['revision'], 'action': 'guide_done', 'data': {'acknowledged': True}})
        s = store.update_participant('P01', {'revision': s['revision'], 'action': 'condition_guide'})
        with self.get('/health', token) as response:
            self.assertTrue(json.load(response)['studyGuide'])
        with self.get('/editor/?guide=1', token) as response:
            self.assertIn(b'editor-bridge.js', response.read())
        for route in PROXY_POST:
            req = urllib.request.Request(self.base + route, data=b'{}', headers={
                'Authorization': 'Bearer ' + token, 'X-Study-Trial': '0', 'X-Study-Phase': 'guide'})
            with self.subTest(condition_guide_route=route), self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(req)
            self.assertEqual(error.exception.code, 409)
        store.update_participant('P01', {'revision': s['revision'], 'action': 'start', 'data': {'acknowledged': True}})
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.get('/editor/?guide=1', token)
        self.assertEqual(error.exception.code, 409)
        req = urllib.request.Request(self.base + '/generate', data=b'{}', headers={
            'Authorization': 'Bearer ' + token, 'X-Study-Trial': '0', 'X-Study-Phase': 'guide'})
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req)
        self.assertEqual(error.exception.code, 409)

    def prepare_audio(self, ident):
        store = self.app.store
        def update(action, data=None):
            s = store.get('participant', ident)
            return store.update_participant(ident, {'revision': s['revision'], 'action': action, 'data': data or {}})
        update('consent', {'agree': True})
        update('guide_done', {'acknowledged': True})
        update('condition_guide')
        update('start', {'acknowledged': True})
        update('task_ready')
        store.save_audio(ident, 0, 'v1', bytes(25 * 44100 * 4))
        update('checkpoint', {'versions': [{'id': 'v1', 'parent': None}], 'initialHeard': True, 'snapshot': {'busy': False}})
        return update

    def test_final_audio_cannot_be_read_by_another_participant(self):
        update = self.prepare_audio('P01')
        s = update('finish', {'version': 'v1'})
        route = '/study/media/' + s['trials'][0]['resultId'] + '.wav'
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.get(route, self.app.token('participant', 'P02'))
        self.assertEqual(error.exception.code, 403)
        with self.get(route, self.app.token('participant', 'P01')) as response:
            self.assertEqual(response.read(4), b'RIFF')

    def test_complete_backup_and_detail_require_admin_and_keep_audio_and_logs(self):
        import io, zipfile
        self.prepare_audio('P01')
        headers = {'Cookie':'study_admin=' + self.app.admin_cookie(int(__import__('time').time())+1000)}
        for path in ('/study/api/admin/backup.zip','/study/api/admin/participants/P01.json','/study/api/admin/events.jsonl'):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.get(path,self.app.token('participant','P01'))
            self.assertEqual(error.exception.code,401)
        req = urllib.request.Request(self.base+'/study/api/admin/backup.zip',headers=headers)
        with urllib.request.urlopen(req) as response:
            with zipfile.ZipFile(io.BytesIO(response.read())) as backup:
                self.assertIn('study.json',backup.namelist())
                self.assertIn('participant/P01.json',backup.namelist())
                self.assertIn('audio/P01/0/v1.f32',backup.namelist())
                self.assertIn('events.jsonl',backup.namelist())
                self.assertEqual(len(backup.read('audio/P01/0/v1.f32')),25*44100*4)
        self.assertFalse(list(self.app.store.root.parent.glob('study-backup-*')))

    def test_expired_model_request_is_rejected_before_upstream_call(self):
        self.app.store.create_participant('P03', 7)
        with patch('study.main.storage.time.time', return_value=1000):
            self.prepare_audio('P03')
        token = self.app.token('participant', 'P03')
        request = urllib.request.Request(self.base + '/generate', data=b'{}', method='POST',
                    headers={'Authorization': 'Bearer ' + token, 'X-Study-Trial': '0', 'X-Study-Phase': 'task'})
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request)
        self.assertEqual(error.exception.code, 409)


if __name__ == '__main__':
    unittest.main()
