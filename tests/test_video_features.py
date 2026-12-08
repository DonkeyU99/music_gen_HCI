"""Tests for the video -> prompt pipeline (video_features.py and the /analyze, /augment, /suggest routes).

    python -m unittest discover -s tests -v        (needs numpy; the ffmpeg tests need ffmpeg on PATH)

No network: the language-model stages are disabled with MUSIC_GEN_LLM=none in the test process (otherwise a
logged-in Claude Code CLI on the machine would be used and billed).
"""
import json
import os
import re
import shutil
import sys
import threading
import struct
import unittest
import urllib.error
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
DEMO = ROOT / "samples" / "demo" / "spring_forest_to_dawn.mp4"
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

    def test_expressive_cues_by_quadrant(self):
        self.assertEqual([vf.expressive_cues(v, a)["emotion"] for v, a in ((.8, .8), (.8, .2), (-.8, .2), (-.8, .8), (0, .8), (0, .2))],
                         ["happy", "peaceful", "sad", "tense", "active", "calm"])
        self.assertIn("staccato", vf.expressive_cues(.8, .8)["words"]); self.assertIn("legato", vf.expressive_cues(-.8, .2)["words"])
        self.assertNotIn("register", vf.CUES["tense"] + vf.CUES["peaceful"])        # prediction and result disagree there
        spec = vf.music_spec(synthetic_low())
        self.assertEqual(spec["cues"], vf.expressive_cues(spec["valence"], spec["arousal"]))
        self.assertIn("expressive cues", server.spec_text(spec)); self.assertIn(spec["cues"]["words"], server.template_prompt(spec)[0]["prompt"])
        f = vf.facts_for_range(spec, 15.0, 22.0)
        self.assertEqual(f["cues"], vf.expressive_cues(f["range_valence"], f["range_arousal"])); self.assertIn("expressive cues", server.fact_lines(f))

    def test_arc_shape_keeps_peaks_and_drops_wiggles(self):
        spring = [[0, 12, 2], [12, 16, 3], [16, 18, 2], [18, 20, 3], [20, 25, 4]]
        self.assertEqual(vf.arc_shape(spring, 25), [[0, 12, 2], [12, 20, 3], [20, 25, 4]])
        self.assertEqual(vf.arc_phrase(spring, 25), "starts soft and laid back, a steady groove from about the middle, ends driving and building")
        self.assertEqual(vf.arc_phrase(spring, 25, seconds=True),
                         "soft and laid back from 0 s to 12 s, a steady groove from 12 s to 20 s, driving and building from 20 s to the end")
        bunny = [[0, 9, 2], [9, 12, 4], [12, 25, 2]]                       # a two-level peak survives
        self.assertEqual(vf.arc_shape(bunny, 25), bunny)
        self.assertEqual(vf.arc_phrase(bunny, 25), "starts soft and laid back, driving and building from about a third in, then soft and laid back for the rest")
        sintel = [[0, 3, 4], [3, 6, 1], [6, 9, 2], [9, 11, 3], [11, 14, 2], [14, 17, 3], [17, 25, 2]]
        self.assertEqual(vf.arc_shape(sintel, 25), [[0, 3, 4], [3, 25, 2]])
        self.assertEqual(vf.arc_phrase([[0, 25, 3]], 25), "a steady groove throughout")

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

    def test_edit_suggestions_take_three_roles(self):
        spec = vf.music_spec(synthetic_low())
        f = vf.facts_for_range(spec, 15.0, 22.0)
        self.assertGreater(f["range_arousal"], f["clip_arousal"]); self.assertEqual(f["mood_shift"], "more agitated")   # the build + peak sit here
        s = vf.template_edit_suggestions(f)
        self.assertEqual([x["role"] for x in s], ["accent", "contrast", "follow"]); self.assertTrue(all(x["instruction"] and x["why"] for x in s))
        self.assertIn("motion peak", s[0]["instruction"]); self.assertIn("cymbal", s[0]["instruction"])   # the moment, with a sonic gesture
        self.assertIn("more agitated", s[1]["why"]); self.assertIn("full and climactic", s[1]["instruction"])  # the clip is calm overall, so contrast = a burst
        busy = dict(f, clip_arousal=0.8); self.assertIn("sparse and quiet", vf.template_edit_suggestions(busy)[1]["instruction"])
        s2 = vf.template_edit_suggestions(vf.facts_for_range(spec, 10.0, 14.0))
        self.assertIn("scene change", s2[0]["instruction"]); self.assertEqual(len({x["instruction"] for x in s2}), 3)
        # with a vision description the accent names what is on screen, and the facts carry the scene
        vlm = {"global": {"valence": 0.2, "arousal": 0.5, "people_count": 1, "facial_affect": "none"},
               "segments": [{"start": 0, "end": 12, "description": "a cyclist weaves through traffic", "valence": 0.1, "arousal": 0.7}], "key_moments": []}
        f3 = vf.facts_for_range(vf.music_spec(synthetic_low(), vlm), 2.0, 8.0)
        self.assertEqual(f3["scenes"][0]["description"], "a cyclist weaves through traffic"); self.assertEqual(f3["scenes"][0]["at"], 0.0)
        self.assertIn("cyclist", vf.template_edit_suggestions(f3)[0]["instruction"])
        # grounding leaves an instruction that already names an energy level alone
        self.assertNotIn("keep the energy", vf.template_instruction("sparse and quiet, no drums", f3))
        self.assertNotIn("energy", vf.template_instruction("solo piano only", f3, role="contrast"))   # nor a contrast
        self.assertNotIn("building", vf.template_instruction("solo piano only", f, role="contrast"))

    def test_chips_follow_the_clip_and_the_selection(self):
        """Seed chips come from the whole clip's description, edit chips from the selected range, so another range gives
        other chips. Feeling, what is seen and what happens speak about the clip and name no instrument; the Music line
        takes each chip from another part of the analysis. No chip has a comma (the page splits on commas); only the
        Music line may say "big" (read as more energy), and none of it moves the tempo."""
        spec = vf.music_spec(synthetic_low())
        self.assertTrue(2 <= len(vf.clip_chips(spec)) <= vf.CHIP_MAX)                          # no description: colour, mood, energy
        clip = dict(spec, mood_tags=["comic", "startled", "playful"], subject="two cartoon tigers, later a big crowd",
                    setting="a stage: neon club, then a dark alley", activity="two tigers dance, then jump; land in the alley",
                    scenes=[{"start": 0, "end": 12, "label": "tigers dancing", "description": "Two tigers dance on a stage.", "valence": 0.5, "arousal": 0.5},
                            {"start": 12, "end": 30, "label": "jump into the alley", "description": "A frightened tiger leaps into a dark alley.",
                             "valence": -0.4, "arousal": 0.7}],
                    hits=[{"t": 19.3, "event": "Tiger jumps, landing hard", "build_from": 16.3}, {"t": 12.0, "event": "Cut to the alley", "build_from": 9.0}])
        seed = vf.clip_chips(clip)
        groups = {g: [c["text"] for c in seed if c["group"] == g] for g in ("Feeling", "You see", "Story", "Music")}
        self.assertEqual(groups["Feeling"], ["funny", "startled", "playful", "like a cartoon"])
        self.assertEqual(groups["You see"], ["two cartoon tigers", "neon club", "dark alley"])
        self.assertEqual(groups["Story"], ["two tigers dance", "tiger jumps", "land in the alley"])   # a cut is not a story event
        sound, shape, pace, hit = groups["Music"]                                              # four aspects, not four instruments
        self.assertIn(sound, [w for w, _ in vf.MUSIC_SOUNDS["playful"]])
        self.assertIn(shape, ("steady all the way", "big in the middle", "build to the end", "big start and soft end", "ups and downs"))
        self.assertTrue(pace.endswith(" pace")); self.assertEqual(hit, "a hit at 0:19")
        dark = vf.clip_chips(dict(clip, brightness="dark" if clip["brightness"] == "bright" else "bright"))
        self.assertNotEqual(sound, [c["text"] for c in dark if c["group"] == "Music"][0])     # the picture's colour picks the sound
        for t in ("funny", "like a cartoon"):                                                  # plain words still pick the clip's mood
            self.assertEqual(vf.read_preference(t)["family"], "playful")
        early, late = vf.range_chips(clip, 0.0, 6.0), vf.range_chips(clip, 15.0, 22.0)
        self.assertNotEqual([c["text"] for c in early], [c["text"] for c in late])
        self.assertEqual([c["text"] for c in early if c["group"] == "You see"], ["tigers dancing"])
        self.assertEqual([c["text"] for c in late if c["group"] == "You see"], ["jump into the alley"])
        self.assertIn("frightened", [c["text"] for c in late if c["group"] == "Feeling"])     # the scene description's own mood word
        self.assertIn("tiger jumps", [c["text"] for c in late if c["group"] == "Story"])      # the key moment inside the range
        music = lambda chips: [c["text"] for c in chips if c["group"] == "Music"]
        self.assertNotEqual(music(early), music(late)); self.assertIn("a hit on the moment", music(late))
        self.assertFalse(set(music(early) + music(late)) & set(groups["Music"]))            # a part offers other sounds than the seed
        for c in seed + early + late + vf.range_chips(spec, 15.0, 22.0):
            self.assertNotIn(",", c["text"]); self.assertTrue(c["why"]); self.assertIn(c["group"], groups)
            self.assertEqual(vf.read_preference(c["text"])["tempo"], 0)
            if c["group"] != "Music":
                self.assertNotRegex(c["text"], r"\bbig\b"); self.assertEqual(vf.read_preference(c["text"])["instruments"], [])
        self.assertEqual(vf.short_event("Woman gasps, startled by something offscreen"), "woman gasps")
        self.assertEqual(vf.short_event("A big pale rabbit appears"), "large pale rabbit appears")
        self.assertEqual(vf.phases("a stage: neon club, then a dark alley"), ["neon club", "a dark alley"])

    def test_suggestions_give_plain_clues_from_the_clip(self):
        """Without mood words the clip's own mood picks the arrangements; the cards name instruments in everyday words;
        the plan line says what the music does when, with the scene on screen, and the creator's energy words move it."""
        spec = dict(vf.music_spec(synthetic_low()), mood_tags=["ominous", "tense"],
                    scenes=[{"start": 0, "end": 12, "label": "empty street"}, {"start": 12, "end": 30, "label": "chase on the bridge"}])
        cards = server.template_prompt(spec, "for my vlog")
        self.assertEqual([c["style"] for c in cards], [r[0] for r in server.FAMILY_STYLES["tense"]])
        self.assertIn("the clip looks spooky, tense", cards[0]["why"])
        self.assertIn("big drums", cards[0]["instruments"]); self.assertIn("taiko", cards[0]["prompt"])    # the prompt keeps the model's term
        self.assertIn("(empty street)", cards[0]["prompt"]); self.assertIn("(chase on the bridge)", cards[0]["prompt"])
        steps = vf.follow_steps(spec)
        self.assertEqual([x["t"] for x in steps], sorted(x["t"] for x in steps))
        self.assertTrue(steps[0]["text"].endswith("· empty street")); self.assertTrue(any("chase on the bridge" in x["text"] for x in steps))
        self.assertTrue(all(x["text"].split(" · ")[0] in vf.PLAIN_LEVEL.values() for x in steps if not x["text"].startswith("hit:")))
        calm = server.write_prompts({"spec": spec}, "calm and gentle", 30.0)["follow"]
        self.assertNotIn("biggest", " ".join(x["text"] for x in calm))
        self.assertEqual(vf.short_event("Cut to dark, still desolate landscape"), "dark still desolate landscape")

    def test_range_ideas_start_from_the_creators_words(self):
        """Typed words lead all three ideas; the range facts only fit them, and the words' energy moves the level."""
        import unittest.mock as m
        spec = vf.music_spec(synthetic_low()); f = vf.facts_for_range(spec, 15.0, 22.0)
        s = vf.template_edit_suggestions(f, "add a funny tuba, louder")
        self.assertEqual([x["role"] for x in s], ["accent", "contrast", "follow"])
        self.assertTrue(all(x["instruction"].startswith("add a funny tuba, louder, ") and "from your words" in x["why"] for x in s))
        self.assertIn("motion peak", s[0]["instruction"]); self.assertNotIn("cymbal", s[0]["instruction"])   # names an instrument: no extra one
        self.assertIn("full and climactic", s[1]["instruction"])                                              # "louder": the contrast goes up
        self.assertIn("sparse and quiet", vf.template_edit_suggestions(f, "calmer, softer")[1]["instruction"])
        lvl = lambda words: vf.template_edit_suggestions(f, words)[2]["instruction"]
        self.assertNotEqual(lvl("add a funny tuba, louder"), lvl("add a funny tuba"))                        # energy words move the level
        self.assertEqual(len({x["instruction"] for x in s}), 3)
        seen = {}
        def fake(system, tool, content, max_tokens=1024):
            seen["system"], seen["text"] = system, content[0]["text"]
            return {"suggestions": [{"role": r, "instruction": "x", "why": "y"} for r in ("accent", "contrast", "follow")]}
        with m.patch.object(server, "claude", fake), m.patch.object(server, "llm_mode", return_value="cli"):
            server.suggest_edit({"analysis": {"spec": spec, "clip_id": "none"}, "range": [15.0, 22.0], "seed_prompt": "s", "words": "add a funny tuba"})
        self.assertTrue(seen["text"].startswith("THE CREATOR'S WORDS for this range: add a funny tuba\n")); self.assertIn("come first", seen["system"])
        with m.patch.object(server, "claude", fake), m.patch.object(server, "llm_mode", return_value="cli"):
            server.suggest_edit({"analysis": {"spec": spec, "clip_id": "none"}, "range": [15.0, 22.0], "seed_prompt": "s"})
        self.assertNotIn("CREATOR'S WORDS", seen["text"]); self.assertNotIn("come first", seen["system"])     # no words: facts alone, as before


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


