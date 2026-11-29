"""Local server for the timeline music editor: serves index.html and wraps a music model.

    GET  /health                       -> {"model": name or null, "suggest": bool}
    POST /generate  {prompt, duration} -> WAV (text-to-music)
    POST /edit?prompt=&start=&end=&abrupt=   (body: WAV) -> WAV, the model regenerates [start, end] (inpainting);
        abrupt in [0, 1] (default 0): 0 blends smoothly into the surroundings, 1 cuts in sharply and changes more
    POST /hum?prompt=&follow=   (body: WAV of a hum or recording, already looped to the track length) -> WAV of
        the same length (audio-to-audio); follow in [0, 1] (default 0.5): 0 uses it as a loose hint, 1 stays close
    POST /suggest {intent, duration, frames:[{t, jpeg}]} -> {suggestions:[{prompt, why}]}
        Claude reads frames sampled from the clip and proposes starting prompts.
        Needs ANTHROPIC_API_KEY (ANTHROPIC_BASE_URL is honoured).

Engines (each runs in its own virtual environment, see scripts/):
    .ace/.venv/bin/python server.py                 ACE-Step 1.5, MIT, no login (default)
    .sa3/.venv/bin/python server.py --engine sa3    Stable Audio 3, needs a Hugging Face login with the license accepted
    python server.py --engine stability             Stable Audio 3 on Stability AI's paid API, needs STABILITY_API_KEY
    python server.py --no-music                     no music model: the page keeps its mock synth, /suggest still works
    python server.py --fake                         stand-in model for wiring tests (used by tests/)
"""
import argparse, io, json, os, struct, sys, threading, time, urllib.error, urllib.request, uuid, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

ROOT = Path(__file__).parent


