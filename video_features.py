"""Video -> structured features -> music spec, the deterministic part of the video-to-prompt pipeline.

Stages (see docs/video_to_prompt.md):
    A. low_level(path)            ffmpeg decodes the clip at a low rate and size; numpy computes per-second
                                  motion, cuts, brightness, saturation, warmth, a visual tempo estimate and peaks.
    C. music_spec(low, vlm=None)  fuses the numeric features with the optional VLM description (stage B,
                                  done in server.py) and maps them to a music spec with fixed, documented rules.
    facts_for_range(spec, a, b)   the facts of one time range, used to ground a range edit (stage D).
    template_instruction(...)     rule-based wording of those facts, the no-language-model fallback.

Only the standard library, numpy and the ffmpeg/ffprobe binaries are needed. Every threshold is a module
constant so the pilot can tune it; the rationale for each rule is in the docs file, not repeated here.
"""
import json
import subprocess

import numpy as np

# ---- stage A constants -------------------------------------------------------------------------------
FPS = 8            # decode rate, frames per second: enough for motion and cuts, cheap for a 60 s clip
WIDTH = 96         # decode width in pixels; height keeps the aspect ratio
CUT_HIST = 0.5     # colour histogram L1 distance (0..2) above which a frame starts a new shot
CUT_MOTION = 0.12  # and the frame difference must also jump above this (both, to avoid flashes)
AROUSAL_P = 95     # motion is normalised so that this percentile maps to 1.0 (robust to a single spike)
PEAK_MIN = 0.6     # a motion peak must reach this normalised arousal
PEAK_GAP = 2.0     # seconds between reported peaks
BPM_RANGE = (60, 180)
BPM_CONF = 0.3     # autocorrelation needed to trust the visual tempo

# ---- stage B input: contact sheets of small frames (docs/video_to_prompt.md, section 3) ---------------
SHEET_TILE = 256         # long edge of one frame, px: actions read from ~160, faces from ~256
SHEET_STEP = 0.5         # seconds between frames for short clips
SHEET_MAX = 70           # frames per clip; ~49 image tokens each at 144x256, so about 3,500 in all
SHEET_EDGE = 1568        # a sheet's long edge and pixel count stay under what the API would downscale
SHEET_PIXELS = 1_150_000

# ---- stage C constants -------------------------------------------------------------------------------
BPM_SLOW, BPM_FAST = 70, 150        # tempo at arousal 0 and 1 (linear in between)
MODE_T = 0.3                        # |valence| above this picks major/minor; below is left open
LEVELS = 5                          # dynamics levels; 1 = sparse/quiet, 5 = full/climactic
MIN_SEG = 2.0                       # seconds; shorter dynamics segments are merged into a neighbour
BUILD = 3.0                         # seconds of build-up before a hit point
HIT_CONF = 0.5                      # VLM key moments below this confidence are ignored
W_AROUSAL = {"motion": 0.6, "vlm": 0.3, "color": 0.1}       # with a VLM description
W_AROUSAL_NOVLM = {"motion": 0.85, "vlm": 0.0, "color": 0.15}
W_VALENCE_PEOPLE = {"vlm": 0.8, "color": 0.2}               # faces are a better valence cue than colour
W_VALENCE_NOPEOPLE = {"vlm": 0.5, "color": 0.5}
W_VALENCE_NOVLM = {"vlm": 0.0, "color": 1.0}

# Controlled vocabulary for dynamics levels: the only energy words the prompt writer may use.
LEVEL_WORDS = {1: "sparse and quiet", 2: "soft and laid back", 3: "a steady groove",
               4: "driving and building", 5: "full and climactic"}
DENSITY_WORDS = {"sparse": "sparse arrangement, few instruments", "medium": "moderate arrangement",
                 "full": "full arrangement, layered instruments"}


