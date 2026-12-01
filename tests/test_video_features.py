"""Tests for the video -> prompt pipeline (video_features.py and the /analyze, /augment, /suggest routes).

    python -m unittest discover -s tests -v        (needs numpy; the ffmpeg tests need ffmpeg on PATH)

No network: the language-model stages are disabled with MUSIC_GEN_LLM=none in the test process (otherwise a
logged-in Claude Code CLI on the machine would be used and billed).
"""
import json
import os
import shutil
import sys
import threading
import struct
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import hum_features as hf  # noqa: E402
import server  # noqa: E402
import video_features as vf  # noqa: E402

SAMPLE = ROOT / "samples" / "tigers_dancing.mp4"
HAVE_FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")


def synthetic_low(seconds=30, peak_at=19, cut_at=12):
    """A stage A result shaped like a 30 s clip: calm, then a cut, then a build to a peak."""
    a = np.full(seconds, 0.2); a[cut_at:] = 0.45; a[peak_at - 2:peak_at] = 0.7; a[peak_at] = 1.0; a[peak_at + 1:] = 0.4
    return {"duration": float(seconds), "fps": 8, "seconds": seconds, "arousal": a.tolist(),
            "brightness": [0.6] * seconds, "saturation": [0.5] * seconds, "warmth": [0.5] * seconds,
            "cuts": [float(cut_at)], "peaks": [{"t": peak_at + 0.3, "arousal": 1.0}], "visual_bpm": None, "visual_bpm_conf": 0.0}


class FrameStatsTest(unittest.TestCase):
    def test_motion_and_cut_signals(self):
        rng = np.random.default_rng(0)
        still = np.full((4, 20, 30, 3), 100, np.uint8)
        moving = np.array([np.roll(rng.integers(0, 255, (20, 30, 3), dtype=np.uint8), i, axis=1) for i in range(4)])
        s1, s2 = vf.frame_stats(still), vf.frame_stats(moving)
        self.assertEqual(s1["motion"][1:].max(), 0)
        self.assertGreater(s2["motion"][1:].min(), 0.1)
        # a hard cut between two different colour fields: large histogram distance and frame difference
        cut = np.concatenate([np.full((2, 20, 30, 3), 30, np.uint8), np.full((2, 20, 30, 3), 220, np.uint8)])
        s3 = vf.frame_stats(cut)
        self.assertGreater(s3["hist_dist"][2], vf.CUT_HIST); self.assertGreater(s3["motion"][2], vf.CUT_MOTION)
        self.assertEqual(s3["hist_dist"][1], 0)

    def test_visual_bpm_finds_a_periodic_motion(self):
        fps, bpm = 8, 120
        t = np.arange(20 * fps) / fps
        motion = 0.5 + 0.5 * np.cos(2 * np.pi * bpm / 60 * t)
        est, conf = vf.visual_bpm(motion, fps)
        self.assertAlmostEqual(est, bpm, delta=3); self.assertGreater(conf, vf.BPM_CONF)
        self.assertEqual(vf.visual_bpm(np.zeros(100), fps), (None, 0.0))


