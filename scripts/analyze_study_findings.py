"""Reproduce the exploratory paired analysis from the shared result JSON only.

python scripts/analyze_study_findings.py --input reports/main-study-2026-12-13/results.json
No API calls or changes to the source data. Standard library only.
"""
import argparse
import hashlib
from itertools import product
import json
from math import comb
from pathlib import Path
from statistics import mean, median

if __package__:
    from .export_study_review import numeric, write_csv
else:
    from export_study_review import numeric, write_csv

QUESTIONS = ('P1', 'P2', 'P3', 'P4', 'P5', 'P6')


def sign_flip_p(differences):
    """Exact two-sided paired mean difference test; enumerate all nonzero signs."""
    ds = [d for d in differences if d]
    observed = abs(sum(ds))
    return sum(abs(sum(d*s for d, s in zip(ds, signs))) >= observed
               for signs in product((-1, 1), repeat=len(ds))) / (2**len(ds))


def sign_p(differences):
    """Two-sided exact binomial sign test, ties omitted."""
    up = sum(d > 0 for d in differences)
    down = sum(d < 0 for d in differences)
    n = up + down
    return min(1.0, 2*sum(comb(n, k) for k in range(min(up, down)+1))/(2**n))


def holm(values):
    adjusted = [None]*len(values)
    bound = 0
    for rank, i in enumerate(sorted(range(len(values)), key=values.__getitem__)):
        bound = max(bound, min(1.0, (len(values)-rank)*values[i]))
        adjusted[i] = bound
    return adjusted


def pairs(participants, other, question, raw_timing=False):
    result = []
    for p in participants:
        by = {t['condition']: t for t in p['trials']}
        if raw_timing and question == 'P2':
            a, b = by['C4']['ratings'].get(question), by[other]['ratings'].get(question)
            a = a if type(a) is int and 1 <= a <= 7 else None
            b = b if type(b) is int and 1 <= b <= 7 else None
        else:
            a, b = numeric(by['C4'], question), numeric(by[other], question)
        if a is not None and b is not None:
            result.append((p['id'], a, b))
    return result


def summarize(rows):
    ds = [a-b for _, a, b in rows]
    return dict(n=len(ds), meanC4=mean(a for _, a, _ in rows) if ds else None,
                meanOther=mean(b for _, _, b in rows) if ds else None,
                meanDifference=mean(ds) if ds else None, medianDifference=median(ds) if ds else None,
                higher=sum(d > 0 for d in ds), equal=ds.count(0), lower=sum(d < 0 for d in ds),
                participantIds=';'.join(p for p, _, _ in rows))


def analyze(source, output):
    original = source.read_bytes()
    data = json.loads(original)
    ps = data['participants']
    assert len({p['id'] for p in ps}) == len(ps)
    assert all(len(p['trials']) == 4 and {t['condition'] for t in p['trials']} == set(data['conditions']) for p in ps)
    main = []
    for other in ('C2', 'C3'):
        for q in QUESTIONS:
            paired = pairs(ps, other, q)
            ds = [a-b for _, a, b in paired]
            main.append(dict(comparison='C4-'+other, questionId=q, **summarize(paired),
                             exactMeanPermutationP=sign_flip_p(ds), exactSignP=sign_p(ds)))
    for pkey in ('exactMeanPermutationP', 'exactSignP'):
        for row, adj in zip(main, holm([r[pkey] for r in main])):
            row[pkey+'_holm12'] = adj
        primary = [r for r in main if r['questionId'] in ('P1', 'P2', 'P3')]
        adjusted = holm([r[pkey] for r in primary])
        for row in main:
            row[pkey+'_holm6primary'] = None
        for row, adj in zip(primary, adjusted):
            row[pkey+'_holm6primary'] = adj
    scenarios = [
        ('all12', ps, False),
        ('without_imported3', [p for p in ps if not p['importedFromTeamTest']], False),
        ('without_P911_playback_report', [p for p in ps if p['id'] != 'P911'], False),
        ('without_P09_P911_final_timing_conflict', [p for p in ps if p['id'] not in ('P09', 'P911')], False),
        ('include_numeric_P2_without_timing_intent', ps, True),
    ]
    sensitivity = []
    for name, group, raw in scenarios:
        for other in ('C2', 'C3'):
            for q in QUESTIONS:
                sensitivity.append(dict(scenario=name, cohortN=len(group), comparison='C4-'+other,
                                        questionId=q, **summarize(pairs(group, other, q, raw))))
    strata = []
    for dimension in ('clip', 'order'):
        for value in sorted({t[dimension] for p in ps for t in p['trials']}):
            for c in data['conditions']:
                trials = [t for p in ps for t in p['trials'] if t[dimension] == value and t['condition'] == c]
                for q in QUESTIONS:
                    vals = [numeric(t, q) for t in trials if numeric(t, q) is not None]
                    strata.append(dict(dimension=dimension, value=value, condition=c, questionId=q,
                                       assignedN=len(trials), validN=len(vals), mean=mean(vals) if vals else None,
                                       median=median(vals) if vals else None))
    prefs = []
    for researcher in sorted({p['researcher'] for p in ps}):
        group = [p for p in ps if p['researcher'] == researcher]
        for option in ('C1', 'C2', 'C3', 'C4', 'similar', 'depends'):
            prefs.append(dict(researcher=researcher, groupN=len(group), preference=option,
                              count=sum(p['finalSurvey']['F1'] == option for p in group)))
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in [('paired_inference.csv', main), ('sensitivity.csv', sensitivity),
                       ('clip_order_descriptives.csv', strata), ('preference_by_recruiter.csv', prefs)]:
        write_csv(output/name, rows)
    manifest = dict(source=str(source), sha256=hashlib.sha256(original).hexdigest(), participants=len(ps),
                    trials=sum(len(p['trials']) for p in ps), analysis='exploratory; participant-paired; two-sided',
                    timingRule='hasTimingIntent=true and numeric P2',
                    primaryFamily='C4-C2 and C4-C3 x P1/P2/P3 (6 comparisons); Holm',
                    secondaryFamily='both comparisons x P1-P6 (12 comparisons); Holm',
                    caveat='Paired label exchangeability and numeric spacing assumed for mean test; sign test supplied as ordinal sensitivity. This is not a randomization test of the original blocked allocation.')
    (output/'analysis_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n')
    assert source.read_bytes() == original
    return main


