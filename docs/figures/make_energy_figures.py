"""Draw the two energy figures of docs/video_to_prompt.md from real data.

    python docs/figures/make_energy_figures.py ANALYSIS.json CLIP.mp4 EXPERIMENT_DIR

ANALYSIS.json  a saved analysis (<clip>.analysis.json, written by POST /freeze)
CLIP.mp4       the same clip, for the film strip (ffmpeg on the PATH)
EXPERIMENT_DIR the energy-wording test output (meta.json and results.json)
Writes docs/energy_pipeline.svg and docs/energy_test.svg. Plain SVG, no plotting library.
"""
import base64, json, subprocess, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import video_features as vf

OUT = Path(__file__).resolve().parents[1]
BLUE, ORANGE, GREY, INK, MUTED, LINE = "#2f6fed", "#c2570c", "#8c959f", "#1f2328", "#57606a", "#d0d7de"
FONT = "font-family=\"Helvetica, Arial, 'DejaVu Sans', sans-serif\""


def esc(s): return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=13, fill=INK, anchor="start", weight=400):
    return f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" font-weight="{weight}">{esc(s)}</text>'


def steps(xs, ys, x0, xw, y0, yh, dur, col, w=2, dash=""):
    """A per-second step line: value i covers [i, i+1) seconds."""
    pts = []
    for i, v in enumerate(ys):
        X1, X2, Y = x0 + i / dur * xw, x0 + min(i + 1, dur) / dur * xw, y0 + yh - v * yh
        pts += [f"{X1:.1f},{Y:.1f}", f"{X2:.1f},{Y:.1f}"]
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<polyline points="{" ".join(pts)}" fill="none" stroke="{col}" stroke-width="{w}"{d}/>'