class MeasureTest(unittest.TestCase):
    def test_saved_analysis_of_an_older_measurement_is_not_reused(self):
        import hashlib, tempfile
        d = Path(tempfile.mkdtemp(dir=os.environ.get("RISELAB_SCRATCH"))); clip = d / "c.mp4"; clip.write_bytes(b"not really a video")
        digest = hashlib.sha256(clip.read_bytes()).hexdigest()
        try:
            for version, reused in (("m1", False), (vf.MEASURE_VERSION, True)):
                (d / "c.analysis.json").write_text(json.dumps({"clip": "c.mp4", "sha256": digest, "analysis": {"low": {"measure": {"version": version}}, "spec": {}}}))
                self.assertEqual(server.saved_analysis([d], digest) is not None, reused)
            (d / "c.analysis.json").write_text(json.dumps({"clip": "c.mp4", "sha256": digest, "analysis": {"low": {}, "spec": {}}}))   # no version
            self.assertIsNone(server.saved_analysis([d], digest))
        finally:
            shutil.rmtree(d)

    def test_measurement_block_is_one_fixed_format(self):
        low = synthetic_low(); low["measure"] = {"version": vf.MEASURE_VERSION, "fps": 8}
        b = vf.measurement_block(low).splitlines()
        self.assertEqual(b[0], f"MEASUREMENTS (computed by code with the same settings for every clip; version {vf.MEASURE_VERSION})")
        self.assertIn("FIXED logarithmic scale", b[2]); self.assertEqual(b[4], "cuts (s): 12.00"); self.assertEqual(b[5], "motion peaks (s): 19.30")
        self.assertEqual(b[6], "second | motion | brightness | colourfulness"); self.assertEqual(len(b), 7 + 30)
        self.assertEqual(b[7], "  0 | 0.20 | 0.60 | 0.50")

    def test_segments_are_cleaned(self):
        segs = [{"start": 8.5, "end": 11.75, "label": "b"}, {"start": 2.8, "end": 11.75, "label": "a"}, {"start": -1, "end": 2.8, "label": "z"},
                {"start": 20, "end": 40, "label": "late"}, {"start": 5, "end": 5, "label": "empty"}]
        self.assertEqual([(s["label"], s["start"], s["end"]) for s in vf.clean_segments(segs, 25.0)],
                         [("z", 0.0, 2.8), ("a", 2.8, 5.0), ("b", 8.5, 11.75), ("late", 20.0, 25.0)])

    def test_prompt_writer_gets_the_feeling_first_and_the_contact_sheets(self):
        import unittest.mock as m
        spec, seen = vf.music_spec(synthetic_low()), {}
        def fake(system, tool, content, max_tokens=1024):
            seen["system"], seen["content"] = system, content
            return {"suggestions": [{"prompt": f"soft folk, {spec['bpm']} bpm", "why": "w"} for _ in range(3)]}
        server.keep_sheets("abc", 0.5, [(0.0, 9.5, b"jpg1"), (10.0, 19.5, b"jpg2")])
        with m.patch.object(server, "claude", fake), m.patch.object(server, "llm_mode", return_value="cli"):
            out = server.write_prompts({"spec": spec, "clip_id": "abc"}, "sad but hopeful", 20.0)
        self.assertTrue(seen["content"][0]["text"].startswith("THE CREATOR'S FEELING: sad but hopeful"))
        self.assertEqual(sum(c["type"] == "image" for c in seen["content"]), 2); self.assertEqual(out["sheets"], 2)
        self.assertIn("CONTACT SHEETS", seen["system"])
        with m.patch.object(server, "claude", fake), m.patch.object(server, "llm_mode", return_value="cli"):
            server.write_prompts({"spec": spec, "clip_id": "gone"}, "calm", 20.0)       # sheets dropped: still works
        self.assertEqual(sum(c["type"] == "image" for c in seen["content"]), 0)
        self.assertTrue(all("sad but hopeful" in p["prompt"] for p in server.template_prompt(spec, "sad but hopeful")))

    def test_rule_based_prompts_start_from_the_creators_text(self):
        """Without a language model the text still decides: energy and tempo words move the spec, named instruments or
        a genre are the arrangement, a mood picks the arrangements; the video only fits them."""
        spec = vf.music_spec(synthetic_low())
        p = vf.read_preference("Funny loud brass section, not too fast! Big crash at 0:25")
        self.assertEqual((p["energy"], p["tempo"], p["instruments"], p["family"]), (1, -1, ["brass section"], "playful"))
        self.assertEqual(vf.read_preference("calm piano, faster")["energy"], -1)
        self.assertEqual(vf.read_preference("jazz with piano and upright bass")["instruments"], ["piano", "upright bass"])
        p2 = vf.read_preference("solo piano, no drums")                                      # a dropped instrument is avoided, not named
        self.assertEqual((p2["instruments"], p2["avoid"]), (["piano"], ["drums"]))
        self.assertTrue(all("drums" not in x["prompt"].replace("no drums", "") for x in server.template_prompt(vf.music_spec(synthetic_low()), "solo piano, no drums")))
        s = vf.apply_preference(spec, p)
        self.assertEqual(s["bpm"], vf.move_tempo(spec["bpm"], -1)); self.assertLess(s["bpm"], spec["bpm"])
        self.assertTrue(all(l >= 3 for *_, l in s["arc"])); self.assertEqual([a for a, *_ in s["arc"]], [a for a, *_ in spec["arc"]])
        self.assertTrue(all(l <= 3 for *_, l in vf.apply_preference(spec, vf.read_preference("calm and gentle"))["arc"]))
        named = server.template_prompt(spec, "Funny loud brass section, not too fast")
        self.assertTrue(all(x["prompt"].startswith("Funny loud brass section, not too fast, ") for x in named))   # the text is the arrangement
        self.assertTrue(all(f"{s['bpm']} bpm" in x["prompt"] and "brass section" in x["instruments"] for x in named))
        self.assertEqual(len({x["prompt"] for x in named}), 3)
        playful = server.template_prompt(spec, "playful")                                     # a mood picks the arrangements
        self.assertEqual([x["style"] for x in playful], [r[0] for r in server.FAMILY_STYLES["playful"]])
        self.assertTrue(all(", playful, instrumental" in x["prompt"] and x["prompt"].startswith(x["style_text"]) for x in playful))
        self.assertIn("from your words: playful mood", playful[0]["why"])
        self.assertEqual(server.template_script(spec, "more drums, faster", "", "soft folk, 100 bpm, building"),
                         "more drums, faster; soft folk, 120 bpm, building")                  # a C2 change applied to the previous script

    def test_script_fuses_words_feeling_previous_and_the_video(self):
        import unittest.mock as m
        spec, seen = vf.music_spec(synthetic_low()), {}
        def fake(system, tool, content, max_tokens=1024):
            seen["system"], seen["tool"], seen["content"] = system, tool, content
            return {"script": f"warm folk, {spec['bpm']} bpm, building, for a scene of a dog running", "why": "w"}
        server.keep_sheets("cmp", 0.5, [(0.0, 9.5, b"jpg1"), (10.0, 19.5, b"jpg2")])
        req = {"analysis": {"spec": spec, "clip_id": "cmp"}, "words": "add a cello", "feeling": "calm", "previous": "soft folk, 90 bpm", "duration": 20}
        with m.patch.object(server, "claude", fake), m.patch.object(server, "llm_mode", return_value="cli"):
            out = server.compose(req)
        text = seen["content"][0]["text"]
        self.assertTrue(text.startswith("THE CREATOR'S WORDS: add a cello\nTHE CREATOR'S FEELING: calm\nPREVIOUS SCRIPT: soft folk, 90 bpm"))
        self.assertIn("MUSIC SPEC:", text); self.assertEqual(sum(c["type"] == "image" for c in seen["content"]), 2)
        self.assertEqual(seen["tool"]["name"], "write_script"); self.assertIn("PREVIOUS SCRIPT", seen["system"])
        self.assertEqual((out["source"], out["sheets"]), ("llm:cli", 2)); self.assertIn("bpm", out["script"])
        with m.patch.object(server, "claude", fake), m.patch.object(server, "llm_mode", return_value="cli"):
            server.compose(dict(req, previous=""))                                          # a first take: no previous script
        self.assertNotIn("PREVIOUS SCRIPT", seen["content"][0]["text"])
        def broken(*a, **k): raise RuntimeError("Anthropic API 400: credit balance is too low")
        with m.patch.object(server, "claude", broken), m.patch.object(server, "llm_mode", return_value="api"):
            out = server.compose(req)                                                         # the model fails: rule-based script
        self.assertEqual(out["source"], "template"); self.assertIn("credit balance", out["error"])
        self.assertEqual(out["script"], "add a cello; soft folk, 90 bpm")                    # the new words lead, the previous script follows
        with m.patch.object(server, "claude", broken), m.patch.object(server, "llm_mode", return_value="api"):
            out = server.compose(dict(req, previous=""))
        self.assertTrue(out["script"].startswith("add a cello, ") and f"{spec['bpm']} bpm" in out["script"])
        picked = server.compose(dict(req, words="cartoon brass, 108 bpm, full and climactic (upside-down fast fall)", previous=""))
        self.assertNotIn("faster", picked["why"])                                           # scene words in a picked prompt are not requests

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    def test_range_edits_see_the_frames_of_their_range(self):
        import unittest.mock as m
        spec, seen = vf.music_spec(synthetic_low()), {}
        def fake(system, tool, content, max_tokens=1024):
            seen["system"], seen["content"] = system, content
            return {"suggestions": [{"role": "accent", "instruction": "x", "why": "y"}] * 3, "instruction": "lift it up, then hold"}
        server.keep_sheets("tig", 0.5, [], video=SAMPLE.read_bytes(), name="t.mp4")
        step, sheets = server.range_sheets("tig", 2.0, 3.0)
        self.assertEqual(step, vf.SHEET_STEP); self.assertAlmostEqual(sheets[0][0], 1.25)     # one second of context before
        with m.patch.object(server, "claude", fake), m.patch.object(server, "llm_mode", return_value="cli"):
            server.suggest_edit({"analysis": {"spec": spec, "clip_id": "tig"}, "range": [2.0, 3.0], "seed_prompt": "s"})
            self.assertEqual(sum(c["type"] == "image" for c in seen["content"]), 1); self.assertIn("reference, not as the truth", seen["system"])
            server.augment({"analysis": {"spec": spec, "clip_id": "tig"}, "range": [2.0, 3.0], "instruction": "lift it up", "seed_prompt": "s"})
            self.assertEqual(sum(c["type"] == "image" for c in seen["content"]), 1)
            server.augment({"analysis": {"spec": spec, "clip_id": "gone"}, "range": [2.0, 3.0], "instruction": "lift it up", "seed_prompt": "s"})
            self.assertEqual(sum(c["type"] == "image" for c in seen["content"]), 0)          # clip gone: facts only

    def test_sheet_cache_keeps_the_latest_clips(self):
        for i in range(server.SHEETS_KEEP + 2):
            server.keep_sheets(f"k{i}", 0.5, [])
        self.assertNotIn("k0", server.SHEETS); self.assertIn(f"k{server.SHEETS_KEEP + 1}", server.SHEETS)
        self.assertLessEqual(len(server.SHEETS), server.SHEETS_KEEP)

    def test_motion_scale_is_fixed_not_relative(self):
        lowp = vf.low_level(SAMPLE)
        self.assertEqual(lowp["measure"]["motion_ref"], vf.MOTION_REF); self.assertEqual(lowp["measure"]["motion_floor"], vf.MOTION_FLOOR)
        self.assertLess(max(lowp["arousal"]), 1.0)                          # a relative scale would put the busiest second at ~1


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
        a = self.post("/analyze?name=tigers_dancing.mp4&fresh=1", SAMPLE.read_bytes(), "video/mp4")
        self.assertIsNone(a["vlm"]); self.assertEqual(a["spec"]["bpm"], 120); self.assertIn("120 bpm", a["summary"])
        s = self.post("/suggest", json.dumps({"intent": "", "duration": 5, "frames": [], "analysis": {"spec": a["spec"]}}).encode())
        self.assertEqual(s["source"], "template"); self.assertEqual(len(s["suggestions"]), 3)
        self.assertEqual([x["role"] for x in s["suggestions"]], ["typical", "organic", "contrast"])
        self.assertTrue(all("120 bpm" in x["prompt"] and x["style"] for x in s["suggestions"]))   # the shared part is in all three
        self.assertEqual(len({x["prompt"] for x in s["suggestions"]}), 3)
        self.assertTrue(all(x["prompt"].startswith(x["style_text"]) for x in s["suggestions"]))   # the card shows this part
        self.assertTrue(all(2 <= len(x["instruments"]) <= 6 for x in s["suggestions"]))
        k = self.post("/chips", json.dumps({"analysis": {"spec": a["spec"]}}).encode())
        self.assertIsNone(k["range"]); self.assertTrue(k["chips"] and all(x["text"] and x["why"] for x in k["chips"]))
        k2 = self.post("/chips", json.dumps({"analysis": {"spec": a["spec"]}, "range": [3.5, 5.0]}).encode())
        self.assertEqual(k2["range"], [3.5, 5.0]); self.assertTrue(k2["chips"] and all(x["group"] in ("Feeling", "You see", "Story", "Music") for x in k2["chips"]))
        c = self.post("/compose", json.dumps({"analysis": {"spec": a["spec"]}, "words": "playful ukulele", "feeling": "", "duration": 5}).encode())
        self.assertEqual(c["source"], "template"); self.assertTrue(c["script"].startswith("playful ukulele, 120 bpm"))
        picked = s["suggestions"][0]["prompt"]                                               # a picked suggestion already has its tempo
        c = self.post("/compose", json.dumps({"analysis": {"spec": a["spec"]}, "words": picked, "feeling": "calm", "duration": 5}).encode())
        self.assertEqual(c["script"], picked.rstrip("."))
        g = self.post("/augment", json.dumps({"analysis": {"spec": a["spec"]}, "range": [2.5, 4.5], "instruction": "build to a peak", "seed_prompt": "x"}).encode())
        self.assertEqual(g["source"], "template"); self.assertTrue(g["instruction"].startswith("build to a peak; "))
        self.assertIn("into the range", g["instruction"])
        e = self.post("/suggest_edit", json.dumps({"analysis": {"spec": a["spec"]}, "range": [2.5, 4.5], "seed_prompt": "x"}).encode())
        self.assertEqual(e["source"], "template"); self.assertEqual(len(e["suggestions"]), 3)
        self.assertEqual([x["role"] for x in e["suggestions"]], ["accent", "contrast", "follow"]); self.assertIn("peak", e["suggestions"][0]["instruction"])
        # a hum: measured locally, then merged into the spec; the prompts then carry its tempo and key
        wav = server.write_wav(hummed_scale(HumTest.A_MINOR, 100)[None], 22050)
        h = self.post("/analyze_hum", wav, "audio/wav")
        self.assertEqual(h["key"], "A minor"); self.assertAlmostEqual(h["bpm"], 100, delta=3)
        m = self.post("/spec", json.dumps({"spec": a["spec"], "hum": h}).encode())
        self.assertEqual((m["spec"]["bpm"], m["spec"]["bpm_source"], m["spec"]["key"]), (100, "hum", "A minor")); self.assertIn("follow the hum", m["summary"])
        s2 = self.post("/suggest", json.dumps({"intent": "", "duration": 5, "frames": [], "analysis": {"spec": m["spec"]}}).encode())
        self.assertTrue(all("100 bpm" in x["prompt"] and "A minor" in x["prompt"] for x in s2["suggestions"]))

    def test_house_sound_is_soft_and_acoustic(self):
        for sys_prompt in (server.SUGGEST_SYSTEM, server.WRITE_SYSTEM, server.EDIT_SUGGEST_SYSTEM):
            self.assertTrue(sys_prompt.endswith(server.SOUND))
        spec = vf.music_spec(synthetic_low())
        texts = [x["prompt"] for x in server.template_prompt(spec)]
        texts += [x["instruction"] for a, b in ((0, 5), (10, 14), (15, 22)) for x in vf.template_edit_suggestions(vf.facts_for_range(spec, a, b))]
        for t in texts:
            self.assertNotRegex(t.lower(), r"synth|electro|edm|drum machine|distort|riser|\bpads?\b")

    def test_demo_clips_are_listed_and_served(self):
        clips = json.load(urllib.request.urlopen(self.url + "/clips"))["clips"]
        reviewed = ["bbb_glide_to_trap.mp4", "sintel_sunset_to_anger.mp4", "spring_forest_to_dawn.mp4"]
        self.assertEqual(sorted(c["name"] for c in clips), reviewed + ["workshop_person_and_robot.mp4"])
        self.assertTrue(all(c["saved"] for c in clips if c["name"] in reviewed))  # A–C ship reviewed analyses; D is newly supplied
        r = urllib.request.urlopen(self.url + "/clips/" + DEMO.name)
        self.assertEqual(r.headers["Content-Type"], "video/mp4"); self.assertEqual(r.read(), DEMO.read_bytes())
        a = self.post("/analyze?name=x.mp4", DEMO.read_bytes(), "video/mp4")   # the saved analysis comes back, no model call
        saved = json.loads(DEMO.with_name(DEMO.stem + ".analysis.json").read_text())["analysis"]
        self.assertTrue(a["frozen"]); self.assertEqual(a["spec"], saved["spec"])
        self.assertEqual(a["low"]["measure"]["version"], vf.MEASURE_VERSION)
        for bad in ("../server.py", "%2e%2e%2fserver.py", "nope.mp4", "make_tigers.py"):   # only listed videos are served
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(self.url + "/clips/" + bad)
            self.assertEqual(e.exception.code, 404)

    def test_prompts_name_the_scene(self):
        self.assertIn("for a scene of", server.WRITE_SYSTEM); self.assertNotIn("no mention of the video", server.WRITE_SYSTEM)
        spec = dict(vf.music_spec(synthetic_low()), activity="Two tigers dance, then jump.", subject="two cartoon tigers")
        self.assertTrue(all(p["prompt"].endswith(", for a scene of two tigers dance, then jump") for p in server.template_prompt(spec)))
        self.assertIn("two cartoon tigers", server.spec_text(dict(spec, setting="a stage")))

    def test_schemas_ask_for_short_labels(self):
        seg = server.DESCRIBE_TOOL["input_schema"]["properties"]["segments"]["items"]
        self.assertIn("label", seg["required"]); self.assertIn('"label" of 2 to 5 words', server.DESCRIBE_SYSTEM)
        self.assertIn("instruments", server.SUGGEST_TOOL["input_schema"]["properties"]["suggestions"]["items"]["properties"])
        vlm = {"global": {}, "segments": [{"start": 0, "end": 5, "label": "dark misty forest", "description": "x", "valence": 0, "arousal": .3}], "key_moments": []}
        self.assertEqual(vf.music_spec(synthetic_low(), vlm)["scenes"][0]["label"], "dark misty forest")

    def test_style_part_is_the_text_before_the_tempo(self):
        p = "Upright piano, fingerpicked nylon guitar and brushed drums, warm room. 120 bpm, major, high register. A steady groove."
        self.assertEqual(server.style_part(p), "Upright piano, fingerpicked nylon guitar and brushed drums, warm room")
        self.assertEqual(server.style_part("Felt piano duo, warm room, 96 bpm, minor"), "Felt piano duo, warm room")
        self.assertEqual(server.style_part("no tempo here"), ""); self.assertEqual(server.style_part("120 bpm, major"), "")

    def test_a_saved_analysis_is_returned_for_the_same_clip(self):
        import tempfile
        d = Path(tempfile.mkdtemp(dir=os.environ.get("RISELAB_SCRATCH"))); clip = d / "demo.mp4"; shutil.copy(SAMPLE, clip)
        server.Handler.clip_dirs = server.Handler.clip_dirs + [d]
        try:
            with self.assertRaises(urllib.error.HTTPError) as e:     # nothing analysed yet
                self.post("/freeze?name=demo.mp4", b"")
            self.assertEqual(e.exception.code, 409)
            a = self.post("/analyze?name=demo.mp4&fresh=1", clip.read_bytes(), "video/mp4"); self.assertFalse(a["frozen"])
            self.assertEqual(self.post("/freeze?name=demo.mp4", b"")["saved"], "demo.analysis.json")
            b = self.post("/analyze?name=renamed.mp4", clip.read_bytes(), "video/mp4")   # matched by content, not by name
            self.assertTrue(b["frozen"]); self.assertEqual(b["spec"], a["spec"])
            self.assertFalse(self.post("/analyze?name=x&fresh=1", clip.read_bytes(), "video/mp4")["frozen"])
            self.assertTrue(next(c for c in json.load(urllib.request.urlopen(self.url + "/clips"))["clips"] if c["name"] == "demo.mp4")["saved"])
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.post("/freeze?name=../server.py", b"")
            self.assertEqual(e.exception.code, 404)
        finally:
            server.Handler.clip_dirs = [p for p in server.Handler.clip_dirs if p != d]; shutil.rmtree(d)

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
