"""Team enrollment, retry safety and role separation; no music requests."""
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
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

    def extra_places(self, extra=2):
        self.app.store.write(Path(self.out) / 'recruitment-capacity.json', {'additionalPerResearcher': extra})

    def confirm_stop(self, participant):
        return self.app.store.set_recruitment_stop(participant['id'], True)

    def prepare_final(self, participant):
        session = self.app.store.get('participant', participant['id'])
        session.update(step='final', trialIndex=3)
        self.app.store.write(self.app.store.path('participant', session['id']), session)
        return session

    def submit_final(self, participant):
        session = self.prepare_final(participant)
        data = {'F1': 'C4', 'F2': 'I could express my request.', 'F3_prompt': 5, 'F3_timeline': 6,
                'finalSurveyVersion': 'final-experience-1', 'F4_initialExperience': 'I described the mood.',
                'F5_timingExperience': '', 'F5_noTimingAttempt': True, 'F6_improvements': ''}
        return self.app.store.update_participant(session['id'], {'action': 'final', 'revision': session['revision'], 'data': data})

    def test_only_submitted_final_questionnaires_close_distinct_slots(self):
        self.extra_places()
        originals = [self.claim('jian') for _ in range(3)]
        for p in originals[:2]: self.submit_final(p)
        last = self.prepare_final(originals[2])
        self.app.store.update_participant(last['id'], {'action': 'draft', 'revision': last['revision'], 'data': {'F2': 'Draft only'}})
        owner = self.recruit.resolve(self.recruit.token('jian'))
        self.assertEqual(self.recruit.available(owner), [])  # A final draft is still reserved.
        self.confirm_stop(last)
        self.assertEqual(self.recruit.available(owner), [last['group']])
        row = next(r for r in self.recruit.overview() if r['id'] == 'jian')
        self.assertEqual(len(row['completedGroups']), 2)
        self.assertFalse(row['targetReached'])
        with self.assertRaises(StudyError):
            self.app.store.create_participant('P99', originals[0]['group'], enrollment_key='cannot-reuse-completed-slot')
        self.submit_final(last)
        self.assertFalse(self.recruit.info(self.recruit.token('jian'))['available'])
        row = next(r for r in self.recruit.overview() if r['id'] == 'jian')
        self.assertEqual(row['completedGroups'], [4, 5, 6])
        self.assertEqual((row['assigned'], row['capacity'], row['remaining'], row['targetReached']), (3, 5, 0, True))
        self.assertTrue(self.recruit.info(self.recruit.token('dongkyu'))['available'])

    def test_duplicate_completions_do_not_count_as_different_slots(self):
        self.extra_places()
        originals = [self.claim('jian') for _ in range(3)]
        self.confirm_stop(originals[0])
        duplicate = self.claim('jian')
        same = next(p for p in originals if p['group'] == duplicate['group'])
        other = next(p for p in originals if p['group'] != duplicate['group'])
        for p in [duplicate, same, other]: self.submit_final(p)
        remaining_group = next(p['group'] for p in originals if p['group'] not in [same['group'], other['group']])
        row = next(r for r in self.recruit.overview() if r['id'] == 'jian')
        self.assertEqual((row['completed'], len(row['completedGroups']), row['targetReached'], row['remaining']), (3, 2, False, 1))
        self.confirm_stop(next(p for p in originals if p['group'] == remaining_group))
        replacement = self.claim('jian')
        self.assertEqual(replacement['group'], remaining_group)
        self.assertEqual(len(self.app.store.all('participant')), 5)

    def test_closed_http_invite_preserves_existing_retries_and_in_progress_tasks(self):
        self.extra_places()
        originals = [self.claim('jian') for _ in range(3)]
        for p in originals[:2]: self.submit_final(p)
        request_id = uuid.uuid4().hex
        self.confirm_stop(originals[2])
        working = self.claim('jian', request_id)
        working.update(step='task')
        working['trials'][0].update(startedAt=100, deadline=520, snapshot={'inputs': {'seedPrompt': 'saved words'}})
        path = self.app.store.path('participant', working['id'])
        self.app.store.write(path, working)
        saved = path.read_bytes()
        personal = self.app.token('participant', working['id'])
        invite = self.recruit.token('jian')
        request = self.start_http()
        with request('/study/api/recruit', token=invite) as response:
            self.assertFalse(json.load(response)['available'])  # Replacement already reserved the slot.
        self.submit_final(originals[2])
        with self.assertRaises(urllib.error.HTTPError) as error:
            request('/study/api/recruit', {'requestId': uuid.uuid4().hex}, invite)
        self.assertEqual(error.exception.code, 409)  # A page opened before closing cannot admit a new participant.
        with request('/study/api/recruit', {'requestId': request_id}, invite) as response:
            self.assertTrue(json.load(response)['url'].endswith(personal))
        with request('/study/api/session', token=personal) as response:
            self.assertEqual(json.load(response)['session'], working)
        self.assertEqual(path.read_bytes(), saved)
        with request('/study/api/session', {'action': 'checkpoint', 'revision': working['revision'],
                     'data': {'versions': [], 'snapshot': working['trials'][0]['snapshot']}}, personal) as response:
            resumed = json.load(response)['session']
        self.assertEqual(resumed['step'], 'task')
        self.assertEqual(resumed['trials'][0]['deadline'], 520)
        self.assertEqual(resumed['trials'][0]['snapshot']['inputs']['seedPrompt'], 'saved words')
        self.app.lease.close()
        self.app = self.new_app(); self.recruit = self.app.recruitment
        self.assertFalse(self.recruit.info(invite)['available'])
        self.assertEqual(self.claim('jian', request_id), resumed)
        self.assertEqual(self.app.token('participant', working['id']), personal)

    def test_last_completion_and_concurrent_claims_use_the_same_lock(self):
        self.extra_places()
        originals = [self.claim('jian') for _ in range(3)]
        for p in originals[:2]: self.submit_final(p)
        self.confirm_stop(originals[2])
        locked, release = threading.Event(), threading.Event()
        def finish():
            with self.app.store.lock:
                locked.set()
                self.assertTrue(release.wait(5))
                return self.submit_final(originals[2])
        with ThreadPoolExecutor(max_workers=8) as pool:
            final = pool.submit(finish)
            self.assertTrue(locked.wait(5))
            claims = [pool.submit(self.claim, 'jian') for _ in range(7)]
            release.set()
            self.assertEqual(final.result()['step'], 'done')
            for future in claims:
                with self.assertRaises(StudyError) as error: future.result()
                self.assertEqual(error.exception.status, 409)
        self.assertEqual(len(self.app.store.all('participant')), 3)

    def test_two_extra_places_preserve_existing_records_links_and_assignments(self):
        originals = [self.claim(r['id']) for r in self.app.protocol['researchers'] for _ in range(3)]
        # An in-progress task and its original deadline must not be reset by extra enrollment.
        working = originals[0]
        working.update(step='task', trialIndex=1)
        working['trials'][1].update(startedAt=100, deadline=520)
        self.app.store.write(self.app.store.path('participant', working['id']), working)
        before = {p: p.read_bytes() for p in (Path(self.out) / 'participant').glob('*.json')}
        manifest = self.app.store.manifest.read_bytes()
        invitations = {p['id']: self.app.invite_url('participant', p['id']) for p in originals}
        tokens = {r['id']: self.recruit.token(r['id']) for r in self.app.protocol['researchers']}
        self.extra_places()
        for p in originals: self.confirm_stop(p)
        for owner in self.app.protocol['researchers']:
            self.assertTrue(self.recruit.info(tokens[owner['id']])['available'])
            extras = [self.claim(owner['id']) for _ in range(2)]
            self.assertEqual(len({p['group'] for p in extras}), 2)
            for p in extras:
                self.assertIn(p['group'], owner['groups'])
                self.assertEqual([[t['condition'], t['clip']] for t in p['trials']], self.app.protocol['groups'][p['group'] - 1])
            self.assertFalse(self.recruit.info(tokens[owner['id']])['available'])
            with self.assertRaises(StudyError): self.claim(owner['id'])
        self.assertTrue(all(p.read_bytes() == body for p, body in before.items()))
        self.assertEqual(self.app.store.manifest.read_bytes(), manifest)
        self.assertEqual({p['id']: self.app.invite_url('participant', p['id']) for p in originals}, invitations)
        self.assertEqual({r['id']: self.recruit.token(r['id']) for r in self.app.protocol['researchers']}, tokens)
        self.assertTrue(all((r['assigned'], r['capacity'], r['remaining']) == (5, 5, 0) for r in self.recruit.overview()))

    def test_extra_places_prefer_slots_without_a_completed_participant(self):
        originals = [self.claim('gyubin') for _ in range(3)]
        complete = originals[0]
        complete['step'] = 'done'
        self.app.store.write(self.app.store.path('participant', complete['id']), complete)
        self.extra_places()
        for p in originals[1:]: self.confirm_stop(p)
        extras = [self.claim('gyubin') for _ in range(2)]
        self.assertEqual({p['group'] for p in extras}, {p['group'] for p in originals[1:]})

    def test_extra_places_are_atomic_and_retries_resume_after_restart(self):
        originals = [self.claim('jian') for _ in range(3)]
        self.extra_places()
        for p in originals[:2]: self.confirm_stop(p)
        def attempt(request_id):
            try: return request_id, self.claim('jian', request_id)
            except StudyError as error:
                self.assertEqual(error.status, 409)
                return request_id, None
        with ThreadPoolExecutor(max_workers=8) as pool:
            attempts = list(pool.map(attempt, [uuid.uuid4().hex for _ in range(16)]))
        accepted = [(req, p) for req, p in attempts if p]
        self.assertEqual(len(accepted), 2)
        self.assertEqual(len({p['id'] for _, p in accepted}), 2)
        self.assertEqual(len(self.app.store.all('participant')), 5)
        links = [self.app.invite_url('participant', p['id']) for _, p in accepted]
        self.app.lease.close()
        self.app = self.new_app(); self.recruit = self.app.recruitment
        for (request_id, original), link in zip(accepted, links):
            resumed = self.claim('jian', request_id)
            self.assertEqual(resumed, original)
            self.assertEqual(self.app.invite_url('participant', resumed['id']), link)
        self.assertFalse(self.recruit.info(self.recruit.token('jian'))['available'])

    def test_capacity_does_not_relax_manual_invites_or_accept_invalid_settings(self):
        first = self.claim('jian')
        self.extra_places()
        with self.assertRaises(StudyError): self.app.store.create_participant('P99', first['group'])
        for _ in range(2): self.claim('jian')
        for p in self.app.store.all('participant')[:2]: self.confirm_stop(p)
        for _ in range(2): self.claim('jian')
        with self.assertRaises(StudyError):
            self.app.store.create_participant('P99', first['group'], enrollment_key='cannot-bypass-capacity')
        for invalid in [-1, True, '2']:
            self.extra_places(invalid)
            with self.assertRaises(StudyError): self.recruit.info(self.recruit.token('jian'))

    def test_existing_full_http_invite_reopens_for_exactly_two_extra_people(self):
        request = self.start_http()
        token = self.recruit.token('jian')
        for _ in range(3): self.claim('jian')
        with request('/study/api/recruit', token=token) as response:
            self.assertFalse(json.load(response)['available'])
        self.extra_places()
        with request('/study/api/recruit', token=token) as response:
            self.assertFalse(json.load(response)['available'])  # Capacity alone does not confirm a dropout.
        for p in self.app.store.all('participant')[:2]: self.confirm_stop(p)
        with request('/study/api/recruit', token=token) as response:
            self.assertTrue(json.load(response)['available'])
        for _ in range(2):
            with request('/study/api/recruit', {'requestId': uuid.uuid4().hex, 'group': 1, 'capacity': 999}, token) as response:
                personal = json.load(response)['url'].rsplit('/', 1)[1]
            with request('/study/api/session', token=personal) as response:
                self.assertIn(json.load(response)['session']['group'], [4, 5, 6])
        with self.assertRaises(urllib.error.HTTPError) as error:
            request('/study/api/recruit', {'requestId': uuid.uuid4().hex}, token)
        self.assertEqual(error.exception.code, 409)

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

    def test_extra_capacity_does_not_release_reserved_or_offline_slots(self):
        self.extra_places()
        originals = [self.claim('jian') for _ in range(3)]
        for p in originals:
            self.app.store.monitor('participant', p['id'], {'lastSeen': 1, 'visible': False})
        self.assertFalse(self.recruit.info(self.recruit.token('jian'))['available'])
        with self.assertRaises(StudyError): self.claim('jian')
        with self.assertRaises(StudyError):
            self.app.store.create_participant('P99', originals[0]['group'], enrollment_key='cannot-bypass-confirmation')
        self.confirm_stop(originals[0])
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(self.claim, 'jian') for _ in range(12)]
        accepted = []
        for f in futures:
            try: accepted.append(f.result())
            except StudyError as e: self.assertEqual(e.status, 409)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]['group'], originals[0]['group'])
        self.confirm_stop(originals[0])  # Double click / retry must not create another opening.
        with self.assertRaises(StudyError): self.claim('jian')
        self.confirm_stop(accepted[0])
        self.assertEqual(self.claim('jian')['group'], originals[0]['group'])
        self.assertFalse(self.recruit.info(self.recruit.token('jian'))['available'])  # Five-person cap retained.

    def test_stop_confirmation_is_admin_only_reversible_and_preserves_resume_and_exports(self):
        self.extra_places()
        originals = [self.claim('jian') for _ in range(3)]
        p = originals[0]
        p['step'] = 'task'
        p['trials'][0].update(startedAt=100, deadline=520, snapshot={'inputs': {'seedPrompt': 'keep me'}})
        self.app.store.write(self.app.store.path('participant', p['id']), p)
        before = {self.app.store.path('participant', s['id']): self.app.store.path('participant', s['id']).read_bytes() for s in originals}
        token = self.app.token('participant', p['id'])
        path = '/study/api/admin/participants/' + p['id'] + '/recruitment-stop'
        request = self.start_http()
        for credentials in [None, token, self.recruit.token('jian')]:
            with self.assertRaises(urllib.error.HTTPError) as e:
                request(path, {'confirmed': True}, token=credentials)
            self.assertEqual(e.exception.code, 401)
        with request('/study/api/admin/access', {'token': self.app.admin_url().split('#access=')[1]}) as r:
            cookie = r.headers['Set-Cookie'].split(';')[0]
        for invalid in [None, 'true', 1]:
            with self.assertRaises(urllib.error.HTTPError) as e: request(path, {'confirmed': invalid}, cookie=cookie)
            self.assertEqual(e.exception.code, 400)
        for confirmed in [True, False, True]:
            with request(path, {'confirmed': confirmed}, cookie=cookie): pass
            self.assertEqual(self.recruit.info(self.recruit.token('jian'))['available'], confirmed)
        with request('/study/api/admin/export.json', cookie=cookie) as r:
            self.assertTrue(json.load(r)['recruitmentStops'][p['id']]['confirmed'])
        import io, zipfile
        with request('/study/api/admin/backup.zip', cookie=cookie) as r:
            with zipfile.ZipFile(io.BytesIO(r.read())) as z:
                self.assertTrue(json.loads(z.read('recruitment-stops/' + p['id'] + '.json'))['confirmed'])
        self.assertTrue(all(path.read_bytes() == body for path, body in before.items()))
        replacement = self.claim('jian')
        with request(path, {'confirmed': False}, cookie=cookie): pass
        self.assertEqual(self.app.store.get('participant', replacement['id']), replacement)
        with request('/study/api/session', token=token) as r:
            self.assertEqual(json.load(r)['session'], p)
        with request('/study/api/session', {'action': 'checkpoint', 'revision': p['revision'],
                     'data': {'versions': [], 'snapshot': p['trials'][0]['snapshot']}}, token) as r:
            resumed = json.load(r)['session']
        self.assertEqual(resumed['trials'][0]['deadline'], 520)
        self.assertEqual(resumed['trials'][0]['snapshot']['inputs']['seedPrompt'], 'keep me')
        self.assertEqual(self.app.token('participant', p['id']), token)
        self.assertFalse(self.recruit.info(self.recruit.token('jian'))['available'])

    def test_legacy_shared_slot_requires_every_occupant_to_be_confirmed(self):
        self.extra_places(3)
        originals = [self.claim('jian') for _ in range(3)]
        legacy = dict(originals[0], id='P90', enrollmentKey='legacy-enrollment')
        self.app.store.write(self.app.store.path('participant', 'P90'), legacy)
        self.confirm_stop(originals[0])
        self.assertFalse(self.recruit.info(self.recruit.token('jian'))['available'])
        self.confirm_stop(legacy)
        self.assertTrue(self.recruit.info(self.recruit.token('jian'))['available'])
        self.app.lease.close()
        self.app = self.new_app(); self.recruit = self.app.recruitment
        replacement = self.claim('jian')
        self.assertEqual(replacement['group'], legacy['group'])
        self.app.store.set_recruitment_stop(legacy['id'], False)
        self.confirm_stop(replacement)
        self.assertFalse(self.recruit.info(self.recruit.token('jian'))['available'])

    def test_original_can_finish_after_confirmation_and_block_replacement(self):
        self.extra_places()
        originals = [self.claim('jian') for _ in range(3)]
        self.confirm_stop(originals[0])
        self.submit_final(originals[0])
        with self.assertRaises(StudyError): self.claim('jian')
        with self.assertRaises(StudyError): self.confirm_stop(originals[0])
        self.app.store.set_recruitment_stop(originals[0]['id'], False)
        self.assertEqual(self.app.store.get('participant', originals[0]['id'])['step'], 'done')

    def test_retract_and_concurrent_claims_share_the_allocation_lock(self):
        self.extra_places()
        originals = [self.claim('jian') for _ in range(3)]
        self.confirm_stop(originals[0])
        locked, release = threading.Event(), threading.Event()
        def retract():
            with self.app.store.lock:
                locked.set()
                self.assertTrue(release.wait(5))
                self.app.store.set_recruitment_stop(originals[0]['id'], False)
        with ThreadPoolExecutor(max_workers=8) as pool:
            action = pool.submit(retract)
            self.assertTrue(locked.wait(5))
            claims = [pool.submit(self.claim, 'jian') for _ in range(7)]
            release.set(); action.result()
            for future in claims:
                with self.assertRaises(StudyError): future.result()
        self.assertEqual(len(self.app.store.all('participant')), 3)

    def check_jian_last_place(self, target):
        # Match the live assignment layout without copying responses or touching live data:
        # three original slots (6, 5, 4), plus one replacement finishing slot 4.
        self.extra_places()
        originals = {slot: self.app.store.create_participant('P0' + str(i), slot)
                     for i, slot in enumerate((6, 5, 4), 1)}
        self.confirm_stop(originals[4])
        finished = self.claim('jian')
        self.assertEqual(finished['group'], 4)
        self.submit_final(finished)
        row = next(r for r in self.recruit.overview() if r['id'] == 'jian')
        self.assertEqual((row['assigned'], row['remaining'], row['completedGroups'], row['availableGroups']),
                         (4, 1, [4], []))
        before = {p: p.read_bytes() for p in (Path(self.out) / 'participant').glob('*.json')}
        self.confirm_stop(originals[target])
        owner = self.recruit.resolve(self.recruit.token('jian'))
        self.assertEqual(self.recruit.available(owner), [target])
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(self.claim, 'jian') for _ in range(12)]
        accepted = []
        for f in futures:
            try: accepted.append(f.result())
            except StudyError as e: self.assertEqual(e.status, 409)
        self.assertEqual([p['group'] for p in accepted], [target])
        self.assertEqual([[t['condition'], t['clip']] for t in accepted[0]['trials']],
                         self.app.protocol['groups'][target - 1])
        row = next(r for r in self.recruit.overview() if r['id'] == 'jian')
        self.assertEqual((row['assigned'], row['remaining'], row['availableGroups']), (5, 0, []))
        self.assertTrue(all(p.read_bytes() == body for p, body in before.items()))

    def test_jian_last_place_can_replace_confirmed_slot_five(self):
        self.check_jian_last_place(5)

    def test_jian_last_place_can_replace_confirmed_slot_six(self):
        self.check_jian_last_place(6)

    def test_researcher_capacity_override_leaves_other_researchers_unchanged(self):
        self.extra_places()
        settings = {'additionalPerResearcher': 2, 'additionalByResearcher': {'jian': 3}}
        path = Path(self.out) / 'recruitment-capacity.json'
        self.app.store.write(path, settings)
        self.assertEqual({r['id']:r['capacity'] for r in self.recruit.overview()},
                         {'dongkyu':5, 'jian':6, 'jaehwi':5, 'gyubin':5})
        for overrides in [None, [], {'jian':True}, {'jian':-1}, {'jian':'3'}, {'unknown':3}]:
            self.app.store.write(path, {**settings, 'additionalByResearcher':overrides})
            with self.assertRaises(StudyError): self.recruit.overview()

    def test_two_fixed_replacements_preserve_originals_and_reserve_both_missing_slots(self):
        self.extra_places()
        originals = {ident:self.app.store.create_participant(ident, slot)
                     for ident,slot in [('P02',6),('P03',5),('P05',4)]}
        finished = self.recruit.invite_replacement('P05', 'P07')
        self.submit_final(finished)
        before = {p:p.read_bytes() for p in (Path(self.out) / 'participant').glob('*.json')}
        self.app.store.write(Path(self.out) / 'recruitment-capacity.json',
                             {'additionalPerResearcher':2, 'additionalByResearcher':{'jian':3}})
        request = self.start_http()
        with request('/study/api/admin/access', {'token':self.app.admin_url().split('#access=')[1]}) as r:
            cookie = r.headers['Set-Cookie'].split(';')[0]
        for source, ident, slot in [('P03','P08',5), ('P02','P09',6)]:
            body = {'id':ident, 'replacementOf':source, 'group':1}
            with self.assertRaises(urllib.error.HTTPError) as e:
                request('/study/api/admin/participants', body, token=self.app.token('participant',source))
            self.assertEqual(e.exception.code, 401)
            with request('/study/api/admin/participants', body, cookie=cookie) as r: first=json.load(r)
            with request('/study/api/admin/participants', body, cookie=cookie) as r: self.assertEqual(json.load(r),first)
            with request('/study/api/session', token=first['url'].rsplit('/',1)[1]) as r: new=json.load(r)['session']
            self.assertEqual((new['id'],new['group'],new['researcher'],new['step']), (ident,slot,'jian','consent'))
            self.assertEqual([[t['condition'],t['clip']] for t in new['trials']], self.app.protocol['groups'][slot-1])
            self.assertTrue(all(not t['versions'] and not t['ratings'] and t['deadline'] is None for t in new['trials']))
        self.assertTrue(all(p.read_bytes()==body for p,body in before.items()))
        row = next(r for r in self.recruit.overview() if r['id']=='jian')
        self.assertEqual((row['assigned'],row['remaining'],row['availableGroups'],row['completedGroups']), (6,0,[],[4]))
        self.app.lease.close(); self.app=self.new_app();self.recruit=self.app.recruitment
        self.assertEqual(self.recruit.invite_replacement('P03','P08')['id'],'P08')
        with self.assertRaises(StudyError):self.recruit.invite_replacement('P02','P10')

    def test_replacement_validation_never_marks_an_unavailable_slot_stopped(self):
        self.extra_places()
        originals=[self.claim('jian') for _ in range(3)]
        for ident in ['', 'L01', '../P99']:
            with self.assertRaises(StudyError):self.recruit.invite_replacement(originals[0]['id'],ident)
        self.assertEqual(self.app.store.recruitment_stops(),{})
        self.submit_final(originals[0])
        with self.assertRaises(StudyError):self.recruit.invite_replacement(originals[0]['id'],'P99')
        self.assertEqual(self.app.store.recruitment_stops(),{})
        replacement=self.recruit.invite_replacement(originals[1]['id'],'P98')
        self.app.store.set_recruitment_stop(originals[1]['id'],False)
        with self.assertRaises(StudyError):self.recruit.invite_replacement(originals[1]['id'],'P97')
        self.assertFalse(self.app.store.recruitment_stops()[originals[1]['id']]['confirmed'])
        self.assertEqual(self.app.store.get('participant','P98'),replacement)

    def test_parallel_fixed_invites_issue_only_one_replacement(self):
        self.extra_places()
        originals=[self.claim('jian') for _ in range(3)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures=[pool.submit(self.recruit.invite_replacement, originals[0]['id'], f'P{i}') for i in range(20,32)]
        accepted=[]
        for f in futures:
            try:accepted.append(f.result())
            except StudyError as e:self.assertEqual(e.status,409)
        self.assertEqual(len(accepted),1)
        self.assertEqual(accepted[0]['group'],originals[0]['group'])
        self.assertFalse(self.recruit.info(self.recruit.token('jian'))['available'])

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
