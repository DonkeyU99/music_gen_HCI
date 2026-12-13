"""Analysis is reproducible from the shared JSON alone and preserves raw scores."""
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from scripts.analyze_study_results import analyze


class SharedAnalysisTests(unittest.TestCase):
    def test_shared_snapshot_totals_pairing_and_missing_values(self):
        source=Path(__file__).resolve().parents[1]/'reports/main-study-2026-12-13/results.json'
        original=source.read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)
            counts=analyze(json.loads(original),out)
            self.assertEqual(counts['trial_ratings_long.csv'],288)
            self.assertEqual(counts['paired_scores.csv'],144)
            def rows(name):
                with (out/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
            timing=[r for r in rows('trial_ratings_long.csv') if r['questionId']=='P2']
            self.assertEqual(sum(r['score']!='' for r in timing),39)
            self.assertEqual(sum(r['rawScore'].isdigit() and r['excludedReason']=='no_timing_intent' for r in timing),6)
            summary=rows('paired_summary.csv')
            expected={'C4-C2':9,'C4-C3':7}
            for comparison,n in expected.items():
                row=next(r for r in summary if r['comparison']==comparison and r['questionId']=='P2')
                self.assertEqual(int(row['n']),n)
            prefs=rows('preference_summary.csv')
            self.assertEqual(sum(int(r['count']) for r in prefs),12)
            self.assertEqual(next(int(r['count']) for r in prefs if r['option']=='C4'),6)
            self.assertTrue(all(r['difference']=='' for r in rows('paired_scores.csv')
                                if r['C4_excludedReason'] or r['other_excludedReason']))
        self.assertEqual(hashlib.sha256(source.read_bytes()).digest(),hashlib.sha256(original).digest())


if __name__ == '__main__':
    unittest.main()
