# Guide to the `feat/video-features` branch

What this branch adds to the timeline music editor, and how to try it in a few minutes.

## What is new

- **Video to prompt.** A loaded clip is analysed once: motion, cuts and colour measured by code on one fixed scale,
  a scene description by Claude, and fixed rules that turn both into a music spec (tempo, key, energy over time,
  key moments, how it is played). The spec drives the three suggested first-track prompts and the range-edit
  suggestions. Details: [video_to_prompt.md](video_to_prompt.md).
- **Clearer page.** The analysis is shown as a panel with the scenes, key moments and energy over time; prompt
  cards show style, instruments and a short reason; a demo clip can be picked from a list; *Download music* saves
  the selected version.
- **Demo clips.** Three 25-second Blender open-movie excerpts in `samples/demo/`, each with a reviewed analysis
  that the server returns for that exact file, so everyone sees the same analysis.
- **Hum.** A hummed tempo and key, when clear, replace the video's guess.
- **Stable Audio 3 API fix.** The model fades out at the end of whatever length it is asked for, so the server
  asks for 1.5 times the clip and keeps the start.
- **Formative study.** A 20-minute listening study for about 8 people, with its page, server, stimuli and
  analysis script. Plan and decisions: [formative_study.md](formative_study.md).

## Try it

Run each from the repository root. Python 3.9+ with numpy and ffmpeg on the PATH.

```bash
python server.py --no-music                  # editor with the mock synth: http://localhost:8770
python study/formative/serve.py              # study page: http://localhost:8780
                                             # researcher view: http://localhost:8780/#results
                                             # labelled listening comparison: http://localhost:8780/listen
python study/formative/analyze.py study/formative/results     # report once answers exist
python -m unittest discover -s tests          # all tests, no network
```

On a remote machine, forward ports 8770 and 8780 first.

## Good to know

- **Claude.** The analysis and suggestions use the Anthropic API when `ANTHROPIC_API_KEY` is set, otherwise a
  logged-in Claude Code CLI, otherwise rule-based templates.
- **Real music.** `python server.py --engine stability` needs `STABILITY_API_KEY` in a `.env` file (git-ignored)
  and costs 8 credits per generation or edit.
- **Saved analyses** are reused only for the same video file and the same measurement version
  (`MEASURE_VERSION` in `video_features.py`). Change the measurement, bump the version.
- **Prompts still use energy wording A.** The formative study decides whether to switch to B or C.
- **Study answers are participant data.** `study/formative/results/` is git-ignored; never commit it.
- **Licences.** The film excerpts are CC BY (Blender Foundation); see the `CREDITS.md` files next to them.