def pipeline(analysis_path, clip):
    a = json.load(open(analysis_path))["analysis"]; low, vlm, s = a["low"], a["vlm"], a["spec"]
    dur, n = low["duration"], low["seconds"]
    m = np.array(low["arousal"]); _, c = vf._color_affect(low); _, v = vf._vlm_curves(vlm, n); f = np.array(s["fused"]["arousal"])
    lv = [1 + int(round(4 * x)) for x in f]; arc = s["arc"]; shape = vf.arc_shape(arc, dur)
    W, L, R = 1100, 200, 48; xw = W - L - R; X = lambda t: L + t / dur * xw
    rows, y = [], 20
    out = [f'<rect x="0" y="0" width="{W}" height="__H__" rx="12" fill="#ffffff" stroke="{LINE}"/>']
    # 0 film strip
    k = 10; tw = xw / k; th = tw * 9 / 16
    for i in range(k):
        t = (i + .5) * dur / k
        jpg = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(clip), "-frames:v", "1", "-vf", "scale=160:-2",
                              "-q:v", "5", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"], capture_output=True, check=True).stdout
        out.append(f'<image x="{L + i * tw:.1f}" y="{y}" width="{tw - 2:.1f}" height="{th:.1f}" preserveAspectRatio="xMidYMid slice" href="data:image/jpeg;base64,{base64.b64encode(jpg).decode()}"/>')
    out.append(text(16, y + th / 2 + 5, "The clip", 15, INK, weight=700))
    for h in s["hits"]:
        out.append(f'<path d="M{X(h["t"]):.1f} {y + th + 4}l6 10h-12z" fill="{ORANGE}"/>')
    y += th + 26

    def panel(title, sub, height=110):
        nonlocal y
        top = y
        out.append(text(16, top + 18, title, 15, INK, weight=700)); out.append(text(16, top + 38, sub, 12, MUTED))
        for g in (0, .5, 1):
            out.append(f'<line x1="{L}" x2="{L + xw}" y1="{top + height - g * height:.1f}" y2="{top + height - g * height:.1f}" stroke="{LINE}" stroke-width="1"/>')
            out.append(text(L - 8, top + height - g * height + 4, f"{g:g}", 11, MUTED, "end"))
        y += height + 34
        return top, height

    # 1 motion
    top, hh = panel("1. Motion (code)", "frame difference, ÷ clip's 95th pct.")
    for i, val in enumerate(m):
        out.append(f'<rect x="{X(i) + 1:.1f}" y="{top + hh - val * hh:.1f}" width="{xw / dur - 2:.1f}" height="{val * hh:.1f}" fill="{BLUE}" opacity=".85"/>')
    for t in low["cuts"]:
        out.append(f'<line x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{top}" y2="{top + hh}" stroke="{MUTED}" stroke-dasharray="3 3"/>')
    out.append(text(X(low["cuts"][0]) + 4, top + 12, "cut", 11, MUTED) if low["cuts"] else "")
    # 2 three estimates
    top, hh = panel("2. Three estimates", "of arousal, 0 calm to 1 maximal")
    out += [steps(range(n), m, L, xw, top, hh, dur, BLUE, 2), steps(range(n), v, L, xw, top, hh, dur, ORANGE, 2.5), steps(range(n), c, L, xw, top, hh, dur, GREY, 1.5, "4 3")]
    lx = L + xw - 450
    for j, (lab, col) in enumerate([("motion (code)", BLUE), ("Claude's scene rating", ORANGE), ("colour (code)", GREY)]):
        out.append(f'<line x1="{lx + j * 150}" x2="{lx + j * 150 + 16}" y1="{top - 8}" y2="{top - 8}" stroke="{col}" stroke-width="3"/>'); out.append(text(lx + j * 150 + 20, top - 4, lab, 11, MUTED))
    # 3 mix with level bands
    top, hh = panel("3. Mixed", "weighted sum of the three", 130)
    bands = [(0, .125, 1), (.125, .375, 2), (.375, .625, 3), (.625, .875, 4), (.875, 1, 5)]
    for lo_, hi_, l in bands:
        out.append(f'<rect x="{L}" y="{top + hh - hi_ * hh:.1f}" width="{xw}" height="{(hi_ - lo_) * hh:.1f}" fill="{BLUE}" opacity="{.03 + .035 * l:.3f}"/>')
        out.append(text(L + xw + 6, top + hh - (lo_ + hi_) / 2 * hh + 4, str(l), 11, MUTED))
    out.append(steps(range(n), f, L, xw, top, hh, dur, INK, 3))
    out.append(text(L + xw + 6, top - 6, "level", 11, MUTED))
    # 4 levels, arc, shape
    out.append(text(16, y + 18, "4. Energy levels", 15, INK, weight=700)); out.append(text(16, y + 38, "1 + round(4 × mixed)", 12, MUTED))
    cell = 26
    for i, l in enumerate(lv):
        out.append(f'<rect x="{X(i) + 1:.1f}" y="{y:.1f}" width="{xw / dur - 2:.1f}" height="{cell}" rx="3" fill="{BLUE}" opacity="{.12 + .17 * l:.2f}"/>')
        out.append(text(X(i + .5), y + 18, str(l), 12, "#ffffff" if l >= 3 else INK, "middle", 600))
    y += cell + 22
    for title, sub, runs in (("5. Energy arc", "runs under 2 s merged", arc), ("6. Main shape", "runs under 20% merged if ±1", shape)):
        out.append(text(16, y + 18, title, 15, INK, weight=700)); out.append(text(16, y + 36, sub, 12, MUTED))
        for a_, b_, l in runs:
            out.append(f'<rect x="{X(a_) + 1:.1f}" y="{y:.1f}" width="{X(b_) - X(a_) - 2:.1f}" height="{cell + 6}" rx="4" fill="{BLUE}" opacity="{.12 + .17 * l:.2f}"/>')
            words = vf.LEVEL_WORDS[l]; fits = len(words) * 6.6 < X(b_) - X(a_) - 8
            out.append(text((X(a_) + X(b_)) / 2, y + 21, words if fits else str(l), 12, "#ffffff" if l >= 3 else INK, "middle", 600))
        y += cell + 30
    for t in range(0, int(dur) + 1, 5):
        out.append(f'<line x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{y - 6}" y2="{y}" stroke="{MUTED}"/>'); out.append(text(X(t), y + 14, f"{t} s", 11, MUTED, "middle"))
    y += 30
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {y}" width="{W}" height="{y}" {FONT}><title>How the energy arc is computed</title>' + "".join(out).replace("__H__", str(y - 2)) + "</svg>"
    (OUT / "energy_pipeline.svg").write_text(svg)


