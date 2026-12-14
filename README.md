# music_gen_HCI: timeline music editing for short-form video

**참가자 안내·설문·관리 화면까지 포함한 스터디를 실행하려면:**
`study/user-study-plan` 브랜치의 [스터디 로컬 실행 안내](study/main/README.md#다른-컴퓨터에서-로컬-실행)를 먼저 읽으세요.
모의 실행과 실제 API 실행의 준비·인증·시작 순서가 있습니다. 아래 설명은 원본 음악 편집기 중심입니다.

**수집한 제작 실험 결과를 함께 보려면:** [최종 결과 공유본](reports/main-study-2026-12-13/README.md)을 확인하세요.
완료자 12명의 최종 음악 48개, 과제별 평가, 마지막 설문·선호와 질문 원문을 담았습니다.
저장소를 내려받아 `reports/main-study-2026-12-13/index.html`을 열면 서버나 API 키 없이 음악과 답변을 볼 수 있습니다.
다운로드 없이 보려면 연구자에게 받은 **결과 전용 공유 링크**를 사용하세요. 기존 관리자 인증이 있는 브라우저에서는 [웹 결과 화면](https://hci-music-study.ngrok.app/results/)으로 들어갈 수 있습니다.
Git 자료로 직접 분석하려면 [자료 사전](reports/main-study-2026-12-13/data_dictionary.md)과 [분석용 표·재현 안내](reports/main-study-2026-12-13/analysis/README.md)를 읽으세요.
조건별 차이·선호 이유·서술 응답을 함께 해석한 [2026-12-14 분석 보고서](reports/main-study-2026-12-13/findings-2026-12-14/README.md)도 확인할 수 있습니다.

A browser prototype for a human-computer-interaction study: **can a timeline-based, iterative editing
interface help non-musician video creators fit generated music to the key moments of their video, with
more control and satisfaction than re-prompting the whole track?**

A creator loads a clip, describes the music they want, and gets a first version. They then select a
time range on the timeline (for example the second before a jump), describe the change, and **only that
range is regenerated** while everything else stays sample-identical. Every version is kept, the changed
region is highlighted, and any version can be compared or restored.

![The editor with the tiger sample clip, a selected range and a v2 edit](docs/screenshot.jpg)

*v1 of `funny videos.mp4` made with the Stability API engine, a range selected.*

It is a research instrument, not a product: it implements the three study conditions, logs the measures
the study needs, and can run against a real text-to-music model with time-range inpainting.

## Contents

- [한국어 빠른 시작](#한국어-빠른-시작)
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

## 한국어 빠른 시작

팀원이 저장소를 받아서 바로 쓰기 위한 요약입니다. 자세한 내용은 아래 영어 섹션을 보세요.

**1. 받기.** 비공개 저장소라서 먼저 collaborator 초대를 받아야 합니다(저장소 Settings → Collaborators).

```bash
git clone https://github.com/DonkeyU99/music_gen_HCI.git
cd music_gen_HCI
```

이미 받아 둔 경우에는 `git pull`로 최신 버전을 받습니다. **서버가 켜져 있었다면 `Ctrl+C`로 끄고 다시
켜야** 새 코드가 적용됩니다(페이지도 새로고침).

**2. 실행.** 아래 셋 중 하나를 고른 뒤 http://localhost:8770 을 엽니다.

| 방법 | 명령 | 필요한 것 |
|---|---|---|
| 화면만 써 보기 (mock 합성기) | `python server.py --no-music` | numpy. 결과는 실제 모델이 아니므로 연구 결론에 쓰지 마세요. |
| ACE-Step (무료, 로컬) | `scripts/setup_ace.sh` 후 `.ace/.venv/bin/python server.py` | [uv](https://docs.astral.sh/uv/), 디스크 약 10 GB (첫 실행 때 모델 다운로드) |
| Stability 유료 API | `STABILITY_API_KEY=sk-본인키 python server.py --engine stability` | [platform.stability.ai](https://platform.stability.ai/)에서 각자 발급한 키와 크레딧. 호출 1회(Generate 또는 구간 편집)에 8 크레딧(US$0.08) |

영상 분석(클립을 올리면 자동 실행)에는 `ffmpeg`/`ffprobe`가 PATH에 있어야 합니다. 프롬프트 추천과 편집
추천은 실행 명령 앞에 `ANTHROPIC_API_KEY=...`를 붙이면 Anthropic API를, 키가 없으면 같은 컴퓨터에 로그인된
Claude Code CLI(`claude`)를, 둘 다 없으면 규칙 기반 템플릿을 씁니다([아래](#prompt-assistant-video--intent--prompt)
참고). 키는 코드, 파일, 채팅에 넣지 말고 실행할 때만 입력하세요.

**3. 사용 순서.** 위쪽 단계 표시(Seed → v1 → v2 … → Done)를 눌러 아무 버전으로나 이동할 수 있습니다.
오른쪽 위에서 조건(C1–C4), 참가자 번호, Export WAV / Export log를 정합니다.

1. **Seed:** 클립을 고르고(필수), **원하는 느낌**을 먼저 쓴 뒤 *✨ Turn into prompts for my clip*을 누르면
   그 느낌을 영상 분석과 콘택트 시트로 다듬은 프롬프트 3개가 나옵니다. 하나를 고르거나 직접 쓰고 **Generate v1 →**.
2. **구간 바꾸기 (C3, C4):** 영상 아래 파형 위를 드래그해 구간을 고릅니다. 양 끝을 잡아 늘리거나 가운데를 잡아
   옮길 수 있고, *Loop selection*으로 그 순간을 반복해 들을 수 있습니다. *How much to change*(A little ↔ A lot)를
   정하고 바꿀 내용을 쓴 뒤 *Edges*(Smooth join ↔ Sharp switch)를 정하고 **Regenerate … → v2**를 누르면 그 구간만
   다시 만들어집니다. 주황 삼각형은 영상에서 찾은 주요 순간입니다. 쓰는 동안 모델이 못 하는 요청(목소리, 효과음,
   무음, 믹싱 등)과 곡 전체에 속하는 요청(템포, 조성)을 알려 주고, 같은 구간에 비슷한 요청을 반복하면
   *How much to change*를 올려 보라고 안내합니다([formative_results_1.md](docs/formative_results_1.md)).
3. **비교:** 윗줄이 이전 버전, 아랫줄이 새 버전이고 바뀐 부분은 파란색입니다. *Compare ▶ v1 / ▶ v2*로 들어보고,
   **← Back to v1**은 새 버전을 만들지 않고 v1으로 이동만 합니다(거기서 다시 편집 가능).
4. **Done:** **Done with vN →** → **Use this track ✓**을 누르면 로그(JSON)가 저장되고 *Next clip*으로 다음 영상을 시작합니다.

**참고.**

- 마이크 녹음은 일반 Chrome에서 하세요. 앱 안에 들어간 브라우저(예: Claude 앱의 Browser pane)는 마이크를
  막을 수 있습니다. 파일 업로드는 어디서나 됩니다.
- Stability API에서 허밍 슬라이더를 끝(*Keep my melody*)까지 두면 허밍을 거의 그대로 돌려줍니다. 그보다 낮게 쓰세요
  ([Limitations](#limitations) 참고).
- 모델 없이 동작을 확인하려면 `python -m unittest discover -s tests`를 실행합니다.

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

**Or: Stable Audio 3 on Stability AI's paid API** (no download, no Hugging Face access needed). Create an
account at [platform.stability.ai](https://platform.stability.ai/) (25 free credits), buy credits under
[Billing](https://platform.stability.ai/dashboard/billing), create a key under
[API keys](https://platform.stability.ai/dashboard/api-keys), then run the server with any Python that has
numpy:

```bash
STABILITY_API_KEY=sk-... python server.py --engine stability
```

Each Generate or range edit is one API call at 8 credits (US$0.08, per the
[pricing page](https://docs.stability.ai/pricing) in November 2026); failed calls are not charged. Your audio
and prompts are sent to Stability AI. The model fades its piece out over the last part of whatever length it is
asked for, so *Generate* asks for 1.5 times the clip (at least 10 s) and keeps the start.

**4. Optional: prompt assistant and video analysis.** Set an Anthropic API key in the shell that runs the
server, or just be logged in to Claude Code on that machine (see
[below](#prompt-assistant-video--intent--prompt)):

```bash
ANTHROPIC_API_KEY=... .ace/.venv/bin/python server.py     # API key
.ace/.venv/bin/python server.py                           # no key: uses `claude` if logged in, else templates
```

A sample clip is in `samples/tigers_dancing.mp4`: a 5 s cartoon with a clear "peak" (the jump at about
3.4 s) to line music up with. Pick it with the file chooser in the Video card.

## Using the interface

Three screens, reached from the step bar at the top (Seed → v1 → v2 … → Done). The top right holds the
study condition (C1–C4; changing it starts a new project), the participant id, *Export WAV* and *Export log*.

1. **Seed.** Choose a clip (required; the track length equals the clip length, max 90 s). Type **how the music
   should feel** (or tap words), then press *✨ Turn into prompts for my clip*: three prompts that start from your
   words and are refined with the clip's analysis and contact sheets. Pick one (it fills *Prompt for v1*, still
   editable) or write your own; with no prompt, the feeling is used as it is. With no words at all a neutral
   prompt is used (`promptAuto`). Humming is not offered in the page any more (not part of this study); the
   server's `/hum` and `/analyze_hum` endpoints still exist.
2. **A version.** The clip plays large; under it the timeline shows the ruler with key moments (orange), the clip
   strip, and the real waveform of the parent version above the current one, the changed part in blue. Click to
   jump. In C3 and C4, drag across the waveform to select a range, drag an edge to resize it, drag the middle to move
   it; *Loop selection* repeats it. On the right: what this version changed, then **Change a part**: the words,
   **How much to change** (*A little* to *A lot*), the words (checked while typing for requests the model cannot do
   and whole-track requests; see [formative_results_1.md](docs/formative_results_1.md)), quick words,
   *✨ Ideas for this part* and **Edges** (*Smooth join* to *Sharp switch*), then **Regenerate a–b → vN**. Only the
   range is regenerated; the page splices the model output back so the rest is sample-identical. Each edit (and
   each C2 retake) can be rated "Did it do what you asked?" 1–5; a request repeated on the same part gets a note to
   raise *How much to change*. *Compare ▶ v1 / ▶ v2* plays the changed region with a second around it; while one
   plays, the other button switches at the same moment. **← Back to v1** moves to the parent version without making a new one; the next edit
   branches from there. In C2 the right panel sends you back to the Seed to regenerate the whole track.
3. **Done.** The final track with every changed part labelled and a short summary. **Use this track ✓** logs
   `accept` and downloads the log; *Next clip* starts the next video.

Status and errors appear in a bar at the bottom (with elapsed seconds while the model works).

Keyboard: `Space` toggles play when no text field is focused.

## Running the study

Four conditions are built in and enforced by the interface (header dropdown; `?cond=C1`…`C4` in the URL also
works). They separate the two parts of our system, timeline editing and prompt suggestions:

| Condition | What the participant can do |
|---|---|
| **C1 · one-shot** (reference) | Describe the music once and get one generation. No edits. With prompt suggestions. |
| **C2 · ours, no timeline editing** | Change the description and regenerate. Every turn replaces the **whole** track. With prompt suggestions. |
| **C3 · ours, no prompt suggestions** | Generate v1, then select a range and describe the change; only that range changes. **No prompt suggestions**: the creator writes their own words, which are still refined (script at Generate, grounding of range edits). |
| **C4 · ours, full** | Timeline editing as in C3, with the prompt suggestions. |

Prompt suggestions = *Turn into prompts for my clip*, *Ideas for this part*, keyword chips from the video (C3 shows
the fixed chips) and the "Instead" wording of the request check (C3 keeps its warnings). The refinement of the
creator's own words runs in every condition: the script step at Generate (*Write the script*) and the grounding of
range edits. C2 vs C4 isolates timeline editing; C3 vs C4 isolates the prompt suggestions. All conditions share the
model, the clip analysis and the refinement. Changing the condition starts a new project (after a confirmation). Logs
made before the four conditions used C3 for what is now C4.

Type a participant id in the header, run a session, then press **Export log** to get
`log_<participant>_<clip>_<condition>.json` (top-level fields also include `clip` and `accepted`):

```jsonc
{
  "participant": "P01", "condition": "C4",
  "sessionMs": 412000,          // wall time from page load to export
  "waitingMs": 38000,           // total time spent waiting on the model (generation, edits, suggestions)
  "backend": "ace-step-1.5/turbo",   // or "mock"
  "versions": [                 // the version tree
    {"id": "v1", "parent": null, "kind": "generate", "prompt": "...", "label": "full track, from hum", "changedFrac": 0,
     "hum": {"source": "mic", "name": "recording", "dur": 7.4}, "follow": 0.5},   // hum and follow are null without a hum
    {"id": "v2", "parent": "v1", "kind": "edit", "prompt": "build to a peak", "range": [12, 20], "abrupt": 0.0, "change": 0.5, "changedFrac": 0.27}
  ],
  "events": [                   // time-ordered, t = ms since page load
    {"t": 3900, "type": "hum", "source": "mic", "name": "recording", "dur": 7.4},
    {"t": 5120, "type": "generate", "version": "v1", "prompt": "...", "hum": {"source": "mic", "name": "recording", "dur": 7.4}, "follow": 0.5},
    {"t": 61000, "type": "edit", "version": "v2", "parent": "v1", "range": [12, 20], "instruction": "...", "abrupt": 0.0, "change": 0.5},
    {"t": 61000, "type": "wait", "kind": "edit", "ms": 9800}
  ]
}
```

Event types: `session_start`, `condition`, `reset`, `video`, `analyze`, `suggest` (with `follow`: the plan line shown above the cards), `use_suggestion`, `hum`,
`hum_clear`, `compose` (`words`, `feeling`, `previous`, `script`, `why`, `source`, `error`: the script written at Generate), `generate`, `hum_analysis`, `spec`, `suggest_edit` (with the creator's `words` the ideas started from), `use_edit_suggestion`, `select` (`range`, `how`: drag, resize, move, whole), `back` (`from`, `to`), `chip` (`from`: `video` for a chip chosen from the clip or the selection, `fixed` otherwise; `group`: Feeling, You see, Story or Music), `chips` (`where`: seed or edit, `range`, `chips`: the chips offered from the video, each time the creator asks for them), `screen`, `clip_play` (`from`: the clip played on its own, without music, on the Seed screen), `accept`, `error`, `export_wav`, `edit`, `revert`, `view`, `play` (`version: "hum"` when
the hum is played), `wait`. The hum's audio is never put in the log, only its source, file name and length.
Added after formative study 1 ([formative_results_1.md](docs/formative_results_1.md)): `request_check` (`where`:
seed or edit, `text`, `cannot`, `whole`), `use_instead`, `edit_rating` (`version`, `rating` 1–5, `kind`),
`compare_switch` (`to`, `at`),
`audio_stall`, `audio_state`; on `edit`: `style` (what the range keeps from the seed), `check` and `repeatOf`
(earlier versions with the same request on the same part). Exported versions carry `rating`.
`video` records `source`: `"file"` (the creator's own) or `"demo"` (picked from the list). `analyze` records
`saved` (a stored analysis was reused) and `fresh` (*Re-analyse*); `freeze` records that an analysis was saved.
Active time can be derived as `sessionMs - waitingMs`;
before/after ratings and interviews are collected outside the tool.

With the video analysis (below) the log also carries `analysis` (the music spec, the vision model's
description and the per-second numbers), `analyze` events (`ms`, `spec`, `vlm`), `suggest.source`
(`llm` or `template`) and, per edit, `augmented` and `augmentSource`: the instruction that actually went
to the model and whether it was worded by the language model or by the rules. `prompt` on an edit stays the
creator's own words. On a generated version (`generate`, `regenerate`) made through the script step, `prompt` is
the script the music model got, `words` and `feeling` are what the creator typed, `scriptSource` says who wrote the
script (`llm:api`, `llm:cli`, `template`) and `scriptEdited` whether the creator changed it before generating.

See [docs/design.md](docs/design.md) for how each design goal and measure maps to the code.

## Music backends

The page only talks to two functions, `backend.generate({prompt, dur, hum, follow})` and
`backend.edit({base, range, instruction, abrupt})`, both returning an `AudioBuffer`. `hum` is null or an
`AudioBuffer` already looped to the track length. Two implementations ship:

| Backend | Where | Notes |
|---|---|---|
| Mock synth | `mockBackend` in `index.html` | Offline, deterministic cue-word synth. Used when no server model is connected. |
| Server model | `serverBackend` in `index.html` + `server.py` | Calls `/generate` (or `/hum` with a hum) and `/edit`; the server wraps ACE-Step or Stable Audio 3. |

Server engines:

| Engine | Flag | License | Login | Weights | Range edit |
|---|---|---|---|---|---|
| ACE-Step 1.5 turbo | `--engine ace` (default) | MIT | none | ~10 GB | `repaint` task with an explicit time mask |
| Stable Audio 3 small-music | `--engine sa3` | Stability Community License + Gemma terms | Hugging Face, gated | about 2.4 GB (estimate) | `inpaint_audio` with start/end seconds |
| Stable Audio 3 (hosted API) | `--engine stability` | Stability AI API terms | `STABILITY_API_KEY`, paid credits | none | `/v2beta/audio/stable-audio/audio-to-audio` on the range plus 1 s of context each side (at least 6 s; padded with silence for shorter clips), `strength` = 0.6 + 0.3 × change |

How the edit sliders are applied. The page builds the edit prompt as `<instruction>. In the style of: <seed prompt>`
(instruction first: with the seed first, its words won when they disagreed).

- **Edges** (`abrupt`, 0 to 1; 0 = *Smooth join*; called "How it comes in" before formative study 1): in the page it shortens the splice
  crossfade from 300 ms to 5 ms (inside the range, capped at half its length); in the mock synth it also pushes
  the energy cues further; ACE-Step maps it to its repaint settings (blend at the edges shrinks from about 0.4 s
  to none, and the repaint turns from balanced to aggressive from 75%).
- **How much should change?** (`change`, 0 to 1, default 0.5; 0 = *A little*): the Stability API engine edits with
  audio-to-audio at `strength` 0.6 + 0.3 × change; the Fake engine blends its noise in by that amount. ACE-Step,
  local Stable Audio 3 and the mock synth ignore it for now.

How **Follow hum** (0 to 1) is applied (`from_audio` in `server.py`, endpoint `POST /hum`):

| Engine | Call | Mapping |
|---|---|---|
| ACE-Step | `cover` task with the hum as `src_audio` (looped to its 10 s minimum, cut back) | `audio_cover_strength` = 0.2 + 0.8 × follow (ACE-Step suggests 0.2 for style only) |
| Stable Audio 3, local | `init_audio` | `init_noise_level` = 0.9 − 0.3 × follow (1 ignores the input) |
| Stability API | `/v2beta/audio/stable-audio/audio-to-audio` (looped to its 6 s minimum, cut back) | `strength` = 0.9 − 0.3 × follow (Stability recommends 0.6 to 0.9) |
| Mock synth | none: it can't follow a melody, so it mixes the hum into the synth | louder the closer it should follow |

To add another engine, add a class to `server.py` with `generate(prompt, duration)`,
`edit(audio, sr, prompt, start, end, abrupt=0.0)` and `from_audio(audio, sr, prompt, follow=0.5)`, each returning
`(array[channels, samples], sample_rate)`, then register it in the `--engine` choices. See [SKILL.md](SKILL.md#recipes).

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

Which suggestion was shown, chosen and finally used is logged. The language model is picked in this order:

1. `ANTHROPIC_API_KEY` in the server's environment (`ANTHROPIC_BASE_URL` is honoured): the Anthropic API.
2. Otherwise, a logged-in [Claude Code](https://docs.anthropic.com/en/docs/claude-code) CLI on the same
   machine (`claude login` once): the server runs `claude -p` with no tools and the same prompts and
   schemas, billed to that account. The page header's `/health` shows `"llm": "api"` or `"cli"`.
3. Otherwise, rule-based templates (one prompt from the video analysis; no vision description).

`MUSIC_GEN_LLM=api|cli|none` forces one of them. For a study, fix it and note it in the report.

### Video analysis (features → music spec → prompt)

When the page is served by `server.py`, loading a clip also sends it once to `POST /analyze` (local only).
The server measures motion, cuts, colour and a visual tempo per second (`video_features.py`), asks the
vision model for a schema-constrained description (people, actions, facial affect, valence/arousal per
segment, key moments; skipped without a key), and maps both to a **music spec** with fixed, cited rules:
tempo, mode, a 5-level energy arc, hit points with a build-up, section boundaries and density. The Seed
card shows a one-line summary. The spec then drives two things:

- **Turn into prompts for my clip** refines the creator's feeling (typed first) with the spec and the contact
  sheets into three prompts that keep the feeling, share tempo, mode and arc and differ in style, in fixed roles:
  *typical* shown as closest, *organic* shown as intimate (smaller) and *contrast* shown as bolder (a less obvious
  genre). All are soft and human-played by default
  (`SOUND` in `server.py`); the creator's own words override that. Every prompt ends with a short
  "for a scene of …" clause naming who is on screen and what they do. The analysis above the cards shows chips (tempo, key,
  playing, look), then the scenes and key moments in time order and the energy over time; each card shows its
  style, role, instruments and a short reason, with the full prompt folded underneath. The creator is not a musician,
  so the cards speak everyday words (a style such as *Cartoon brass band*, "plucked violins" rather than "pizzicato
  strings"; the prompt itself keeps the model's terms), and one line above them, **How the music follows your clip**,
  says what the music does when, from the video: `0:00 lively · squirrel gliding over forest → 0:09 biggest ·
  upside-down fast fall → 0:10.7 hit: squirrel swings or falls upside down → …` (rules, `follow_steps`; the creator's
  energy words move it). Without a language model three rule-based prompts are returned, still text first: energy and tempo words in the creator's text adjust the spec, named instruments or a genre become the arrangement, a mood word picks it (if the words name no mood, the clip's own mood does), and the video only fits that (see [docs/video_to_prompt.md](docs/video_to_prompt.md#first-track)).
- **Keyword chips from the video, when the creator asks.** The fixed chips show first, so the creator's own words
  come first. *Suggest keywords from my clip* (after the analysis) replaces them with chips from the description of
  the whole clip, in four labelled lines. Three speak about the clip: **Feeling** (its mood in plain
  words, "nervous" for the vision model's "apprehensive", and the kind of story it is like: "like a thriller"),
  **You see** (who and where: "young woman with short red hair", "ruined stone city at sunset") and **Story** (how it
  starts, its main moment, how it ends: "looks out over ruins", "woman gasps", "ends in a dark desolate landscape").
  **Music** takes each chip from another part of the analysis, so they are not four instruments: a sound for the
  clip's mood and colour (`MUSIC_SOUNDS`: "deep drums" for a dark tense clip, "tremolo strings" for a bright one),
  the shape of its energy ("big in the middle", "build to the end"), its tempo as a walk or a run ("running pace";
  words like "fast" would move the tempo), a hit on its main moment ("a hit at 0:11"), then a second sound and how
  busy the picture is. The script step and the grounding turn all these words into music. In C4, *Suggest new
  keywords from the timeline* replaces the chips under the edit box with the same four lines for the selected range
  only (Feeling: how its mood differs from the clip and the mood words of its scene descriptions, "worried",
  "fierce"; You see: its scenes; Story: its key moments and whether things build, calm down, keep going or stay
  quiet; Music: its energy shape, a sound for its own mood that the seed line does not offer and that changes from
  scene to scene, a hit on its key moment or a switch on its scene change, a fade out, soft intro, fewer or more
  drums by where it sits, and its rhythm), labelled with the range;
  selecting another part brings the fixed chips back until the creator asks again. Rules on the local server (`clip_chips` / `range_chips` in `video_features.py`, `POST /chips`),
  a few milliseconds, no language model. Hovering a chip shows why it was offered. Without an analysis the fixed
  chips are shown.
- **Ideas for this part** (C4) works like the seed: the creator first types what should change in the range (the
  button waits for words), and the three ideas start from those words. The facts of the selected range (what is
  on screen there, key moments with their offset, scene changes, energy at entry/exit, the range's mood against
  the clip) then fit them, in three roles: *accent* ties the words to a concrete on-screen moment, *contrast*
  takes them further from the track's overall mood, *follow* shapes them along the range's energy (the words'
  own energy words move the level). Each says which part of the words it keeps and which fact it fits. Without a
  language model three rule-based ones are returned, still starting with the words.
- **Generate** (every condition, the first take and every C2 regeneration) takes two clicks. *Write the script*
  sends the creator's words (their prompt box: own text, a picked suggestion, or both), their feeling and, for
  another whole-track take, the previous script to `POST /compose`, where the language model fuses them with the
  music spec and contact sheets into one script. Every concrete request in the creator's words is kept; tempo,
  arc and scene come from the video unless the words say otherwise. The script appears in an editable box with
  a short reason; the second click (*Generate v1* / *Regenerate → vN*) sends it to the music model. Changing the
  words afterwards discards the script. Without a language model (or if it fails) the script is rule-based: the
  words as typed, plus the video's tempo, arc and scene when the words state no tempo.
- **Apply to range** (C3, C4) grounds the creator's words in the same range facts. The creator's words stay
  verbatim and at most one clause is appended; the Versions panel shows the grounded instruction and why.
- **A hum** (mic or file) is measured locally too (`hum_features.py`: tempo and key, numbers only). Where the
  measurement is confident, its tempo and key replace the video's guess in the spec, since the track will be
  generated from that hum; the energy arc and key moments still come from the video. The analysis line says
  what followed the hum, and the three prompts all state its tempo and key.
- The **mock synth** also reads the spec directly: its bar energy follows the arc and a riser leads into each
  key moment, so the arc is audible even without a music model. Real models get it through the prompt text.

The rules, their thresholds and the literature behind each are in [docs/video_to_prompt.md](docs/video_to_prompt.md).
Needs `ffmpeg`/`ffprobe` on the PATH; the analysis runs in all conditions.

## Architecture

```
 browser (index.html, no build step)                         server.py  (127.0.0.1:8770)
 ┌─────────────────────────────────────────────┐    HTTP    ┌────────────────────────────────┐
 │ video + canvas timeline  (thumbs, waveform) │ ─────────▶ │ GET  /health                   │
 │ versions[]  (immutable, parent pointers)    │            │ POST /generate  → music model  │
 │ study conditions C1–C4  + event log         │ ◀───────── │ POST /edit      → inpainting   │
 │ hum: mic (MediaRecorder) or file, looped    │    WAV     │ POST /hum       → from audio   │
 │ splice(old, new, range)  keeps the rest     │            │ POST /suggest   → Claude vision│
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
server.py               local server + engines (ACE-Step, Stable Audio 3) + prompt assistant + video analysis routes
video_features.py       video -> per-second features -> music spec (rules); range facts for grounded edits
hum_features.py         hum -> tempo and key (numpy); merges them into the video's music spec
docs/video_to_prompt.md the pipeline, every mapping rule with its threshold and literature
scripts/setup_ace.sh    install ACE-Step 1.5 into .ace/ (pinned commit)
scripts/setup_sa3.sh    install Stable Audio 3 into .sa3/ (pinned commit)
samples/                tigers_dancing.mp4 test clip and the script that draws it
tests/test_server.py    model-free tests for the server (fake engine)
study/formative/             formative listening study: index.html (page), listen.html (labelled comparison), serve.py (run it), analyze.py (report), stimuli/
docs/branch_guide.md          what the feat/video-features branch adds and how to try it
docs/formative_study.md       why and how to run it, and what it decides for the C1-C3 study
tests/test_formative.py       the study server and its statistics
tests/test_video_features.py  feature extraction, mapping rules, hum analysis and the /analyze, /suggest, /augment, /suggest_edit, /analyze_hum, /spec routes (no network)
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
- **Stable Audio 3 access is gated.** If your Hugging Face account is not authorized, use ACE-Step or the paid API.
- **The Stability API engine was checked with three real calls** (November 2026): one generate and two
  inpaints on a 10 s track. `mask_start`/`mask_end` are in seconds. In a 4 to 6 s inpaint, the API's raw output
  differed most inside 4 to 6 s (relative difference 0.5 to 1.3 per half second), spilled a little into
  6 to 6.5 s (0.4), and also changed the last 0.5 s of the track (1.3). Elsewhere the difference was 0.1 to
  0.2, which is re-encoding. The page keeps only the selected range, so the final track was sample-identical
  outside 4 to 6 s. Audio quality has not been judged by listening.
- **Hum following is weak in the one measured case.** With ACE-Step and a synthetic 6 s sine melody
  (0.5 s notes), the hummed note's share of the output's pitch energy was 0.13 at Loose and 0.16 at Follow
  100% (chance 0.08; the hum itself scored 0.76). Trying ACE-Step's `cover_noise_strength` gave 0.10 to
  0.19 with one seed each, too noisy to justify. The Stability API went the other way: at Follow 100%
  (`strength` 0.6) on the same melody it returned almost a copy of the input (waveform correlation 0.96 with
  the hum, at about a quarter of its level, no added drums), so the close end of the slider is too close
  there. Lower Follow settings, real hums and local Stable Audio 3 have not been measured or listened to.
- **The microphone needs a normal browser.** Embedded browsers (such as the Claude desktop app's Browser pane)
  may block it; the page then says "Microphone unavailable" and a file still works. Recording was tested with
  a synthetic stream in place of the microphone.
- **One generation at a time** per server (a lock serializes requests).
- **The server serves only the demo clips it lists** (`samples/` and `--clips` folders). A clip chosen with the file
  chooser stays in the browser; it reaches the server only for analysis.
- **Range edges are not beat-aligned**, so an edit that starts mid-bar can sound abrupt even at 0%.
- **Abruptness is lightly tested:** on one ACE-Step clip, 100% departed from the original faster and more
  strongly right after the start edge than 0%, but its effect on how it sounds has not been evaluated.
- **Why the Stability engine edits with audio-to-audio, not inpaint** (measured December 2026 on one 12 s pop
  track, range 4 to 8 s, instruction "very quiet and calm, soft ambient pad only, no drums"): inpaint regenerated
  the range (waveform correlation with the original about 0 inside, 0.98 to 1.00 outside) but kept its style,
  since it has no strength control and `cfg_scale` defaults to 1 (cfg 7 changed little). Audio-to-audio at
  `strength` 0.6 / 0.75 / 0.9 gave correlations 0.68 / 0.22 / 0.03 with the original range and an onset measure
  of 0.136 / 0.074 / 0.047 (original 0.174), so the slider grades the change and the high end follows the words.
  In the page on the tiger clip (1 to 3.5 s, "soft ambient pad only, no drums"), *A little* gave correlation 0.46
  and *A lot* -0.02 (onset 0.102 vs 0.038, original 0.118). No setting made the range quieter (output loudness
  stays about the same). Audio-to-audio sees only 1 s of context each side, so seams can be audible;
  *Blend in gently* crossfades 300 ms. Listening was informal (one listener).

## Privacy and safety

- The server binds to `127.0.0.1` only. Your video stays on your machine, and so does your audio unless you use `--engine stability`.
- The video is uploaded only to the local server (`127.0.0.1`) for analysis and deleted after it. With a local
  engine, the only data that leaves the machine is downscaled frames (about 12, sampled at motion peaks and
  cuts), the per-second numbers, the intent text and edit instructions, sent to the Anthropic API when a key is
  set (or through the logged-in Claude Code CLI). Do not use participant footage you are not allowed to send
  to a third party.
- With `--engine stability`, prompts and the current track's audio (or the hum) are sent to Stability AI on
  every Generate and range edit.
- A recorded hum is the participant's voice. It stays in the browser (and goes to the local server or the
  chosen API on Generate); it is not saved or logged.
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
