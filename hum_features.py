"""Hum / recording -> tempo and key, and their fusion into the video's music spec (docs/video_to_prompt.md, "Adding a hum").

The creator's hum is an explicit input, so where it is measurable it overrides what was inferred from the video:
tempo (the audio-to-audio engines keep the hum's pulse anyway, so the prompt must agree with it) and mode / key
(a hummed melody has a key; the video only has a colour- and face-based guess). Energy arc, key moments,
sections and density still come from the video. Pure numpy; no language model.
"""
import numpy as np

import video_features as vf

SR = 8000              # analysis rate; a hum has no useful content above 4 kHz
HOP = 0.02             # s, envelope and pitch hop
FRAME = 0.04           # s, pitch frame
F_MIN, F_MAX = 80.0, 1000.0
VOICED = 0.6           # normalised autocorrelation needed to call a frame pitched
MIN_VOICED = 25        # pitched frames (0.5 s) needed to trust the key
MODE_MARGIN = 0.05     # correlation margin between the best major and the best minor key
# Krumhansl & Kessler (1982) key profiles
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _resample(x, sr):
    if sr == SR:
        return x.astype(np.float32)
    n = int(round(len(x) * SR / sr))
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def hum_features(audio, sr):
    """audio: (channels, samples) or (samples,) float. Returns tempo, key and confidences (JSON-serialisable)."""
    x = np.asarray(audio, dtype=np.float32)
    x = x.mean(0) if x.ndim == 2 else x
    x = _resample(x, sr)
    hop, frame = int(HOP * SR), int(FRAME * SR)
    n = max(0, (len(x) - frame) // hop)
    frames = np.stack([x[i * hop:i * hop + frame] for i in range(n)]) if n else np.zeros((0, frame), np.float32)
    rms = np.sqrt((frames ** 2).mean(1) + 1e-12)
    # tempo: onset strength = rising energy, then the same autocorrelation picker as the visual tempo
    onset = np.maximum(0, np.diff(rms, prepend=rms[:1]))
    bpm, bpm_conf = vf.visual_bpm(onset, 1 / HOP) if n else (None, 0.0)
    # pitch per frame by autocorrelation, voiced frames -> pitch-class histogram weighted by loudness
    hist = np.zeros(12)
    lo, hi = int(SR / F_MAX), int(SR / F_MIN)
    voiced = 0
    thr = 0.1 * rms.max() if n else 0
    for f, r in zip(frames, rms):
        if r < thr:
            continue
        f = f - f.mean()
        ac = np.correlate(f, f, "full")[frame - 1:]
        if ac[0] <= 0:
            continue
        ac = ac / ac[0]
        lag = lo + int(np.argmax(ac[lo:hi + 1]))
        if ac[lag] < VOICED:
            continue
        pc = int(round(12 * np.log2(SR / lag / 440.0))) % 12
        hist[(pc + 9) % 12] += r              # shift so index 0 is C
        voiced += 1
    key, mode, mode_conf = None, "open", 0.0
    if voiced >= MIN_VOICED and hist.sum() > 0:
        h = hist / hist.sum()
        corr = lambda prof, k: np.corrcoef(h, np.roll(prof, k))[0, 1]
        maj = max(range(12), key=lambda k: corr(MAJOR, k)); mnr = max(range(12), key=lambda k: corr(MINOR, k))
        cm, cn = corr(MAJOR, maj), corr(MINOR, mnr)
        mode_conf = float(abs(cm - cn))
        if cm >= cn:
            key, mode = f"{NAMES[maj]} major", "major"
        else:
            key, mode = f"{NAMES[mnr]} minor", "minor"
    return {"duration": round(len(x) / SR, 2), "bpm": None if bpm is None else round(float(bpm), 1), "bpm_conf": round(float(bpm_conf), 3),
            "key": key, "mode": mode, "mode_conf": round(mode_conf, 3), "voiced_frames": int(voiced),
            "pitch_classes": [round(float(v), 3) for v in (hist / hist.sum() if hist.sum() else hist)]}


def merge_hum(spec, hum):
    """The video spec with tempo and mode taken from the hum where the hum is confident. Returns a new spec."""
    out = dict(spec)
    applied = {"bpm": False, "mode": False}
    if hum.get("bpm") and hum.get("bpm_conf", 0) >= vf.BPM_CONF:
        cands = [hum["bpm"] * k for k in (0.5, 1, 2) if vf.BPM_RANGE[0] <= hum["bpm"] * k <= vf.BPM_RANGE[1]]
        if cands:
            out["bpm"] = int(round(min(cands, key=lambda c: abs(c - spec["bpm"])) / 2) * 2)
            out["bpm_source"] = "hum"; applied["bpm"] = True
    if hum.get("key") and hum.get("mode_conf", 0) >= MODE_MARGIN:
        out["mode"], out["key"] = hum["mode"], hum["key"]; applied["mode"] = True
    out["hum"] = {k: hum.get(k) for k in ("bpm", "bpm_conf", "key", "mode", "mode_conf", "duration")}
    out["hum"]["applied"] = applied
    return out