class MusicSpecTest(unittest.TestCase):
    def test_rules_without_vlm(self):
        low = synthetic_low(); spec = vf.music_spec(low)
        self.assertEqual(spec["bpm_source"], "arousal")
        self.assertEqual(spec["bpm"], int(round((vf.BPM_SLOW + (vf.BPM_FAST - vf.BPM_SLOW) * spec["arousal"]) / 2) * 2))
        self.assertEqual(spec["mode"], "open")                      # grey colour: valence near 0
        self.assertEqual(spec["hits"][0]["event"], "motion peak"); self.assertEqual(spec["hits"][0]["build_from"], 19.3 - vf.BUILD)
        self.assertEqual(spec["sections"], [[0.0, 12.0], [12.0, 30.0]])
        levels = [l for _, _, l in spec["arc"]]
        self.assertEqual(spec["arc"][0][0], 0.0); self.assertEqual(spec["arc"][-1][1], 30.0)
        self.assertGreater(max(levels), min(levels))                # the build is visible in the arc
        for a, b, _ in spec["arc"]: self.assertGreaterEqual(b - a, vf.MIN_SEG)
        self.assertEqual(spec, vf.music_spec(low))                  # deterministic

    def test_vlm_merges_into_the_spec(self):
        low = synthetic_low()
        vlm = {"global": {"setting": "stage", "subject": "dancer", "people_count": 1, "activity": "dancing", "camera": "static",
                          "facial_affect": "smiling", "valence": 0.9, "arousal": 0.6, "mood_tags": ["joyful"]},
               "segments": [{"start": 0, "end": 12, "description": "warm-up", "valence": 0.8, "arousal": 0.3},
                            {"start": 12, "end": 30, "description": "dance", "valence": 0.9, "arousal": 0.8}],
               "key_moments": [{"t": 19.5, "event": "she jumps", "confidence": 0.9}, {"t": 5, "event": "maybe", "confidence": 0.2},
                               {"t": 20.0, "event": "she lands", "confidence": 0.8}]}
        spec = vf.music_spec(low, vlm)
        self.assertEqual(spec["mode"], "major")                     # faces win over grey colour
        # the jump merges with the motion peak at 19.3; the landing near the same peak stays separate; low confidence dropped
        self.assertEqual([(h["event"], h["source"]) for h in spec["hits"]], [("she jumps", "motion+vlm"), ("she lands", "vlm")])
        vlm["global"].update(people_count=0, facial_affect="smiling")
        self.assertTrue(vf.music_spec(low, vlm)["fused"]["people"])  # a drawn smiling face still counts as a face
        vlm["global"].update(facial_affect="none")
        self.assertFalse(vf.music_spec(low, vlm)["fused"]["people"])
        self.assertEqual(spec["mood_tags"], ["joyful"]); self.assertTrue(spec["fused"]["people"])

    def test_motion_peaks_the_vlm_did_not_confirm_are_dropped(self):
        low = synthetic_low(); low["peaks"] = low["peaks"] + [{"t": 8.0, "arousal": 0.9}]   # e.g. a shaky camera
        vlm = {"global": {}, "segments": [], "key_moments": [{"t": 19.5, "event": "she jumps", "confidence": 0.9}]}
        self.assertEqual([h["t"] for h in vf.music_spec(low, vlm)["hits"]], [low["peaks"][0]["t"]])          # only the confirmed one
        self.assertIn(8.0, [h["t"] for h in vf.music_spec(low)["hits"]])                                   # without a VLM: all peaks

    def test_visual_tempo_overrides_and_picks_the_octave(self):
        low = synthetic_low(); low["visual_bpm"], low["visual_bpm_conf"] = 61.0, 0.8
        spec = vf.music_spec(low)
        self.assertEqual(spec["bpm_source"], "visual_period"); self.assertEqual(spec["bpm"], 122)
        low["visual_bpm_conf"] = 0.1
        self.assertEqual(vf.music_spec(low)["bpm_source"], "arousal")

    def test_range_facts_and_template(self):
        spec = vf.music_spec(synthetic_low())
        f = vf.facts_for_range(spec, 15.0, 22.0)
        self.assertEqual(len(f["hits"]), 1); self.assertAlmostEqual(f["hits"][0]["at"], 4.3)
        self.assertEqual(f["cuts"], [])
        s = vf.template_instruction("build to a peak", f)
        self.assertTrue(s.startswith("build to a peak; ")); self.assertIn("4.3 s into the range", s)
        f2 = vf.facts_for_range(spec, 10.0, 14.0)
        self.assertEqual(f2["cuts"], [12.0]); self.assertIn("scene change at 2.0 s", vf.template_instruction("", f2))
        # a suggestion that already names the key moment is not grounded with the same moment twice
        self.assertNotIn("hit the accent", vf.template_instruction("build to a peak on the motion peak", f))

    def test_edit_suggestions_follow_the_range_facts(self):
        spec = vf.music_spec(synthetic_low())
        s = vf.template_edit_suggestions(vf.facts_for_range(spec, 15.0, 22.0))
        self.assertEqual(len(s), 3); self.assertTrue(all(x["instruction"] and x["why"] for x in s))
        self.assertEqual(s[0]["instruction"], "build to a peak on the motion peak")      # the hit inside the range comes first
        self.assertTrue(s[-1]["instruction"].startswith("calmer"))                         # always one opposite direction
        s2 = vf.template_edit_suggestions(vf.facts_for_range(spec, 10.0, 14.0))
        self.assertIn("scene change", s2[0]["instruction"])
        self.assertEqual(len({x["instruction"] for x in s2}), 3)


def hummed_scale(notes, bpm, sr=22050):
    """A hummed melody: one decaying tone per beat with a little vibrato (float32 mono)."""
    out = []
    for m in notes:
        t = np.arange(int(sr * 60 / bpm)) / sr
        f = 440 * 2 ** ((m - 69) / 12) * (1 + 0.005 * np.sin(2 * np.pi * 5 * t))
        ph = 2 * np.pi * np.cumsum(f) / sr
        out.append(np.minimum(1, t / 0.03) * np.exp(-3 * t) * (np.sin(ph) + 0.3 * np.sin(2 * ph)))
    return np.concatenate(out).astype(np.float32)