def read_wav(data):
    """16/24/32-bit PCM or 32-bit float WAV -> ((channels, samples) float32, sr). Hosted APIs don't promise a format."""
    pos, raw = 12, None
    while pos + 8 <= len(data) and raw is None:
        cid, n = data[pos:pos + 4], int.from_bytes(data[pos + 4:pos + 8], "little")
        if cid == b"fmt ":
            tag, ch, sr = struct.unpack_from("<HHI", data, pos + 8); bits = struct.unpack_from("<H", data, pos + 22)[0]
            if tag == 0xFFFE: tag = struct.unpack_from("<H", data, pos + 32)[0]  # WAVE_FORMAT_EXTENSIBLE: real tag in the GUID
        elif cid == b"data":
            raw = data[pos + 8:pos + 8 + n]
        pos += 8 + n + (n & 1)
    raw = raw[:len(raw) - len(raw) % (ch * bits // 8)]
    if tag == 3 and bits == 32: x = np.frombuffer(raw, "<f4").astype(np.float32)
    elif tag == 1 and bits == 16: x = np.frombuffer(raw, "<i2") / np.float32(2 ** 15)
    elif tag == 1 and bits == 24:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        x = ((b[:, 0] | b[:, 1] << 8 | b[:, 2] << 16) << 8 >> 8) / np.float32(2 ** 23)
    elif tag == 1 and bits == 32: x = np.frombuffer(raw, "<i4") / np.float32(2 ** 31)
    else: raise ValueError(f"unsupported WAV format (tag {tag}, {bits} bit)")
    return x.astype(np.float32).reshape(-1, ch).T, sr  # (channels, samples), sr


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

    def edit(self, audio, sr, prompt, start, end, abrupt=0.0):
        out = audio.copy(); a, b = int(start * sr), int(end * sr)
        out[:, a:b] = 0.2 * np.random.default_rng(0).standard_normal((out.shape[0], b - a))
        return out, sr

    def from_audio(self, audio, sr, prompt, follow=0.5):
        t = np.arange(audio.shape[1]) / sr
        return follow * audio + 0.2 * np.sin(2 * np.pi * 220 * t), sr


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

    def edit(self, audio, sr, prompt, start, end, abrupt=0.0):  # abrupt: no matching control in this engine
        out = self.m.generate(prompt=prompt, duration=audio.shape[1] / sr,
                              inpaint_audio=(sr, self.torch.from_numpy(audio)),
                              inpaint_mask_start_seconds=start, inpaint_mask_end_seconds=end)
        return out[0].cpu().numpy(), self.sr

    def from_audio(self, audio, sr, prompt, follow=0.5):  # init_noise_level 1 = full noise, ignores the input
        out = self.m.generate(prompt=prompt, duration=audio.shape[1] / sr,
                              init_audio=(sr, self.torch.from_numpy(audio)), init_noise_level=0.9 - 0.3 * follow)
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

    def edit(self, audio, sr, prompt, start, end, abrupt=0.0):
        # abrupt 0 = ACE-Step's defaults (balanced, strength 0.5, ~0.4 s latent blend at the edges);
        # towards 1 the blend shrinks to nothing and the repaint gets less conservative, fully "aggressive" from 0.75
        src = Path(self.tmp.name) / "src.wav"; src.write_bytes(write_wav(audio, sr))
        return self._generate(task_type="repaint", caption=prompt, src_audio=str(src),
                              repainting_start=start, repainting_end=end, chunk_mask_mode="explicit",
                              repaint_latent_crossfade_frames=round(10 * (1 - abrupt)),
                              repaint_mode="aggressive" if abrupt >= 0.75 else "balanced",
                              repaint_strength=0.5 * max(0.0, 1 - abrupt / 0.75))

    def from_audio(self, audio, sr, prompt, follow=0.5):
        # "cover" task: the source's structure guides the new track; audio_cover_strength 1 follows it fully,
        # ACE-Step suggests 0.2 for style only. Short input loops to the model's 10 s minimum, then is cut back.
        n = audio.shape[1]; m = max(n, int(10 * sr))
        src = Path(self.tmp.name) / "hum.wav"; src.write_bytes(write_wav(np.tile(audio, (1, -(-m // n)))[:, :m], sr))
        out, osr = self._generate(task_type="cover", caption=prompt, src_audio=str(src),
                                  audio_cover_strength=0.2 + 0.8 * follow)
        return out[:, :round(n * osr / sr)], osr


class StabilityAPI:
    """Stable Audio 3 on Stability AI's paid API (docs.stability.ai/api-reference/stable-audio): 8 credits
    (US$0.08) per generate or edit; failed calls are not charged. Each call is a job: the POST answers 202 with
    {"id"}, then GET results/{id} answers 202 until it returns the audio. Inpaint input must be 6 to 380 s long."""
    name = "stable-audio-3/api"

    def __init__(self, key, base="https://api.stability.ai"):
        self.key, self.base = key, base.rstrip("/")

    def _open(self, req):
        try:
            return urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Stability API {e.code}: {e.read().decode(errors='replace')[:300]}") from None

    def _call(self, task, fields, audio=None):
        bd = uuid.uuid4().hex
        parts = [f'--{bd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
        if audio is not None:
            parts.append(f'--{bd}\r\nContent-Disposition: form-data; name="audio"; filename="in.wav"\r\n'
                         f'Content-Type: audio/wav\r\n\r\n'.encode() + audio + b"\r\n")
        hdr = {"authorization": f"Bearer {self.key}", "accept": "audio/*"}
        job = self._open(urllib.request.Request(f"{self.base}/v2beta/audio/stable-audio/{task}",
                                                b"".join(parts) + f"--{bd}--\r\n".encode(),
                                                {**hdr, "content-type": f"multipart/form-data; boundary={bd}"}))
        url = f"{self.base}/v2beta/audio/results/{json.loads(job.read())['id']}"
        for _ in range(200):
            r = self._open(urllib.request.Request(url, headers=hdr))
            if r.status == 200: return read_wav(r.read())
            time.sleep(3)
        raise RuntimeError("Stability API: job still running after 10 minutes")

    def generate(self, prompt, duration):
        return self._call("text-to-audio", {"model": "stable-audio-3", "prompt": prompt, "output_format": "wav",
                                            "duration": f"{max(1.0, duration):.2f}"})

    def edit(self, audio, sr, prompt, start, end, abrupt=0.0):  # abrupt: no matching control in this API
        n = audio.shape[1]; src = np.pad(audio, ((0, 0), (0, max(0, int(6 * sr) - n))))  # pad short clips to 6 s
        out, osr = self._call("inpaint", {"model": "stable-audio-3", "prompt": prompt, "output_format": "wav",
                                          "duration": f"{src.shape[1] / sr:.2f}",
                                          "mask_start": f"{start:.2f}", "mask_end": f"{end:.2f}"},
                              write_wav(src, sr))
        return out[:, :round(n * osr / sr)], osr  # drop the padding again

    def from_audio(self, audio, sr, prompt, follow=0.5):
        # strength: 0 returns the input, 1 ignores it; Stability suggests 0.6 to 0.9, so follow maps to 0.9..0.6
        n = audio.shape[1]; m = max(n, int(6 * sr)); src = np.tile(audio, (1, -(-m // n)))[:, :m]  # loop to 6 s
        out, osr = self._call("audio-to-audio", {"model": "stable-audio-3", "prompt": prompt, "output_format": "wav",
                                                 "duration": f"{m / sr:.2f}", "strength": f"{0.9 - 0.3 * follow:.2f}"},
                              write_wav(src, sr))
        return out[:, :round(n * osr / sr)], osr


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
                    audio, sr = self.model.edit(audio, sr, q["prompt"], float(q["start"]), float(q["end"]),
                                                float(q.get("abrupt", 0)))
                elif url.path == "/hum":
                    audio, sr = read_wav(body)
                    audio, sr = self.model.from_audio(audio, sr, q["prompt"], float(q.get("follow", 0.5)))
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
    ap.add_argument("--engine", choices=["ace", "sa3", "stability"], default="ace",
                    help="music model: ACE-Step 1.5, Stable Audio 3 (local), or Stable Audio 3 on Stability AI's paid API")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--no-music", action="store_true", help="skip the music model; page keeps its mock synth")
    ap.add_argument("--device", default=None, help="cuda | mps | cpu (default: auto)")
    a = ap.parse_args()
    try:
        Handler.model = (None if a.no_music else Fake() if a.fake
                         else AceStep() if a.engine == "ace"
                         else StabilityAPI(os.environ.get("STABILITY_API_KEY") or sys.exit(
                             "set STABILITY_API_KEY first: https://platform.stability.ai/dashboard/api-keys"))
                         if a.engine == "stability" else StableAudio3(a.model, a.device))
    except Exception as e:
        if type(e).__name__ != "GatedRepoError":
            raise
        raise SystemExit("Hugging Face access missing: accept the license on the model page and run "
                         ".sa3/.venv/bin/hf auth login, or use the default engine (ACE-Step, no login).")
    print(f"{Handler.model.name if Handler.model else 'no music model'} ready at http://localhost:{a.port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
