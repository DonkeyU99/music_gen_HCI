"""Local server for the timeline music editor: serves index.html and wraps a music model.

    GET  /health                       -> {"model": name or null, "suggest": bool}
    POST /generate  {prompt, duration} -> WAV (text-to-music)
    POST /edit?prompt=&start=&end=     (body: WAV) -> WAV, the model regenerates [start, end] (inpainting)
    POST /suggest {intent, duration, frames:[{t, jpeg}]} -> {suggestions:[{prompt, why}]}
        Claude reads frames sampled from the clip and proposes starting prompts.
        Needs ANTHROPIC_API_KEY (ANTHROPIC_BASE_URL is honoured).

Engines (each runs in its own virtual environment, see scripts/):
    .ace/.venv/bin/python server.py                 ACE-Step 1.5, MIT, no login (default)
    .sa3/.venv/bin/python server.py --engine sa3    Stable Audio 3, needs a Hugging Face login with the license accepted
    python server.py --no-music                     no music model: the page keeps its mock synth, /suggest still works
    python server.py --fake                         stand-in model for wiring tests (used by tests/)
"""
import argparse, io, json, os, threading, urllib.error, urllib.request, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

ROOT = Path(__file__).parent


def read_wav(data):
    with wave.open(io.BytesIO(data)) as w:
        assert w.getsampwidth() == 2, "expected 16-bit PCM"
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
        return x.reshape(-1, w.getnchannels()).T, w.getframerate()  # (channels, samples), sr


def write_wav(x, sr):
    x = np.atleast_2d(np.clip(x, -1, 1))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(x.shape[0]); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((x.T * 32767).astype("<i2").tobytes())
    return buf.getvalue()


class Fake:
    """Stand-in that only proves the page <-> server path: a tone for generate, noise in the mask for edit."""
    name = "fake"

    def generate(self, prompt, duration):
        sr = 44100; t = np.arange(int(duration * sr)) / sr
        return 0.2 * np.sin(2 * np.pi * 220 * t)[None], sr

    def edit(self, audio, sr, prompt, start, end):
        out = audio.copy(); a, b = int(start * sr), int(end * sr)
        out[:, a:b] = 0.2 * np.random.default_rng(0).standard_normal((out.shape[0], b - a))
        return out, sr


class StableAudio3:
    """Stable Audio 3 (github.com/Stability-AI/stable-audio-3). generate() returns [batch, channels, samples]
    in [-1, 1] at model.model.sample_rate; inpaint_audio is a (sample_rate, [channels, samples] tensor) tuple."""

    def __init__(self, model, device=None):
        import torch
        from stable_audio_3 import StableAudioModel
        self.torch, self.name = torch, f"stable-audio-3/{model}"
        self.m = StableAudioModel.from_pretrained(model, device=device)
        self.sr = self.m.model.sample_rate

    def generate(self, prompt, duration):
        return self.m.generate(prompt=prompt, duration=duration)[0].cpu().numpy(), self.sr

    def edit(self, audio, sr, prompt, start, end):
        out = self.m.generate(prompt=prompt, duration=audio.shape[1] / sr,
                              inpaint_audio=(sr, self.torch.from_numpy(audio)),
                              inpaint_mask_start_seconds=start, inpaint_mask_end_seconds=end)
        return out[0].cpu().numpy(), self.sr


class AceStep:
    """ACE-Step 1.5 (github.com/ACE-Step/ACE-Step-1.5), turbo DiT, instrumental, no language model.
    generate_music() returns audios[i]["tensor"] as [channels, samples] float32 and ["sample_rate"]."""
    name = "ace-step-1.5/turbo"

    def __init__(self):
        import sys, tempfile
        root = ROOT / ".ace"; sys.path.insert(0, str(root))
        from acestep.handler import AceStepHandler
        from acestep.llm_inference import LLMHandler
        from acestep.inference import GenerationParams, GenerationConfig, generate_music
        from acestep.model_downloader import ensure_main_model
        ok, msg = ensure_main_model(root / "checkpoints")  # downloads ~10 GB on first run
        if not ok: raise RuntimeError(msg)
        self.dit, self.llm = AceStepHandler(), LLMHandler()  # the language model stays uninitialised: thinking=False
        msg, ok = self.dit.initialize_service(project_root=str(root), config_path="acestep-v15-turbo",
                                              device="auto", offload_to_cpu=False)
        if not ok: raise RuntimeError(msg)
        self.P, self.C, self.run = GenerationParams, GenerationConfig, generate_music
        self.tmp = tempfile.TemporaryDirectory()

    def _generate(self, **kw):
        params = self.P(thinking=False, instrumental=True, lyrics="[Instrumental]", inference_steps=8, shift=3.0, **kw)
        res = self.run(self.dit, self.llm, params, self.C(batch_size=1), save_dir=self.tmp.name)
        if not res.success: raise RuntimeError(res.error)
        a = res.audios[0]; return a["tensor"].numpy(), a["sample_rate"]

    def generate(self, prompt, duration):  # the model's minimum length is 10 s; the page trims to the clip
        return self._generate(task_type="text2music", caption=prompt, duration=max(10.0, duration))

    def edit(self, audio, sr, prompt, start, end):
        src = Path(self.tmp.name) / "src.wav"; src.write_bytes(write_wav(audio, sr))
        return self._generate(task_type="repaint", caption=prompt, src_audio=str(src),
                              repainting_start=start, repainting_end=end, chunk_mask_mode="explicit")


