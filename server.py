"""Local server for the timeline music editor: serves index.html and wraps a music model.

    GET  /health                       -> {"model": name or null, "suggest": bool}
    GET  /clips                        -> {clips: [{name, size, saved}]}  demo videos in samples/demo/ and --clips folders
    GET  /clips/<name>                 -> that video file (only files in the list are served)
    POST /freeze?name=<clip>           -> save that clip's latest analysis as <clip>.analysis.json next to it; from then
        on /analyze returns it for the same file (matched by sha256), so every session sees the same analysis
    POST /generate  {prompt, duration} -> WAV (text-to-music)
    POST /edit?prompt=&start=&end=&abrupt=&change=   (body: WAV) -> WAV, the model regenerates [start, end]
        (inpainting; audio-to-audio on the range for the Stability API); abrupt in [0, 1] (default 0): 0 blends
        smoothly into the surroundings, 1 cuts in sharply; change in [0, 1] (default 0.5): how far the range may
        move from the original (Stability API: strength 0.6..0.9; the mock and Fake also use it)
    POST /hum?prompt=&follow=   (body: WAV of a hum or recording, already looped to the track length) -> WAV of
        the same length (audio-to-audio); follow in [0, 1] (default 0.5): 0 uses it as a loose hint, 1 stays close
    POST /analyze   (body: the video file)  -> {low, vlm, spec, summary}   see docs/video_to_prompt.md
        Stage A (numpy) + B (Claude vision, if a key is set) + C (rules) once per clip.
    POST /suggest {intent, duration, analysis?, frames?:[{t, jpeg}]} -> {suggestions:[{prompt, why, style, role}]}
        With `analysis`, Claude words the music spec (stage D); without, the older frames-only path.
        Without a language model it returns three template prompts built from the spec.
    POST /compose {analysis, words, feeling, previous?, duration} -> {script, why, source}
        At every Generate: the creator's words and feeling (and, for another whole-track take, the previous script)
        fused with the music spec and contact sheets into the one script the music model gets; rule-based fallback.
    POST /augment {analysis, range:[s, e], instruction, seed_prompt} -> {instruction, used_facts, why, source}
        Grounds a range edit in the facts of that range. Falls back to a rule-based sentence without a model.
    POST /suggest_edit {analysis, range:[s, e], seed_prompt, words?} -> {suggestions:[{instruction, why}], source}
        Three edit instructions for the selected range: they start from the creator's typed `words`, and the facts of
        the range fit them (from the facts alone without words).
    POST /classify_edit {instruction} -> {cannot, whole, korean}   rule-based, no model (edit_requests.py): requests
        the model cannot do (voice, sound effects, beat sync, silence, mixing) and requests about the whole track
    POST /chips {analysis, range?:[s, e]} -> {chips:[{text, why}], range}   keyword chips, rules only: from the whole
        clip's summary (seed) or from the selected range (edit); fast enough to follow every change of the selection
    POST /analyze_hum (body: WAV of the hum) -> {bpm, bpm_conf, key, mode, mode_conf, ...}   numbers only, local
    POST /spec {spec, hum} -> {spec, summary}   the video spec with the hum's tempo and key applied where confident

    Language model for the Claude stages, in order: the Anthropic API when ANTHROPIC_API_KEY is set
    (ANTHROPIC_BASE_URL is honoured), else the locally logged-in Claude Code CLI (`claude -p`), else rule-based
    templates. MUSIC_GEN_LLM=api|cli|none forces one of them (default: auto). The music models read English only:
    Korean prompts are translated (language model, cached; a small glossary without one) before they reach them.

Engines (each runs in its own virtual environment, see scripts/):
    .ace/.venv/bin/python server.py                 ACE-Step 1.5, MIT, no login (default)
    .sa3/.venv/bin/python server.py --engine sa3    Stable Audio 3, needs a Hugging Face login with the license accepted
    python server.py --engine stability             Stable Audio 3 on Stability AI's paid API, needs STABILITY_API_KEY
    python server.py --no-music                     no music model: the page keeps its mock synth, /suggest still works
    python server.py --fake                         stand-in model for wiring tests (used by tests/)
"""
import argparse, base64, hashlib, io, json, mimetypes, os, re, shutil, struct, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request, uuid, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import numpy as np

