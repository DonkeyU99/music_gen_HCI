# Design notes: from the study proposal to the code

This prototype implements the project proposal "Temporal music editing for short-form video creators"
(course project, Generative Models & Unsupervised Learning). This file maps the proposal onto the code so a
change can be judged against the research intent.

## Research question

Does a **timeline-based iterative editing** interface help non-musician creators fit music to the key
moments of their video, and make them feel more in control and satisfied, than **naive text prompting**?
Quality and experience are the two evaluation axes.

Running example: a 30 s dance Short whose music peaks while the dancer prepares, before the jump. The
creator wants the peak to land on the jump and to leave the rest of the track alone. Re-prompting
regenerates everything; selecting 0:12 to 0:20 regenerates only that section.

## Design goals and where they live

| Goal | Meaning | Implementation |
|---|---|---|
| **G1. The creator supplies the seed** | Video plus words (text alone sounds generic), plus humming. | Video card; `#prompt`; the prompt assistant (`/suggest`) turns intent + frames into prompts; a hum (mic or file, `setHum`) goes through `/hum` (audio-to-audio) with a *Follow hum* setting. |
| **G2. Adjust, don't regenerate** | Each turn edits the same track; only the selected range changes. | `backend.edit` + `splice()` in `index.html`: the model output is spliced into the previous version only inside `[start, end]`, so the rest is sample-identical. C3 only. |
| **G3. Make choices visible** | Show what changed, where and why, and allow reverts. | `diff()` marks changed 0.1 s blocks (orange on the timeline, listed in the Versions panel); parent waveform drawn in gray; Before/After playback; `revertTo()`; the "What" line shows the backend's description of the change. |

The "why" line is only rich for the mock synth (it states the parsed cues). Real models return their name
and the instruction; a future version could ask a language model to explain the change.

Edit controls beyond the proposal: an **abruptness** slider (smooth to abrupt) sets how sharply an edited range
enters and how far it departs from the original; it is stored per edit in the log (`abrupt`, 0 to 1). It is part
of the C3 interaction, so any study that uses it should say so.

## Study conditions

Defined in `index.html` (`HINTS`, `ui()`); all share model, seed inputs, prompt assistant and time limit.

| | C1 one-shot | C2 iterative, full regenerate | C3 timeline editing |
|---|---|---|---|
| Generate | once | repeatedly, each replaces the whole track (new version) | once (v1) |
| Range selection and edit | no | no | yes |
| Revert | n/a | yes | yes |
| Primary comparison | reference | **C2 vs C3** | **C2 vs C3** |

## Measures and where they are logged

| Measure (proposal) | Source in the log |
|---|---|
| Revision process: edit history | `events` (`generate`, `edit`, `revert`, `view`) and the `versions` tree |
| Active time | `sessionMs - waitingMs` |
| Waiting time | `waitingMs`, per-call `wait` events |
| Before/after audio | `Export WAV` per version; `changedFrac` and `range` per version |
| Requested change vs result | each edit's `instruction`, `range`, and `changedFrac` |
| Prompt assistance | `suggest` (all alternatives shown), `use_suggestion` (which was picked), then `generate`/`edit` prompts (what was finally used) |
| Humming as a seed | `hum` / `hum_clear` events (source, name, length; never the audio); `hum` and `follow` on each generated version |
| Fit to video, quality, satisfaction, control (1 to 7 ratings) | **collected outside the tool** (questionnaire, interview) |

## Model choice

The proposal selects Stable Audio 3 for all conditions because it offers text-to-audio, audio-to-audio and
inpainting, produces instrumental audio, and (unlike a closed service such as Suno) lets the model be held
constant across conditions. Stable Audio 3 is implemented (`--engine sa3`) but its weights are gated; the
default engine is **ACE-Step 1.5**, which also offers text-to-music and time-range repaint and needs no login.
Whichever engine is used must be the same for every condition, and the study report should name it.

## Prompt assistant

Based on the strategies surveyed in *When It's Hard to Explain* (DIS '26, doi:10.1145/3800645.3813033):
guide prompt construction, refine automatically, show alternatives, explain the interpretation. The
assistant returns three alternatives with reasons and the creator stays in control of the final prompt.
Treat it as part of the system under test: if it is on in one condition it must be on in all of them.

## Known gaps relative to the proposal

- Humming is a seed for Generate only; a hum cannot guide a range edit. How closely the engines follow a hum
  is unmeasured for real hums (weak for ACE-Step on one synthetic melody, see the README).
- No explicit marker for the video's key moments; the creator uses the video strip and playhead.
- The "why" explanation for real-model edits is minimal.
- No built-in questionnaire; ratings are gathered separately.
