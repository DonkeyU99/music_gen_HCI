"""Summarise the formative study: which energy wording fits best, and where people want to change the music.

    python study/formative/analyze.py study/formative/results          # a folder of P01.json ... (serve.py)
    python study/formative/analyze.py music_fit_sessions.json          # the export of the artifact's "전체 JSON 받기"
    python study/formative/analyze.py RESULTS --csv ratings.csv        # also write one row per rated track

Prints a Markdown report. Standard library only (no scipy): the Friedman test uses the chi-square tail for
2 degrees of freedom, exp(-x/2), which is exact for three conditions; Wilcoxon signed-rank p-values are exact,
by enumerating every sign pattern.
"""
import argparse, csv, itertools, json, math, statistics as st, sys
from pathlib import Path

VARIANTS = {"A": "A: every change in order", "B": "B: main shape, relative", "C": "C: main shape, seconds"}
CLIP_NAMES = {"spring_forest_to_dawn": "Spring (rises to the end)", "sintel_sunset_to_anger": "Sintel (strongest at the start)",
              "bbb_glide_to_trap": "Big Buck Bunny (short peak in the middle)"}


def load(path):
    p = Path(path)
    sessions = [json.loads(f.read_text()) for f in sorted(p.glob("P*.json"))] if p.is_dir() else json.loads(p.read_text())
    return [s for s in sessions if isinstance(s, dict) and s.get("clipOrder")]


def rows(sessions):
    out = []
    for s in sessions:
        for ci, c in enumerate(s["clipOrder"]):
            b = s.get("best", {}).get(c, {})
            for ti, t in enumerate(s["trackOrder"][c]):
                r = s.get("ratings", {}).get(f"{c}/{t}", {})
                out.append({"pid": s["pid"], "clip": c, "clip_pos": ci + 1, "take": t, "variant": t[0], "track_pos": ti + 1,
                            "flow": r.get("flow"), "fit": r.get("fit"), "heard_s": round(r.get("heard") or 0), "best": int(b.get("take") == t)})
    return out


def ranks(xs):
    """Average ranks, 1 = smallest; ties share the mean of their positions."""
    order = sorted(range(len(xs)), key=lambda i: xs[i]); r = [0.0] * len(xs); i = 0
    while i < len(xs):
        j = i
        while j + 1 < len(xs) and xs[order[j + 1]] == xs[order[i]]: j += 1
        for k in range(i, j + 1): r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def friedman(table):
    """table: one row per participant, one column per condition. (chi2, p, Kendall's W); p exact only for 3 columns."""
    n, k = len(table), len(table[0])
    R = [ranks(row) for row in table]; Rj = [sum(r[j] for r in R) for j in range(k)]
    chi2 = 12 / (n * k * (k + 1)) * sum(x * x for x in Rj) - 3 * n * (k + 1)
    ties = sum(sum(t ** 3 - t for t in (row.count(v) for v in set(row))) for row in table)
    chi2 /= max(1e-12, 1 - ties / (n * (k ** 3 - k)))
    p = math.exp(-chi2 / 2) if k == 3 else float("nan")
    return chi2, p, chi2 / (n * (k - 1))


def wilcoxon(x, y):
    """Exact two-sided signed-rank test of x vs y (pairs with no difference are dropped). (W+, p, n used)."""
    d = [a - b for a, b in zip(x, y) if a != b]
    if not d:
        return 0.0, 1.0, 0
    r = ranks([abs(v) for v in d]); w = sum(ri for ri, v in zip(r, d) if v > 0); mid = sum(r) / 2
    hits = sum(abs(sum(ri for ri, s in zip(r, signs) if s) - mid) >= abs(w - mid) - 1e-9 for signs in itertools.product((0, 1), repeat=len(d)))
    return w, hits / 2 ** len(d), len(d)


def holm(ps):
    order = sorted(range(len(ps)), key=lambda i: ps[i]); adj = [0.0] * len(ps); prev = 0.0
    for rank, i in enumerate(order):
        prev = max(prev, min(1.0, (len(ps) - rank) * ps[i])); adj[i] = prev
    return adj