def test_figure(exp):
    meta, res = json.load(open(Path(exp) / "meta.json")), json.load(open(Path(exp) / "results.json"))
    names = {"spring_forest_to_dawn": "Spring: strongest at the end", "sintel_sunset_to_anger": "Sintel: strongest at the start",
             "bbb_glide_to_trap": "Big Buck Bunny: short peak in the middle"}
    cols = {"A": GREY, "B": BLUE, "C": ORANGE}; W, pw, ph, gap = 1100, 330, 150, 25; out = []
    for k, (clip, m) in enumerate(meta.items()):
        x0, y0, dur = 20 + k * (pw + gap), 64, m["dur"]; r = res[clip]; n = int(dur); X = lambda t: x0 + t / dur * pw
        out.append(text(x0, 30, names.get(clip, clip), 14, INK, weight=700))
        out.append(f'<rect x="{X(r["high"][0]):.1f}" y="{y0}" width="{X(r["high"][1]) - X(r["high"][0]):.1f}" height="{ph}" fill="{ORANGE}" opacity=".10"/>')
        aro = np.array(m["arousal"][:n]); aro = (aro - aro.min()) / max(1e-9, aro.max() - aro.min())
        out.append(f'<polygon points="{X(0)},{y0 + ph} ' + " ".join(f"{X(i + .5):.1f},{y0 + ph - x * ph:.1f}" for i, x in enumerate(aro)) + f' {X(dur)},{y0 + ph}" fill="{GREY}" opacity=".22"/>')
        legend = []
        for v in "ABC":
            loud = np.mean([r["takes"][f"{v}{t}"]["loud"] for t in (1, 2)], axis=0); loud = (loud - loud.min()) / max(1e-9, loud.max() - loud.min())
            out.append(f'<polyline points="' + " ".join(f"{X(i + .5):.1f},{y0 + ph - x * ph:.1f}" for i, x in enumerate(loud)) + f'" fill="none" stroke="{cols[v]}" stroke-width="{3 if v == "B" else 2}"/>')
            legend.append((v, np.mean([r["takes"][f"{v}{t}"]["contrast_db"] for t in (1, 2)])))
        out.append(f'<rect x="{x0}" y="{y0}" width="{pw}" height="{ph}" fill="none" stroke="{LINE}"/>')
        for t in (0, 10, 20):
            out.append(text(X(t), y0 + ph + 14, f"{t} s", 11, MUTED, "middle"))
        for j, (v, cdb) in enumerate(legend):
            out.append(f'<line x1="{x0 + j * 110}" x2="{x0 + j * 110 + 16}" y1="{y0 + ph + 34}" y2="{y0 + ph + 34}" stroke="{cols[v]}" stroke-width="3"/>')
            out.append(text(x0 + j * 110 + 20, y0 + ph + 38, f"{v}: {cdb:+.1f} dB", 12, INK))
    out.append(text(20, 52, "grey area: the video's mixed arousal · lines: music loudness per second (mean of two takes) · shaded: the video's strongest part · dB: how much louder the music is there", 11, MUTED))
    H = 64 + ph + 52
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" {FONT}><title>Does the music follow the energy</title><rect width="{W}" height="{H}" rx="12" fill="#ffffff" stroke="{LINE}"/>' + "".join(out) + "</svg>"
    (OUT / "energy_test.svg").write_text(svg)


if __name__ == "__main__":
    pipeline(sys.argv[1], sys.argv[2]); test_figure(sys.argv[3]); print("wrote", OUT / "energy_pipeline.svg", OUT / "energy_test.svg")
