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
MOTION_FLOOR, MOTION_REF = 0.002, 0.10   # fixed log scale for every clip: a mean grey change per frame (8 fps) of 0.002
                   # (sensor noise, a still shot) is 0 and 0.10 (fast action, a whip pan) is 1. Log, so a calm clip keeps
                   # its own ups and downs while still reading calmer than a busy one. Measured p95 on five clips:
                   # 0.02 (slow fog) to 0.19 (fast cuts)
PEAK_MIN = 0.75    # a motion peak must reach this arousal on that fixed scale
MEASURE_VERSION = "m2"   # bump when anything above changes: saved analyses of another version are not reused
PEAK_GAP = 2.0     # seconds between reported peaks
BPM_RANGE = (60, 180)
BPM_CONF = 0.3     # autocorrelation needed to trust the visual tempo

# ---- stage C constants -------------------------------------------------------------------------------
BPM_SLOW, BPM_FAST = 70, 150        # tempo at arousal 0 and 1 (linear in between)
MODE_T = 0.3                        # |valence| above this picks major/minor; below is left open
MOOD_SHIFT = 0.15                   # a range whose valence/arousal differs from the clip mean by more than this is "a different mood"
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

# Expressive cues per emotion quadrant (valence sign x arousal), from Eerola, Friberg & Bresin (2013), Table 3:
# predictions after Juslin & Scherer (2005), checked against their listening results. Only cues where the
# prediction and the result agree are kept (register is dropped for "tense" and "peaceful", where they disagree).
# Tempo and mode are not here: the tempo and mode rules already set them.
CUE_AROUSAL = 0.5                   # arousal at or above this is the "active" half (0.5 = ordinary activity on the stage B anchors)
CUES = {"happy": "high register, detached staccato playing",
        "tense": "strong dynamics, brighter and sharper timbre such as brass or bowed strings",
        "sad": "low register, soft dynamics, legato playing, dark timbre",
        "peaceful": "soft dynamics, legato playing, soft dull timbre such as flute or felt piano",
        "active": "detached staccato playing",                # valence unclear: only the cues shared by happy and tense
        "calm": "soft dynamics, legato playing"}              # valence unclear: only the cues shared by sad and peaceful


def expressive_cues(valence, arousal):
    """{"emotion", "words"} for a valence (-1..1) and arousal (0..1); valence within MODE_T of 0 counts as unclear."""
    active = arousal >= CUE_AROUSAL
    emotion = ("happy" if active else "peaceful") if valence > MODE_T else ("tense" if active else "sad") if valence < -MODE_T \
        else ("active" if active else "calm")
    return {"emotion": emotion, "words": CUES[emotion]}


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


def jpeg_frames(path, times, width=512):
    """JPEG bytes of the frames nearest to the given times (for the VLM), via ffmpeg, no image library."""
    out = []
    for t in times:
        jpg = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
                              "-vf", f"scale={width}:-2", "-q:v", "4", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"],
                             capture_output=True, check=True).stdout
        if jpg:
            out.append((float(t), jpg))
    return out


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
    # motion without cut frames (a cut is not movement), on one fixed scale for every clip, so a calm clip stays calm
    m = st["motion"].copy()
    for t in cuts:
        m[int(round(t * fps))] = m[max(0, int(round(t * fps)) - 1)]
    a_frame = np.clip(np.log(np.maximum(m, MOTION_FLOOR) / MOTION_FLOOR) / np.log(MOTION_REF / MOTION_FLOOR), 0, 1)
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
    # the clip's own most active moments, whatever their size: only to choose which frames the VLM sees
    local = sorted((v, s) for s, v in enumerate(arousal) if v > 0 and v >= max(arousal[max(0, s - 1):s + 2]))[::-1]
    salient = []
    for v, s in local:
        if all(abs(s - x) >= PEAK_GAP for x in salient):
            salient.append(s)
    bpm, conf = visual_bpm(m, fps)
    return {"measure": {"version": MEASURE_VERSION, "fps": fps, "width": WIDTH, "motion_scale": "log", "motion_floor": MOTION_FLOOR, "motion_ref": MOTION_REF, "smooth_s": 0.5,
                        "cut_hist": CUT_HIST, "cut_motion": CUT_MOTION, "peak_min": PEAK_MIN},
            "duration": round(dur, 3), "fps": fps, "seconds": n_sec,
            "motion": [round(v, 4) for v in bins(m)],
            "arousal": [round(v, 3) for v in arousal],
            "salient": [{"t": s + 0.5, "arousal": round(float(arousal[s]), 3)} for s in sorted(salient[:3])],
            "brightness": [round(v, 3) for v in bins(st["brightness"])],
            "saturation": [round(v, 3) for v in bins(st["saturation"])],
            "warmth": [round(v, 3) for v in bins(st["warmth"])],
            "cuts": cuts, "peaks": peaks,
            "visual_bpm": None if bpm is None else round(bpm, 1), "visual_bpm_conf": round(conf, 3)}


