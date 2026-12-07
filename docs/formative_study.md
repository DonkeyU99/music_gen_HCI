# Formative study: does the energy wording fit, and where do people want to edit?

> Results of the first run (2026-12-04 and 12-05, 8 people) and what changed because of them:
> [formative_results_1.md](formative_results_1.md).

A short, moderated listening study with about 8 people, run before the main study that compares C1 (one-shot),
C2 (iterative, full regeneration) and C3 (timeline range editing). It answers four questions the main study
depends on.

| Question | Why the main study needs it |
|---|---|
| 1. Which energy wording should the first-track prompt use? | C1, C2 and C3 all start from the same first track. It should be as good as we can make it, so the conditions are not compared against a weak start. |
| 2. Can prompt text alone place energy in time? | C1 and C2 can only change the prompt; C3 can change one range. If the text cannot move a peak to the right second, that gap is what C3 should close, and it becomes a hypothesis. |
| 3. Where, and how, do people want to change the music? | The marked ranges show what C3 edits will look like, whether they sit on the video's key moments, and which clips make the conditions differ. |
| 4. Do the measures and the timing work? | The 1–7 items, the 15-second listening rule and a 20-minute session are tried before 12 people take the main study. |

## Design

- **Within-subjects.** Every participant hears all 18 tracks: 3 clips × 3 wordings × 2 takes. The instruments,
  tempo and key are the same in all six tracks of a clip; only the energy wording differs
  (see [Does the music follow the energy?](video_to_prompt.md#does-the-music-follow-the-energy-a-measurement)).
- **Wordings.** A: every energy change in order, no times (what the prompts use today). B: the main shape with
  relative positions. C: the main shape in seconds.
- **Blind.** Tracks are shown as "음악 1" to "음악 6". Which wording a track has is never shown to participants.
- **Order.** The clip order follows the participant number through all six orders (P01–P06 one each, P07 and
  P08 repeat the first two). The order of the six tracks is shuffled per participant and clip, reproducibly.
- **Listening.** A track can be rated only after 15 s of listening. The time listened is stored.

## Measures

| When | What | Scale |
|---|---|---|
| Start | Age band, editing frequency, editing tools, platforms posted to, how music is added, time spent picking music, AI music tools, music training, listening device, hardest part (free text) | choices, free text |
| Each track | "음악의 세기 변화가 영상의 흐름과 맞는다" (**flow**) | 1–7 |
| Each track | "음악이 영상의 분위기에 어울린다" (**fit**) | 1–7 |
| Each clip | Best track, why, and a range in that track the person still wants to change (from–to seconds) with how | choice, seconds, free text |
| End | Regenerate the whole track, or change only one range, and why | free text |

## Running a session

```bash
python study/formative/serve.py --out <folder for answers>    # prints http://localhost:8780
```

Open the address in the browser (on a remote machine, forward port 8780 first). The researcher types the
participant number (P01–P99), the participant ticks consent and goes through the steps. Answers are saved after
every click as `<out>/P01.json`; a reload resumes where it stopped. The researcher view is
`http://localhost:8780/#results`. The 18 stimuli are in `study/formative/stimuli/` with their sources in its
`CREDITS.md`. The same page also runs as a claude.ai artifact, where answers go to the artifact's database.

For researchers, `http://localhost:8780/listen` shows the same 18 tracks side by side with the video's energy
curve, and, on request, which wording each track has, its loudness curve and its numbers. Each researcher can
rate the tracks there and save the ratings (`<out>/listening/<name>.json`). Do not show this page to participants.

Suggested script for the moderator, about 25 minutes:

1. Consent and purpose, 2 min. Earphones on, volume set on the first track.
2. Participant questions, 2 min.
3. Three clips, about 5 min each. Do not hint at which tracks differ or how.
4. Last question, 2 min.
5. Optional 5-minute talk: play the range the person marked and ask what they expected to hear there.

## Analysis

```bash
python study/formative/analyze.py <folder for answers> --csv ratings.csv
```

prints a Markdown report:

- **Primary: flow by wording.** Each participant's mean over clips and takes, then mean, SD and median per
  wording; a Friedman test over A, B and C; exact Wilcoxon signed-rank tests for B vs A, C vs A and B vs C with
  Holm correction. With 8 people only large differences can show; read the effect sizes, not only p.
- **Secondary.** The same for fit; flow per clip and wording; how often each wording is picked as best (chance is
  one in three); how far the two takes of one wording lie apart for the same person.
- **Qualitative.** The marked ranges and the "why" and "how" answers, grouped by theme on an affinity diagram
  (for example "should hit on the event", "mood is wrong", "starts too quietly").

### Decisions it feeds

| Finding | Decision |
|---|---|
| B or C beats A on flow (median gain of 1 point or more, or Holm p < .05) | Switch the first-track prompts to that wording (`arc_phrase`). If B and C tie, use B: it is shorter. |
| No wording works on the clips whose peak is at the start or in the middle | Prompt text controls only the overall direction. Main-study hypothesis: C3 beats C2 on fit over time, most on such clips; include at least one. |
| Most marked ranges contain one of the video's key moments | C3's range suggestions anchored on key moments are on target. If not, look at what the ranges contain instead. |
| The two takes differ as much as the wordings do | Give every main-study participant the same first track per clip (generate once, reuse), or the take adds noise to the C1–C3 comparison. |
| Most people prefer changing one range to regenerating all | Supports C3's premise; quote the reasons in the paper. |

## Pilot so far

One researcher rated the 18 tracks on the blind listening page (1 to 5, not the study's 1 to 7). This is not
data, only a check of the material:

| Clip | A (two takes) | B | C |
|---|---|---|---|
| Spring | 1, 1 | 1, 5 | 5, 1 |
| Sintel | 1, 1 | 1, 2 | 4, 1 |
| Big Buck Bunny | 1, 1 | 1, 1 | 1, 1 |

- Wording A got the lowest rating every time.
- Takes of the same wording differed by up to 4 points, so the take matters as much as the wording.
- In *Big Buck Bunny* no track worked: "the squirrel hitting the bushes and about to fall, none of it matches
  the music". Sudden physical events are exactly what a whole-track prompt cannot place.
- The loudness measure barely agreed with these ratings (Spearman 0.18 over the 18 tracks), so loudness alone
  cannot replace people's judgement.