LOCK = threading.Lock()  # one generation at a time

SUGGEST_MODEL = "claude-sonnet-5-5"
SUGGEST_SYSTEM = """You help non-musician short-form video creators write the first text prompt for a text-to-music model.
You get the creator's rough intent (it may be empty) and frames sampled evenly from their clip, each with a timestamp.
Propose 3 alternative prompts that differ in a meaningful way (for example mood, energy arc or instrumentation), so the creator can choose.
Each prompt: instrumental, at most 40 words, naming genre, mood, tempo in bpm, key instruments and how the energy moves over time, matched to what the frames show.
No artist names, no lyrics, no mention of the video itself.
For each, give a one-sentence "why" that points at what you saw (cite timestamps) and at the creator's intent.
If the intent conflicts with the visuals, follow the intent and say so. If there are no frames, rely on the intent alone and say so."""
SUGGEST_TOOL = {
    "name": "propose_prompts", "description": "Return the alternative music prompts.",
    "input_schema": {"type": "object", "required": ["suggestions"], "properties": {"suggestions": {
        "type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "object", "required": ["prompt", "why"],
        "properties": {"prompt": {"type": "string"}, "why": {"type": "string"}}}}}}}


def suggest(req):
    key, base = os.environ.get("ANTHROPIC_API_KEY"), os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
    frames = req.get("frames", [])
    content = [{"type": "text", "text": f"Creator's rough intent: {req.get('intent') or '(none given)'}\n"
                f"Clip length: {float(req['duration']):.0f} s. {len(frames)} frame(s) follow."}]
    for f in frames:
        content += [{"type": "text", "text": f"Frame at {float(f['t']):.1f} s"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": f["jpeg"]}}]
    body = {"model": SUGGEST_MODEL, "max_tokens": 1024, "system": SUGGEST_SYSTEM, "tools": [SUGGEST_TOOL],
            "tool_choice": {"type": "tool", "name": "propose_prompts"}, "messages": [{"role": "user", "content": content}]}
    headers = {"content-type": "application/json", "anthropic-version": "2023-06-01", **({"x-api-key": key} if key else {})}
    r = urllib.request.Request(base.rstrip("/") + "/v1/messages", json.dumps(body).encode(), headers)
    try:
        resp = json.load(urllib.request.urlopen(r, timeout=120))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Anthropic API {e.code}: {e.read().decode()[:300]}") from None
    return next(b["input"] for b in resp["content"] if b["type"] == "tool_use")


class Handler(BaseHTTPRequestHandler):
    model = None

    def send(self, code, body, ctype, **headers):
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in headers.items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            self.send(200, json.dumps({"model": self.model and self.model.name,
                                       "suggest": bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_BASE_URL"))}).encode(),
                      "application/json")
        elif path in ("/", "/index.html"):
            self.send(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
        else:
            self.send(404, b"not found", "text/plain")

    def do_POST(self):
        url = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(url.query).items()}
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            if url.path == "/suggest":
                return self.send(200, json.dumps(suggest(json.loads(body))).encode(), "application/json")
            if self.model is None:
                return self.send(404, b"no music model loaded (started with --no-music)", "text/plain")
            with LOCK:
                if url.path == "/generate":
                    req = json.loads(body)
                    audio, sr = self.model.generate(req["prompt"], float(req["duration"]))
                elif url.path == "/edit":
                    audio, sr = read_wav(body)
                    audio, sr = self.model.edit(audio, sr, q["prompt"], float(q["start"]), float(q["end"]))
                else:
                    return self.send(404, b"not found", "text/plain")
            self.send(200, write_wav(audio, sr), "audio/wav", **{"X-Model": self.model.name})
        except Exception as e:  # surface the reason in the page instead of a bare 500
            self.send(500, str(e).encode(), "text/plain")

    def log_message(self, fmt, *args):
        print(self.address_string(), fmt % args)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="small-music", help="Stable Audio 3 variant (--engine sa3 only)")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--engine", choices=["ace", "sa3"], default="ace", help="music model: ACE-Step 1.5 or Stable Audio 3")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--no-music", action="store_true", help="skip the music model; page keeps its mock synth")
    ap.add_argument("--device", default=None, help="cuda | mps | cpu (default: auto)")
    a = ap.parse_args()
    try:
        Handler.model = (None if a.no_music else Fake() if a.fake
                         else AceStep() if a.engine == "ace" else StableAudio3(a.model, a.device))
    except Exception as e:
        if type(e).__name__ != "GatedRepoError":
            raise
        raise SystemExit("Hugging Face access missing: accept the license on the model page and run "
                         ".sa3/.venv/bin/hf auth login, or use the default engine (ACE-Step, no login).")
    print(f"{Handler.model.name if Handler.model else 'no music model'} ready at http://localhost:{a.port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