def vlm_sample_times(low, n_even=6, n_event=6):
    """Times to show the VLM: evenly spaced frames plus frames just before/at the strongest events: motion peaks
    (largest first), then cuts, then the clip's own most active moments."""
    dur = low["duration"]
    times = [(i + 0.5) / n_even * dur for i in range(n_even)]
    events = [p["t"] for p in sorted(low["peaks"], key=lambda p: -p["arousal"])] + list(low["cuts"]) \
        + [x["t"] for x in low.get("salient", [])]
    events = [t for i, t in enumerate(events) if all(abs(t - u) > 0.5 for u in events[:i])][:n_event]
    for t in events:
        times += [max(0, t - 0.5), min(dur - 0.05, t + 0.1)]
    times = sorted({round(min(max(t, 0), max(dur - 0.05, 0)), 2) for t in times})
    out = []
    for t in times:                                             # drop near-duplicates
        if not out or t - out[-1] > 0.3:
            out.append(t)
    return out


# ------------------------------------------------------------------------------------------------------
# Stage C: fusion and music spec
# ------------------------------------------------------------------------------------------------------
def measurement_block(low):
    """Stage A's numbers as the VLM receives them: one fixed, versioned format for every clip, with the definitions,
    so the model reads the same quantities the same way each time. Stored with the analysis as `vlm_input`."""
    M = low.get("measure", {})
    rows = [f"{s:>3} | {a:.2f} | {b:.2f} | {c:.2f}" for s, (a, b, c) in enumerate(zip(low["arousal"], low["brightness"], low["saturation"]))]
    return "\n".join([
        f"MEASUREMENTS (computed by code with the same settings for every clip; version {M.get('version', '?')})",
        f"clip length: {low['duration']:.1f} s, analysed at {M.get('fps', FPS)} frames per second",
        f"motion: how much the picture changes per second, 0 to 1 on a FIXED logarithmic scale shared by all clips "
        f"(0 = a still shot, 0.5 = slow drift or gentle movement, 1 = fast action or a whip pan); a calm clip has small "
        f"values, do not rescale them",
        "brightness: mean grey level, 0 dark to 1 bright; colourfulness: mean saturation, 0 grey to 1 vivid",
        "cuts (s): " + (", ".join(f"{t:.2f}" for t in low["cuts"]) or "none"),
        "motion peaks (s): " + (", ".join(f"{p['t']:.2f}" for p in low["peaks"]) or "none"),
        "second | motion | brightness | colourfulness", *rows])


def _color_affect(low):
    """Per-second colour valence and arousal in -1..1 / 0..1 from brightness and saturation
    (Valdez & Mehrabian 1994: pleasure = .69 B + .22 S, arousal = -.31 B + .60 S, standardised predictors)."""
    b, s = np.array(low["brightness"]), np.array(low["saturation"])
    bz, sz = 2 * b - 1, 2 * s - 1                               # 0..1 -> -1..1, a crude standardisation
    val = np.clip((0.69 * bz + 0.22 * sz) / 0.91, -1, 1)
    aro = np.clip(0.5 + (-0.31 * bz + 0.60 * sz) / 0.91 * 0.5, 0, 1)
    return val, aro


def clean_segments(segments, dur):
    """The VLM's segments made usable: inside [0, dur], in time order, and not overlapping (a segment that starts
    inside the previous one ends that one there). Deterministic, so the same VLM answer always gives the same spec."""
    segs = sorted((dict(s, start=max(0.0, min(float(s["start"]), dur)), end=max(0.0, min(float(s["end"]), dur)))
                   for s in segments if "start" in s and "end" in s), key=lambda s: s["start"])
    for a, b in zip(segs, segs[1:]):
        a["end"] = min(a["end"], b["start"])
    return [s for s in segs if s["end"] - s["start"] > 1e-6]