def report(sessions):
    R = rows(sessions); rated = [r for r in R if r["flow"] and r["fit"]]
    done = [s for s in sessions if s.get("finishedAt")]
    L = [f"# Formative study summary", "", f"Participants: {len(sessions)} started, {len(done)} finished. Rated tracks: {len(rated)}.", ""]
    # per participant x wording means (over clips and takes)
    full = [s["pid"] for s in sessions if all(any(r["pid"] == s["pid"] and r["variant"] == v and r["flow"] for r in rated) for v in VARIANTS)]
    for q, name in (("flow", "Energy follows the video (flow)"), ("fit", "Fits the mood (fit)")):
        per = {pid: [st.mean(r[q] for r in rated if r["pid"] == pid and r["variant"] == v) for v in VARIANTS] for pid in full}
        L += [f"## {name}, 1 to 7", "", "| Wording | Mean | SD | Median | Participants |", "|---|---|---|---|---|"]
        for j, v in enumerate(VARIANTS):
            xs = [per[p][j] for p in full]
            if xs: L.append(f"| {VARIANTS[v]} | {st.mean(xs):.2f} | {st.stdev(xs) if len(xs) > 1 else 0:.2f} | {st.median(xs):.2f} | {len(xs)} |")
        if len(full) >= 2:
            chi2, p, w = friedman([per[pid] for pid in full])
            pairs = [("B", "A"), ("C", "A"), ("B", "C")]; tests = [wilcoxon([per[q_][list(VARIANTS).index(a)] for q_ in full], [per[q_][list(VARIANTS).index(b)] for q_ in full]) for a, b in pairs]
            adj = holm([t[1] for t in tests])
            L += ["", f"Friedman over A, B, C: chi2(2) = {chi2:.2f}, p = {p:.3f}, Kendall's W = {w:.2f} (n = {len(full)}).", ""]
            L += [f"- {a} vs {b}: W+ = {t[0]:g} of {t[2]} non-tied pairs, exact p = {t[1]:.3f}, Holm p = {pa:.3f}" for (a, b), t, pa in zip(pairs, tests, adj)]
        L.append("")
    # by clip
    L += ["## Flow by clip and wording (mean over participants and takes)", "", "| Clip | " + " | ".join(VARIANTS) + " |", "|---|---|---|---|"]
    for c in CLIP_NAMES:
        cells = []
        for v in VARIANTS:
            xs = [r["flow"] for r in rated if r["clip"] == c and r["variant"] == v]
            cells.append(f"{st.mean(xs):.2f}" if xs else "–")
        L.append(f"| {CLIP_NAMES[c]} | " + " | ".join(cells) + " |")
    # take noise: how far the two takes of one wording are apart for the same person
    gaps = [abs(a["flow"] - b["flow"]) for a in rated for b in rated if a["pid"] == b["pid"] and a["clip"] == b["clip"] and a["variant"] == b["variant"] and a["take"] < b["take"]]
    L += ["", f"Two takes of the same wording differ by {st.mean(gaps):.2f} points on average (flow) for the same person." if gaps else "", ""]
    # best picks
    picks = [r["variant"] for r in R if r["best"]]
    L += ["## Picked as best", "", "| Wording | Times | Share (chance 33%) |", "|---|---|---|"]
    L += [f"| {VARIANTS[v]} | {picks.count(v)} | {picks.count(v) / len(picks):.0%} |" for v in VARIANTS] if picks else ["| – | – | – |"]
    # change ranges (input for C3)
    L += ["", "## Ranges people wanted to change", ""]
    for s in sessions:
        for c in s["clipOrder"]:
            b = s.get("best", {}).get(c, {})
            if b.get("change") or b.get("from") is not None:
                L.append(f"- {s['pid']}, {CLIP_NAMES.get(c, c)}: {b.get('from', '?')}–{b.get('to', '?')} s. {b.get('change', '')}")
    L += ["", "## Whole track or one range?", ""] + [f"- {s['pid']}: {s['final']['change']}" for s in sessions if s.get("final", {}).get("change")]
    # background
    L += ["", "## Participants", ""]
    for key in ("age", "edit", "tools", "platforms", "musicway", "picktime", "aimusic", "training", "device"):
        vals = [x for s in sessions for x in (s.get("background", {}).get(key) if isinstance(s.get("background", {}).get(key), list) else [s.get("background", {}).get(key)]) if x]
        if vals: L.append(f"- {key}: " + ", ".join(f"{v} {vals.count(v)}" for v in sorted(set(vals), key=lambda x: -vals.count(x))))
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("results", help="folder of P01.json ... or one exported JSON list")
    ap.add_argument("--csv", help="also write one row per rated track to this CSV")
    a = ap.parse_args()
    S = load(a.results)
    if not S:
        sys.exit("no sessions found")
    sys.stdout.write(report(S))
    if a.csv:
        with open(a.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows(S)[0])); w.writeheader(); w.writerows(rows(S))
