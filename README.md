# music_gen_HCI: timeline music editing for short-form video

A browser prototype for a human-computer-interaction study: **can a timeline-based, iterative editing
interface help non-musician video creators fit generated music to the key moments of their video, with
more control and satisfaction than re-prompting the whole track?**

A creator loads a clip, describes the music they want, and gets a first version. They then select a
time range on the timeline (for example the second before a jump), describe the change, and **only that
range is regenerated** while everything else stays sample-identical. Every version is kept, the changed
region is highlighted, and any version can be compared or restored.

![The editor with the tiger sample clip, a selected range and a v2 edit](docs/screenshot.jpg)

*The screenshot uses the built-in mock synth. With a real model the interface is identical.*

It is a research instrument, not a product: it implements the three study conditions, logs the measures
the study needs, and can run against a real text-to-music model with time-range inpainting.

## Contents

- [Quick start](#quick-start)
- [Using the interface](#using-the-interface)
- [Running the study](#running-the-study)
- [Music backends](#music-backends)
- [Prompt assistant (video + intent to prompt)](#prompt-assistant-video--intent--prompt)
- [Architecture](#architecture)
- [Repository layout](#repository-layout)
- [Testing](#testing)
- [Limitations](#limitations)
- [Privacy and safety](#privacy-and-safety)
- [Licenses and credits](#licenses-and-credits)
- [Contributing and AI-assisted development](#contributing-and-ai-assisted-development)

## Quick start

Needs Python 3.9+ with numpy for the server. Nothing else for the mock.

**1. Zero install: mock synth.** Open `index.html` in a recent Chrome-based browser (the one this was tested in), or run the server
without a music model:

```bash
python server.py --no-music        # then open http://localhost:8770
```

The mock is a small procedural synth that reacts to a few cue words (`peak`, `calm`, `riser`,
`no drums`, ...). It exists so the interface, the study conditions and the logging can be tried with no
model. **Do not draw study conclusions from it.**

**2. Real model: ACE-Step 1.5 (MIT license, no login).** Recommended. Needs [uv](https://docs.astral.sh/uv/),
about 10 GB of disk for weights, and works on Apple Silicon (MPS/MLX), CUDA and CPU:

```bash
scripts/setup_ace.sh                       # clones ACE-Step into .ace/ and installs its own venv
.ace/.venv/bin/python server.py            # first run downloads the weights (~10 GB), then open http://localhost:8770
```

The page header shows `ace-step-1.5/turbo` when the real model is connected. On an Apple M2 Max, a 10 s
generation took about 11 s and a range repaint of a 10 s track 10 to 25 s once warm (the very first request
took about a minute because of model loading).

**3. Optional: Stable Audio 3.** Its weights are gated on Hugging Face, so first accept the license on the
[model page](https://huggingface.co/stabilityai/stable-audio-3-small-music) and log in with a token that
can read gated repos (a *Read* token, or a fine-grained token with "read access to public gated repos"):

```bash
scripts/setup_sa3.sh
.sa3/.venv/bin/hf auth login
.sa3/.venv/bin/python server.py --engine sa3 [--device cpu]
```

**4. Optional: prompt assistant.** Set an Anthropic API key in the shell that runs the server (see
[below](#prompt-assistant-video--intent--prompt)):

```bash
ANTHROPIC_API_KEY=... .ace/.venv/bin/python server.py
```

A sample clip is in `samples/tigers_dancing.mp4`: a 5 s cartoon with a clear "peak" (the jump at about
3.4 s) to line music up with. Pick it with the file chooser in the Video card.

## Using the interface

1. **Video.** Choose a short clip (30 to 60 s is the target). Without a clip you get a blank timeline whose
   length you can set. The track length equals the clip length (max 90 s).
2. **Seed.** Optionally type a rough intent and press *Suggest prompts from video* (needs the prompt
   assistant). Pick a suggestion or write your own description, then press *Generate v1*.
3. **Timeline.** Click to seek and play. Drag to select a range (condition C3), or type exact start/end
   seconds. Gray behind the waveform is the parent version and orange marks what changed.
4. **Edit the selected range.** Describe the change in plain words and press *Apply to range*. Only the
   range is regenerated; the page splices the model output back so the rest is sample-identical.
5. **Versions.** Each edit is a new version. The panel states what changed and where, and has *Before* /
   *After* playback of the changed region and *Revert*, which restores an older version as a new one.
6. **Export.** *Export WAV* saves the current version. *Export log* saves the study log (below).

Keyboard: `Space` toggles play when no text field is focused.

## Running the study

The three conditions of the proposal are built in and enforced by the interface (header dropdown):

| Condition | What the participant can do |
|---|---|
| **C1 · one-shot** (reference) | Describe the music once and get one generation. No edits. |
| **C2 · iterative prompting** | Change the description and regenerate. Every turn replaces the **whole** track. |
| **C3 · timeline editing** | Generate v1, then select a range and describe the change. Only that range changes. |

All conditions share the same model, the same seed inputs and the same prompt assistant, so C2 vs C3
isolates the interaction style. Changing the condition starts a new project (after a confirmation).

Type a participant id in the header, run a session, then press **Export log** to get
`log_<participant>_<condition>.json`:

```jsonc
{
  "participant": "P01", "condition": "C3",
  "sessionMs": 412000,          // wall time from page load to export
  "waitingMs": 38000,           // total time spent waiting on the model (generation, edits, suggestions)
  "backend": "ace-step-1.5/turbo",   // or "mock"
  "versions": [                 // the version tree
    {"id": "v1", "parent": null, "kind": "generate", "prompt": "...", "label": "full track", "changedFrac": 0},
    {"id": "v2", "parent": "v1", "kind": "edit", "prompt": "build to a peak", "range": [12, 20], "changedFrac": 0.27}
  ],
  "events": [                   // time-ordered, t = ms since page load
    {"t": 5120, "type": "generate", "version": "v1", "prompt": "..."},
    {"t": 61000, "type": "edit", "version": "v2", "parent": "v1", "range": [12, 20], "instruction": "..."},
    {"t": 61000, "type": "wait", "kind": "edit", "ms": 9800}
  ]
}
```

Event types: `session_start`, `condition`, `reset`, `video`, `suggest`, `use_suggestion`, `generate`,
`edit`, `revert`, `view`, `play`, `wait`. Active time can be derived as `sessionMs - waitingMs`;
before/after ratings and interviews are collected outside the tool.

See [docs/design.md](docs/design.md) for how each design goal and measure maps to the code.

## Music backends

The page only talks to two functions, `backend.generate({prompt, dur})` and
`backend.edit({base, range, instruction})`, both returning an `AudioBuffer`. Two implementations ship:

| Backend | Where | Notes |
|---|---|---|
| Mock synth | `mockBackend` in `index.html` | Offline, deterministic cue-word synth. Used when no server model is connected. |
| Server model | `serverBackend` in `index.html` + `server.py` | Calls `/generate` and `/edit`; the server wraps ACE-Step or Stable Audio 3. |

Server engines:

| Engine | Flag | License | Login | Weights | Range edit |
|---|---|---|---|---|---|
| ACE-Step 1.5 turbo | `--engine ace` (default) | MIT | none | ~10 GB | `repaint` task with an explicit time mask |
| Stable Audio 3 small-music | `--engine sa3` | Stability Community License + Gemma terms | Hugging Face, gated | about 2.4 GB (estimate) | `inpaint_audio` with start/end seconds |

To add another engine, add a class to `server.py` with `generate(prompt, duration)` and
`edit(audio, sr, prompt, start, end)` returning `(array[channels, samples], sample_rate)`, then register it in
the `--engine` choices. See [SKILL.md](SKILL.md#recipes).

## Prompt assistant (video + intent → prompt)

Writing the first prompt is hard when the music has to match a video. The *Suggest prompts from video*
button builds a starting prompt from the creator's rough intent and what is in the clip:

1. The browser samples 8 frames evenly from the clip (downscaled JPEGs with timestamps).
2. `POST /suggest` sends them with the intent to Claude (`claude-sonnet-5-5`, vision).
3. Claude returns **three alternative prompts** that differ in mood, energy arc or instrumentation, each
   with a one-sentence reason citing what it saw (for example "frames at 3.5 s show a jump, so the
   energy rises there"). If the intent conflicts with the visuals, it follows the intent and says so.
4. The creator picks one, edits it freely, and generates.

This follows strategies for reducing prompt uncertainty surveyed in Ponochevnyi et al., *"When It's Hard to
Explain: Strategies for Reducing Prompt Uncertainty In Multimodal Generative Systems"*, DIS '26
([doi:10.1145/3800645.3813033](https://doi.org/10.1145/3800645.3813033)): guiding prompt construction,
refining prompts automatically, showing alternatives, and explaining how a prompt was interpreted. That
paper is a review of 71 systems, not a specification of this pipeline.

Requires `ANTHROPIC_API_KEY` in the server's environment (`ANTHROPIC_BASE_URL` is honoured). Which
suggestion was shown, chosen and finally used is logged. Without a key the button is disabled.

## Architecture

```
 browser (index.html, no build step)                         server.py  (127.0.0.1:8770)
 ┌─────────────────────────────────────────────┐    HTTP    ┌────────────────────────────────┐
 │ video + canvas timeline  (thumbs, waveform) │ ─────────▶ │ GET  /health                   │
 │ versions[]  (immutable, parent pointers)    │            │ POST /generate  → music model  │
 │ study conditions C1/C2/C3  + event log      │ ◀───────── │ POST /edit      → inpainting   │
 │ splice(old, new, range)  keeps the rest     │    WAV     │ POST /suggest   → Claude vision│
 │ backend = mockBackend | serverBackend       │            └───────────┬────────────────────┘
 └─────────────────────────────────────────────┘                        │ in-process
                                                          ACE-Step 1.5  or  Stable Audio 3
                                                          (each in its own venv: .ace/ .sa3/)
```

Key decisions:

- **The page guarantees "only the range changes".** Whatever the model does outside the mask, the page
  splices only `[start, end]` (with a 30 ms crossfade) into the previous version. The diff view therefore
  shows exactly the edited range.
- **Versions are immutable** with parent pointers; revert creates a new version that points at the old
  audio. Nothing is ever overwritten, which keeps the log analyzable.
- **Models run in their own virtual environments** because their dependency pins differ. The server needs only
  the standard library and numpy.
- **Audio is mono 44.1 kHz in the page**, regardless of the model's native format; the server and
  `toMono()` convert.

## Repository layout

```
index.html              the whole front end: UI, timeline, versions, conditions, log, mock synth
server.py               local server + engines (ACE-Step, Stable Audio 3) + prompt assistant
scripts/setup_ace.sh    install ACE-Step 1.5 into .ace/ (pinned commit)
scripts/setup_sa3.sh    install Stable Audio 3 into .sa3/ (pinned commit)
samples/                tigers_dancing.mp4 test clip and the script that draws it
tests/test_server.py    model-free tests for the server (fake engine)
docs/design.md          design goals, conditions and measures mapped to the code
SKILL.md                guide for AI coding assistants and new contributors
CLAUDE.md               short pointer to SKILL.md plus working rules
```

## Testing

```bash
python -m unittest discover -s tests -v     # model-free server tests (needs numpy)
```

The front end has no test runner; verify it in a browser. The fast loop is
`python server.py --fake` (a stand-in model, instant) or opening `index.html` (mock synth), then
generate, drag a range, apply an edit, and confirm the "Changed" line reports only that range.

## Limitations

- **The mock synth is for interface piloting only.** It follows a handful of cue words; free-form text such as
  "add a guitar solo" only re-rolls notes. Use a real engine for anything else.
- **Audio quality has not been evaluated.** ACE-Step was verified end to end (generation and range repaint
  through the page change only the selected range); Stable Audio 3 was wired up from its documentation and
  source but never run, because the author's Hugging Face account was not granted access. Seams at range edges can be audible.
- **ACE-Step generates at least 10 s.** For shorter clips the page generates 10 s and trims, and range edits
  on a short clip use the short source directly.
- **Stereo output is mixed down to mono** in the page.
- **Stable Audio 3 access is gated.** If your Hugging Face account is not authorized, use ACE-Step.
- **One generation at a time** per server (a lock serializes requests).
- **The video is never served by the server.** Choose it with the file chooser; it stays in the browser.
- **Range edges are not beat-aligned**, so an edit that starts mid-bar can sound abrupt.

## Privacy and safety

- The server binds to `127.0.0.1` only. Your video and audio stay on your machine.
- The only data that leaves the machine is the 8 downscaled frames and the intent text, sent to the
  Anthropic API when you press *Suggest prompts from video*. Do not use participant footage you are not
  allowed to send to a third party.
- Tokens and API keys are read from the environment or the Hugging Face login only. They are never written
  to files or logs; `.gitignore` excludes `.env`.
- Model weights and the cloned engines (`.ace/`, `.sa3/`) are git-ignored.

## Licenses and credits

- This repository: MIT (see [LICENSE](LICENSE)).
- [ACE-Step 1.5](https://github.com/ACE-Step/ACE-Step-1.5): MIT.
- [Stable Audio 3](https://github.com/Stability-AI/stable-audio-3): Stability AI Community License; the
  weights also include components under the Gemma Terms of Use. Not installed unless you run `setup_sa3.sh`.
- Claude (Anthropic) is used only through the optional prompt assistant.
- `samples/tigers_dancing.mp4` is drawn by `samples/make_tigers.py` and is free to use.

## Contributing and AI-assisted development

[SKILL.md](SKILL.md) is written so that a coding assistant (or a new contributor) can be productive
immediately: the project map, the invariants that must not break, how to verify a change, and recipes for
the common edits. It is also installed as a Claude Code skill at `.claude/skills/music-gen-hci/SKILL.md`.