class HumTest(unittest.TestCase):
    A_MINOR = [69, 71, 72, 74, 76, 77, 79, 81, 79, 77, 76, 74, 72, 71, 69, 72] * 2
    C_MAJOR = [60, 62, 64, 65, 67, 69, 71, 72, 71, 69, 67, 65, 64, 62, 60, 64] * 2

    def test_tempo_and_key_of_a_hummed_melody(self):
        h = hf.hum_features(hummed_scale(self.A_MINOR, 100), 22050)
        self.assertAlmostEqual(h["bpm"], 100, delta=3); self.assertGreater(h["bpm_conf"], vf.BPM_CONF)
        self.assertEqual((h["key"], h["mode"]), ("A minor", "minor")); self.assertGreater(h["mode_conf"], hf.MODE_MARGIN)
        h2 = hf.hum_features(hummed_scale(self.C_MAJOR, 132)[None], 22050)        # (channels, samples) also accepted
        self.assertAlmostEqual(h2["bpm"], 132, delta=3); self.assertEqual(h2["key"], "C major")
        s = hf.hum_features(np.zeros(44100), 44100)
        self.assertIsNone(s["bpm"]); self.assertIsNone(s["key"]); self.assertEqual(s["mode"], "open")

    def test_hum_overrides_tempo_and_mode_only_when_confident(self):
        spec = vf.music_spec(synthetic_low()); spec["bpm"], spec["bpm_source"] = 134, "visual_period"
        m = hf.merge_hum(spec, {"bpm": 100.4, "bpm_conf": .6, "key": "A minor", "mode": "minor", "mode_conf": .2, "duration": 9})
        self.assertEqual((m["bpm"], m["bpm_source"], m["mode"], m["key"]), (100, "hum", "minor", "A minor"))
        self.assertEqual(m["arc"], spec["arc"]); self.assertEqual(m["hits"], spec["hits"])     # the video keeps the arc
        self.assertEqual(m["hum"]["applied"], {"bpm": True, "mode": True})
        self.assertEqual(hf.merge_hum(spec, {"bpm": 66, "bpm_conf": .6, "key": None, "mode": "open", "mode_conf": 0})["bpm"], 132)  # octave nearest the video
        weak = hf.merge_hum(spec, {"bpm": 100, "bpm_conf": .1, "key": "A minor", "mode": "minor", "mode_conf": .01})
        self.assertEqual((weak["bpm"], weak["mode"]), (134, spec["mode"])); self.assertEqual(weak["hum"]["applied"], {"bpm": False, "mode": False})
        self.assertIn("from the hum", vf.spec_summary(m)); self.assertIn("too unclear", vf.spec_summary(weak))
        self.assertNotIn("hum", spec)                                                           # input untouched


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class SampleClipTest(unittest.TestCase):
    def test_low_level_on_the_bundled_clip(self):
        low = vf.low_level(SAMPLE)
        self.assertEqual(low["seconds"], 5); self.assertEqual(len(low["arousal"]), 5)
        self.assertAlmostEqual(low["visual_bpm"], 120, delta=4)    # the clip is drawn at 120 bpm
        self.assertTrue(low["peaks"] and 3.3 <= low["peaks"][0]["t"] <= 4.3)   # the jump
        self.assertEqual(low["cuts"], [])

    def test_contact_sheets_cover_the_clip_every_half_second(self):
        step, sheets = vf.contact_sheets(SAMPLE)
        self.assertEqual(step, 0.5)
        self.assertEqual((sheets[0][0], sheets[-1][1]), (0.25, 4.75))              # 10 frames, 0.25 s .. 4.75 s
        jpg = sheets[0][2]; self.assertEqual(jpg[:2], b"\xff\xd8")
        h, w = struct.unpack(">HH", jpg[jpg.index(b"\xff\xc0") + 5:][:4])         # JPEG frame header: height, width
        self.assertLessEqual(max(w, h), vf.SHEET_EDGE); self.assertLessEqual(w * h, vf.SHEET_PIXELS)

    def test_long_clips_spread_at_most_SHEET_MAX_frames(self):
        self.assertEqual(vf.sheet_step(30), 0.5)
        self.assertAlmostEqual(vf.sheet_step(60), 60 / vf.SHEET_MAX)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"): os.environ.pop(k, None)
        os.environ["MUSIC_GEN_LLM"] = "none"
        server.Handler.model = server.Fake()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.url = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def post(self, path, data, ctype="application/json"):
        return json.load(urllib.request.urlopen(urllib.request.Request(self.url + path, data, {"Content-Type": ctype}), timeout=60))

    def test_analyze_suggest_augment_without_a_language_model(self):
        info = json.load(urllib.request.urlopen(self.url + "/health"))
        self.assertTrue(info["analyze"]); self.assertIsNone(info["llm"]); self.assertFalse(info["suggest"])
        a = self.post("/analyze?name=tigers_dancing.mp4", SAMPLE.read_bytes(), "video/mp4")
        self.assertIsNone(a["vlm"]); self.assertEqual(a["spec"]["bpm"], 120); self.assertIn("120 bpm", a["summary"])
        s = self.post("/suggest", json.dumps({"intent": "", "duration": 5, "frames": [], "analysis": {"spec": a["spec"]}}).encode())
        self.assertEqual(s["source"], "template"); self.assertEqual(len(s["suggestions"]), 3)
        self.assertEqual([x["role"] for x in s["suggestions"]], ["typical", "organic", "contrast"])
        self.assertTrue(all("120 bpm" in x["prompt"] and x["style"] for x in s["suggestions"]))   # the shared part is in all three
        self.assertEqual(len({x["prompt"] for x in s["suggestions"]}), 3)
        g = self.post("/augment", json.dumps({"analysis": {"spec": a["spec"]}, "range": [2.5, 4.5], "instruction": "build to a peak", "seed_prompt": "x"}).encode())
        self.assertEqual(g["source"], "template"); self.assertTrue(g["instruction"].startswith("build to a peak; "))
        self.assertIn("into the range", g["instruction"])
        e = self.post("/suggest_edit", json.dumps({"analysis": {"spec": a["spec"]}, "range": [2.5, 4.5], "seed_prompt": "x"}).encode())
        self.assertEqual(e["source"], "template"); self.assertEqual(len(e["suggestions"]), 3)
        self.assertIn("peak", e["suggestions"][0]["instruction"])
        # a hum: measured locally, then merged into the spec; the prompts then carry its tempo and key
        wav = server.write_wav(hummed_scale(HumTest.A_MINOR, 100)[None], 22050)
        h = self.post("/analyze_hum", wav, "audio/wav")
        self.assertEqual(h["key"], "A minor"); self.assertAlmostEqual(h["bpm"], 100, delta=3)
        m = self.post("/spec", json.dumps({"spec": a["spec"], "hum": h}).encode())
        self.assertEqual((m["spec"]["bpm"], m["spec"]["bpm_source"], m["spec"]["key"]), (100, "hum", "A minor")); self.assertIn("follow the hum", m["summary"])
        s2 = self.post("/suggest", json.dumps({"intent": "", "duration": 5, "frames": [], "analysis": {"spec": m["spec"]}}).encode())
        self.assertTrue(all("100 bpm" in x["prompt"] and "A minor" in x["prompt"] for x in s2["suggestions"]))

    def test_llm_mode_resolution(self):
        env = dict(os.environ)
        try:
            os.environ.pop("ANTHROPIC_API_KEY", None); os.environ.pop("ANTHROPIC_BASE_URL", None)
            os.environ["MUSIC_GEN_LLM"] = "none"; self.assertIsNone(server.llm_mode())
            os.environ["MUSIC_GEN_LLM"] = "api"; self.assertIsNone(server.llm_mode())          # no key
            os.environ["ANTHROPIC_API_KEY"] = "x"; self.assertEqual(server.llm_mode(), "api")
            os.environ["MUSIC_GEN_LLM"] = "auto"; self.assertEqual(server.llm_mode(), "api")   # the key wins over the CLI
            os.environ.pop("ANTHROPIC_API_KEY")
            self.assertEqual(server.llm_mode(), "cli" if shutil.which("claude") else None)
        finally:
            os.environ.clear(); os.environ.update(env)

    def test_cli_result_parsing(self):
        """claude_cli reads the structured_output of the result line; a failure is a RuntimeError, not a crash."""
        import unittest.mock as m
        ok = b'{"type":"system"}\n{"type":"result","is_error":false,"structured_output":{"suggestions":[]}}\n'
        with m.patch.object(server.subprocess, "run", return_value=m.Mock(stdout=ok, stderr=b"", returncode=0)), \
             m.patch.object(server.shutil, "which", return_value="/usr/bin/claude"):
            self.assertEqual(server.claude_cli("s", server.SUGGEST_TOOL, [{"type": "text", "text": "x"}]), {"suggestions": []})
        bad = b'{"type":"result","is_error":true,"result":"Not logged in"}\n'
        with m.patch.object(server.subprocess, "run", return_value=m.Mock(stdout=bad, stderr=b"", returncode=1)), \
             m.patch.object(server.shutil, "which", return_value="/usr/bin/claude"):
            with self.assertRaises(RuntimeError): server.claude_cli("s", server.SUGGEST_TOOL, [])


if __name__ == "__main__":
    unittest.main()
