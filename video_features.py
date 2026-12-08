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
import re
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

# ---- stage B input: contact sheets of small frames (docs/video_to_prompt.md, section 3) ---------------
SHEET_TILE = 256         # long edge of one frame, px: actions read from ~160, faces from ~256
SHEET_STEP = 0.5         # seconds between frames for short clips
SHEET_MAX = 70           # frames per clip; ~49 image tokens each at 144x256, so about 3,500 in all
SHEET_EDGE = 1568        # a sheet's long edge and pixel count stay under what the API would downscale
SHEET_PIXELS = 1_150_000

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


# ------------------------------------------------------------------------------------------------------
# The creator's text, read by rules (used when no language model is available). The text decides the music;
# the video then only fits it: tempo base, where the energy rises and falls, key moments, scene.
# ------------------------------------------------------------------------------------------------------
MORE_ENERGY = ("energetic", "intense", "busy", "dynamic", "exciting", "excited", "driving", "loud", "powerful", "epic",
               "upbeat", "hype", "lively", "bouncy", "big", "strong", "wild", "crazy", "killing",
               "louder", "bigger", "stronger", "busier", "fuller", "lift it up", "build up", "tension builds")
LESS_ENERGY = ("calm", "soft", "gentle", "relaxed", "quiet", "chill", "peaceful", "mellow", "sleepy", "tender", "subtle",
               "low-key", "light", "calmer", "softer", "quieter", "gentler", "lighter", "fade out")
FASTER = ("fast", "faster", "quick", "quicker", "speedy", "rapid", "upbeat")
SLOWER = ("slow", "slower", "slowly", "unhurried", "laid-back")
TEMPO_MOVE = 0.2                 # "faster"/"slower" moves the tempo by this share (the language model is told 15 to 25 %)
INSTRUMENTS = ("acoustic guitar", "electric guitar", "upright bass", "african percussion", "hand percussion", "hand claps",
               "string quartet", "brass section", "felt piano", "music box", "piano", "guitar", "ukulele", "banjo", "violin",
               "viola", "cello", "strings", "harp", "brass", "trumpet", "trombone", "tuba", "horns", "horn", "saxophone",
               "sax", "flute", "clarinet", "bassoon", "oboe", "woodwinds", "whistle", "whistling", "recorder", "accordion",
               "harmonica", "organ", "rhodes", "marimba", "xylophone", "glockenspiel", "celesta", "vibraphone", "kalimba",
               "bells", "drums", "percussion", "congas", "bongos", "taiko", "timpani", "shaker", "tambourine", "choir",
               "bass", "synth", "synths")   # longest first, so "acoustic guitar" is taken before "guitar"
GENRES = ("bossa nova", "lo-fi", "hip hop", "jazz", "folk", "rock", "funk", "blues", "classical", "orchestral", "ambient",
          "pop", "reggae", "latin", "country", "swing", "waltz", "tango", "march", "polka", "gospel", "soul", "disco",
          "afrobeat", "samba", "flamenco", "celtic", "bluegrass", "ragtime", "electronic", "edm", "metal", "punk", "trap")
MOOD_FAMILIES = {   # a family picks the three arrangements when the text names no instrument or genre; first match wins
    "playful": ("funny", "playful", "silly", "quirky", "goofy", "cute", "cartoon", "bouncy", "cheeky", "comic", "whimsical"),
    "tense": ("tense", "dark", "scary", "suspense", "suspenseful", "angry", "ominous", "creepy", "threatening", "anxious",
              "apprehensive", "startled", "menacing", "nervous", "spooky", "thriller"),
    "dreamy": ("dreamy", "magical", "ethereal", "floating", "wonder", "fairy", "nostalgic", "hazy", "mysterious", "atmospheric",
               "misty"),
    "cinematic": ("cinematic", "epic", "heroic", "grand", "majestic", "triumphant", "emotional", "awe", "adventurous",
                  "dramatic", "determined", "brave", "movie", "trailer"),
    "energetic": ("energetic", "upbeat", "exciting", "happy", "joyful", "party", "fun", "hype", "lively"),
    "calm": ("calm", "warm", "soft", "peaceful", "gentle", "relaxed", "sad", "hopeful", "chill", "mellow", "tender",
             "desolate", "lonely", "melancholy", "serene", "lullaby")}
