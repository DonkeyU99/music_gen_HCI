---
name: music-gen-hci
description: Work on the music_gen_HCI timeline music editor, a research prototype for editing generated music for videos by regenerating only a selected time range. Use when changing index.html or server.py, adding or debugging a music model backend (ACE-Step, Stable Audio 3, the mock synth), changing the C1/C2/C3 study conditions or the event log, working on the video-to-prompt assistant, or setting up and verifying the project.
---

# music_gen_HCI: project guide for AI assistants and contributors

A browser tool where a creator loads a video, gets generated music, then **selects a time range and
regenerates only that range** (inpainting). It exists to run an HCI study comparing three conditions.
Read `README.md` for usage and `docs/design.md` for the research intent behind the design.

## Project map

| File | What it is |
|---|---|
| `index.html` | The entire front end: one file, no build step, no dependencies. |
| `server.py` | Local server (stdlib + numpy): serves the page, wraps the music model, calls Claude for prompt suggestions. |
| `scripts/setup_ace.sh`, `setup_sa3.sh` | Install a model engine into `.ace/` or `.sa3/` (own venv, pinned commit). |
| `tests/test_server.py` | Model-free server tests using the `Fake` engine, plus `StabilityAPI` against a local stand-in (no key, no charge). |
| `samples/` | `tigers_dancing.mp4` (5 s test clip, jump at ~3.4 s) and `make_tigers.py` that draws it. |

`index.html` sections, in order (search for the banner comments):
1. **Backend**: `mockBackend` (procedural synth: `newScore`, `parseEdit`, `applyPatch`, `render`), `splice`, `serverBackend`, `toMono`, `call`; `backend` is chosen after `/health`.
2. **State and analysis**: the `S` state object, `peaks`, `diff`, `addVersion`, `wavBlob`.
3. **Playback**: `play`, `stop`, `tick`, `seek` (music from an `AudioBuffer`, video kept in step).
4. **Timeline**: `draw()` (canvas: video thumbs, ruler, waveforms, selection, playhead) and pointer handlers.
5. **Actions**: `run()` (busy + waiting-time accounting), generate/edit/revert/reset handlers, the hum seed (`setHum`, mic via `MediaRecorder`, file input; `loopTo` fits it to the track), export, `makeThumbs`, `sampleFrames`, the suggest handler.
6. **UI state**: `ui()` (the single place that enables/disables controls per condition) and `renderVersions()`.

## Invariants: do not break these

1. **Only the selected range changes.** `serverBackend.edit` and `mockBackend.edit` must return `splice(base, generated, start, end, fadeFor(abrupt))`.
   Never return the model output as-is: models re-encode the whole clip and alter the outside slightly. The "Changed" line
   and the study's `changedFrac` depend on the rest being sample-identical.
2. **Versions are immutable.** `addVersion` appends; a revert is a new version pointing at old audio. Never mutate an existing buffer.
3. **Study conditions are enforced in `ui()`.** C1: one generation. C2: whole-track regeneration, no range. C3: v1 then range edits.
   Do not add capabilities to one condition without deciding it for all (see `docs/design.md`); changing a condition resets the project.
4. **The log schema is a contract.** Analysis scripts depend on event names and fields (`README.md` → Running the study). Add fields or
   events freely; rename or remove nothing without updating the README and docs.
5. **All audio in the page is mono, 44.1 kHz (`SR`) and equal to the clip length.** `toMono(ab, n)` decodes, mixes down and fits to exactly `n` samples.
6. **No build step, no framework, no network calls from the page except to its own server.** `server.py` imports only the stdlib and numpy at top level; model libraries are imported inside the engine classes.
7. **Secrets never touch files, logs or commits.** Tokens and keys come from the environment or the engine's own login.

## Run and verify

```bash
python -m unittest discover -s tests -v        # server tests, no model, <1 s
python server.py --fake                        # instant stand-in model: tests page <-> server wiring (tone / noise in the range)
python server.py --no-music                    # page keeps the mock synth; /suggest works if a key is set
.ace/.venv/bin/python server.py                # real model (after scripts/setup_ace.sh); weights ~10 GB on first run
```

