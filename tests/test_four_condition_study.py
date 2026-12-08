"""Four-condition behavior and failure paths; no external model calls."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from study.main.storage import Store, StudyError
from study.main.operations import Operations
from study.main.policy import validate_live_clips
from study.main.serve import ROOT

PROTOCOL = json.loads((ROOT / 'study/main/protocol.json').read_text())


class FourConditionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Store(self.tmp, PROTOCOL, 'test', True)
        self.ops = Operations(SimpleNamespace(store=self.store, protocol=PROTOCOL))

    def update(self, action, data=None):
        s = self.store.get('participant', 'P01')
        return self.store.update_participant('P01', {'revision':s['revision'], 'action':action, 'data':data or {}})

    def start(self, condition):
        slot = next(i+1 for i,g in enumerate(PROTOCOL['groups']) if g[0][0] == condition)
        self.store.create_participant('P01', slot)
        self.update('consent', {'agree':True})
        self.update('guide_done', {'acknowledged':True})
        self.update('condition_guide')
        self.update('start', {'acknowledged':True})
        return self.update('task_ready')

    def saved_music(self):
        self.store.save_audio('P01', 0, 'v1', bytes(25*44100*4))
        return self.update('checkpoint', {'versions':[{'id':'v1','kind':'generate','parent':None}], 'snapshot':{}})

    def test_first_generation_is_blocked_after_deadline_without_any_music(self):
        for condition in ('C2', 'C3', 'C4'):
            with self.subTest(condition=condition):
                # Independent study folders: no resetting an existing participant.
                folder=Path(self.tmp)/condition
                self.store=Store(folder, PROTOCOL, 'test', True)
                self.ops=Operations(SimpleNamespace(store=self.store, protocol=PROTOCOL))
                with patch('time.time', return_value=1000):
                    s=self.start(condition)
                self.assertEqual(s['trials'][0]['deadline'], 1420)
                with patch('time.time', return_value=1421), self.assertRaises(StudyError):
                    self.ops.create('P01', {'id':uuid.uuid4().hex,'trial':0,'kind':'generate',
                        'meta':{'parent':None,'kind':'generate','prompt':'warm'}})

    def test_capability_mapping_enforces_edit_vs_whole_generation(self):
        for condition, allowed in [('C1',None),('C2','edit'),('C3','generate'),('C4','edit')]:
            with self.subTest(condition=condition):
                self.store=Store(Path(self.tmp)/condition,PROTOCOL,'test',True)
                self.ops=Operations(SimpleNamespace(store=self.store,protocol=PROTOCOL))
                self.start(condition);self.saved_music()
                for kind in ('generate','edit'):
                    body={'id':uuid.uuid4().hex,'trial':0,'kind':kind,'meta':{
                        'parent':0,'kind':'edit' if kind=='edit' else 'regenerate','prompt':'brighter','range':[1,3]}}
                    if kind==allowed:
                        op=self.ops.create('P01',body)
                        self.ops.cancel(op['id'],'P01')
                    else:
                        with self.assertRaises(StudyError):self.ops.create('P01',body)

    def test_empty_result_records_failure_without_inventing_audio(self):
        with patch('time.time',return_value=1000):self.start('C2')
        with patch('time.time',return_value=1419),self.assertRaises(StudyError):self.update('finish_empty')
        with patch('time.time',return_value=1421):s=self.update('finish_empty')
        self.assertEqual(s['step'],'intent')
        self.assertTrue(s['trials'][0]['noOutput'])
        self.assertIsNone(s['trials'][0]['final'])
        self.assertEqual(self.store.results(),[])

    def test_live_study_refuses_placeholder_or_duplicate_videos(self):
        validate_live_clips(PROTOCOL,ROOT)
        missing=copy.deepcopy(PROTOCOL);missing['clips']['D']['file']=None
        with self.assertRaises(StudyError):validate_live_clips(missing,ROOT)
        p=copy.deepcopy(PROTOCOL);p['clips']['D']['file']=p['clips']['A']['file']
        with self.assertRaises(StudyError):validate_live_clips(p,ROOT)

    def test_listener_timing_question_is_required_only_with_timing_intent(self):
        self.start('C1');self.saved_music();s=self.update('finish',{'version':'v1'})
        self.update('intent',{'I1':'Warm piano','I2':'Accent at the jump','hasTimingIntent':True})
        # A completed fixture with one available artifact isolates listener validation.
        s=self.store.get('participant','P01');s['step']='done';self.store.write(self.store.path('participant','P01'),s)
        l=self.store.create_listener('L01')
        def update(action,data):
            nonlocal l
            l=self.store.update_listener('L01',{'revision':l['revision'],'action':action,'data':data});return l
        self.assertNotIn('intentions',update('consent',{'agree':True}))
        self.assertTrue(update('e1',{'value':5,'heard':True})['hasTimingIntent'])
        with self.assertRaises(StudyError):update('e2',{'value':6})
        self.assertEqual(update('e2',{'value':6,'E3':'unknown'})['step'],'done')
        ratings=next(iter(self.store.get('listener','L01')['ratings'].values()))
        self.assertEqual((ratings['E1'],ratings['E2'],ratings['E3']),(5,6,'unknown'))

    def test_live_assignment_slot_cannot_be_reused(self):
        self.store.preview=False
        self.store.create_participant('P01',1)
        with self.assertRaises(StudyError):self.store.create_participant('P02',1)
        self.assertEqual(self.store.create_participant('P02',2)['group'],2)


if __name__ == '__main__':unittest.main()
