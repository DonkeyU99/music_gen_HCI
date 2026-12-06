"""Tests for the changes made after formative study 1 (docs/formative_results_1.md). No network, no model.

    python -m unittest tests.test_formative_1 -v

The requests below are the ones participants typed or described (results PDF, pp. 1, 4–5). The page tests run the
page's own functions in QuickJS (pip install quickjs; skipped without it).
"""
import json
import os
import re
import sys
import threading
import unittest
import unittest.mock as m
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("MUSIC_GEN_LLM", "none")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import edit_requests as er  # noqa: E402
import server  # noqa: E402

try:
    import quickjs
except ImportError:
    quickjs = None

PAGE = (ROOT / "index.html").read_text()


def kinds(r):
    return ([n["kind"] for n in r["cannot"]], [n["kind"] for n in r["whole"]])


class ClassifyTest(unittest.TestCase):
    def test_requests_from_the_study(self):
        cases = {   # what people asked for (finding 1) -> (cannot, whole-track)
            "120Hz 부스트 해줘": (["mixing"], []),
            "여기서 비명 소리 넣어줘": (["voice"], []),
            "효과음처럼 반응하게": (["sfx"], []),
            "이 부분 무음으로": (["silence"], []),
            "발걸음에 박자 맞춰줘": (["sync"], []),
            "템포를 더 빠르게": ([], ["tempo"]),
            "change the key to minor": ([], ["key"]),
            "add a scream here": (["voice"], []),
            "more tense, add drums": ([], []),                       # an ordinary musical request: no note
            "챙 소리 하나 추가": ([], []),                              # a hit is music: the model can try
            "comedic big band with a really big horn": ([], []),
        }
        for text, want in cases.items():
            self.assertEqual(kinds(er.classify(text)), want, text)

    def test_messages_in_both_languages(self):
        r = er.classify("비명 소리, 더 빠르게"); self.assertTrue(r["korean"])
        for note in r["cannot"] + r["whole"]:
            self.assertTrue(note["en"] and note["ko"] and note["instead"])
            self.assertTrue(er.has_korean(note["ko"])); self.assertFalse(er.has_korean(note["en"]))

    def test_gloss(self):
        self.assertEqual(er.gloss("0-5초 잔잔하게, 5-12초 장난스럽게"), "0-5 s calm, 5-12 s playful")
        self.assertEqual(er.gloss("드럼 빼고 피아노로"), "no drums piano")
        self.assertEqual(er.gloss("playful, bouncy"), "playful, bouncy")
        self.assertFalse(er.has_korean(er.gloss("장난스러운 분위기, 예상치 못한 반전, 무성영화, 슬랩스틱 코미디, 찰리 채플린, 톰과 제리.")))


class ServerTest(unittest.TestCase):
    def setUp(self):
        server.ENGLISH_CACHE.clear()

    def test_korean_reaches_the_model_in_english(self):
        self.assertEqual(server.to_english("playful"), "playful")
        with m.patch.object(server, "claude", lambda *a, **k: {"english": "playful, slapstick comedy"}), \
             m.patch.object(server, "llm_mode", return_value="cli"):
            self.assertEqual(server.to_english("장난스럽게, 슬랩스틱 코미디"), "playful, slapstick comedy")
        def broken(*a, **k): raise RuntimeError("no credit")
        with m.patch.object(server, "claude", broken), m.patch.object(server, "llm_mode", return_value="api"):
            self.assertEqual(server.to_english("0-5초 잔잔하게"), "0-5 s calm")              # the glossary
        for system in (server.SUGGEST_SYSTEM, server.WRITE_SYSTEM, server.COMPOSE_SYSTEM, server.EDIT_SUGGEST_SYSTEM, server.AUGMENT_SYSTEM):
            self.assertIn(server.ENGLISH, system)

    def test_an_edit_keeps_only_the_seeds_style(self):
        """The edit prompt used to carry the whole seed: "loud horns ... soft dynamics ... from 16 s"."""
        seed = ("Legato strings, warm cello and felt piano, soft dynamics, 98 bpm, soft and laid back from 0 s over the dark "
                "forest, driving and building from 19 s as the cloud rolls in, for a scene of a child with a torch.")
        style = server.edit_style(seed)
        self.assertEqual(style, "Legato strings, warm cello and felt piano, 98 bpm")
        self.assertIsNone(server.WHOLE_TRACK_WORDS.search(style))
        spec = {"arc": [[0.0, 25.0, 3]], "hits": [], "sections": [[0.0, 25.0]], "bpm": 98, "mode": "open", "valence": 0, "arousal": .5}
        with m.patch.object(server.vf, "facts_for_range", return_value={}), m.patch.object(server.vf, "template_instruction", return_value="x"):
            out = server.augment({"analysis": {"spec": spec}, "range": [19, 23], "instruction": "loud horns", "seed_prompt": seed})
        self.assertEqual(out["style"], style)                                                # rule-based fallback
        fake = lambda *a, **k: {"instruction": "loud horns, at 1 s", "used_facts": [], "why": "", "style": "strings, French horn, 98 bpm, soft dynamics"}
        with m.patch.object(server, "claude", fake), m.patch.object(server, "llm_mode", return_value="cli"), \
             m.patch.object(server.vf, "facts_for_range", return_value={"start": 19, "end": 23, "level_in": 3, "level_out": 3, "hits": [], "cuts": []}), \
             m.patch.object(server, "fact_lines", return_value=""), m.patch.object(server, "range_frames", return_value=[]):
            out = server.augment({"analysis": {"spec": spec}, "range": [19, 23], "instruction": "loud horns", "seed_prompt": seed})
        self.assertEqual(out["style"], style)                                                # still says "dynamics": replaced


