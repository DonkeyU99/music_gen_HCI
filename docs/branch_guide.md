# Guide to the `feat/video-features` branch

> **Merged into `prompt-from-intent`** (on top of the `ui-redesign` page). What changed there: the vision model
> sees **contact sheets** (a frame every 0.5 s, 256 px) instead of frames picked around motion peaks, and the
> first-track suggestions start from **how the creator wants the music to feel**, typed first, refined with the
> music spec (the rules below, unchanged) and the contact sheets. The analysis panel and demo picker of this
> branch's page are not in the redesigned page; the demo clips are still served by `/clips`. See
> [video_to_prompt.md](video_to_prompt.md), steps B and D.

Start here. This page covers the three things this branch adds: the formative study page, three demo videos, and
the changes to video-to-prompt. Each part links to the longer document behind it.

```bash
python server.py --no-music                  # the editor, mock synth: http://localhost:8770
python study/formative/serve.py              # the formative study: http://localhost:8780
python -m unittest discover -s tests          # all tests, no network
```

Python 3.9+ with numpy, and ffmpeg on the PATH. On a remote machine, forward ports 8770 and 8780 first.

## 1. Formative study page

A 20-minute, moderated listening study for about 8 people, to run before the main study that compares C1, C2
and C3. It decides which energy wording the first-track prompt should use, tests whether prompt text alone can
place energy in time, and collects where people want to change the music (input for C3).

| Address | Who | What |
|---|---|---|
| `http://localhost:8780` | participant | the study itself |
| `http://localhost:8780/#results` | researcher | means by wording and clip, wanted ranges, CSV and JSON download |
| `http://localhost:8780/listen` | researcher only | the same 18 tracks side by side, with labels and loudness curves on request; save your own ratings |

What a participant does: consent, nine questions about editing and music habits, then for each of three clips a
silent preview, six music versions rated 1–7 for "energy follows the video" and "fits the mood" (after at least
15 s of listening each), the best version, and a range they would still change. A last question asks whether
they would rather regenerate the whole track or change one range.

- The researcher types the participant number (P01–P99). The clip order follows it through all six orders; the
  track order is shuffled per participant. Which wording a track has is never shown to participants.
- Answers are saved after every click as `P01.json` in the folder given with `--out` (default
  `study/formative/results/`, git-ignored: participant data is never committed). A reload resumes.
- `python study/formative/analyze.py <answers folder>` prints the report (Friedman and Wilcoxon tests, no scipy).
- Files: `study/formative/` (`index.html`, `listen.html`, `serve.py`, `analyze.py`, `stimuli/` with 18 videos).

More: [formative_study.md](formative_study.md), with the moderator script and the decisions each result feeds.

## 2. Three demo videos

Three 25-second excerpts from Blender open movies, chosen because the mood clearly changes inside the clip. They
are in `samples/demo/` with their sources and licences in `CREDITS.md`. The original sound is removed.

| File | Source | What changes |
|---|---|---|
| `spring_forest_to_dawn.mp4` | *Spring* (2019) 5:30–5:55, CC BY 4.0 | a dark spirit forest, then a sunrise over a mountain meadow, then a cloud surging at the child |
| `sintel_sunset_to_anger.mp4` | *Sintel* (2010) 5:36–6:01, CC BY 3.0 | alarm, a still sunset, a hard determined stare, a dark landscape |
| `bbb_glide_to_trap.mp4` | *Big Buck Bunny* (2008) 7:13–7:38, CC BY 3.0 | a playful glide, a sudden fall, then a branch above a row of spikes |

- In the editor, pick one from "or pick a demo clip…" next to the file chooser. Only these three are listed
  (add folders with `--clips DIR`).
- Each comes with a reviewed `<clip>.analysis.json`. For that exact file the server returns it instead of
  analysing again, so everyone sees the same scenes, moments and spec. *Save for this clip* and *Re-analyse* in
  the analysis panel replace or bypass it.
- The formative study uses the same three clips, each with six generated music tracks.

## 3. Changes to video-to-prompt

Compared with the first version on `main` ("feat: video to prompt"):

**Measuring the video**
- Motion is measured on one fixed logarithmic scale for every clip (a grey change of 0.002 per frame is 0, 0.10
  is 1), instead of each clip's own busiest moments. A calm clip now reads calm next to a busy one and still
  keeps its own ups and downs.
- Every analysis records how it was measured (`low.measure`, version `m2`). A saved analysis from another
  version is not reused.

**What Claude is given and returns**
- The numbers go to Claude as one versioned block in a fixed format with their definitions. The block and the
  frame times are stored with the analysis (`vlm_input`), so it is always clear what Claude saw.
- Close-up frames go to the strongest motion peaks first, then cuts, then the clip's most active moments.
- Claude names each scene in 2–5 words and each key moment in at most 8. Overlapping scenes are tidied by code.

**Rules**
- Playing cues per emotion (register, loudness, articulation, timbre), taken from music-emotion research; only
  cues where prediction and listening result agree.
- A hum's tempo and key, when clearly measured, replace the video's guess.
- A "main shape" wording of the energy arc exists (`arc_phrase`), but prompts still use the full list until the
  formative study decides.

**Prompts and suggestions**
- Soft, human-played instruments by default; the creator's own words override it.
- Three first-track prompts in fixed roles (typical, organic, contrast), each listing its instruments and ending
  with "for a scene of …" (who is on screen, what they do).
- Range suggestions in three roles: accent a moment on screen, contrast the track on purpose, follow the energy.
  A grounded edit keeps the creator's words and adds only timing.

**Page and engine**
- An analysis panel (summary chips, scenes and key moments in time order, energy over time), clearer prompt
  cards with the full prompt folded, *Suggest* that waits for a running analysis, the demo picker and
  *Download music*.
- Stable Audio 3 API: the model fades out at the end of whatever length it is asked for, so the server asks for
  1.5 times the clip and keeps the start.

**What we learned so far.** With 18 generated tracks, every energy wording followed a rise to the end, but none
placed a peak at the start or a short peak in the middle; a pilot listener rated the current wording lowest.
Prompt text carries the overall direction, not the timing: the gap C3's range edit is meant to close.

More: [video_to_prompt.md](video_to_prompt.md), with an overview figure, a worked example, how the energy is
computed, the research behind each rule and the measurement above.

## Good to know

- **Claude** is used through `ANTHROPIC_API_KEY`, else a logged-in Claude Code CLI, else rule-based templates.
- **Real music:** `python server.py --engine stability` needs `STABILITY_API_KEY` in a git-ignored `.env`
  (8 credits per generation or edit).
- **Changing the measurement?** Bump `MEASURE_VERSION` in `video_features.py`, re-analyse the demo clips and
  save them again.