# ------------------------------------------------------------------------------------------------------
# Stage A: low-level features
# ------------------------------------------------------------------------------------------------------
def probe(path):
    """(width, height, duration_s) via ffprobe."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "json", str(path)],
                         capture_output=True, check=True).stdout
    j = json.loads(out)
    s = j["streams"][0]
    return int(s["width"]), int(s["height"]), float(j["format"]["duration"])


def decode(path, fps=FPS, width=WIDTH):
    """Decode the clip to uint8 RGB frames [n, h, w, 3] at a low rate and size."""
    w0, h0, dur = probe(path)
    h = max(2, int(round(width * h0 / w0 / 2)) * 2)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"fps={fps},scale={width}:{h}",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], capture_output=True, check=True).stdout
    n = len(raw) // (width * h * 3)
    return np.frombuffer(raw[: n * width * h * 3], dtype=np.uint8).reshape(n, h, width, 3), dur


# 3x5 bitmap glyphs for the time labels, so no image library is needed
_GLYPHS = {"0": "111101101101111", "1": "010110010010111", "2": "111001111100111", "3": "111001111001111",
           "4": "101101111001001", "5": "111100111001111", "6": "111100111101111", "7": "111001001001001",
           "8": "111101111101111", "9": "111101111001111", ".": "000000000000010", "s": "000011010001110"}


def _label(img, text, scale=2):
    """Write `text` in white on a black box at the top-left of an RGB uint8 image, in place."""
    w = (4 * len(text) + 1) * scale
    img[:7 * scale, :w] = 0
    for k, ch in enumerate(text):
        g = np.array([int(b) for b in _GLYPHS[ch]], bool).reshape(5, 3)
        g = np.kron(g, np.ones((scale, scale), bool))
        y, x = scale, (1 + 4 * k) * scale
        img[y:y + g.shape[0], x:x + g.shape[1]][g] = 255


def _jpeg(rgb):
    h, w = rgb.shape[:2]
    return subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-i", "pipe:0",
                           "-q:v", "3", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"],
                          input=np.ascontiguousarray(rgb).tobytes(), capture_output=True, check=True).stdout


def sheet_step(dur):
    """Seconds between frames: SHEET_STEP for short clips, wider for long ones so at most SHEET_MAX frames."""
    return max(SHEET_STEP, dur / SHEET_MAX)


def contact_sheets(path, dur=None):
    """Stage B input: one frame every sheet_step(dur) seconds (at the middle of each step), SHEET_TILE px on the
    long edge, each labelled with its time, tiled left to right and top to bottom into as few JPEG sheets as fit
    under SHEET_EDGE / SHEET_PIXELS. Returns (step, [(first_t, last_t, jpeg bytes)])."""
    w0, h0, d = probe(path); dur = dur or d
    tw, th = (SHEET_TILE, max(2, round(SHEET_TILE * h0 / w0 / 2) * 2)) if w0 >= h0 else (max(2, round(SHEET_TILE * w0 / h0 / 2) * 2), SHEET_TILE)
    step = sheet_step(dur); n = max(1, min(SHEET_MAX, int(dur / step)))
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{step / 2:.3f}", "-i", str(path), "-vf", f"fps=1/{step:.4f},scale={tw}:{th}",
                          "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], capture_output=True, check=True).stdout
    frames = np.frombuffer(raw[: len(raw) // (tw * th * 3) * tw * th * 3], np.uint8).reshape(-1, th, tw, 3).copy()
    gap = 4; cols = max(1, SHEET_EDGE // (tw + gap))
    rows = max(1, min(SHEET_EDGE // (th + gap), SHEET_PIXELS // (cols * (tw + gap) * (th + gap))))
    out = []
    for k in range(0, len(frames), cols * rows):
        chunk = frames[k:k + cols * rows]; c = min(cols, len(chunk)); r = -(-len(chunk) // cols)
        sheet = np.full((r * (th + gap) - gap, c * (tw + gap) - gap, 3), 255, np.uint8)
        for i, f in enumerate(chunk):
            t = step / 2 + (k + i) * step; _label(f, f"{t:.1f}s")
            y, x = (i // cols) * (th + gap), (i % cols) * (tw + gap); sheet[y:y + th, x:x + tw] = f
        out.append((round(step / 2 + k * step, 2), round(step / 2 + (k + len(chunk) - 1) * step, 2), _jpeg(sheet)))
    return step, out


def frame_stats(frames):
    """Per-frame signals from uint8 RGB frames: motion, hist_dist, brightness, saturation, warmth (all 0..1-ish)."""
    f = frames.astype(np.float32) / 255
    gray = f.mean(axis=3)                                     # [n, h, w]
    mx, mn = f.max(axis=3), f.min(axis=3)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    brightness = gray.mean(axis=(1, 2))
    saturation = sat.mean(axis=(1, 2))
    warmth = (f[..., 0] - f[..., 2]).mean(axis=(1, 2)) * 0.5 + 0.5   # red minus blue, mapped to 0..1
    motion = np.zeros(len(f)); hist_dist = np.zeros(len(f))
    hists = [np.concatenate([np.histogram(f[i, ..., c], bins=8, range=(0, 1))[0] for c in range(3)]).astype(np.float32)
             for i in range(len(f))]
    hists = [h / max(h.sum(), 1) for h in hists]
    for i in range(1, len(f)):
        motion[i] = np.abs(gray[i] - gray[i - 1]).mean()
        hist_dist[i] = np.abs(hists[i] - hists[i - 1]).sum()
    return {"motion": motion, "hist_dist": hist_dist, "brightness": brightness, "saturation": saturation, "warmth": warmth}


def visual_bpm(motion, fps):
    """Tempo of repetitive motion from the autocorrelation of the frame-difference signal. (bpm, confidence)."""
    x = motion - motion.mean()
    if len(x) < 2 * fps or np.abs(x).max() < 1e-6:
        return None, 0.0
    ac = np.correlate(x, x, mode="full")[len(x) - 1:]
    ac = ac / max(ac[0], 1e-9)
    lo, hi = int(round(fps * 60 / BPM_RANGE[1])), int(round(fps * 60 / BPM_RANGE[0]))
    hi = min(hi, len(ac) - 1)
    if hi <= lo:
        return None, 0.0
    lag = lo + int(np.argmax(ac[lo:hi + 1]))
    # refine the lag with a parabolic fit around the maximum for sub-frame resolution
    if 0 < lag < len(ac) - 1:
        y0, y1, y2 = ac[lag - 1], ac[lag], ac[lag + 1]
        d = y0 - 2 * y1 + y2
        lag = lag + (0.5 * (y0 - y2) / d if abs(d) > 1e-9 else 0)
    conf = float(ac[int(round(lag))])
    return float(60 * fps / lag), max(0.0, conf)


def low_level(path):
    """Stage A for a clip on disk. Returns a JSON-serialisable dict of per-second bins and summaries."""
    frames, dur = decode(path)
    st = frame_stats(frames)
    n_sec = int(np.ceil(dur))
    fps = FPS
    cuts = []
    for i in range(1, len(frames)):
        if st["hist_dist"][i] > CUT_HIST and st["motion"][i] > CUT_MOTION:
            t = i / fps
            if not cuts or t - cuts[-1] > 0.5:
                cuts.append(round(t, 2))
    # motion without cut frames (a cut is not movement), normalised to a robust 0..1 arousal signal
    m = st["motion"].copy()
    for t in cuts:
        m[int(round(t * fps))] = m[max(0, int(round(t * fps)) - 1)]
    scale = max(float(np.percentile(m, AROUSAL_P)), 1e-6)
    a_frame = np.clip(m / scale, 0, 1)
    k = max(1, int(fps * 0.5))                                 # 0.5 s box smoothing
    a_smooth = np.convolve(a_frame, np.ones(k) / k, mode="same")

    def bins(x):
        return [float(np.mean(x[int(s * fps):max(int(s * fps) + 1, int((s + 1) * fps))])) if int(s * fps) < len(x) else 0.0
                for s in range(n_sec)]

    arousal = bins(a_smooth)
    peaks = []
    for s in range(n_sec):
        v = arousal[s]
        if v >= PEAK_MIN and v >= max(arousal[max(0, s - 1):s + 2]) and (not peaks or s + 0.5 - peaks[-1]["t"] >= PEAK_GAP):
            # refine the time inside the second with the frame-level signal
            seg = a_smooth[int(s * fps):int((s + 1) * fps)]
            t = s + (int(np.argmax(seg)) + 0.5) / fps if len(seg) else s + 0.5
            peaks.append({"t": round(float(t), 2), "arousal": round(float(v), 3)})
    bpm, conf = visual_bpm(m, fps)
    return {"duration": round(dur, 3), "fps": fps, "seconds": n_sec,
            "arousal": [round(v, 3) for v in arousal],
            "brightness": [round(v, 3) for v in bins(st["brightness"])],
            "saturation": [round(v, 3) for v in bins(st["saturation"])],
            "warmth": [round(v, 3) for v in bins(st["warmth"])],
            "cuts": cuts, "peaks": peaks,
            "visual_bpm": None if bpm is None else round(bpm, 1), "visual_bpm_conf": round(conf, 3)}


# ------------------------------------------------------------------------------------------------------
# Stage C: fusion and music spec
# ------------------------------------------------------------------------------------------------------
def _color_affect(low):
    """Per-second colour valence and arousal in -1..1 / 0..1 from brightness and saturation
    (Valdez & Mehrabian 1994: pleasure = .69 B + .22 S, arousal = -.31 B + .60 S, standardised predictors)."""
    b, s = np.array(low["brightness"]), np.array(low["saturation"])
    bz, sz = 2 * b - 1, 2 * s - 1                               # 0..1 -> -1..1, a crude standardisation
    val = np.clip((0.69 * bz + 0.22 * sz) / 0.91, -1, 1)
    aro = np.clip(0.5 + (-0.31 * bz + 0.60 * sz) / 0.91 * 0.5, 0, 1)
    return val, aro


def _vlm_curves(vlm, n):
    """Per-second valence/arousal from the VLM segments (None if no VLM)."""
    if not vlm:
        return None, None
    g = vlm.get("global", {})
    val = np.full(n, float(g.get("valence", 0))); aro = np.full(n, float(g.get("arousal", 0.5)))
    for seg in vlm.get("segments", []):
        a, b = int(max(0, np.floor(seg["start"]))), int(min(n, np.ceil(seg["end"])))
        if b > a:
            val[a:b] = float(seg.get("valence", g.get("valence", 0)))
            aro[a:b] = float(seg.get("arousal", g.get("arousal", 0.5)))
    return val, aro


def fuse(low, vlm=None):
    """Combine stage A and stage B into per-second valence (-1..1) and arousal (0..1) plus a global valence."""
    n = low["seconds"]
    c_val, c_aro = _color_affect(low)
    m_aro = np.array(low["arousal"])
    v_val, v_aro = _vlm_curves(vlm, n)
    g = (vlm or {}).get("global", {})
    # faces (even cartoon ones) carry valence: people visible or a readable facial expression
    people = bool(vlm and (g.get("people_count", 0) > 0 or g.get("facial_affect", "none") != "none"))
    wa = W_AROUSAL if vlm else W_AROUSAL_NOVLM
    wv = (W_VALENCE_PEOPLE if people else W_VALENCE_NOPEOPLE) if vlm else W_VALENCE_NOVLM
    aro = wa["motion"] * m_aro + wa["color"] * c_aro + (wa["vlm"] * v_aro if v_aro is not None else 0)
    val = wv["color"] * c_val + (wv["vlm"] * v_val if v_val is not None else 0)
    return {"valence": [round(float(x), 3) for x in val], "arousal": [round(float(x), 3) for x in np.clip(aro, 0, 1)],
            "valence_mean": round(float(val.mean()), 3), "arousal_mean": round(float(aro.mean()), 3),
            "people": people, "weights": {"arousal": wa, "valence": wv}}


def _levels(arousal):
    """Quantise arousal to LEVELS steps and merge into runs no shorter than MIN_SEG seconds: [[start, end, level]]."""
    lv = [1 + int(round((LEVELS - 1) * a)) for a in arousal]
    runs = []
    for i, l in enumerate(lv):
        if runs and runs[-1][2] == l:
            runs[-1][1] = i + 1
        else:
            runs.append([i, i + 1, l])
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for i, r in enumerate(runs):
            if r[1] - r[0] < MIN_SEG:
                j = i - 1 if i > 0 and (i == len(runs) - 1 or abs(runs[i - 1][2] - r[2]) <= abs(runs[i + 1][2] - r[2])) else i + 1
                nb = runs[j]
                nb[0], nb[1] = min(nb[0], r[0]), max(nb[1], r[1])
                runs.pop(i); changed = True; break
    # a merge can leave equal neighbours; join them
    out = []
    for r in runs:
        if out and out[-1][2] == r[2]:
            out[-1][1] = r[1]
        else:
            out.append(r)
    return [[float(a), float(b), int(l)] for a, b, l in out]


def _bpm(fused, low):
    a = fused["arousal_mean"]
    from_arousal = BPM_SLOW + (BPM_FAST - BPM_SLOW) * a
    vb, conf = low.get("visual_bpm"), low.get("visual_bpm_conf", 0)
    if vb and conf >= BPM_CONF:
        # choose the octave (x0.5, x1, x2) of the visual tempo closest to the arousal tempo, inside BPM_RANGE
        cands = [vb * k for k in (0.5, 1, 2) if BPM_RANGE[0] <= vb * k <= BPM_RANGE[1]]
        if cands:
            return int(round(min(cands, key=lambda c: abs(c - from_arousal)) / 2) * 2), "visual_period"
    return int(round(from_arousal / 2) * 2), "arousal"


def music_spec(low, vlm=None):
    """Stage C: the rule-based music spec. Deterministic for a given (low, vlm)."""
    fused = fuse(low, vlm)
    dur = low["duration"]
    bpm, bpm_src = _bpm(fused, low)
    v = fused["valence_mean"]
    mode = "major" if v > MODE_T else "minor" if v < -MODE_T else "open"
    arc = _levels(fused["arousal"])
    arc[-1][1] = round(dur, 2)
    hits = []
    for p in low["peaks"]:
        hits.append({"t": p["t"], "event": "motion peak", "source": "motion", "confidence": p["arousal"]})
    for k in sorted((vlm or {}).get("key_moments", []), key=lambda k: float(k["t"])):
        if float(k.get("confidence", 0)) >= HIT_CONF:
            # a motion peak within 1 s of a VLM moment is the same event: keep the VLM's words. A second VLM moment
            # near the same peak (jump, then landing) stays a separate hit so neither is lost.
            near = [h for h in hits if abs(h["t"] - float(k["t"])) <= 1.0 and h["source"] == "motion"]
            if near:
                near[0].update({"event": k["event"], "source": "motion+vlm", "confidence": max(near[0]["confidence"], float(k["confidence"]))})
            else:
                hits.append({"t": round(float(k["t"]), 2), "event": k["event"], "source": "vlm", "confidence": float(k["confidence"])})
    if vlm and isinstance(vlm.get("key_moments"), list):
        # the VLM saw the whole clip (contact sheets): a motion peak it did not confirm is usually camera movement
        # (a moving car, a shaky shot), so it is dropped; without a VLM the motion peaks are all there is
        hits = [h for h in hits if h["source"] != "motion"]
    hits.sort(key=lambda h: h["t"])
    for h in hits:
        h["build_from"] = round(max(0.0, h["t"] - BUILD), 2)
    sections = [0.0] + [t for t in low["cuts"]]
    for seg in (vlm or {}).get("segments", []):
        if seg["start"] > 0.5 and all(abs(seg["start"] - s) > 1.0 for s in sections):
            sections.append(round(float(seg["start"]), 2))
    sections = sorted(set(sections))
    bounds = [[sections[i], sections[i + 1] if i + 1 < len(sections) else round(dur, 2)] for i in range(len(sections))]
    a = fused["arousal_mean"]
    density = "sparse" if a < 1 / 3 else "medium" if a < 2 / 3 else "full"
    g = (vlm or {}).get("global", {})
    return {"bpm": bpm, "bpm_source": bpm_src, "mode": mode, "valence": v, "arousal": a,
            "brightness": "bright" if np.mean(low["brightness"]) > 0.5 else "dark",
            "warmth": "warm" if np.mean(low["warmth"]) > 0.52 else "cool" if np.mean(low["warmth"]) < 0.48 else "neutral",
            "arc": arc, "hits": hits, "sections": bounds, "density": density,
            "cut_rate": round(len(low["cuts"]) / max(dur, 1e-6), 3),
            "mood_tags": list(g.get("mood_tags", []))[:5], "setting": g.get("setting", ""), "activity": g.get("activity", ""),
            "people_count": int(g.get("people_count", 0) or 0), "facial_affect": g.get("facial_affect", "none"),
            "fused": fused}


# ------------------------------------------------------------------------------------------------------
# Stage D support: facts of a range, and the rule-based wording
# ------------------------------------------------------------------------------------------------------
def facts_for_range(spec, start, end):
    """What the analysis says about [start, end]: level at the start and end, hits and section changes inside."""
    def level_at(t):
        for a, b, l in spec["arc"]:
            if a <= t < b:
                return l
        return spec["arc"][-1][2]
    lv_in, lv_out = level_at(start), level_at(max(start, end - 0.01))
    peak_lv = max([l for a, b, l in spec["arc"] if a < end and b > start] or [lv_in])
    hits = [h for h in spec["hits"] if start <= h["t"] <= end]
    cuts = [b[0] for b in spec["sections"][1:] if start < b[0] < end]
    return {"start": start, "end": end, "level_in": lv_in, "level_out": lv_out, "level_peak": peak_lv,
            "hits": [{"t": h["t"], "at": round(h["t"] - start, 1), "event": h["event"], "build_from": h["build_from"]} for h in hits],
            "cuts": [round(c, 1) for c in cuts], "bpm": spec["bpm"], "mode": spec["mode"]}


def template_edit_suggestions(facts):
    """Three rule-based edit instructions for a range: one per direction the facts support (the no-language-model path)."""
    lo, hi = LEVEL_WORDS[max(1, min(facts["level_in"], facts["level_out"]) - 1)], LEVEL_WORDS[min(LEVELS, facts["level_peak"] + 1)]
    out = []
    if facts["hits"]:
        h = facts["hits"][0]
        out.append({"instruction": f"build to a peak on the {h['event']}", "why": f"key moment {h['at']:.1f} s into the range"})
    elif facts["cuts"]:
        out.append({"instruction": "mark the scene change with an accent", "why": f"scene change {facts['cuts'][0] - facts['start']:.1f} s into the range"})
    if facts["level_out"] > facts["level_in"]:
        out.append({"instruction": f"build up from {LEVEL_WORDS[facts['level_in']]} to {LEVEL_WORDS[facts['level_out']]}", "why": "the video's energy rises across this range"})
    elif facts["level_out"] < facts["level_in"]:
        out.append({"instruction": f"settle from {LEVEL_WORDS[facts['level_in']]} to {LEVEL_WORDS[facts['level_out']]}", "why": "the video's energy drops across this range"})
    else:
        out.append({"instruction": f"more intense, {hi}", "why": f"the video stays {LEVEL_WORDS[facts['level_in']]} here; a lift is one option"})
    out.append({"instruction": f"calmer, {lo}", "why": "the opposite direction, to compare"})
    return out[:3]


def template_instruction(instruction, facts):
    """Rule-based grounding clause appended to the user's words (the no-language-model path)."""
    parts = []
    if facts["hits"] and facts["hits"][0]["event"].lower() not in instruction.lower():
        h = facts["hits"][0]
        parts.append(f"hit the accent on the {h['event']} {h['at']:.1f} s into the range, building for about {min(BUILD, h['at']):.0f} s before it")
    if facts["level_out"] > facts["level_in"]:
        parts.append(f"energy rises from {LEVEL_WORDS[facts['level_in']]} to {LEVEL_WORDS[facts['level_out']]}")
    elif facts["level_out"] < facts["level_in"]:
        parts.append(f"energy settles from {LEVEL_WORDS[facts['level_in']]} to {LEVEL_WORDS[facts['level_out']]}")
    else:
        parts.append(f"keep the energy {LEVEL_WORDS[facts['level_in']]}")
    if facts["cuts"]:
        parts.append("mark the scene change at " + ", ".join(f"{c - facts['start']:.1f} s" for c in facts["cuts"]) + " into the range")
    text = instruction.strip().rstrip(".")
    return (text + "; " if text else "") + "; ".join(parts)


def spec_summary(spec):
    """One line for the UI and for the prompt writer's context."""
    hits = ", ".join(f"{h['event']} at {h['t']:.1f}s" for h in spec["hits"][:3]) or "none"
    arc = " -> ".join(f"{LEVEL_WORDS[l]} ({a:.0f}-{b:.0f}s)" for a, b, l in spec["arc"])
    mode = f"{spec['key']} (from the hum)" if spec.get("key") else f"{spec['mode']} mode"
    hum = spec.get("hum")
    tail = ""
    if hum:
        used = [k for k, v in hum["applied"].items() if v]
        tail = (f"; hum: {hum['bpm'] or '?'} bpm, {hum['key'] or 'key unclear'}"
                + (f" ({' and '.join(used)} follow the hum)" if used else " (too unclear to use; video values kept)"))
    return (f"{spec['bpm']} bpm ({spec['bpm_source']}), {mode}, {spec['brightness']}/{spec['warmth']}, "
            f"{spec['density']} density; energy: {arc}; key moments: {hits}{tail}")