import edit_requests as er
import hum_features as hf
import video_features as vf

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

    def edit(self, audio, sr, prompt, start, end, abrupt=0.0, change=1.0):
        out = audio.copy(); a, b = int(start * sr), int(end * sr)
        out[:, a:b] = (1 - change) * out[:, a:b] + change * 0.2 * np.random.default_rng(0).standard_normal((out.shape[0], b - a))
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

    def edit(self, audio, sr, prompt, start, end, abrupt=0.0, change=0.5):  # abrupt, change: no matching control in this engine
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

    def edit(self, audio, sr, prompt, start, end, abrupt=0.0, change=0.5):  # change: not mapped for ACE-Step yet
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
        # The model ends its piece by fading out over the last part of whatever length it is asked for (measured:
        # asked for 5 s it fades from about 3 s, asked for 10 s from about 5.5 s). So ask for more than the clip
        # and keep the start, which is still full, ending in a 50 ms fade against a click.
        ask = min(GEN_MAX, max(GEN_MIN, GEN_MARGIN * duration))
        out, sr = self._call("text-to-audio", {"model": "stable-audio-3", "prompt": prompt, "output_format": "wav",
                                               "duration": f"{ask:.2f}"})
        return fade_out(out[:, :round(duration * sr)], sr), sr

    def edit(self, audio, sr, prompt, start, end, abrupt=0.0, change=0.5):
        # audio-to-audio on the range plus up to 1 s of context each side (at least the API's 6 s): its strength sets how
        # much the range changes, which inpaint has no control for. change 0..1 -> strength 0.6..0.9 (0.6 kept the
        # original's waveform, correlation 0.68; 0.9 followed the words, 0.03; README Limitations). The page keeps only
        # [start, end] of what comes back, so the context only gives the model the surrounding music.
        n = audio.shape[1]; w = max(int(6 * sr), int((end - start + 2) * sr))
        a = max(0, min(int((start - 1) * sr), n - w)); b = min(n, a + w)
        src = np.pad(audio[:, a:b], ((0, 0), (0, max(0, w - (b - a)))))  # clips under 6 s: pad with silence
        out, osr = self._call("audio-to-audio", {"model": "stable-audio-3", "prompt": prompt, "output_format": "wav",
                                                 "duration": f"{w / sr:.2f}", "strength": f"{0.6 + 0.3 * change:.2f}"},
                              write_wav(src, sr))
        if osr != sr:  # back to the input's rate (linear), so the piece fits the track
            t = np.arange(round(out.shape[1] * sr / osr)) * osr / sr
            out = np.stack([np.interp(t, np.arange(out.shape[1]), ch) for ch in out])
        if out.shape[0] != audio.shape[0]: out = np.repeat(out.mean(0, keepdims=True), audio.shape[0], 0)
        res = audio.copy(); k = min(b - a, out.shape[1]); res[:, a:a + k] = out[:, :k]
        return res, sr

    def from_audio(self, audio, sr, prompt, follow=0.5):
        # strength: 0 returns the input, 1 ignores it; Stability suggests 0.6 to 0.9, so follow maps to 0.9..0.6
        n = audio.shape[1]; m = max(n, int(6 * sr)); src = np.tile(audio, (1, -(-m // n)))[:, :m]  # loop to 6 s
        out, osr = self._call("audio-to-audio", {"model": "stable-audio-3", "prompt": prompt, "output_format": "wav",
                                                 "duration": f"{m / sr:.2f}", "strength": f"{0.9 - 0.3 * follow:.2f}"},
                              write_wav(src, sr))
        return out[:, :round(n * osr / sr)], osr


LOCK = threading.Lock()  # one generation at a time
GEN_MARGIN, GEN_MIN, GEN_MAX = 1.5, 10.0, 180.0   # StabilityAPI.generate asks for 1.5x the clip, 10 to 180 s


def fade_out(x, sr, seconds=0.05):
    """(channels, samples) with a short linear fade at the end, so a cut-off track does not click."""
    n = min(x.shape[1], int(seconds * sr))
    if n:
        x = x.copy(); x[:, -n:] *= np.linspace(1, 0, n, dtype=x.dtype)
    return x

SUGGEST_MODEL = "claude-sonnet-5-5"
# House sound: soft, human-played. Appended to every instruction that writes music text; the creator's words override it.
SOUND = """
Sound: unless the creator's own words ask for something else, everything is soft and played by people on real
instruments (felt or upright piano, nylon or fingerpicked guitar, upright bass, brushes, hand percussion, cello,
strings, clarinet, flute, Rhodes), with gentle attacks unless the expressive cues ask for sharper ones, loose human
timing and a warm natural room. Do not use
synths, synth bass, pads, EDM, electro, synth pop, drum machines, programmed or four-on-the-floor beats, risers,
whooshes, glitch, distortion or heavy compression, and do not name them even to exclude them. High energy comes
from fuller playing and more players, not from electronic or aggressive sounds."""
# The music models read English only; in formative study 1 people wrote in Korean (P14) or skipped the suggestions
# because they were in English (P26).
ENGLISH = """
Write everything that goes to the music model in English, even when the creator writes in Korean or another
language: translate their words faithfully and keep every request in them."""
SUGGEST_SYSTEM = """You help non-musician short-form video creators write the first text prompt for a text-to-music model.
You get the creator's rough intent (it may be empty) and frames sampled evenly from their clip, each with a timestamp.
Propose 3 alternative prompts that differ in a meaningful way (for example mood, energy arc or instrumentation), so the creator can choose.
Each prompt: instrumental, at most 40 words, with its 2 to 6 main instruments also listed in "instruments", naming genre, mood, tempo in bpm, key instruments and how the energy moves over time, matched to what the frames show.
No artist names, no lyrics. End each prompt with one short clause of at most 12 words, "for a scene of ...", saying who is on screen and
what they do; it tells the music model the context. Name no sound effects (no roars, footsteps or crowd noise).
For each, give a "why" of at most 20 words that points at what you saw (cite timestamps) and at the creator's intent.
If the intent conflicts with the visuals, follow the intent and say so. If there are no frames, rely on the intent alone and say so.""" + ENGLISH + SOUND
SUGGEST_TOOL = {
    "name": "propose_prompts", "description": "Return the alternative music prompts.",
    "input_schema": {"type": "object", "required": ["suggestions"], "properties": {"suggestions": {
        "type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "object", "required": ["prompt", "why"],
        "properties": {"prompt": {"type": "string"}, "why": {"type": "string"},
                       "style": {"type": "string", "description": "2-4 word label of the style, e.g. 'Playful funk'"},
                       "instruments": {"type": "array", "maxItems": 6, "items": {"type": "string"},
                                       "description": "the 2 to 6 main instruments of this prompt, short names"},
                       "role": {"type": "string", "enum": ["typical", "organic", "contrast"]}}}}}}}
ROLES = {"typical": "the most natural way to play the creator's feeling for this video, softly played", "organic": "a smaller, more intimate arrangement",
         "contrast": "a bolder, less obvious genre that keeps the creator's feeling and follows the arc"}


def llm_mode():
    """'api' (Anthropic API key), 'cli' (logged-in Claude Code) or None. MUSIC_GEN_LLM=api|cli|none forces one."""
    pref = os.environ.get("MUSIC_GEN_LLM", "auto")
    api = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_BASE_URL"))
    cli = bool(shutil.which("claude"))
    if pref == "none": return None
    if pref == "api": return "api" if api else None
    if pref == "cli": return "cli" if cli else None
    return "api" if api else "cli" if cli else None


def has_llm():
    return llm_mode() is not None


def claude(system, tool, content, max_tokens=1024):
    """One structured call: the model must answer through `tool`; returns the tool input dict."""
    mode = llm_mode()
    if mode is None:
        raise RuntimeError("no language model: set ANTHROPIC_API_KEY or log in to Claude Code (`claude login`)")
    if mode == "cli":
        return claude_cli(system, tool, content)
    key, base = os.environ.get("ANTHROPIC_API_KEY"), os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
    body = {"model": SUGGEST_MODEL, "max_tokens": max_tokens, "temperature": 0, "system": system, "tools": [tool],
            "tool_choice": {"type": "tool", "name": tool["name"]}, "messages": [{"role": "user", "content": content}]}
    headers = {"content-type": "application/json", "anthropic-version": "2023-06-01", **({"x-api-key": key} if key else {})}
    r = urllib.request.Request(base.rstrip("/") + "/v1/messages", json.dumps(body).encode(), headers)
    try:
        resp = json.load(urllib.request.urlopen(r, timeout=120))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Anthropic API {e.code}: {e.read().decode()[:300]}") from None
    return next(b["input"] for b in resp["content"] if b["type"] == "tool_use")


def claude_cli(system, tool, content):
    """The same call through the logged-in Claude Code CLI: the content blocks (text and base64 images) go in as
    one stream-json user message, the tool's input schema becomes --json-schema, and the result's
    structured_output is returned. No tools, no session, an empty working directory (so no project instructions
    are picked up). Note: --bare would skip the stored login, so it is not used."""
    cmd = [shutil.which("claude"), "-p", "--no-session-persistence", "--tools", "", "--model", SUGGEST_MODEL,
           "--system-prompt", system, "--json-schema", json.dumps(tool["input_schema"]),
           "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    msg = {"type": "user", "message": {"role": "user", "content": content}}
    with tempfile.TemporaryDirectory() as d:
        p = subprocess.run(cmd, input=json.dumps(msg).encode(), capture_output=True, cwd=d, timeout=300)
    res = None
    for line in p.stdout.decode(errors="replace").splitlines():
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if isinstance(j, dict) and j.get("type") == "result":
            res = j
    if res is None:
        raise RuntimeError(f"claude CLI gave no result (exit {p.returncode}): {p.stderr.decode(errors='replace')[:300]}")
    if res.get("is_error") or "structured_output" not in res:
        raise RuntimeError(f"claude CLI: {str(res.get('result'))[:300]}")
    return res["structured_output"]


TRANSLATE_SYSTEM = """Translate a short-form video creator's words about music into natural English for an instrumental
text-to-music model. Keep every request and its meaning (moods, instruments, genres, more or less, times such as
"0-5 s"); keep parts already in English as they are; add nothing and drop nothing. Comedy terms become their usual
English equivalents (e.g. 슬랩스틱 -> slapstick, 예능 -> variety-show comedy)."""
TRANSLATE_TOOL = {"name": "english", "description": "The English translation.",
                  "input_schema": {"type": "object", "required": ["english"], "properties": {"english": {"type": "string"}}}}
ENGLISH_CACHE = {}


def to_english(text):
    """The creator's text in English for the music model, which reads English only. Text without Hangul comes back as
    it is. With a language model: a faithful translation (cached per text); without one, or if it fails: the
    English words of a small glossary (edit_requests.gloss)."""
    t = (text or "").strip()
    if not er.has_korean(t):
        return t
    if t not in ENGLISH_CACHE:
        out = None
        if has_llm():
            try:
                out = claude(TRANSLATE_SYSTEM, TRANSLATE_TOOL, [{"type": "text", "text": t}], max_tokens=300)["english"].strip()
            except Exception:
                out = None
        ENGLISH_CACHE[t] = out if out and not er.has_korean(out) else er.gloss(t)
    return ENGLISH_CACHE[t]


def suggest(req):
    if req.get("analysis"):
        return write_prompts(req["analysis"], req.get("intent") or "", float(req["duration"]))
    if not has_llm():
        raise RuntimeError("no video analysis yet and no ANTHROPIC_API_KEY: load a clip (analysed locally) or set a key")
    frames = req.get("frames", [])
    content = [{"type": "text", "text": f"Creator's rough intent: {req.get('intent') or '(none given)'}\n"
                f"Clip length: {float(req['duration']):.0f} s. {len(frames)} frame(s) follow."}]
    for f in frames:
        content += [{"type": "text", "text": f"Frame at {float(f['t']):.1f} s"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": f["jpeg"]}}]
    return claude(SUGGEST_SYSTEM, SUGGEST_TOOL, content)


# ---- video -> prompt pipeline (docs/video_to_prompt.md). Stage A and C live in video_features.py. ----
DESCRIBE_SYSTEM = """You describe a short video for a downstream system that will later choose music. You do NOT talk about
music, genre, tempo or instruments. Describe only what is visible.
You receive contact sheets: small frames taken at a fixed interval across the whole clip, each labelled with its
time, and a MEASUREMENTS block computed by code with the same settings for every clip (per second motion on a fixed
scale, brightness, colourfulness; cuts; motion peaks). Use the frames for meaning and timing: setting, people,
actions, facial expression, camera work.
The numbers are a useful reference, not the truth: they come from simple pixel arithmetic and can be wrong. Camera
movement (a moving car, a shaky or panning shot), lighting changes, fades or compression raise motion or fake a cut;
a fast action in a small part of the picture can read as calm. Start from the numbers, then double-check them
against the frames at the same times. Where the frames clearly show something different, go by the frames (rate
arousal from what happens, report a key moment only where the frames show an event, at the labelled time where it
happens). Where the frames do not clearly say otherwise, keep the numbers: they are measured the same way for
every clip.
Rate affect on fixed anchors so ratings are comparable across videos:
  valence: -1 clearly negative (sad, tense, grim), 0 neutral or ambiguous, +1 clearly positive (joy, warmth, triumph)
  arousal: 0 still or calm (static shot, resting), 0.5 ordinary activity (walking, talking), 1 maximal (jumping, sprinting, fast cuts)
Split the clip into segments: runs of seconds with one scene and one affect; split at cuts or clear changes.
Give each segment a "label" of 2 to 5 words (e.g. "dark misty forest") besides its description.
Report a key moment only when one visible event would be a natural place for music to react (a jump, a
reveal, a landing, something dropped), with the exact second and what happens in at most 8 words. If no people are visible,
say so and rate affect from the setting and the motion. Do not guess identities."""
DESCRIBE_TOOL = {
    "name": "describe_video", "description": "Structured description of the clip.",
    "input_schema": {"type": "object", "required": ["global", "segments", "key_moments"], "properties": {
        "global": {"type": "object", "required": ["setting", "subject", "people_count", "activity", "camera", "facial_affect", "valence", "arousal", "mood_tags"],
                   "properties": {"setting": {"type": "string"}, "subject": {"type": "string"}, "people_count": {"type": "integer"},
                                  "activity": {"type": "string"}, "camera": {"type": "string", "enum": ["static", "handheld", "pan", "fast-cut"]},
                                  "facial_affect": {"type": "string", "enum": ["none", "neutral", "smiling", "laughing", "focused", "tense", "sad"]},
                                  "valence": {"type": "number", "minimum": -1, "maximum": 1}, "arousal": {"type": "number", "minimum": 0, "maximum": 1},
                                  "mood_tags": {"type": "array", "maxItems": 5, "items": {"type": "string"}}}},
        "segments": {"type": "array", "items": {"type": "object", "required": ["start", "end", "label", "description", "valence", "arousal"],
                     "properties": {"start": {"type": "number"}, "end": {"type": "number"}, "label": {"type": "string"}, "description": {"type": "string"},
                                    "valence": {"type": "number", "minimum": -1, "maximum": 1}, "arousal": {"type": "number", "minimum": 0, "maximum": 1}}}},
        "key_moments": {"type": "array", "items": {"type": "object", "required": ["t", "event", "confidence"],
                        "properties": {"t": {"type": "number"}, "event": {"type": "string"}, "confidence": {"type": "number", "minimum": 0, "maximum": 1}}}}}}}

WRITE_SYSTEM = """You write the first text prompt for an instrumental text-to-music model, for a non-musician short-form
video creator. You get, in this order of authority:
1. THE CREATOR'S FEELING: what they typed about how the music should feel. It decides the mood, character and any
   genre or instrument they name. Every prompt must keep it; never replace it with a mood you prefer.
2. A MUSIC SPEC computed by code from the video: tempo, mode, energy arc over time, key moments, expressive cues.
3. CONTACT SHEETS of the clip: small frames at a fixed interval, each labelled with its time.
Your job is to refine the creator's feeling into prompts that fit this particular video. Use the spec for tempo,
mode, arc and cues, and look at the contact sheets to check the spec against what is really on screen and to time
the arc ("builds as they start running, eases off when they reach the door").
The spec is computed by code from simple pixel measurements and a first look at the clip, so use it as a
reference, not as the truth. Double-check it against the contact sheets before you write: is something really
happening at each key moment's time, do the energy changes fall where the picture changes, does the scene clause
match who is on screen? Where the frames clearly show something different (a key moment with nothing visible at
that time, a "driving" stretch where nothing moves, an event the spec missed), go by the frames and use their time
labels. Where the frames do not clearly say otherwise, keep the spec.
The spec also describes the video, not what the creator wants. Before writing, apply the feeling to it:
- Overall energy: if the feeling asks for more energy (busy, dynamic, intense, driving, exciting), raise every
  level of the arc: no level below "a steady groove", and the spec's peaks become "full and climactic". If it asks
  for less (calm, soft, gentle, relaxed), lower every level: none above "a steady groove". Keep WHERE the arc rises
  and falls (that comes from the video); change only how high it sits. Never write an energy word that goes
  against the feeling (no "soft and laid back" for a busy request, no "driving" for a calm one).
- Tempo: if the feeling asks for faster or slower, move the spec's tempo by 15 to 25 percent in that direction
  (stay within 60 to 180 bpm); otherwise keep the spec's tempo.
- Mood, character, genre or instruments the feeling names replace the spec's.
- Playing cues: keep the spec's cues only if they fit the feeling; otherwise use cues that do (calm or sleepy:
  legato, soft dynamics; busy or excited: detached, accented, fuller playing).
In "why", say in a few words what you changed from the video because of the feeling.
Propose 3 prompts, each at most 45 words, that ALL state the tempo in bpm (after the rule above), the mode if it is major or minor (when the spec's mode is "open", write no mode at
all), and the energy arc using only the energy words given, and that differ ONLY in genre, instrumentation or
production style. Start each prompt with the style (genre, instruments, production), then the tempo, mode and arc.
Write the arc as its main changes tied to what happens on screen at that time, as seen in the contact sheets (e.g.
"soft and laid back as he lets go of the bike, driving and building through the chase, settling at the mailbox"),
not as a bare list of energy words; merge small ups and downs. No artist names, no lyrics. End each prompt with one short clause of at
most 12 words, "for a scene of ...", saying who is on screen and what they do, as seen in the contact sheets; it
tells the music model the context. Name no sound effects (no roars, footsteps or crowd noise).
The three take fixed roles, in this order: "typical" = the most natural way to play the creator's feeling for
this kind of video; "organic" = a smaller, more intimate arrangement (one to three instruments) with the same
feeling; "contrast" = a bolder, less obvious genre or production that still keeps the creator's feeling and follows
the arc. Give each a 2-4 word "style" label, its 2 to 6 main instruments in "instruments", and a "why" of at most 20
words that says which part of the creator's words it keeps and what in the video (cite a time) it fits; do not
repeat the tempo or the key moments in "why", they are the same for all three. The creator is not a musician and
reads "style", "instruments" and "why": write those in everyday words ("Cartoon brass band"; "plucked violins", not
"pizzicato strings"; "big drums", not "taiko"); musical terms belong only in the prompt. If the feeling names a genre, all
three follow it and differ in instrumentation and production. All three also carry the spec's expressive cues
(register, dynamics, articulation, timbre) in their own words, after the rule above. If the
tempo or key comes from the creator's own hum, every prompt states both (e.g. "100 bpm, A minor"): the track will
be generated from that hum and must not fight it.""" + ENGLISH + SOUND

COMPOSE_SYSTEM = """You write the final script that an instrumental text-to-music model receives for a short-form video, for
a non-musician creator. It is made at every Generate (the first take and every later whole-track take). You get, in
this order of authority:
1. THE CREATOR'S WORDS (what is in their prompt box: their own text, a suggestion they picked, or both) and THE
   CREATOR'S FEELING (a few words on how the music should feel). Every concrete request in them must survive in the
   script: mood, character, genre, instruments, faster or slower, more or less energy, a moment they name. Never drop
   one, never contradict one, never replace their mood with one you prefer.
2. PREVIOUS SCRIPT, only when they are making another take of the whole track: their words may be a change to it
   ("more drums", "calmer at the end", "faster"). Apply that change to the previous script and keep everything they
   did not ask to change. If their words read as a fresh description, follow them instead.
3. A MUSIC SPEC computed by code from the video: tempo, mode, energy arc over time, key moments, expressive cues.
4. CONTACT SHEETS of the clip: small frames at a fixed interval, each labelled with its time.
Fuse them into ONE script. Take tempo, mode, energy arc and key moments from the spec, except where the creator's
words or feeling say otherwise: more energy raises every level of the arc, less energy lowers it, keeping where it
rises and falls; "faster"/"slower" moves the tempo by 15 to 25 percent (60 to 180 bpm); named moods, genres and
instruments replace the spec's. The spec is a reference, not the truth: check it against the contact sheets, and
where the frames clearly show something different, go by the frames and their time labels.
If the creator's words are already a full prompt (for example a suggestion they picked), keep its wording and only
correct or add what the video or their feeling requires.
The script: at most 60 words; start with the style (genre, instruments, production), then the tempo in bpm, the mode
if it is major or minor (none when the spec's mode is "open"), then the energy arc as its main changes tied to what
happens on screen at that time ("soft as she walks in, building as the crowd turns, settling at the end"), using only
the energy words given; end with one clause of at most 12 words, "for a scene of ...", saying who is on screen and
what they do. No artist names, no lyrics, no sound effects. If the tempo or key comes from the creator's own hum,
state both. In "why" (at most 25 words) say what you kept from the creator and what you took from the video (cite a
time).""" + ENGLISH + SOUND
COMPOSE_TOOL = {
    "name": "write_script", "description": "Return the one final script for the music model.",
    "input_schema": {"type": "object", "required": ["script", "why"], "properties": {
        "script": {"type": "string"}, "why": {"type": "string"}}}}

VERIFY = """
The RANGE FACTS come from code and a first look at the clip: use them as a reference, not as the truth. You also
get the frames of the range. Double-check the facts against them (is the key moment really at that time, is the
scene what the facts say, did the facts miss an event?). Where the frames clearly show something different, go by
the frames and their time labels; where they do not clearly say otherwise, keep the facts."""
AUGMENT_SYSTEM = """A creator selected a time range of a music track for a short video and typed what should change there.
Rewrite it as ONE instruction for the music model:
- The creator's words come FIRST and UNCHANGED.
- Then add at most one short clause that says WHEN things should happen inside the range, using what happens on
  screen (given below), in seconds into the range or in relative terms ("land a hit on the splash about 8 seconds in").
- The creator decides the direction and the mood. Never add an energy or mood direction that contradicts or waters
  down their words (if they ask for busier, do not say settle or calm down). Use the on-screen events only to time
  accents, builds and drops that serve what the creator asked for.
- Add no genre, tempo or instruments unless the creator asked.
- If nothing on screen helps, return the creator's words alone.
Also return "style": what the range must keep from the seed prompt so it still joins the track: its genre, its
instruments and its tempo and key (e.g. "cinematic chamber orchestra with strings, French horn, harp and timpani,
98 bpm"), at most 18 words. Leave out every energy, dynamics, timing and scene word of the seed (no "soft dynamics",
no "from 12 s", no "for a scene of"): they describe the whole track, and the music model only hears this range. Never
keep a word that contradicts the creator's words, and add the instrument they ask for if the seed lacks it.""" + VERIFY + ENGLISH
EDIT_SUGGEST_SYSTEM = """A creator selected a time range of a generated music track for a short video and wants that range to sound
clearly different from the rest of the track, for a reason that comes from the video. You get the seed prompt
the whole track was made from and the RANGE FACTS: what is on screen in the range, key moments with their seconds
into the range, scene changes, the energy at entry and exit, and how the range's mood compares with the clip.
Propose exactly 3 edit instructions (at most 16 words each, plain words a non-musician could type), in these roles:
- "accent": sound a concrete thing or action that is on screen in this range. Name it (the object, the move, the
  moment) and give it a sonic gesture: an instrument, a texture, a hit, a silence. It must be absent from the seed prompt.
- "contrast": deliberately depart from the seed prompt's overall mood or instrumentation (different texture,
  density or character), justified by the range's own mood, a scene change or a moment in the facts. If nothing
  in the facts differs, say it is a deliberate counterpoint.
- "follow": follow the range's energy direction using only the energy words given, played with the range's
  expressive cues.
No tempo, no key. Each gets a one-sentence "why" that quotes the fact it uses (the on-screen thing, the second,
or the mood difference) and says how the result will differ from the seed. Make the difference through
instrument, register, density, silence or playing style.""" + VERIFY + ENGLISH + SOUND
EDIT_WORDS_FIRST = """
THE CREATOR'S WORDS for this range come first: they typed what should change here before asking for ideas. All
three ideas start from those words and keep every concrete request in them (an instrument, a mood, more or less, a
sound they name); never replace their idea with one you prefer, and an instrument they name may appear even if the
seed has it. The three roles become three ways of fitting their words to this range: "accent" ties their words to
the concrete on-screen thing or moment in this range (name it and give the second); "contrast" takes their words
further away from the seed prompt's mood or instrumentation; "follow" shapes their words along the range's energy
direction, using only the energy words given (their own energy words move the level). Each idea may use up to 24
words, which overrides the limit above. In "why", say which part of their words it keeps and which fact of the range
it fits."""
EDIT_SUGGEST_TOOL = {
    "name": "suggest_edits", "description": "Edit instructions for the selected range.",
    "input_schema": {"type": "object", "required": ["suggestions"], "properties": {
        "suggestions": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "object", "required": ["role", "instruction", "why"],
                        "properties": {"role": {"type": "string", "enum": ["accent", "contrast", "follow"]},
                                       "instruction": {"type": "string"}, "why": {"type": "string"}}}}}}}

AUGMENT_TOOL = {
    "name": "ground_instruction", "description": "The grounded instruction.",
    "input_schema": {"type": "object", "required": ["instruction", "used_facts", "why"], "properties": {
        "instruction": {"type": "string"}, "used_facts": {"type": "array", "items": {"type": "string"}}, "why": {"type": "string"},
        "style": {"type": "string", "description": "genre, instruments, tempo and key to keep from the seed; no energy, dynamics, timing or scene words"}}}}


SHEETS = {}        # sha256 of a clip -> (step, sheets): its contact sheets, kept so the prompt writer can look at them too
VIDEOS = {}        # sha256 of a clip -> (bytes, file name): kept so range edits can look at the frames of their range
SHEETS_KEEP = 8    # clips kept; the oldest is dropped
RANGE_PAD = 1.0    # seconds of context shown before and after a selected range


def keep_sheets(digest, step, sheets, video=None, name="clip"):
    SHEETS[digest] = (step, sheets)
    if video is not None:
        VIDEOS[digest] = (video, name)
    for d in (SHEETS, VIDEOS):
        while len(d) > SHEETS_KEEP:
            d.pop(next(iter(d)))


def range_sheets(clip_id, start, end):
    """(step, sheets) for [start - RANGE_PAD, end + RANGE_PAD] of a clip the server still has, labelled in clip
    time; None if the clip is gone (e.g. after a server restart)."""
    if not clip_id or clip_id not in VIDEOS:
        return None
    video, name = VIDEOS[clip_id]
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / ("clip" + (Path(name).suffix or ".mp4")); p.write_bytes(video)
        return vf.contact_sheets(p, None, start - RANGE_PAD, end + RANGE_PAD)


def range_frames(req, a, b):
    """Message blocks with the frames of the selected range (or a note that there are none)."""
    sheets = range_sheets(req["analysis"].get("clip_id"), float(a), float(b))
    if not sheets:
        return [{"type": "text", "text": "(no frames of this range available: rely on the RANGE FACTS)"}]
    return [{"type": "text", "text": f"FRAMES of the range with {RANGE_PAD:.0f} s of context on each side. Their labels are seconds of the "
                                     f"whole clip; the range starts at {float(a):.1f} s, so subtract {float(a):.1f} for seconds into the range."}] \
        + sheet_content(*sheets)


def clip_sheets(video, name="clip"):
    """(step, sheets) for a clip given as bytes, from the cache or made now (ffmpeg only, no model call)."""
    digest = hashlib.sha256(video).hexdigest()
    VIDEOS.setdefault(digest, (video, name))
    if digest not in SHEETS:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ("clip" + (Path(name).suffix or ".mp4")); p.write_bytes(video)
            keep_sheets(digest, *vf.contact_sheets(p, vf.probe(p)[2]), video=video, name=name)
    return SHEETS[digest]


def analyze(video, name="clip"):
    """Stage A + B + C for an uploaded clip (bytes). Returns a JSON-serialisable analysis. `clip_id` (the sha256)
    names the clip's contact sheets, which stay on the server for the prompt writer (write_prompts)."""
    digest = hashlib.sha256(video).hexdigest()
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / ("clip" + (Path(name).suffix or ".mp4"))
        p.write_bytes(video)
        low = vf.low_level(p)
        step, sheets = vf.contact_sheets(p, low["duration"]); keep_sheets(digest, step, sheets, video, name)
        vlm, vlm_error, sent = None, None, vlm_input(low, step, sheets)
        if has_llm():
            try:
                vlm = describe(low, sent, step, sheets)
            except Exception as e:  # the pipeline still works on stage A alone
                vlm_error = str(e)[:300]
    spec = vf.music_spec(low, vlm)
    return {"low": low, "vlm": vlm, "vlm_error": vlm_error, "vlm_input": sent, "spec": spec, "summary": vf.spec_summary(spec), "clip_id": digest}


def vlm_input(low, step, sheets):
    """What stage B sends besides the images: the contact sheet layout and the measurement block (also stored with
    the analysis, so it is always clear what the model saw)."""
    return {"measure": low.get("measure"), "contact_sheets": {"step": round(step, 3), "spans": [[round(x, 2), round(y, 2)] for x, y, _ in sheets]},
            "numbers": vf.measurement_block(low)}


def sheet_content(step, sheets):
    """The contact sheets as message blocks: a line saying how to read them, then each sheet with its time span."""
    content = [{"type": "text", "text": f"{len(sheets)} contact sheet image(s) follow: one frame every {step:.2f} s, left to right "
                                        f"and top to bottom, each labelled with its time in seconds."}]
    for a, b, jpg in sheets:
        content += [{"type": "text", "text": f"Contact sheet, {a:.1f} s to {b:.1f} s"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpg).decode()}}]
    return content


def describe(low, sent, step, sheets):
    """Stage B: the VLM describes the whole clip from contact sheets of small frames, with the measurement block."""
    content = [{"type": "text", "text": sent["numbers"]}] + sheet_content(step, sheets)
    return claude(DESCRIBE_SYSTEM, DESCRIBE_TOOL, content, max_tokens=2048)


def spec_text(spec):
    lines = [f"tempo: {spec['bpm']} bpm (from {spec['bpm_source']}" + (", the creator's own hum" if spec['bpm_source'] == 'hum' else "") + ")",
             f"key: {spec['key']} (from the creator's hum)" if spec.get("key") else f"mode: {spec['mode']}",
             f"colour: {spec['brightness']}, {spec['warmth']}", f"density: {vf.DENSITY_WORDS[spec['density']]}",
             "energy arc: " + "; ".join(f"{a:.0f}-{b:.0f} s {vf.LEVEL_WORDS[l]}" for a, b, l in spec["arc"]),
             "key moments: " + ("; ".join(f"{h['t']:.1f} s {h['event']} (build from {h['build_from']:.1f} s)" for h in spec["hits"]) or "none")]
    if spec.get("cues"): lines.append(f"expressive cues for a {spec['cues']['emotion']} mood (music emotion research): {spec['cues']['words']}")
    if spec.get("mood_tags"): lines.append("mood: " + ", ".join(spec["mood_tags"]))
    if spec.get("setting"): lines.append(f"scene: {spec.get('subject', '')}; {spec['setting']}; {spec['activity']}; people: {spec['people_count']}, faces: {spec['facial_affect']}")
    return "\n".join(lines) + "\nallowed energy words: " + "; ".join(vf.LEVEL_WORDS.values())


TEMPLATE_INSTRUMENTS = {"typical": ["fingerpicked guitar", "upright bass", "brushed drums"], "organic": ["felt piano", "cello"],
                        "contrast": ["Rhodes", "clarinet", "upright bass", "brushes"]}
TEMPLATE_STYLES = [  # (role, style label, instrumentation) for the no-language-model path; mood and pace pick the row
    ("typical", "Soft acoustic folk", "soft acoustic folk with fingerpicked guitar, upright bass and brushed drums, loose human timing, warm room"),
    ("organic", "Quiet piano and cello", "intimate felt piano with a quiet cello, close and gentle, warm room"),
    ("contrast", "Mellow jazz trio", "mellow jazz trio with Rhodes, clarinet and upright bass, light brushes, warm room")]


def style_part(prompt):
    """The style part a prompt opens with (genre, instruments, production): the text before the sentence, or else
    the clause, that states the tempo. Only for display on the card; the full prompt still goes to the model."""
    m = re.search(r"\d{2,3}\s*bpm", prompt, re.I)
    head = prompt[:m.start()] if m else ""
    cut = head.rfind(". ") if ". " in head else head.rfind(", ")
    return head[:cut].strip(" ,.") if cut > 0 else ""


FAMILY_STYLES = {   # (style label, arrangement, instruments) for typical / organic / contrast, chosen by the text's mood
    # (or, when the text names none, the clip's); labels in everyday words, the arrangement in the model's terms
    "playful": [("Cartoon bounce", "bouncy pizzicato strings with clarinet, bassoon and glockenspiel, light hand percussion", ["pizzicato strings", "clarinet", "bassoon", "glockenspiel"]),
                ("Ukulele and whistle", "ukulele and whistling with hand claps, close and dry", ["ukulele", "whistling", "hand claps"]),
                ("Cartoon brass band", "tuba, trombone and muted trumpet with snare, a cartoon brass band", ["tuba", "trombone", "muted trumpet", "snare"])],
    "energetic": [("Funky band", "upbeat live funk band with slap bass, horns, guitar and drums", ["slap bass", "horns", "guitar", "drums"]),
                  ("Hand drums and guitar", "hand percussion groove with congas, shaker and acoustic guitar", ["congas", "shaker", "acoustic guitar"]),
                  ("Street brass band", "street brass band with snare, tuba and trumpets", ["snare", "tuba", "trumpets"])],
    "tense": [("Thriller strings", "low string ostinato with cellos and basses, taiko hits", ["cellos", "basses", "taiko"]),
              ("Solo cello", "solo cello with sparse low piano", ["cello", "piano"]),
              ("Dark horns and drums", "dark brass and timpani with muted horns", ["brass", "timpani", "muted horns"])],
    "dreamy": [("Harp and strings", "harp with soft strings and celesta", ["harp", "strings", "celesta"]),
               ("Music box piano", "music box and felt piano, close and gentle", ["music box", "felt piano"]),
               ("Floating guitar", "slow ambient guitar with swelling bowed strings", ["guitar", "bowed strings"])],
    "cinematic": [("Movie orchestra", "orchestral strings, horns and timpani", ["strings", "horns", "timpani"]),
                  ("Piano and strings", "solo piano with a string quartet", ["piano", "string quartet"]),
                  ("Drums and choir", "ensemble percussion with choir and low brass", ["percussion", "choir", "low brass"])]}


# Everyday names for the instruments on the suggestion cards (the prompt keeps the model's terms)
PLAIN_INSTRUMENT = {"pizzicato strings": "plucked violins", "glockenspiel": "little bells", "celesta": "twinkly bells",
                    "taiko": "big drums", "timpani": "big drums", "felt piano": "soft piano", "rhodes": "electric piano",
                    "upright bass": "double bass", "brushed drums": "soft drums", "brushes": "soft drums",
                    "slap bass": "funky bass", "congas": "hand drums", "basses": "double basses", "muted horns": "soft horns",
                    "muted trumpet": "trumpet", "fingerpicked guitar": "acoustic guitar", "snare": "snare drum",
                    "bowed strings": "violins", "low brass": "low horns", "music box": "music box"}


def plain_instruments(names):
    return [PLAIN_INSTRUMENT.get(n.lower(), n) for n in names]


def follow_for(spec, intent):
    """What the music will do and when, in plain words (rules: vf.follow_steps), after the creator's energy words."""
    text = er.gloss(intent) if er.has_korean(intent) else intent
    return vf.follow_steps(vf.apply_preference(spec, vf.read_preference(text)))


def template_styles(pref, words=""):
    """The three arrangements, decided by the creator's text. If it names instruments or a genre, the text itself is
    the arrangement and the three only vary it; else its mood family picks them; else the house rows."""
    named = pref["genres"] + pref["instruments"]
    if named:
        inst = pref["instruments"] or [pref["genres"][0] + " band"]
        head, drums = named[0].capitalize(), "drums" not in pref["avoid"]   # no drums added if the words drop them
        return [("typical", f"{head}, full", f"{words}, full lively arrangement", inst),
                ("organic", f"{head}, stripped back", f"{words}, stripped back to {' and '.join(inst[:2])} alone, close", inst[:2]),
                ("contrast", f"{head}, bolder", f"{words}, bolder production with {'bigger drums and ' if drums else ''}sharper accents",
                 inst + (["drums"] if drums and "drums" not in inst else []))]
    rows = FAMILY_STYLES.get(pref["family"])
    if rows:
        return [(role, label, text, inst) for role, (label, text, inst) in zip(ROLES, rows)]
    return [(role, style, instr, TEMPLATE_INSTRUMENTS[role]) for role, style, instr in TEMPLATE_STYLES]


def spec_tail(spec):
    """The video's part of a rule-based prompt: tempo, mode, density, energy arc (its main changes, each with the
    scene on screen as it starts), first key moment, scene."""
    mode = f", {spec['key']}" if spec.get("key") else "" if spec["mode"] == "open" else f", {spec['mode']} key"
    arc = ", then ".join(vf.LEVEL_WORDS[l] + (f" ({sc.replace(',', '')})" if (sc := vf.scene_at(spec, a, min(b, a + 2))) else "")
                         for a, b, l in vf.arc_shape(spec["arc"], spec["arc"][-1][1]))   # the main changes, with what is on screen
    hit = f", accent at {spec['hits'][0]['t']:.0f} s" if spec["hits"] else ""
    scene = f", for a scene of {spec['activity'][0].lower()}{spec['activity'][1:].rstrip('.')}" if spec.get("activity") else ""
    return f"{spec['bpm']} bpm{mode}, {vf.DENSITY_WORDS[spec['density']]}, {arc}{hit}{scene}"


TEMPLATE_ROLE_WHY = {"typical": "the closest arrangement", "organic": "a smaller, more intimate arrangement",
                     "contrast": "a bolder take on the same words"}   # neutral: ROLES' "softly played" can contradict the text


def template_prompt(spec, intent=""):
    """Three rule-based prompts (typical, organic, contrast). The creator's text comes first and decides them: its
    instruments, genre or mood pick the arrangements, its energy and tempo words adjust the spec; the video then only
    fits them (tempo base, arc timing, key moment, scene). When the text names instruments or a genre it opens each
    prompt as the arrangement; otherwise it follows the chosen arrangement as the mood. It is never dropped. When the
    text names no mood, instrument or genre, the clip's own mood picks the arrangements."""
    pref = vf.read_preference(intent)
    s = vf.apply_preference(spec, pref)
    words = intent.strip().rstrip(".") if intent else ""
    named = bool(pref["genres"] + pref["instruments"])
    mood = words or ", ".join(spec.get("mood_tags") or [spec["brightness"], spec["warmth"]])
    cues = f", {s['cues']['words']}" if s.get("cues") else ""
    took = (pref["genres"] + pref["instruments"] or ([f"{pref['family']} mood"] if pref["family"] else [])) + s["applied"]
    fam = pref["family"] or vf.clip_family(spec)
    source = (f"from your words: {', '.join(took)}" if took else
              f"the clip looks {', '.join([vf.PLAIN_MOOD.get(t.lower(), t) for t in (spec.get('mood_tags') or [])][:3]) or fam}")
    return [{"role": role, "style": style, "style_text": instr, "instruments": plain_instruments(inst),
             "prompt": f"{instr}{'' if named else ', ' + mood}, instrumental{cues}, {spec_tail(s)}",
             "why": f"Rule-based: {source}; {TEMPLATE_ROLE_WHY[role]}."}
            for role, style, instr, inst in template_styles(dict(pref, family=fam), words)]


def write_prompts(analysis, intent, duration):
    """Stage D for v1: the creator's feeling first, refined into three prompts with the music spec (rules) and the
    clip's contact sheets (if the server still has them for analysis["clip_id"]); validated for tempo."""
    spec, follow = analysis["spec"], follow_for(analysis["spec"], intent)
    if not has_llm():
        return {"suggestions": template_prompt(spec, to_english(intent)), "source": "template", "follow": follow}
    sheets = SHEETS.get(analysis.get("clip_id") or "")
    content = [{"type": "text", "text": f"THE CREATOR'S FEELING: {intent or '(none given: choose from the video)'}\n"
                                        f"Clip length: {duration:.0f} s.\nMUSIC SPEC:\n{spec_text(spec)}"}]
    content += sheet_content(*sheets) if sheets else [{"type": "text", "text": "(no contact sheets for this clip: rely on the spec)"}]
    try:
        for attempt in range(2):
            out = claude(WRITE_SYSTEM, SUGGEST_TOOL, content)
            bad = [s for s in out["suggestions"] if any(abs(int(m) - spec["bpm"]) > 6 for m in re.findall(r"(\d{2,3})\s*bpm", s["prompt"], re.I))]
            if not bad or intent:   # the creator's feeling may legitimately move the tempo
                break
            content.append({"type": "text", "text": f"Rejected: the tempo must be {spec['bpm']} bpm. Try again."})
        for s, role in zip(out["suggestions"], ROLES):   # labels the page shows; filled in if the model left them out
            s.setdefault("role", role); s.setdefault("style", " ".join(s["prompt"].split(",")[0].split()[:4]).capitalize())
            s["style_text"] = style_part(s["prompt"]); s["instruments"] = plain_instruments(s.get("instruments") or [])
        out.update(source="llm:" + llm_mode(), sheets=len(sheets[1]) if sheets else 0, follow=follow); return out
    except Exception as e:  # the model failed (not logged in, network): the rule-based prompts still work
        t = template_prompt(spec, er.gloss(intent) if er.has_korean(intent) else intent); t[0]["why"] += f" (language model unavailable: {str(e)[:120]})"
        return {"suggestions": t, "source": "template", "error": str(e)[:300], "follow": follow}


def template_script(spec, words, feeling="", previous=""):
    """The no-language-model script, with the creator's text first: their words, then the video's part after the
    text's energy and tempo words are applied to it. A picked suggestion (it states a tempo) is already fitted to the
    video and is kept. For another whole-track take, the new words lead and change the previous script ("faster"
    moves its tempo)."""
    words, pref = words.strip().rstrip("."), vf.read_preference(f"{words} {feeling}")
    if previous:
        base = previous.strip().rstrip(".")
        m = re.search(r"(\d{2,3})\s*bpm", base, re.I)
        if m and pref["tempo"]:
            base = base[:m.start(1)] + str(vf.move_tempo(int(m.group(1)), pref["tempo"])) + base[m.end(1):]
        return f"{words}; {base}" if words else base
    if re.search(r"\d{2,3}\s*bpm", words, re.I):
        return words
    lead = words or feeling.strip().rstrip(".") or "instrumental"
    return f"{lead}, {spec_tail(vf.apply_preference(spec, pref))}"


def compose(req):
    """Stage D at Generate: the creator's words and feeling, the previous script (another whole-track take), the
    music spec and the contact sheets fused into the one script the music model gets; the page shows it to the
    creator to read or edit before the music is made. Rule-based fallback without a model."""
    spec, words, feeling = req["analysis"]["spec"], (req.get("words") or "").strip(), (req.get("feeling") or "").strip()
    previous = (req.get("previous") or "").strip()
    if not has_llm():   # the rule-based path reads English only
        words, feeling = to_english(words), to_english(feeling)
    # a picked prompt is kept as it is; its scene words ("upside-down fast fall") are not requests, so nothing is "applied"
    picked = not previous and re.search(r"\d{2,3}\s*bpm", words, re.I)
    applied = [] if picked else vf.apply_preference(spec, vf.read_preference(f"{words} {feeling}"))["applied"]
    fallback = {"script": template_script(spec, words, feeling, previous), "source": "template",
                "why": ("Rule-based: your new words, applied to the previous script" if previous else
                        "Rule-based: your picked prompt, already fitted to the video" if re.search(r"\d{2,3}\s*bpm", words, re.I) else
                        "Rule-based: your words first, then the video's tempo, energy arc and scene")
                       + (f" ({', '.join(applied)} from your words)." if applied else ".")}
    if not has_llm():
        return fallback
    sheets = SHEETS.get(req["analysis"].get("clip_id") or "")
    text = (f"THE CREATOR'S WORDS: {words or '(none)'}\nTHE CREATOR'S FEELING: {feeling or '(none)'}\n"
            + (f"PREVIOUS SCRIPT: {previous}\n" if previous else "")
            + f"Clip length: {float(req['duration']):.0f} s.\nMUSIC SPEC:\n{spec_text(spec)}")
    content = [{"type": "text", "text": text}]
    content += sheet_content(*sheets) if sheets else [{"type": "text", "text": "(no contact sheets for this clip: rely on the spec)"}]
    try:
        out = claude(COMPOSE_SYSTEM, COMPOSE_TOOL, content, max_tokens=600)
        out.update(source="llm:" + llm_mode(), sheets=len(sheets[1]) if sheets else 0); return out
    except Exception as e:  # the model failed (no credit, not logged in, network): the rule-based script still works
        fallback["error"] = str(e)[:300]; return fallback


def analyze_hum(wav):
    """Tempo and key of a hum or recording (WAV bytes). Numbers only; nothing leaves the machine."""
    audio, sr = read_wav(wav)
    return hf.hum_features(audio, sr)


def merged_spec(req):
    """{spec, hum} -> the spec with the hum's tempo and key applied where confident, plus its summary line."""
    spec = hf.merge_hum(req["spec"], req["hum"]) if req.get("hum") else req["spec"]
    return {"spec": spec, "summary": vf.spec_summary(spec)}


def fact_lines(facts):
    """The range facts as plain lines for the language model (stage D): what is on screen (from the VLM's scenes),
    key moments and scene changes in seconds into the range, the energy and the mood compared with the clip."""
    a, b = facts["start"], facts["end"]
    lines = [f"range {a:.1f}-{b:.1f} s ({b - a:.1f} s long)", f"energy at entry: {vf.LEVEL_WORDS[facts['level_in']]}; at exit: {vf.LEVEL_WORDS[facts['level_out']]}"]
    lines += [f"key moment {h['at']:.1f} s into the range: {h['event']}" for h in facts["hits"]]
    lines += [f"scene change {c - a:.1f} s into the range" for c in facts["cuts"]]
    lines += [f"on screen {s['at']:.1f}-{s['until']:.1f} s into the range: {s['description']} (valence {s['valence']:+.1f}, arousal {s['arousal']:.1f})"
              for s in facts.get("scenes", []) if s.get("description")]
    if "range_valence" in facts:
        lines.append(f"mood of this range vs the whole clip: valence {facts['range_valence']:+.2f} vs {facts['clip_valence']:+.2f}, "
                     f"arousal {facts['range_arousal']:.2f} vs {facts['clip_arousal']:.2f}"
                     + (f" -> this range is {facts['mood_shift']}" if facts.get("mood_shift") else " -> about the same"))
    if facts.get("cues"):
        lines.append(f"expressive cues for this range's own mood ({facts['cues']['emotion']}): {facts['cues']['words']}")
    return "\n".join(lines) + "\nallowed energy words: " + "; ".join(vf.LEVEL_WORDS.values())


def suggest_edit(req):
    """Edit instructions for a selected range. With the creator's typed words (`words`) the ideas start from them
    and the range facts only fit them; without, they come from the range facts alone. Template fallback."""
    spec, (a, b), words = req["analysis"]["spec"], req["range"], (req.get("words") or "").strip()
    facts = vf.facts_for_range(spec, float(a), float(b))
    fallback = {"suggestions": vf.template_edit_suggestions(facts, words if has_llm() else to_english(words)), "source": "template", "facts": facts}
    if not has_llm():
        return fallback
    content = [{"type": "text", "text": (f"THE CREATOR'S WORDS for this range: {words}\n" if words else "")
                + f"Seed prompt of the track: {req.get('seed_prompt', '')}\nRANGE FACTS:\n{fact_lines(facts)}"}] + range_frames(req, a, b)
    try:
        out = claude(EDIT_SUGGEST_SYSTEM + (EDIT_WORDS_FIRST if words else ""), EDIT_SUGGEST_TOOL, content, max_tokens=600)
        out.update(source="llm:" + llm_mode(), facts=facts); return out
    except Exception as e:
        fallback["error"] = str(e)[:300]; return fallback


WHOLE_TRACK_WORDS = re.compile(r"\b(from|until|at)\s+\d+(\.\d+)?\s*s\b|for a scene of|\bdynamics\b|" + "|".join(map(re.escape, vf.LEVEL_WORDS.values())), re.I)


def edit_style(seed):
    """Rule-based "style" for a range edit: the seed's opening style part (genre, instruments) plus its tempo and key,
    without the clauses that describe the whole track (energy words, times, the scene). The edit prompt used to carry
    the whole seed: "loud horns ... In the style of: ... soft dynamics ... from 16 s ..." asked for both at once
    (docs/formative_results_1.md)."""
    head = style_part(seed) or seed.split(".")[0]
    keep = [c.strip() for c in re.split(r",|;", head) if c.strip() and not WHOLE_TRACK_WORDS.search(c)]
    tempo_key = re.findall(r"\d{2,3}\s*bpm|\b[A-G][#b]? (?:major|minor)\b|\b(?:major|minor) key\b", seed, re.I)
    return ", ".join(dict.fromkeys(keep + tempo_key))


def augment(req):
    """Stage D for a range edit: the creator's words (in English) plus one grounded clause, and the style the range
    keeps from the seed (`style`, used by the page instead of the whole seed prompt); template fallback."""
    spec, (a, b), instr = req["analysis"]["spec"], req["range"], to_english(req.get("instruction") or "")
    facts = vf.facts_for_range(spec, float(a), float(b))
    style = edit_style(req.get("seed_prompt") or "")
    fallback = {"instruction": vf.template_instruction(instr, facts, req.get("role")), "used_facts": [json.dumps(facts)], "why": "rule-based wording of the range facts",
                "style": style, "source": "template", "facts": facts}
    if not has_llm():
        return fallback
    content = [{"type": "text", "text": f"Seed prompt of the track: {req.get('seed_prompt', '')}\nCreator's words: {instr}\nRANGE FACTS:\n{fact_lines(facts)}"}] + range_frames(req, a, b)
    if req.get("role") == "contrast":   # the point is to leave the video's energy curve, so keep timing facts only
        content[0]["text"] += "\nThis is a deliberate contrast: add timing only, no energy words and no other moments than the one named."
    try:
        out = claude(AUGMENT_SYSTEM, AUGMENT_TOOL, content, max_tokens=400)
        if instr and instr.lower().rstrip(" .!") not in out["instruction"].lower():  # closing punctuation may change
            return fallback
        s = (out.get("style") or "").strip()
        if not s or len(s.split()) > 25 or WHOLE_TRACK_WORDS.search(s):   # missing, too long or still describing the whole track
            out["style"] = style
        out.update(source="llm:" + llm_mode(), facts=facts); return out
    except Exception as e:
        fallback["error"] = str(e)[:300]; return fallback


VIDEO_EXT = {".mp4", ".webm", ".mov", ".m4v", ".ogv", ".mkv"}


def clip_index(dirs):
    """{file name: path} of the video files directly inside the given folders; the first folder wins a name clash.
    Only these files can be served by /clips/<name>, so a request cannot reach anything else on disk."""
    out = {}
    for d in dirs:
        d = Path(d)
        if d.is_dir():
            for p in sorted(d.iterdir()):
                if p.is_file() and p.suffix.lower() in VIDEO_EXT:
                    out.setdefault(p.name, p)
    return out


SAVED_SUFFIX = ".analysis.json"   # a saved analysis sits next to its clip: clip.mp4 -> clip.analysis.json
RECENT = {}                        # sha256 of a clip -> its latest analysis, so /freeze can save exactly what was shown


def saved_analysis(dirs, digest):
    """The saved analysis of the clip with this sha256, if one of the listed clips has one; else None."""
    for p in clip_index(dirs).values():
        f = p.with_name(p.stem + SAVED_SUFFIX)
        if f.is_file():
            j = json.loads(f.read_text())
            measured = (j.get("analysis", {}).get("low", {}).get("measure") or {}).get("version")
            if j.get("sha256") == digest and measured == vf.MEASURE_VERSION:   # an older measurement is analysed again
                return dict(j["analysis"], frozen=True, saved_at=j.get("saved_at"))
    return None


class Handler(BaseHTTPRequestHandler):
    model = None
    clip_dirs = [ROOT / "samples" / "demo"]   # demo clips offered in the page; --clips and MUSIC_GEN_CLIPS add folders

    def send(self, code, body, ctype, **headers):
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in headers.items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            self.send(200, json.dumps({"model": self.model and self.model.name, "suggest": has_llm(), "analyze": True,
                                       "llm": llm_mode()}).encode(), "application/json")
        elif path in ("/", "/index.html"):
            self.send(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/clips":
            clips = [{"name": n, "size": p.stat().st_size, "saved": p.with_name(p.stem + SAVED_SUFFIX).is_file()}
                     for n, p in clip_index(self.clip_dirs).items()]
            self.send(200, json.dumps({"clips": clips}).encode(), "application/json")
        elif path.startswith("/clips/"):
            p = clip_index(self.clip_dirs).get(unquote(path[len("/clips/"):]))
            if p is None:
                return self.send(404, b"no such clip", "text/plain")
            self.send(200, p.read_bytes(), mimetypes.guess_type(p.name)[0] or "application/octet-stream")
        else:
            self.send(404, b"not found", "text/plain")

    def do_POST(self):
        url = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(url.query).items()}
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            if url.path == "/suggest":
                return self.send(200, json.dumps(suggest(json.loads(body))).encode(), "application/json")
            if url.path == "/analyze":   # a clip with a saved analysis gets it back unchanged, unless ?fresh=1
                digest = hashlib.sha256(body).hexdigest()
                out = None if q.get("fresh") else saved_analysis(self.clip_dirs, digest)
                if out is None:
                    out = RECENT[digest] = dict(analyze(body, q.get("name", "clip")), frozen=False)
                else:                    # a saved analysis: its contact sheets are still needed by the prompt writer
                    clip_sheets(body, q.get("name", "clip")); out = dict(out, clip_id=digest)
                return self.send(200, json.dumps(out).encode(), "application/json")
            if url.path == "/freeze":    # save the latest analysis of a listed clip next to it, for every later session
                p = clip_index(self.clip_dirs).get(q.get("name", ""))
                if p is None:
                    return self.send(404, b"only listed demo clips can keep a saved analysis", "text/plain")
                digest = hashlib.sha256(p.read_bytes()).hexdigest()
                if digest not in RECENT:
                    return self.send(409, b"analyse this clip first", "text/plain")
                a = {k: v for k, v in RECENT[digest].items() if k != "frozen"}
                p.with_name(p.stem + SAVED_SUFFIX).write_text(json.dumps(
                    {"clip": p.name, "sha256": digest, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"), "analysis": a}))
                return self.send(200, json.dumps({"saved": p.stem + SAVED_SUFFIX}).encode(), "application/json")
            if url.path == "/augment":
                return self.send(200, json.dumps(augment(json.loads(body))).encode(), "application/json")
            if url.path == "/compose":
                return self.send(200, json.dumps(compose(json.loads(body))).encode(), "application/json")
            if url.path == "/suggest_edit":
                return self.send(200, json.dumps(suggest_edit(json.loads(body))).encode(), "application/json")
            if url.path == "/analyze_hum":
                return self.send(200, json.dumps(analyze_hum(body)).encode(), "application/json")
            if url.path == "/spec":
                return self.send(200, json.dumps(merged_spec(json.loads(body))).encode(), "application/json")
            if url.path == "/classify_edit":   # requests the model cannot do, requests about the whole track
                return self.send(200, json.dumps(er.classify(json.loads(body).get("instruction", ""))).encode(), "application/json")
            if url.path == "/chips":   # keyword chips: from the whole clip, or from the selected range (rules, milliseconds)
                req = json.loads(body); spec, rng = req["analysis"]["spec"], req.get("range")
                chips = vf.range_chips(spec, *rng) if rng else vf.clip_chips(spec)
                return self.send(200, json.dumps({"chips": chips, "range": rng}).encode(), "application/json")
            if self.model is None:
                return self.send(404, b"no music model loaded (started with --no-music)", "text/plain")
            with LOCK:
                # every prompt reaches the model in English (a Korean script or instruction typed by hand, too)
                if url.path == "/generate":
                    req = json.loads(body)
                    audio, sr = self.model.generate(to_english(req["prompt"]), float(req["duration"]))
                elif url.path == "/edit":
                    audio, sr = read_wav(body)
                    audio, sr = self.model.edit(audio, sr, to_english(q["prompt"]), float(q["start"]), float(q["end"]),
                                                float(q.get("abrupt", 0)), float(q.get("change", 0.5)))
                elif url.path == "/hum":
                    audio, sr = read_wav(body)
                    audio, sr = self.model.from_audio(audio, sr, to_english(q["prompt"]), float(q.get("follow", 0.5)))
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
    ap.add_argument("--clips", action="append", default=[], metavar="DIR",
                    help="folder of demo videos to offer in the page (repeatable; MUSIC_GEN_CLIPS also works, "
                         "folders separated by ':'); samples/demo/ is always offered")
    a = ap.parse_args()
    Handler.clip_dirs += [Path(d) for d in a.clips + os.environ.get("MUSIC_GEN_CLIPS", "").split(os.pathsep) if d]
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
    print(f"{Handler.model.name if Handler.model else 'no music model'} ready at http://localhost:{a.port}; "
          f"language model: {llm_mode() or 'none (rule-based templates)'}; demo clips: {len(clip_index(Handler.clip_dirs))}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
