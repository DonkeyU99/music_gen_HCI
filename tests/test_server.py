"""Wiring tests for server.py that need no model and no network.

    python -m unittest discover -s tests -v        (needs numpy)
"""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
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
        self.assertIn(b"Timeline Music Editor", urllib.request.urlopen(self.url + "/").read())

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


if __name__ == "__main__":
    unittest.main()