def _vlm_curves(vlm, n):
    """Per-second valence/arousal from the VLM segments (None if no VLM)."""
    if not vlm:
        return None, None
    g = vlm.get("global", {})
    val = np.full(n, float(g.get("valence", 0))); aro = np.full(n, float(g.get("arousal", 0.5)))
    for seg in clean_segments(vlm.get("segments", []), float(n)):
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
    hits.sort(key=lambda h: h["t"])
    for h in hits:
        h["build_from"] = round(max(0.0, h["t"] - BUILD), 2)
    sections = [0.0] + [t for t in low["cuts"]]
    for seg in clean_segments((vlm or {}).get("segments", []), dur):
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
            "arc": arc, "hits": hits, "sections": bounds, "density": density, "cues": expressive_cues(v, a),
            "scenes": [{"start": round(float(s["start"]), 2), "end": round(float(s["end"]), 2), "label": s.get("label", ""), "description": s.get("description", ""),
                        "valence": float(s.get("valence", g.get("valence", 0))), "arousal": float(s.get("arousal", g.get("arousal", 0.5)))}
                       for s in clean_segments((vlm or {}).get("segments", []), dur)],
            "cut_rate": round(len(low["cuts"]) / max(dur, 1e-6), 3),
            "mood_tags": list(g.get("mood_tags", []))[:5], "setting": g.get("setting", ""), "activity": g.get("activity", ""), "subject": g.get("subject", ""),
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
    scenes = [{"at": round(max(0.0, s["start"] - start), 1), "until": round(min(end, s["end"]) - start, 1), "description": s["description"],
               "valence": s["valence"], "arousal": s["arousal"]} for s in spec.get("scenes", []) if s["start"] < end and s["end"] > start]
    fused = spec.get("fused") or {}
    a, b = int(max(0, np.floor(start))), int(max(np.ceil(end), np.floor(start) + 1))
    rv = float(np.mean(fused["valence"][a:b])) if fused.get("valence") and len(fused["valence"]) > a else spec["valence"]
    ra = float(np.mean(fused["arousal"][a:b])) if fused.get("arousal") and len(fused["arousal"]) > a else spec["arousal"]
    shift = []
    if rv - spec["valence"] > MOOD_SHIFT: shift.append("brighter")
    elif spec["valence"] - rv > MOOD_SHIFT: shift.append("darker")
    if ra - spec["arousal"] > MOOD_SHIFT: shift.append("more agitated")
    elif spec["arousal"] - ra > MOOD_SHIFT: shift.append("calmer")
    return {"start": start, "end": end, "level_in": lv_in, "level_out": lv_out, "level_peak": peak_lv,
            "hits": [{"t": h["t"], "at": round(h["t"] - start, 1), "event": h["event"], "build_from": h["build_from"]} for h in hits],
            "cuts": [round(c, 1) for c in cuts], "bpm": spec["bpm"], "mode": spec["mode"], "scenes": scenes,
            "range_valence": round(rv, 2), "range_arousal": round(ra, 2), "clip_valence": spec["valence"], "clip_arousal": spec["arousal"],
            "cues": expressive_cues(rv, ra),
            "mood_shift": " and ".join(shift)}


def template_edit_suggestions(facts):
    """Three rule-based edit instructions for a range, one per role (the no-language-model path):
    accent = sound a concrete on-screen moment; contrast = deliberately depart from the track's overall mood;
    follow = the energy direction of the range."""
    # accent: the key moment if there is one, else the scene description, else the scene change
    if facts["hits"]:
        h = facts["hits"][0]
        accent = {"instruction": f"a soft cymbal swell into one warm piano chord on the {h['event']}, then a beat of silence",
                  "why": f"key moment {h['at']:.1f} s into the range: {h['event']}"}
    elif facts["scenes"] and facts["scenes"][0]["description"]:
        d = facts["scenes"][0]["description"]
        accent = {"instruction": f"add light hand percussion that follows this: {d[:60].rstrip('.')}",
                  "why": f"on screen here: {d}"}
    elif facts["cuts"]:
        accent = {"instruction": "mark the scene change with a soft cymbal swell and a low cello note",
                  "why": f"scene change {facts['cuts'][0] - facts['start']:.1f} s into the range"}
    else:
        accent = {"instruction": "add a gentle plucked guitar counter-melody on top", "why": "no distinct moment in this range; a new layer makes the change audible"}
    # contrast: go against the clip's overall mood, with the range's own mood or a scene change as the reason
    busy_track = facts["clip_arousal"] >= 0.5                 # go against the track's overall character, not the range's
    contrast = {"instruction": ("strip everything back to solo felt piano, sparse and quiet, no drums" if busy_track
                                else "open into a full and climactic string ensemble with warm low drums"),
                "why": (f"this range reads {facts['mood_shift']} than the clip as a whole; a deliberate contrast with the track's overall mood" if facts["mood_shift"]
                        else "a deliberate counterpoint to the track's overall mood, so the change is unmistakable")}
    # follow: the energy direction inside the range
    if facts["level_out"] > facts["level_in"]:
        follow = {"instruction": f"build up from {LEVEL_WORDS[facts['level_in']]} to {LEVEL_WORDS[facts['level_out']]}", "why": "the video's energy rises across this range"}
    elif facts["level_out"] < facts["level_in"]:
        follow = {"instruction": f"settle from {LEVEL_WORDS[facts['level_in']]} to {LEVEL_WORDS[facts['level_out']]}", "why": "the video's energy drops across this range"}
    else:
        hi = LEVEL_WORDS[min(LEVELS, facts["level_peak"] + 1)]
        follow = {"instruction": f"lift the whole range to {hi} with brushed drums and upright bass", "why": f"the video stays {LEVEL_WORDS[facts['level_in']]} here; one level up keeps the shape but is audible"}
    return [dict(accent, role="accent"), dict(contrast, role="contrast"), dict(follow, role="follow")]