def plot_findings(source, output):
    """Optional publication/export figure; requires matplotlib."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    data = json.loads(source.read_bytes())
    ps = data['participants']
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.8), gridspec_kw={'width_ratios':[1, 1.1]})
    labels = ['C4: recommendations + range edit', 'C3: recommendations + whole regen.',
              'C2: direct input + range edit', 'C1: one generation', 'Similar', 'Depends']
    options = ['C4', 'C3', 'C2', 'C1', 'similar', 'depends']
    counts = [sum(p['finalSurvey']['F1'] == o for p in ps) for o in options]
    axes[0].barh(labels, counts, color=['#2258d4']+['#9aabc2']*5, height=.65)
    axes[0].invert_yaxis(); axes[0].set_xlim(0, 7)
    for i, count in enumerate(counts):
        axes[0].text(count+.12, i, f'{count}/12', va='center')
    axes[0].set_xlabel('Participants'); axes[0].set_title('A. Preferred workflow (all 12)', loc='left')
    rows = sorted(pairs(ps, 'C3', 'P2'), key=lambda r: (r[1]-r[2], r[0]))
    for i, (pid, a, b) in enumerate(rows):
        diff = a-b
        axes[1].plot([0, diff], [i, i], color='#b8c5d9', linewidth=3, zorder=1)
        axes[1].scatter(diff, i, color='#2258d4' if diff>0 else '#b55d36', s=65, zorder=2)
        axes[1].annotate(f'{diff:+d}', (diff, i), xytext=(8, 0), textcoords='offset points', va='center')
    axes[1].set_yticks(range(len(rows)), [r[0] for r in rows]); axes[1].axvline(0, color='#707985', linewidth=1)
    axes[1].set_xlim(-3, 6); axes[1].set_xticks(range(-3, 7)); axes[1].set_xlabel('Timing rating difference: C4 minus C3 (1-7 scale)')
    axes[1].set_title('B. Matched timing ratings (7 valid pairs)', loc='left')
    axes[1].text(.03, .98, '6 higher / 1 lower; mean +2.14, median +3', transform=axes[1].transAxes, va='top', fontsize=9)
    axes[1].set_ylim(-.7, len(rows)+.3)
    for ax in axes:
        ax.spines[['top','right']].set_visible(False)
    fig.suptitle('Creator study: preference and timing experience', fontsize=14, fontweight='bold')
    fig.text(.02, .02, 'Self-reports only. P2 includes numeric answers with timing intent in both conditions. Different clips per condition.\nExploratory mean sign-flip p=.078; Holm adjustment across 6 primary contrasts p=.469. No confirmed superiority.', fontsize=9)
    fig.tight_layout(rect=(0,.11,1,.95))
    for extension in ('png', 'pdf'):
        fig.savefig(output/('findings_summary.'+extension), dpi=180)
    plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--plot', action='store_true', help='Also export PNG/PDF; requires matplotlib')
    args = parser.parse_args()
    output = args.output or args.input.parent/'findings-2026-12-14'
    rows = analyze(args.input, output)
    if args.plot:
        plot_findings(args.input, output)
    print(json.dumps(rows, ensure_ascii=False, indent=2))