FAMILY_CUES = {"playful": "happy", "tense": "tense", "dreamy": "peaceful", "energetic": "active", "calm": "calm"}


def read_preference(text):
    """What the creator's text asks for, by keyword: energy and tempo direction (-1, 0, +1; "not too fast" counts as
    slower), the instruments and genres it names, and a mood family. Only a fallback for the language model."""
    t = f" {(text or '').lower()} "
    neg = lambda w: re.search(r"\b(?:not|no|never|less)\s+(?:too\s+|so\s+|very\s+)?" + re.escape(w) + r"\b", t)
    has = lambda w: bool(re.search(r"\b" + re.escape(w) + r"\b", t)) and not neg(w)
    energy = int(any(has(w) for w in MORE_ENERGY)) - int(any(has(w) for w in LESS_ENERGY) or any(neg(w) for w in MORE_ENERGY))
    tempo = int(any(has(w) for w in FASTER) or any(neg(w) for w in SLOWER)) - int(any(has(w) for w in SLOWER) or any(neg(w) for w in FASTER))
    named, avoid, rest = [], [], t
    for w in INSTRUMENTS:                                       # in the text's own order, each once
        m = re.search(r"\b" + re.escape(w) + r"\b", rest)
        if not m: continue
        dropped = re.search(r"\b(?:no|without|drop|remove|cut|mute|lose|less)\s+(?:the\s+|any\s+)?$", rest[:m.start()])
        (avoid.append(w) if dropped else named.append((m.start(), w))); rest = rest[:m.start()] + " " * len(w) + rest[m.end():]
    genres = [w for _, w in sorted((t.find(w), w) for w in GENRES if re.search(r"\b" + re.escape(w) + r"\b", t))]
    family = next((f for f, words in MOOD_FAMILIES.items() if any(has(w) for w in words)), None)
    return {"energy": max(-1, min(1, energy)), "tempo": max(-1, min(1, tempo)), "instruments": [w for _, w in sorted(named)][:4], "avoid": avoid,
            "genres": genres[:2], "family": family or ("energetic" if energy > 0 else "calm" if energy < 0 else None)}


def move_tempo(bpm, direction):
    return int(max(60, min(180, round(bpm * (1 + TEMPO_MOVE * direction))))) if direction else bpm


def apply_preference(spec, pref):
    """The video's spec with the creator's text applied, the same rules the language model gets: more energy raises
    every arc level (none below "a steady groove"), less lowers it (none above); where the arc rises and falls stays
    the video's. "Faster"/"slower" moves the tempo (not when it comes from a hum). The mood family sets the playing
    cues. Returns a new spec plus "applied": short notes on what the text changed."""
    s, applied = dict(spec), []
    if pref["energy"] > 0:
        s["arc"] = [(a, b, max(3, min(5, l + 1))) for a, b, l in spec["arc"]]; applied.append("more energy")
    elif pref["energy"] < 0:
        s["arc"] = [(a, b, min(3, max(1, l - 1))) for a, b, l in spec["arc"]]; applied.append("less energy")
    if pref["tempo"] and spec.get("bpm_source") != "hum":
        s["bpm"] = move_tempo(spec["bpm"], pref["tempo"]); applied.append("faster" if pref["tempo"] > 0 else "slower")
    if pref["family"] in FAMILY_CUES:
        e = FAMILY_CUES[pref["family"]]; s["cues"] = {"emotion": e, "words": CUES[e]}
    s["applied"] = applied
    return s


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