Page checks (use the browser pane or any browser at http://localhost:8770; open `index.html` directly for the mock):
- Load `samples/tigers_dancing.mp4` via the file chooser, *Generate v1*, drag a range on the waveform (or set `S.sel = [a, b]; ui()`), type an instruction, *Apply to range*.
- Expected: a new version whose "Changed" line lists only that range, the rest "identical"; in C2 a regenerate reports ~100% changed.
- `S`, `backend`, `ui()` are globals, so state can be inspected and driven from the browser console.

There is no front-end test runner. Do not claim a UI change works without driving it in a browser.

## Recipes

**Add a music engine** (server side)
1. Add a class to `server.py` with `name`, `generate(prompt, duration) -> (np.ndarray[channels, samples], sample_rate)`, `edit(audio, sr, prompt, start, end, abrupt=0.0) -> same` and `from_audio(audio, sr, prompt, follow=0.5) -> same, same length as audio` (the hum seed, `/hum`). `audio` is `[channels, samples]` float32 in [-1, 1]; `start`/`end` are seconds. Import heavy libraries inside `__init__`.
   `abrupt` (0 to 1, default 0) is the smooth-to-abrupt setting from the edit card; map it to whatever your model offers (blend width, aggressiveness) or ignore it.
2. Add it to `--engine` choices and the `Handler.model = ...` selection in `__main__`.
3. Add `scripts/setup_<engine>.sh` (own venv, pinned commit) and a row in the README engine table. The front end needs no change.

**Add a mock cue word** (`parseEdit` in `index.html`): add a regex that sets a field of `patch` and a note string; fields are applied to bars by `applyPatch` and used by `render`. Keep the cue list text under "Edit the selected range" in sync.

**Add a log event**: call `log('name', {...})` where the action happens; document it in the README event list.

**Change the study conditions**: edit `HINTS`, the per-condition rules in `ui()` (`gen`/`edit`/range controls), and the table in `docs/design.md`.

**Change the prompt assistant**: the instructions are `SUGGEST_SYSTEM` and `SUGGEST_TOOL` (forces structured output) in `server.py`; frames are sampled in `sampleFrames` (8 frames, 512 px, JPEG q0.7). Keep suggestions in all conditions or none.

## Known gotchas (learned the hard way)

- **ACE-Step** (`AceStep`): minimum duration 10 s (the server generates 10 s, the page trims). Repaint needs `task_type="repaint"`, a `src_audio` file path, `repainting_start/end`, and `chunk_mask_mode="explicit"`. `thinking=False` plus an uninitialised `LLMHandler` skips the language model. Output tensors are stereo 48 kHz. First run downloads ~10 GB into `.ace/checkpoints`. Use Python 3.11 or 3.12 (`uv sync --python 3.12`).
- **Stable Audio 3** (`StableAudio3`): `inpaint_audio` is a `(sample_rate, tensor[channels, samples])` tuple. The README example of the upstream repo shows `torchaudio.load` order, which is wrong; follow the source. `generate()` returns `[batch, channels, samples]` at `model.model.sample_rate`.
- **Hugging Face gated access** fails with `GatedRepoError`/401 even when logged in if: the license was accepted on another account, or the token is a *fine-grained* token without "read access to public gated repos". A classic *Read* token avoids the second. `HfApi().auth_check(repo)` shows the real state. Never paste a token into chat or files.
- The server does not serve videos or other static files; the page reads the video through the file chooser. A file picked in a different origin cannot be fetched by the page.
- `requestAnimationFrame` pauses in hidden browser tabs, so playback position will not advance there; it is not a bug.
- The page can be opened as a plain file (`file://`): there is no `/health`, so it uses the mock synth and the prompt assistant is disabled.
- Abruptness: `fadeFor(abrupt)` sets the page's splice crossfade (30 ms to 2 ms; never 0, to avoid clicks). ACE-Step's own edge blend defaults to ~0.4 s (`repaint_latent_crossfade_frames=10`), which is why edits sound smooth without it.
- `?mock` on the URL forces the mock synth even when a server model is connected.
- Parameters that look like units: `S.sel` and all ranges are **seconds**; `diff()` works in 0.1 s blocks; `splice` crossfades 30 ms inside the range.

## Style

Follow `CLAUDE.md`: smallest change that works, no speculative features, match the existing compact style, touch only what the request needs,
and remove only the leftovers your own change created. Prefer extending `S`/`ui()` over adding new globals or frameworks.
