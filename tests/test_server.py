"""Wiring tests for server.py that need no model and no network.

    python -m unittest discover -s tests -v        (needs numpy)
"""
import json
import re
import struct
import sys
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.Handler.model = server.Fake()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.url = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def post(self, path, data, ctype="application/json"):
        req = urllib.request.Request(self.url + path, data, {"Content-Type": ctype})
        return urllib.request.urlopen(req, timeout=10)

    def test_health_names_the_model(self):
        info = json.load(urllib.request.urlopen(self.url + "/health"))
        self.assertEqual(info["model"], "fake")

    def test_page_is_served(self):
        self.assertIn(b"<title>Music Studio</title>", urllib.request.urlopen(self.url + "/").read())

    def test_generate_returns_a_wav_of_the_requested_length(self):
        r = self.post("/generate", json.dumps({"prompt": "x", "duration": 2}).encode())
        audio, sr = server.read_wav(r.read())
        self.assertEqual(audio.shape[1], 2 * sr)
        self.assertEqual(r.headers["X-Model"], "fake")

    def test_edit_changes_only_the_selected_range(self):
        base = (0.2 * np.sin(np.arange(4 * 44100) / 20))[None].astype(np.float32)
        r = self.post("/edit?prompt=x&start=1&end=2", server.write_wav(base, 44100), "audio/wav")
        out, sr = server.read_wav(r.read())
        a, b = sr, 2 * sr
        np.testing.assert_allclose(out[:, :a], base[:, :a], atol=1e-3)      # before: unchanged
        np.testing.assert_allclose(out[:, b:], base[:, b:], atol=1e-3)      # after: unchanged
        self.assertGreater(np.abs(out[:, a:b] - base[:, a:b]).max(), 0.1)   # inside: regenerated

    def test_edit_accepts_the_abrupt_setting(self):
        base = (0.2 * np.sin(np.arange(2 * 44100) / 20))[None].astype(np.float32)
        for q in ("", "&abrupt=0", "&abrupt=1"):
            r = self.post("/edit?prompt=x&start=0.5&end=1" + q, server.write_wav(base, 44100), "audio/wav")
            self.assertEqual(r.status, 200)

    def test_edit_passes_the_change_setting_to_the_model(self):  # Fake: change 0 keeps the range, 1 replaces it
        base = (0.2 * np.sin(np.arange(2 * 44100) / 20))[None].astype(np.float32)
        same, _ = server.read_wav(self.post("/edit?prompt=x&start=0.5&end=1&change=0", server.write_wav(base, 44100), "audio/wav").read())
        new, _ = server.read_wav(self.post("/edit?prompt=x&start=0.5&end=1&change=1", server.write_wav(base, 44100), "audio/wav").read())
        np.testing.assert_allclose(same, base, atol=1e-3)
        self.assertGreater(np.abs(new - base).max(), 0.1)

    def test_hum_returns_music_of_the_same_length(self):
        hum = (0.3 * np.sin(np.arange(3 * 44100) / 30))[None].astype(np.float32)
        r = self.post("/hum?prompt=x&follow=0.7", server.write_wav(hum, 44100), "audio/wav")
        out, sr = server.read_wav(r.read())
        self.assertEqual(out.shape[1], 3 * sr)

    def test_no_music_model_answers_404_but_health_still_works(self):
        server.Handler.model = None
        try:
            info = json.load(urllib.request.urlopen(self.url + "/health"))
            self.assertIsNone(info["model"])
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.post("/generate", json.dumps({"prompt": "x", "duration": 1}).encode())
            self.assertEqual(e.exception.code, 404)
        finally:
            server.Handler.model = server.Fake()

    def test_wav_roundtrip(self):
        x = (np.random.default_rng(0).uniform(-0.5, 0.5, (2, 1000))).astype(np.float32)
        y, sr = server.read_wav(server.write_wav(x, 48000))
        self.assertEqual(sr, 48000)
        np.testing.assert_allclose(y, x, atol=1e-3)

    def test_read_wav_handles_float_and_24_bit(self):
        x = np.random.default_rng(1).uniform(-0.9, 0.9, (2, 500)).astype(np.float32)
        y, sr = server.read_wav(float_wav(x, 44100))
        self.assertEqual(sr, 44100); np.testing.assert_array_equal(y, x)
        i = np.round(x.T.reshape(-1) * 2 ** 23).astype("<i4")
        pcm24 = np.stack([i & 255, i >> 8 & 255, i >> 16 & 255], 1).astype(np.uint8).tobytes()
        y, _ = server.read_wav(riff(1, 2, 44100, 24, pcm24))
        np.testing.assert_allclose(y, x, atol=1e-6)