def contact_sheets(path, dur=None, start=0.0, end=None):
    """Stage B input: one frame every sheet_step(span) seconds (at the middle of each step), SHEET_TILE px on the
    long edge, each labelled with its time in the clip, tiled left to right and top to bottom into as few JPEG
    sheets as fit under SHEET_EDGE / SHEET_PIXELS. start/end limit it to part of the clip (range edits).
    Returns (step, [(first_t, last_t, jpeg bytes)])."""
    w0, h0, d = probe(path); dur = dur or d
    start = max(0.0, float(start)); end = min(dur, float(end)) if end is not None else dur
    span = max(end - start, 0.1)
    tw, th = (SHEET_TILE, max(2, round(SHEET_TILE * h0 / w0 / 2) * 2)) if w0 >= h0 else (max(2, round(SHEET_TILE * w0 / h0 / 2) * 2), SHEET_TILE)
    step = sheet_step(span); n = max(1, min(SHEET_MAX, int(span / step)))
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start + step / 2:.3f}", "-i", str(path), "-vf", f"fps=1/{step:.4f},scale={tw}:{th}",
                          "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], capture_output=True, check=True).stdout
    frames = np.frombuffer(raw[: len(raw) // (tw * th * 3) * tw * th * 3], np.uint8).reshape(-1, th, tw, 3).copy()
    gap = 4; cols = max(1, SHEET_EDGE // (tw + gap))
    rows = max(1, min(SHEET_EDGE // (th + gap), SHEET_PIXELS // (cols * (tw + gap) * (th + gap))))
    out = []
    for k in range(0, len(frames), cols * rows):
        chunk = frames[k:k + cols * rows]; c = min(cols, len(chunk)); r = -(-len(chunk) // cols)
        sheet = np.full((r * (th + gap) - gap, c * (tw + gap) - gap, 3), 255, np.uint8)
        for i, f in enumerate(chunk):
            t = start + step / 2 + (k + i) * step; _label(f, f"{t:.1f}s")
            y, x = (i // cols) * (th + gap), (i % cols) * (tw + gap); sheet[y:y + th, x:x + tw] = f
        out.append((round(start + step / 2 + k * step, 2), round(start + step / 2 + (k + len(chunk) - 1) * step, 2), _jpeg(sheet)))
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
    bpm, conf = visual_bpm(m, fps)
    return {"measure": {"version": MEASURE_VERSION, "fps": fps, "width": WIDTH, "motion_scale": "log", "motion_floor": MOTION_FLOOR, "motion_ref": MOTION_REF, "smooth_s": 0.5,
                        "cut_hist": CUT_HIST, "cut_motion": CUT_MOTION, "peak_min": PEAK_MIN},
            "duration": round(dur, 3), "fps": fps, "seconds": n_sec,
            "motion": [round(v, 4) for v in bins(m)],
            "arousal": [round(v, 3) for v in arousal],
            "brightness": [round(v, 3) for v in bins(st["brightness"])],
            "saturation": [round(v, 3) for v in bins(st["saturation"])],
            "warmth": [round(v, 3) for v in bins(st["warmth"])],
            "cuts": cuts, "peaks": peaks,
            "visual_bpm": None if bpm is None else round(bpm, 1), "visual_bpm_conf": round(conf, 3)}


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
    if vlm and isinstance(vlm.get("key_moments"), list):
        # the VLM saw the whole clip (contact sheets): a motion peak it did not confirm is usually camera movement
        # (a moving car, a shaky shot), so it is dropped; without a VLM the motion peaks are all there is
        hits = [h for h in hits if h["source"] != "motion"]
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


def words_first_edit_suggestions(facts, text):
    """Rule-based range ideas when the creator typed what should change: their words open every idea and the range
    facts only fit them. accent = their words landing on the on-screen moment; contrast = their words pushed far from
    the rest of the track; follow = their words shaped by the range's energy, moved by their own energy words."""
    pref = read_preference(text)
    mine = f"from your words: {text}"
    shift = lambda l: max(1, min(LEVELS, l + pref["energy"]))
    lin, lout = shift(facts["level_in"]), shift(facts["level_out"])
    swell = "" if pref["instruments"] or pref["avoid"] else ", with a soft cymbal swell into it"   # only if the words name no sound
    if facts["hits"]:
        h = facts["hits"][0]
        accent = {"instruction": f"{text}, landing {h['at']:.1f} s in, as {h['event'][0].lower()}{h['event'][1:]}{swell}",
                  "why": f"{mine}; from the video: key moment {h['at']:.1f} s into the range ({h['event']})"}
    elif facts["cuts"]:
        c = facts["cuts"][0] - facts["start"]
        accent = {"instruction": f"{text}, starting right at the scene change {c:.1f} s in", "why": f"{mine}; from the video: scene change {c:.1f} s into the range"}
    elif facts["scenes"] and facts["scenes"][0]["description"]:
        d = facts["scenes"][0]["description"]
        accent = {"instruction": f"{text}, following what happens on screen: {d[:60].rstrip('.')}", "why": f"{mine}; on screen here: {d}"}
    else:
        accent = {"instruction": f"{text}, as a new layer on top of the track", "why": f"{mine}; no distinct moment in this range, so a new layer makes it audible"}
    louder = pref["energy"] > 0 or (pref["energy"] == 0 and facts["clip_arousal"] < 0.5)   # against the track unless the words say
    contrast = {"instruction": f"{text}, pushed far from the rest of the track: " + ("full and climactic, every player in" if louder else "stripped back, sparse and quiet, no drums"),
                "why": f"{mine}; a deliberate contrast with the track's overall mood" + (f" (this range reads {facts['mood_shift']} than the clip)" if facts["mood_shift"] else "")}
    shape, why = ((f"building from {LEVEL_WORDS[lin]} to {LEVEL_WORDS[lout]}", "the video's energy rises across this range") if lout > lin else
                  (f"settling from {LEVEL_WORDS[lin]} to {LEVEL_WORDS[lout]}", "the video's energy drops across this range") if lout < lin else
                  (f"staying {LEVEL_WORDS[lin]}", "the video's energy holds steady here"))
    follow = {"instruction": f"{text}, {shape}", "why": f"{mine}" + (" (its energy words move the level)" if pref["energy"] else "") + f"; from the video: {why}"}
    return [dict(accent, role="accent"), dict(contrast, role="contrast"), dict(follow, role="follow")]


# ------------------------------------------------------------------------------------------------------
# Keyword chips: tap-to-add words chosen from this clip (seed) and from the selected range (edit). Rules only, so
# they come back in milliseconds and can follow every change of the selection.
# ------------------------------------------------------------------------------------------------------
# Chips are for non-musicians and speak about the clip, not about music: how it feels (its mood in plain words and a
# kind of story it is like), what is seen (who, where), and what happens (the story, the key moments). The music
# model gets them as the creator's words; the script step and the grounding add the music. Each "like a ..." routes
# back to its mood family in read_preference. No chip says "big": read_preference would take it as more energy.
LIKE_A = {"playful": "like a cartoon", "tense": "like a thriller", "dreamy": "like a fairy tale",
          "cinematic": "like a movie trailer", "energetic": "like a party", "calm": "like a lullaby"}
PLAIN_MOOD = {"apprehensive": "nervous", "ominous": "spooky", "desolate": "lonely", "whimsical": "quirky", "comic": "funny",
              "awe": "grand", "atmospheric": "misty", "determined": "brave", "ethereal": "floating", "melancholy": "sad"}
# Mood words a scene description may use (the vision model writes them: "wide-eyed and anxious", "frightened,
# grimacing face"), for the feeling of a selected part; plain forms through PLAIN_MOOD and SCENE_MOOD.
SCENE_MOODS = ("anxious", "worried", "wary", "frightened", "scared", "startled", "shock", "shocked", "angry", "fierce",
               "eerie", "mysterious", "ominous", "menacing", "playful", "joyful", "happy", "excited", "curious", "calm",
               "peaceful", "serene", "sad", "lonely", "desolate", "hopeful", "relieved", "tense", "gloomy", "dramatic")
SCENE_MOOD = {"shock": "shocked", "wary": "worried", "eerie": "spooky"}
PART_MOOD = {"happy": "cheerful", "tense": "tense", "sad": "gloomy", "peaceful": "peaceful", "active": "lively", "calm": "quiet"}
PLAIN_LEVEL = {1: "very quiet", 2: "soft", 3: "steady", 4: "lively", 5: "biggest"}   # LEVEL_WORDS for people
CUE_FAMILY = {"happy": "playful", "tense": "tense", "sad": "calm", "peaceful": "dreamy", "active": "energetic", "calm": "calm"}
CHIP_MAX = 14     # four groups: feeling (up to 4), you see (3), story (3), music (4)
# Sounds a non-musician can still read, per mood family, each marked for a bright or a dark picture (or either): the
# Music line of the chips takes the ones that fit the clip's colour first, so two clips of one mood get other sounds
MUSIC_SOUNDS = {
    "playful": [("plucky strings", "bright"), ("whistling", "bright"), ("xylophone", "bright"), ("bouncy bass", "dark"),
                ("muted trumpet", "dark"), ("ukulele", "any")],
    "tense": [("tremolo strings", "bright"), ("ticking plucks", "bright"), ("deep drums", "dark"), ("low strings", "dark"),
              ("dark brass", "dark"), ("heartbeat drum", "any")],
    "dreamy": [("twinkly bells", "bright"), ("airy flute", "bright"), ("soft harp", "any"), ("music box", "any"),
               ("swelling strings", "dark")],
    "cinematic": [("soaring strings", "bright"), ("french horns", "bright"), ("full orchestra", "any"), ("big drums", "dark"),
                  ("choir", "dark")],
    "energetic": [("hand claps", "bright"), ("brass hits", "bright"), ("driving beat", "any"), ("funky bass", "dark"),
                  ("punchy drums", "dark")],
    "calm": [("acoustic guitar", "bright"), ("gentle flute", "bright"), ("soft piano", "any"), ("warm cello", "dark"),
             ("soft brushes", "dark")]}
CHIP_STOP = {"to", "of", "the", "a", "an", "with", "beside", "and", "from", "at", "in", "on", "into", "by", "while",
             "through", "over", "across", "toward", "towards", "near", "after", "before", "for", "as"}


def phases(text):
    """A description's parts in order: a heading before ': ' is dropped, then it is split at '; ', ', then',
    ' then' and ', later' ("looks out over ruins, reacts with alarm then determination, then runs; ends ...")."""
    t = (text or "").split(": ", 1)[-1]
    return [p.strip() for p in re.split(r";\s*|,\s*(?:then|later)\s+|\s+then\s+", t) if p.strip()]


def music_sounds(fam, brightness, skip=()):
    """The family's sounds, those for the picture's brightness first, then either, then the rest."""
    pool = MUSIC_SOUNDS[fam]
    ranked = [w for w, tag in pool if tag == brightness] + [w for w, tag in pool if tag == "any"] + [w for w, tag in pool if tag not in (brightness, "any")]
    return [w for w in ranked if w not in skip]


def clip_music(spec):
    """The Music line of the seed chips, each from another part of the analysis: a sound for the clip's mood and
    colour, the shape of its energy, its tempo, its main moment as a hit, a second sound, and how busy it is."""
    fam, bpm, dur = clip_family(spec), spec["bpm"], spec["arc"][-1][1]
    sounds = music_sounds(fam, spec["brightness"])
    levels = [l for _, _, l in arc_shape(spec["arc"], dur)]
    shape = (("steady all the way", "the clip's energy stays about the same") if len(levels) == 1 else
             ("big in the middle", "the clip's energy peaks in the middle") if max(levels[1:-1] or [0]) > max(levels[0], levels[-1]) else
             ("build to the end", "the clip's energy rises toward the end") if levels[-1] > levels[0] else
             ("big start and soft end", "the clip's energy drops toward the end") if levels[-1] < levels[0] else
             ("ups and downs", "the clip's energy goes up and down"))
    # the pace as a walk or a run: "fast" or "slow" would move the tempo (read_preference), these only name it
    pace = ("running pace" if bpm >= 125 else "brisk walking pace" if bpm >= 110 else "resting pace" if bpm <= 72 else
            "strolling pace" if bpm <= 88 else "walking pace")
    real = [h for h in spec["hits"] if h["event"] != "motion peak" and not h["event"].lower().startswith("cut ")]
    level = lambda t: next((l for a, b, l in spec["arc"] if a <= t < b), spec["arc"][-1][2])
    music = [(sounds[0], f"fits a {fam}, {spec['brightness']} clip"), shape, (pace, f"the clip moves at about {bpm} bpm")]
    if real:
        h = max(real, key=lambda h: (level(h["t"]), -h["t"]))
        music.append((f"a hit at {tfmt(round(h['t']))}", f"the clip's main moment, at {tfmt(h['t'])}: {h['event']}"))
    music.append((sounds[1], f"fits a {fam}, {spec['brightness']} clip"))
    cuts = len(spec.get("sections") or []) - 1
    music.append(("punchy rhythm", f"{cuts} scene changes keep the picture busy") if cuts >= dur / 5 else
                 ("just a few instruments", "the picture stays simple") if spec["density"] == "sparse" else
                 ("full band", "the picture is full of movement") if spec["density"] == "full" else
                 ("long smooth notes", "few scene changes"))
    return music


def range_music(spec, f):
    """The Music line of a selected part: its energy shape, a sound for its own mood (not one the seed line offers;
    each scene of the clip gets another), a hit on its key moment or a switch on its scene change, how it sits in the
    clip, and its rhythm."""
    start, end, lin, lout = f["start"], f["end"], f["level_in"], f["level_out"]
    emotion = f["cues"]["emotion"]   # active/calm: valence unclear, so the clip's own mood family
    fam = CUE_FAMILY[emotion] if emotion in ("happy", "tense", "sad", "peaceful") else clip_family(spec)
    sounds = music_sounds(fam, spec["brightness"], {w for w, _ in clip_music(spec)})
    scene = sum(1 for b in spec["sections"][1:] if b[0] <= start)
    music = [("build up" if lout > lin else "calm down" if lout < lin else "keep it big" if lin >= 4 else
              "keep it soft" if lin <= 2 else "lift it up",
              f"the video goes from {LEVEL_WORDS[lin]} to {LEVEL_WORDS[lout]} here" if lout != lin else f"the video stays {LEVEL_WORDS[lin]} here"),
             (sounds[scene % len(sounds)], f"fits a {fam} part")]
    real = [h for h in f["hits"] if h["event"] != "motion peak" and not h["event"].lower().startswith("cut ")]
    if real:
        music.append(("a hit on the moment", f"key moment {real[0]['at']:.1f} s into this part: {real[0]['event']}"))
    elif f["cuts"]:
        music.append(("switch on the cut", f"scene change {f['cuts'][0] - start:.1f} s into this part"))
    music.append(("fade out", "this part ends the clip") if end >= spec["arc"][-1][1] - 0.5 else
                 ("soft intro", "this part starts the clip") if start <= 0.5 else
                 ("drop the drums", f"the video is {LEVEL_WORDS[lin]} here") if max(lin, lout) <= 2 else
                 ("add hand claps" if fam in ("playful", "energetic") else "more drums", f"the video is {LEVEL_WORDS[max(lin, lout)]} here"))
    music.append(("busier rhythm", "the picture moves a lot here") if max(lin, lout) >= 4 else
                 ("long soft notes", "the picture is calm here") if max(lin, lout) <= 2 else
                 ("lighter rhythm", "the picture moves at an easy pace here"))
    return music


def clip_family(spec):
    """The mood family of the clip itself: its first mood tag that has one, else its expressive-cue emotion."""
    return family_of(spec.get("mood_tags") or []) or CUE_FAMILY.get((spec.get("cues") or {}).get("emotion"), "calm")


def scene_at(spec, a, b):
    """The label of the scene that overlaps [a, b] most ('' without scenes). follow_steps asks for the first 2 s of
    an energy run: the scene on screen when the music changes."""
    best = max(spec.get("scenes") or [], key=lambda s: min(b, s["end"]) - max(a, s["start"]), default=None)
    return (best.get("label") or "").strip() if best and min(b, best["end"]) > max(a, best["start"]) else ""


def follow_steps(spec):
    """What the music will do and when, in plain words: the main energy changes (arc_shape) with the scene on screen,
    and the key moments, sorted by time. Shown above the suggestions so a non-musician sees how they follow the clip."""
    runs = arc_shape(spec["arc"], spec["arc"][-1][1])
    steps = [(a, PLAIN_LEVEL[l] + (f" · {sc}" if (sc := scene_at(spec, a, min(b, a + 2))) else "")) for a, b, l in runs]
    steps += [(h["t"], f"hit: {short_event(h['event'])}") for h in spec["hits"] if h["event"] != "motion peak"]
    return [{"t": round(t, 1), "text": x} for t, x in sorted(steps)]


def family_of(words):
    """The mood family of the first word that has one (words in their own order of importance)."""
    for w in words:
        for fam, ws in MOOD_FAMILIES.items():
            if w.lower() in ws:
                return fam
    return None


def tfmt(t):
    """0:22 for whole seconds, 0:00.4 otherwise (as the page writes times)."""
    return f"{int(t // 60)}:{int(t % 60):02d}" if abs(t - round(t)) < 0.05 else f"{int(t // 60)}:{t % 60:04.1f}"


def short_event(event, n=6):
    """A description (key moment, scene, subject, setting) cut to its first clause and a few words for a chip, with no
    comma (the page uses commas to tell chips apart), no 'animated', no leading article and no 'big':
    'Woman gasps, startled by something' -> 'woman gasps'."""
    text = re.sub(r"\banimated\s+", "", event.strip().rstrip("."), flags=re.I)
    text = re.sub(r"^(?:cut (?:to|from)\s+|(?:a|an|the)\s+)", "", text, flags=re.I)
    clause = text.split(",")[0] if len(text.split(",")[0].split()) >= 2 else text.replace(",", "")   # 'dark, still ...' keeps going
    words = clause.split()[:n]
    while words and words[-1].lower() in CHIP_STOP:
        words.pop()
    text = re.sub(r"\bbig\b", "large", " ".join(words), flags=re.I)
    return text[:1].lower() + text[1:]


def _chips(groups):
    """[(group, cap, [(text, why), ...]), ...] -> [{text, why, group}], each text once, at most cap per group."""
    out, seen = [], set()
    for group, cap, items in groups:
        n = 0
        for text, why in items:
            if text and text.lower() not in seen and n < cap:
                seen.add(text.lower()); out.append({"text": text, "why": why, "group": group}); n += 1
    return out[:CHIP_MAX]


def clip_chips(spec):
    """Seed chips from the description of the whole clip, in four groups. Feeling: its mood tags in plain words and
    the kind of story it is like. You see: who and where (subject, setting). Story: how it starts, its main moment,
    how it ends. Music (clip_music): sounds, energy shape, tempo, main hit and texture from the analysis. Without a
    vision-model description: the colour and mood, and where the energy goes."""
    tags = [t for t in (spec.get("mood_tags") or []) if t]
    emotion = (spec.get("cues") or {}).get("emotion", "calm")
    fam = clip_family(spec)
    feel = [(PLAIN_MOOD.get(t.lower(), t), f"the clip looks {t}") for t in tags[:3]]
    if not tags:
        feel += [(f"{spec['brightness']} and {spec['warmth']}", "the clip's colour"), (emotion, "the clip's overall mood")]
    feel.append((LIKE_A[fam], f"the clip feels {fam}"))
    who, where = phases(spec.get("subject")), phases(spec.get("setting"))
    seen = [(short_event(p), f"on screen: {spec['subject']}") for p in who[:1]]
    seen += [(short_event(p), f"the setting: {spec['setting']}") for p in where[:1] + where[1:][-1:]]
    seen += [(short_event(p), f"on screen: {spec['subject']}") for p in who[1:2]]   # a second who only if room is left
    level = lambda t: next((l for a, b, l in spec["arc"] if a <= t < b), spec["arc"][-1][2])
    real = [h for h in spec["hits"] if h["event"] != "motion peak" and not h["event"].lower().startswith("cut ")]
    steps = phases(spec.get("activity"))
    story = [(short_event(steps[0]), f"what happens: {spec['activity']}")] if steps else []
    if real:
        h = max(real, key=lambda h: (level(h["t"]), -h["t"]))
        story.append((short_event(h["event"]), f"the clip's main moment, at {tfmt(h['t'])}: {h['event']}"))
    if len(steps) > 1:
        story.append((short_event(steps[-1]), f"what happens: {spec['activity']}"))
    if not steps:
        first, last = spec["arc"][0][2], spec["arc"][-1][2]
        if last > first: story.append(("builds to the end", "the clip's energy rises toward the end"))
        elif last < first: story.append(("calm ending", "the clip's energy drops at the end"))
    return _chips([("Feeling", 4, feel), ("You see", 3, seen), ("Story", 3, story), ("Music", 4, clip_music(spec))])


def range_chips(spec, start, end):
    """Edit chips for the selected range only, in the same four groups. Feeling: how its mood differs from the whole
    clip and the mood words of its scene descriptions (else a plain word for its own valence and arousal). You see:
    the scenes on screen in it. Story: its key moments and whether things build, calm down, keep going or stay quiet
    in it. Music (range_music): its energy shape, a sound for its own mood, a hit or switch, where it sits and its
    rhythm. A different selection gives different chips."""
    start, end = float(start), float(end)
    f = facts_for_range(spec, start, end)
    lin, lout = f["level_in"], f["level_out"]
    feel = [(w.replace("more agitated", "more tense"), f"this part reads {w} than the whole clip") for w in f["mood_shift"].split(" and ") if w]
    over = [(min(end, x["end"]) - max(start, x["start"]), x) for x in spec.get("scenes") or [] if x.get("label")]
    over = sorted([o for o in over if o[0] >= min(0.5, (end - start) / 4)], key=lambda o: -o[0])[:2]
    said = [(m.start(), m.group(1).lower(), x["description"]) for _, x in sorted(over, key=lambda o: o[1]["start"])
            for m in re.finditer(r"\b(" + "|".join(SCENE_MOODS) + r")\b", x.get("description") or "", re.I)]
    feel += [(PLAIN_MOOD.get(w, SCENE_MOOD.get(w, w)), f"on screen here: {d}") for _, w, d in said]
    if not said:   # the description names no mood: the part's own valence and arousal, in a plain word
        feel.append((PART_MOOD[f["cues"]["emotion"]], f"this part reads {f['cues']['emotion']} (valence and arousal of its scenes)"))
    seen = [(short_event(x["label"]), f"on screen {tfmt(max(start, x['start']))}–{tfmt(min(end, x['end']))}: {x.get('description') or x['label']}")
            for _, x in sorted(over, key=lambda o: o[1]["start"])]
    story = [(short_event(h["event"]), f"key moment {h['at']:.1f} s into this part: {h['event']}")
             for h in f["hits"] if h["event"] != "motion peak" and not h["event"].lower().startswith("cut ")][:2]
    if lout > lin: story.append(("tension builds", f"the video's energy rises here, {LEVEL_WORDS[lin]} to {LEVEL_WORDS[lout]}"))
    elif lout < lin: story.append(("things calm down", f"the video's energy drops here, {LEVEL_WORDS[lin]} to {LEVEL_WORDS[lout]}"))
    elif lin >= 4: story.append(("the action keeps going", f"the video stays {LEVEL_WORDS[lin]} here"))
    elif lin <= 2: story.append(("a quiet moment", f"the video stays {LEVEL_WORDS[lin]} here"))
    return _chips([("Feeling", 3, feel), ("You see", 2, seen), ("Story", 3, story), ("Music", 4, range_music(spec, f))])


def template_edit_suggestions(facts, words=""):
    """Three rule-based edit instructions for a range, one per role (the no-language-model path):
    accent = sound a concrete on-screen moment; contrast = deliberately depart from the track's overall mood;
    follow = the energy direction of the range. If the creator typed what should change, their words lead."""
    if words and words.strip():
        return words_first_edit_suggestions(facts, words.strip().rstrip("."))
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
