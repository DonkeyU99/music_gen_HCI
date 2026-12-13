"""Shared study results retain answers without exposing operational records."""
import collections
import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest

from scripts import export_study_review as review


class StudyReviewTests(unittest.TestCase):
    def test_non_numeric_and_skipped_answers_are_not_zero_scores(self):
        q = dict(id='P2', scale=review.SCALE, options={})
        for value, label in review.SPECIAL.items():
            self.assertEqual(review.answer_text(q, value, {}), label)
        self.assertEqual(review.answer_text(q, None, {}), '응답 없음')
        self.assertEqual(review.answer_text(q, 1, {}), '1 / 7')
        q['id'] = 'F5_timingExperience'
        self.assertIn('서술 생략', review.answer_text(q, '', {'F5_noTimingAttempt': True}))

    def test_paired_comparisons_require_two_eligible_answers(self):
        def trial(condition, value, timing=True):
            return dict(condition=condition, hasTimingIntent=timing,
                        ratings={f'P{i}': value for i in range(1, 7)})
        ps = [dict(trials=[trial('C1', 3), trial('C2', 2), trial('C3', 5), trial('C4', 6)]),
              dict(trials=[trial('C1', 3), trial('C2', 7, False), trial('C3', 'unknown'), trial('C4', 1)])]
        original = copy.deepcopy(ps)
        ratings, pairs = review.summaries(ps)
        c2 = next(r for r in ratings if r['condition']=='C2' and r['questionId']=='P2')
        self.assertEqual((c2['n'], c2['mean'], c2['noTimingIntent']), (1, 2, 1))
        pair = next(r for r in pairs if r['comparison']=='C4-C2' and r['questionId']=='P2')
        self.assertEqual((pair['n'], pair['median'], pair['higher']), (1, 4, 1))
        pair = next(r for r in pairs if r['comparison']=='C4-C2' and r['questionId']=='P1')
        self.assertEqual((pair['n'], pair['mean']), (2, -1))
        self.assertEqual(ps, original)

    def test_shared_prose_masks_contacts_and_credentials(self):
        counts = collections.Counter()
        text = {'text': 'https://example.test/study/join/P01.secret a@example.test 010-1234-5678 ' + 'sk-' + 'x'*20}
        scrubbed = review.scrub(text, counts)
        self.assertEqual(scrubbed['text'].count('[공유본에서 가림]'), 4)
        self.assertEqual(sum(counts.values()), 4)
        self.assertIn('a@example.test', text['text'])

    def test_embedded_answers_cannot_escape_json_script(self):
        value = {'answer': '</script><script>alert("test")</script>&'}
        rendered = review.render_html(value)
        embedded = rendered.split('<script type="application/json" id="data">', 1)[1].split('</script>', 1)[0]
        self.assertNotIn('<script>', embedded)
        self.assertEqual(json.loads(embedded), value)

    def test_csv_retains_numeric_values_and_neutralizes_formulas(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'answers.csv'
            review.write_csv(path, [{'answer': '=1+2', 'score': 6}, {'answer': '그대로', 'score': 'unknown'}])
            with path.open(encoding='utf-8-sig', newline='') as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows, [{'answer': "'=1+2", 'score': '6'}, {'answer': '그대로', 'score': 'unknown'}])

    def test_build_keeps_only_completed_final_results_without_source_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def put(name, value):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value))
            protocol = dict(creatorCount=1, conditions={c: {'name': c} for c in ('C1','C2','C3','C4')},
                            clips={'A': {'file': 'clip.mp4', 'seconds': .001}},
                            groups=[[[c, 'A'] for c in ('C1','C2','C3','C4')]],
                            intentions=[['I1', 'Music?'], ['I2', 'Moment?']],
                            ratings=[[f'P{i}', f'Rating {i}?'] for i in range(1, 7)],
                            preference=[['C4', 'Range and suggestions']], featureRatings=[])
            put('study.json', {'protocol': protocol})
            put('surveys/final-experience-1.json', {'questions': [], 'noTimingLabel': 'No timing'})
            p = dict(id='P01', group=1, researcher='owner', researcherName='Researcher', step='done',
                     finalSurvey={'F1': 'C4', 'F2': 'because'}, finalSurveyVersion='final-experience-1', trials=[])
            for i, condition in enumerate(('C1','C2','C3','C4')):
                p['trials'].append(dict(condition=condition, clip='A', final='v1', resultId=f'R{i}',
                    intentions={'I1':'warm', 'I2':'jump'}, ratings={f'P{j}': 6 for j in range(1, 7)},
                    hasTimingIntent=True, versions=[{'id':'v1','operationId':f'op{i}','prompt':'warm'}],
                    snapshot={'events':[{'type':'error'}]}))
                put(f'operations/op{i}.json', dict(id=f'op{i}', participant='P01', trial=i, status='saved'))
                audio = root / f'audio/P01/{i}/v1.f32'
                audio.parent.mkdir(parents=True, exist_ok=True)
                audio.write_bytes(b'\0' * 176)
            put('participant/P01.json', p)
            put('participant/P02.json', dict(id='P02', group=1, step='task', trials=[]))
            put('events.jsonl', {'event':'final', 'participant':'P01', 'step':'done'})
            before = {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*') if path.is_file()}
            result = review.build(root)
            self.assertEqual([p['id'] for p in result['participants']], ['P01'])
            self.assertEqual(len(result['participants'][0]['trials']), 4)
            self.assertNotIn('snapshot', result['participants'][0]['trials'][0])
            self.assertNotIn('inventory', result)
            self.assertEqual(sum(a['questionId']=='F1' for a in result['answers']), 1)
            self.assertEqual(before, {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*') if path.is_file()})


if __name__ == '__main__':
    unittest.main()
