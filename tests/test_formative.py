"""Tests for the formative study server and analysis (study/formative). No network, no model.

    python -m unittest tests.test_formative -v
"""
import json, random, sys, tempfile, threading, unittest, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "study" / "formative"))
import analyze  # noqa: E402
import serve  # noqa: E402


def session(pid, flow_by_variant, finished=True):
    clips = ["spring_forest_to_dawn", "sintel_sunset_to_anger", "bbb_glide_to_trap"]
    takes = ["A1", "A2", "B1", "B2", "C1", "C2"]
    return {"pid": pid, "version": 2, "clipOrder": clips, "trackOrder": {c: takes for c in clips}, "background": {"age": "20a", "tools": ["capcut"]},
            "ratings": {f"{c}/{t}": {"flow": flow_by_variant[t[0]], "fit": 4, "heard": 20} for c in clips for t in takes},
            "best": {c: {"take": "B1", "why": "x", "from": 9, "to": 12, "change": "hit on the fall"} for c in clips},
            "final": {"change": "only the range"}, "step": "done", **({"finishedAt": "2026-12-02"} if finished else {})}


class StatsTest(unittest.TestCase):
    def test_friedman_matches_the_hand_computed_value(self):
        chi2, p, w = analyze.friedman([[1, 2, 3]] * 4)              # rank sums 4, 8, 12
        self.assertAlmostEqual(chi2, 8.0); self.assertAlmostEqual(p, 0.018315638, places=6); self.assertAlmostEqual(w, 1.0)
        chi2, p, w = analyze.friedman([[2, 2, 2]] * 5)              # all tied: no evidence
        self.assertLess(chi2, 1e-9)

    def test_wilcoxon_exact(self):
        w, p, n = analyze.wilcoxon([2, 3, 4, 5, 6, 7, 8, 9], [1] * 8)   # all 8 positive: p = 2 / 2^8
        self.assertEqual((w, n), (36, 8)); self.assertAlmostEqual(p, 2 / 256)
        self.assertEqual(analyze.wilcoxon([1, 2], [1, 2])[1], 1.0)
        self.assertEqual(analyze.holm([0.01, 0.04, 0.03]), [0.03, 0.06, 0.06])

    def test_report_on_simulated_sessions(self):
        rnd = random.Random(0)
        S = [session(f"P{i:02d}", {"A": 2, "B": 5 + rnd.choice([0, 1]), "C": 4}) for i in range(1, 9)]
        txt = analyze.report(S)
        self.assertIn("8 started, 8 finished", txt); self.assertIn("Friedman over A, B, C", txt)
        self.assertIn("| B: main shape, relative | ", txt); self.assertIn("P01, Spring (rises to the end): 9–12 s. hit on the fall", txt)
        self.assertEqual(len(analyze.rows(S)), 8 * 18)


@unittest.skipUnless((ROOT / "study/formative/stimuli/spring_forest_to_dawn_A1.mp4").is_file(), "stimuli not present")
class ServeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); serve.Handler.out = Path(cls.tmp.name)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), serve.Handler); cls.url = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.tmp.cleanup()

    def req(self, path, data=None, method=None, headers=None):
        return urllib.request.urlopen(urllib.request.Request(self.url + path, data, headers or {}, method=method), timeout=10)

    def test_page_and_health(self):
        page = self.req("/").read().decode()
        self.assertTrue(page.startswith("<!doctype html>")); self.assertIn("<title>Music Fit Study</title>", page)
        self.assertTrue(json.load(self.req("/api/health"))["ok"])

    def test_sessions_round_trip(self):
        s = session("P07", {"A": 1, "B": 3, "C": 2}, finished=False)
        self.assertEqual(json.load(self.req("/api/sessions/P07", json.dumps(s).encode(), "PUT", {"Content-Type": "application/json"}))["saved"], "P07")
        self.assertEqual(json.load(self.req("/api/sessions/P07"))["ratings"], s["ratings"])
        self.assertIn("P07", [x["pid"] for x in json.load(self.req("/api/sessions"))])
        for path, body in (("/api/sessions/P7", s), ("/api/sessions/../x", s), ("/api/sessions/P08", s)):   # bad id, traversal, id mismatch
            with self.assertRaises(urllib.error.HTTPError):
                self.req(path, json.dumps(body).encode(), "PUT")
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.req("/api/sessions/P99")
        self.assertEqual(e.exception.code, 404)

    def test_listening_page_and_ratings(self):
        page = self.req("/listen").read().decode()
        self.assertIn("listening_test.json", page); self.assertIn("stimuli/", page)
        data = json.load(self.req("/listening_test.json")); self.assertEqual(len(data["results"]), 3)
        for clip, r in data["results"].items():                       # every track the page lists exists in stimuli/
            for take in r["takes"]:
                self.assertTrue((ROOT / "study/formative/stimuli" / f"{clip}_{take}.mp4").is_file())
        body = {"rater": "JK", "ratings": {"bbb_glide_to_trap/A1": 1}}
        self.assertEqual(json.load(self.req("/api/listening/JK", json.dumps(body).encode(), "PUT"))["saved"], "JK")
        self.assertEqual(json.load(self.req("/api/listening"))[0]["ratings"], body["ratings"])
        with self.assertRaises(urllib.error.HTTPError):
            self.req("/api/listening/../x", json.dumps(body).encode(), "PUT")

    def test_stimuli_seek_and_nothing_else(self):
        r = self.req("/stimuli/spring_forest_to_dawn_A1.mp4", headers={"Range": "bytes=100-199"})
        self.assertEqual((r.status, r.headers["Content-Range"].split("/")[0], len(r.read())), (206, "bytes 100-199", 100))
        for bad in ("/stimuli/../serve.py", "/stimuli/nope.mp4", "/serve.py"):
            with self.assertRaises(urllib.error.HTTPError):
                self.req(bad)


if __name__ == "__main__":
    unittest.main()