class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.Handler.model = server.Fake()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.url = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def post(self, path, obj):
        return urllib.request.urlopen(urllib.request.Request(self.url + path, json.dumps(obj).encode(), {"Content-Type": "application/json"}), timeout=10)

    def test_classify_edit(self):
        self.assertEqual(kinds(json.load(self.post("/classify_edit", {"instruction": "비명 소리랑 효과음, 템포 빠르게"}))), (["voice", "sfx"], ["tempo"]))

    def test_generate_gets_english(self):
        seen = []
        class Rec(server.Fake):
            def generate(self, prompt, duration):
                seen.append(prompt); return super().generate(prompt, duration)
        old, server.Handler.model = server.Handler.model, Rec()
        try:
            with m.patch.object(server, "llm_mode", return_value=None):
                self.post("/generate", {"prompt": "잔잔하게 피아노", "duration": 1}).read()
        finally:
            server.Handler.model = old
        self.assertEqual(seen, ["calm piano"])


def cut(name, kind="function"):
    """The source of one top-level function or const from the page."""
    if kind == "function":
        mm = re.search(rf"^(async )?function {name}\([^\n]*}}\s*$", PAGE, re.M) or re.search(rf"^(async )?function {name}\(.*?^}}", PAGE, re.S | re.M)
    else:
        mm = re.search(rf"^const {name} = .*?;[ \t]*(//[^\n]*)?$", PAGE, re.S | re.M)
    assert mm, name
    return mm.group(0)


@unittest.skipUnless(quickjs, "quickjs not installed")
class PageLogicTest(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval("\n".join(["const S = {versions: []}; const DOM = {change: {value: '50'}, instr: {value: ''}}; const $ = id => DOM[id];",
                                *[cut(n, "const") for n in ("KO", "CHECKS", "FILLER", "wordSet", "overlaps", "repeats", "chainOf", "CHANGE_HINT")],
                                cut("similar"), cut("changeHintReason")]))
        self.js.eval("""S.versions = [{id: 'v1', kind: 'generate'}, {id: 'v2', kind: 'edit', parent: 0, range: [10, 15], prompt: 'add a scream here'},
                                      {id: 'v3', kind: 'edit', parent: 1, range: [11, 16], prompt: 'add a scream'}]; S.sel = [10, 15];""")

    def test_repeated_requests(self):
        ids = lambda text, a, b: self.js.eval(f"repeats(S.versions[2], [{a}, {b}], {text!r}).map(x => x.id).join(',')")
        self.assertEqual(ids("scream here please", 10, 15), "v2,v3")
        self.assertEqual(ids("scream here please", 20, 25), "")                         # another part
        self.assertEqual(ids("calmer strings", 10, 15), "")                              # other words
        self.assertEqual(ids("add drums here", 10, 15), "")                              # only filler words shared
        self.js.eval("S.versions[1].prompt = '챙 소리 추가'")
        self.assertEqual(ids("챙 소리 넣어줘", 10, 15), "v2")
        self.js.eval("S.versions[1].prompt = '지팡이 내려칠때, 잘 어울리게 하기.'")
        self.assertEqual(ids("지팡이 내려칠때, 잘 어울리게 하기.", 10, 15), "v2")      # the same words again
        self.assertEqual(ids("토끼 나올때 잘 어울리게 하기", 10, 15), "")             # only generic words shared

    def test_when_how_much_to_change_glows(self):
        reason = lambda: self.js.eval("String(changeHintReason(S.versions[1]))")
        self.js.eval("S.versions[1].prompt = 'creepy tiptoe'")
        self.assertEqual(reason(), "null")                                               # not rated yet
        self.js.eval("S.versions[1].rating = 2"); self.assertEqual(reason(), "rating")
        self.js.eval("DOM.change.value = '80'"); self.assertEqual(reason(), "null")      # already high
        self.js.eval("DOM.change.value = '50'; S.versions[1].rating = 4"); self.assertEqual(reason(), "null")
        self.js.eval("DOM.instr.value = 'more creepy tiptoe please'"); self.assertEqual(reason(), "repeat")
        self.js.eval("DOM.instr.value = ''; S.versions[1].rating = 1; CHECKS['creepy tiptoe'] = {cannot: [{kind: 'voice'}]}")
        self.assertEqual(reason(), "null")                                               # more change cannot help


class PageTest(unittest.TestCase):
    def test_page_uses_the_route_and_logs(self):
        for s in ("/classify_edit", "edit_rating", "change_hint", "audio_stall", "compare_switch", 'id="changeBox"', "style: g && g.style"):
            self.assertIn(s, PAGE)

    def test_how_much_to_change_comes_before_the_instruction(self):           # P24 saw the slider too late
        self.assertLess(PAGE.index('id="change"'), PAGE.index('id="instr"'))


if __name__ == "__main__":
    unittest.main()