def riff(tag, ch, sr, bits, raw):
    fmt = struct.pack("<HHIIHH", tag, ch, sr, sr * ch * bits // 8, ch * bits // 8, bits)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(raw)) + raw
    return b"RIFF" + struct.pack("<I", len(body)) + body


def float_wav(x, sr):  # what a hosted API may send back: 32-bit float, stereo
    return riff(3, x.shape[0], sr, 32, x.T.astype("<f4").tobytes())


class StubStability(BaseHTTPRequestHandler):
    """Stands in for api.stability.ai: POST -> 202 {"id"}, first poll -> 202, second poll -> float WAV."""
    posts, polls, fail = [], 0, None

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        fields = dict(re.findall(rb'name="(\w+)"\r\n\r\n([^\r]*)\r\n', body))
        StubStability.posts.append((self.path, self.headers["authorization"], fields, body))
        if self.fail: return self.reply(self.fail, b'{"name": "payment_required", "errors": ["no credits"]}')
        self.reply(202, b'{"id": "job1"}')

    def do_GET(self):
        StubStability.polls += 1
        if StubStability.polls % 2: return self.reply(202, b'{"status": "in-progress"}')
        secs = float(self.posts[-1][2][b"duration"])
        self.reply(200, float_wav(0.1 * np.ones((2, round(secs * 44100)), np.float32), 44100), "audio/wav")

    def reply(self, code, body, ctype="application/json"):
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def log_message(self, *a): pass


class StabilityAPITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), StubStability)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.api = server.StabilityAPI("test-key", f"http://127.0.0.1:{cls.httpd.server_address[1]}")

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        StubStability.posts.clear(); StubStability.polls = 0; StubStability.fail = None
        p = mock.patch.object(server.time, "sleep"); p.start(); self.addCleanup(p.stop)  # don't wait between polls

    def test_generate_posts_the_job_and_polls_until_the_audio_is_ready(self):
        audio, sr = self.api.generate("calm piano", 2)
        path, auth, fields, _ = StubStability.posts[0]
        self.assertEqual(path, "/v2beta/audio/stable-audio/text-to-audio")
        self.assertEqual(auth, "Bearer test-key")
        self.assertEqual((fields[b"model"], fields[b"output_format"]), (b"stable-audio-3", b"wav"))
        self.assertEqual(StubStability.polls, 2)
        self.assertEqual(fields[b"duration"], b"10.00")    # asks for more than the clip: the model fades out at its end
        self.assertEqual((audio.shape, sr), ((2, 2 * 44100), 44100))

    def test_edit_sends_the_range_with_context_and_maps_change_to_strength(self):
        sr = 44100; base = np.arange(20 * sr, dtype=np.float32)[None] % 100 / 1000
        for change, strength in ((0, b"0.60"), (1, b"0.90")):
            StubStability.posts.clear()
            audio, out_sr = self.api.edit(base, sr, "calmer", 8, 12, change=change)
            path, _, fields, body = StubStability.posts[0]
            self.assertEqual(path, "/v2beta/audio/stable-audio/audio-to-audio")
            self.assertEqual((fields[b"strength"], fields[b"duration"]), (strength, b"6.00"))  # 4 s range + 1 s each side
            sent, _ = server.read_wav(body[body.index(b"RIFF"):])
            np.testing.assert_allclose(sent[0], base[0, 7 * sr:13 * sr], atol=1e-3)  # 7..13 s of the track
            self.assertEqual((audio.shape, out_sr), (base.shape, sr))
            np.testing.assert_allclose(audio[0, 7 * sr:13 * sr], 0.1, atol=1e-3)  # the model's piece, back in place
            np.testing.assert_array_equal(audio[0, :7 * sr], base[0, :7 * sr])     # the rest untouched

    def test_edit_pads_clips_shorter_than_6_s_and_trims_back(self):
        audio, sr = self.api.edit(np.zeros((1, 4 * 44100), np.float32), 44100, "drums", 1, 2.5)
        path, _, fields, body = StubStability.posts[0]
        self.assertEqual(path, "/v2beta/audio/stable-audio/audio-to-audio")
        self.assertEqual(fields[b"duration"], b"6.00")
        sent, _ = server.read_wav(body[body.index(b"RIFF"):])
        self.assertEqual(sent.shape[1], 6 * 44100)
        self.assertEqual(audio.shape[1], 4 * 44100)

    def test_audio_to_audio_loops_short_hums_to_6_s_and_trims_back(self):
        hum = np.arange(4 * 44100, dtype=np.float32)[None] % 100 / 1000
        audio, sr = self.api.from_audio(hum, 44100, "brass", follow=1.0)
        path, _, fields, body = StubStability.posts[0]
        self.assertEqual(path, "/v2beta/audio/stable-audio/audio-to-audio")
        self.assertEqual((fields[b"strength"], fields[b"duration"]), (b"0.60", b"6.00"))
        sent, _ = server.read_wav(body[body.index(b"RIFF"):])
        np.testing.assert_allclose(sent[0, 4 * 44100:], hum[0, :2 * 44100], atol=1e-3)  # looped, not silence
        self.assertEqual(audio.shape[1], 4 * 44100)

    def test_api_errors_reach_the_page(self):
        StubStability.fail = 402
        with self.assertRaisesRegex(RuntimeError, "Stability API 402: .*no credits"):
            self.api.generate("x", 2)


if __name__ == "__main__":
    unittest.main()
