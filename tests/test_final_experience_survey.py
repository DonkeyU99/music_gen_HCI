"""Additional final questions retain old links/responses and export with their version."""
import csv
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer

from study.main.storage import Store, StudyError
from study.main.serve import App, Handler

PROTOCOL = json.loads((Path(__file__).resolve().parents[1] / 'study/main/protocol.json').read_text())
BASE = {'F1': 'C4', 'F2': '원하는 순간에 맞출 수 있었다.', 'F3_prompt': 5, 'F3_timeline': 6}
EXPERIENCE = {'finalSurveyVersion': 'final-experience-1', 'F4_initialExperience': ' 처음에는 느낌을 직접 적었다. ',
              'F5_timingExperience': '점프하는 순간에 맞춰 바꿨지만 조금 늦었다.',
              'F5_noTimingAttempt': False, 'F6_improvements': '구간 끝 손잡이를 찾기 어려웠다.'}


class FinalExperienceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name, PROTOCOL, 'editor-test', True)
        s = self.store.create_participant('P01', 1)
        s.update(step='final', trialIndex=3)
        self.store.write(self.store.path('participant', 'P01'), s)

    def update(self, action, data):
        s = self.store.get('participant', 'P01')
        return self.store.update_participant('P01', {'action': action, 'revision': s['revision'], 'data': data})

    def test_draft_reload_and_complete_retains_answers_and_version(self):
        self.update('draft', {**BASE, **EXPERIENCE})
        self.store = Store(self.tmp.name, PROTOCOL, 'editor-test', True)
        draft = self.store.get('participant', 'P01')['finalDraft']
        self.assertEqual(draft, {**BASE, **EXPERIENCE})
        result = self.update('final', draft)
        self.assertEqual(result['step'], 'done')
        self.assertEqual(result['finalSurveyVersion'], EXPERIENCE['finalSurveyVersion'])
        self.assertEqual(result['finalSurvey']['F4_initialExperience'], EXPERIENCE['F4_initialExperience'].strip())
        self.assertEqual(result['finalSurvey']['F5_timingExperience'], EXPERIENCE['F5_timingExperience'])
        self.assertEqual(result['finalSurvey']['F6_improvements'], EXPERIENCE['F6_improvements'])
        self.assertIs(result['finalSurvey']['F5_noTimingAttempt'], False)
        self.assertEqual(self.store.get('participant', 'P01'), result)

    def test_no_timing_attempt_and_optional_improvement_need_no_text(self):
        data = {**BASE, **EXPERIENCE, 'F5_noTimingAttempt': True}
        del data['F5_timingExperience']
        del data['F6_improvements']
        result = self.update('final', data)['finalSurvey']
        self.assertIs(result['F5_noTimingAttempt'], True)
        self.assertEqual(result['F5_timingExperience'], '')
        self.assertEqual(result['F6_improvements'], '')

    def test_invalid_new_answers_do_not_complete_or_replace_saved_draft(self):
        self.update('draft', {**BASE, **EXPERIENCE})
        before = self.store.path('participant', 'P01').read_bytes()
        cases = [{'F4_initialExperience': '  '}, {'F5_timingExperience': ''}, {'F6_improvements': 'x' * 2001},
                 {'F4_initialExperience': None}, {'F5_noTimingAttempt': 'true'}, {'finalSurveyVersion': 'unknown'},
                 {'finalSurveyVersion': None}]
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(StudyError):
                self.update('final', {**BASE, **EXPERIENCE, **changes})
            self.assertEqual(self.store.path('participant', 'P01').read_bytes(), before)

    def test_existing_forms_records_and_invitation_manifest_remain_compatible(self):
        manifest = self.store.manifest.read_bytes()
        legacy = self.update('final', BASE)
        self.assertEqual(legacy['finalSurvey'], BASE)
        self.assertEqual(legacy['finalSurveyVersion'], 'legacy')
        # Completed records from before the update did not have a survey version.
        legacy.pop('finalSurveyVersion')
        self.store.write(self.store.path('participant', 'P01'), legacy)
        participant = self.store.path('participant', 'P01').read_bytes()
        reopened = Store(self.tmp.name, PROTOCOL, 'editor-test', True)
        self.assertEqual(reopened.manifest.read_bytes(), manifest)
        self.assertEqual(reopened.path('participant', 'P01').read_bytes(), participant)
        self.assertEqual(json.loads((reopened.root / 'surveys/final-experience-1.json').read_text()), reopened.final_survey)

    def test_csv_json_and_backup_preserve_experience_responses(self):
        with tempfile.TemporaryDirectory() as folder:
            app = App(folder, preview=True)
            self.addCleanup(app.lease.close)
            s = app.store.create_participant('P01', 1)
            s.update(step='final', trialIndex=3)
            app.store.write(app.store.path('participant', 'P01'), s)
            app.store.update_participant('P01', {'revision': 0, 'action': 'final', 'data': {**BASE, **EXPERIENCE}})
            handler = type('QuietSurveyHandler', (Handler,), {'app': app, 'test_app': None, 'log_message': lambda *args: None})
            http = ThreadingHTTPServer(('127.0.0.1', 0), handler)
            threading.Thread(target=http.serve_forever, daemon=True).start()
            def get(path):
                with urllib.request.urlopen(f'http://127.0.0.1:{http.server_port}' + path) as response:
                    return response.read()
            try:
                config = json.loads(get('/study/config'))
                self.assertEqual(config['finalSurvey'], app.store.final_survey)
                rows = list(csv.DictReader(io.StringIO(get('/study/api/admin/participants.csv').decode('utf-8-sig'))))
                self.assertEqual(len(rows), 4)
                for row in rows:
                    self.assertEqual(row['finalSurveyVersion'], EXPERIENCE['finalSurveyVersion'])
                    self.assertEqual(row['F5_timingExperience'], EXPERIENCE['F5_timingExperience'])
                    self.assertEqual(row['F6_improvements'], EXPERIENCE['F6_improvements'])
                    self.assertEqual(row['F5_noTimingAttempt'], 'False')
                export = json.loads(get('/study/api/admin/export.json'))
                self.assertEqual(export['participants'][0]['finalSurvey']['F5_timingExperience'], EXPERIENCE['F5_timingExperience'])
                self.assertEqual(export['finalSurveyDefinition'], app.store.final_survey)
                with zipfile.ZipFile(io.BytesIO(get('/study/api/admin/backup.zip'))) as backup:
                    self.assertEqual(json.loads(backup.read('surveys/final-experience-1.json')), app.store.final_survey)
                    self.assertEqual(json.loads(backup.read('participant/P01.json'))['finalSurveyVersion'], EXPERIENCE['finalSurveyVersion'])
            finally:
                http.shutdown()
                http.server_close()
                app.lease.close()