def template_instruction(instruction, facts, role=None):
    """Rule-based grounding clause appended to the user's words (the no-language-model path)."""
    parts = []
    if role != "contrast" and facts["hits"] and facts["hits"][0]["event"].lower() not in instruction.lower():
        h = facts["hits"][0]
        parts.append(f"hit the accent on the {h['event']} {h['at']:.1f} s into the range, building for about {min(BUILD, h['at']):.0f} s before it")
    names_level = role == "contrast" or any(w in instruction.lower() for w in LEVEL_WORDS.values())
    if names_level:
        pass                                                    # the creator (or a suggestion) already set the energy
    elif facts["level_out"] > facts["level_in"]:
        parts.append(f"energy rises from {LEVEL_WORDS[facts['level_in']]} to {LEVEL_WORDS[facts['level_out']]}")
    elif facts["level_out"] < facts["level_in"]:
        parts.append(f"energy settles from {LEVEL_WORDS[facts['level_in']]} to {LEVEL_WORDS[facts['level_out']]}")
    else:
        parts.append(f"keep the energy {LEVEL_WORDS[facts['level_in']]}")
    if facts["cuts"]:
        parts.append("mark the scene change at " + ", ".join(f"{c - facts['start']:.1f} s" for c in facts["cuts"]) + " into the range")
    text = instruction.strip().rstrip(".")
    return (text + "; " if text else "") + "; ".join(parts)


SHAPE_MIN = 0.2      # a dynamics run shorter than this share of the clip is merged away if its level is within 1 of a neighbour


def arc_shape(arc, dur):
    """The energy arc reduced to its main shape: short runs within one level of a neighbour are merged into it, so
    small ups and downs disappear but a real peak or drop (two levels or more) stays. [[start, end, level]]."""
    runs = [list(r) for r in arc]
    while len(runs) > 1:
        cand = [(r[1] - r[0], i) for i, r in enumerate(runs) if r[1] - r[0] < SHAPE_MIN * dur
                and any(abs(runs[j][2] - r[2]) <= 1 for j in (i - 1, i + 1) if 0 <= j < len(runs))]
        if not cand:
            break
        _, i = min(cand)
        nbrs = [j for j in (i - 1, i + 1) if 0 <= j < len(runs) and abs(runs[j][2] - runs[i][2]) <= 1]
        j = min(nbrs, key=lambda j: (abs(runs[j][2] - runs[i][2]), j))
        runs[j][0], runs[j][1] = min(runs[j][0], runs[i][0]), max(runs[j][1], runs[i][1]); runs.pop(i)
        merged = [runs[0]]
        for r in runs[1:]:
            if r[2] == merged[-1][2]: merged[-1][1] = r[1]
            else: merged.append(r)
        runs = merged
    return runs


def arc_phrase(arc, dur, seconds=False):
    """The main shape as words, with positions relative to the clip ("from about the middle") or in seconds."""
    runs = arc_shape(arc, dur)
    def pos(t):
        f = t / max(dur, 1e-6)
        return "soon after the start" if f < .15 else "about a third in" if f < .42 else "about the middle" if f < .6 \
            else "about two thirds in" if f < .8 else "near the end"
    if seconds:
        return ", ".join(f"{LEVEL_WORDS[l]} from {a:.0f} s" + (f" to {b:.0f} s" if i < len(runs) - 1 else " to the end")
                         for i, (a, b, l) in enumerate(runs))
    if len(runs) == 1:
        return f"{LEVEL_WORDS[runs[0][2]]} throughout"
    parts = [f"starts {LEVEL_WORDS[runs[0][2]]}"]
    parts += [f"{LEVEL_WORDS[l]} from {pos(a)}" for a, b, l in runs[1:-1]]
    a, b, l = runs[-1]
    parts.append(f"ends {LEVEL_WORDS[l]}" if a / max(dur, 1e-6) >= .6 else f"then {LEVEL_WORDS[l]} for the rest")
    return ", ".join(parts)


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
