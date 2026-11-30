# Video to prompt: how the clip's content reaches the music model

This document specifies the pipeline that turns the creator's video into information the text-to-music
model can use, both for the first generation (v1) and for range edits (C3). It is written so that every
mapping can be defended in the study report: each rule names its inputs, its outputs, its thresholds and
the literature it rests on. Thresholds without a literature value are marked as **design choices** and are
module constants in `video_features.py` so the pilot can tune them.

## 1. Why a pipeline instead of "send frames to a language model"

The original prompt assistant sent eight evenly spaced frames and the creator's intent to a vision
language model (VLM) and asked for three prompts. That works, but it has three problems for a study:

1. **Not reproducible.** The same clip gets a different tempo, mood and structure on every call, so a
   difference between conditions can come from the assistant rather than from the interface.
2. **Not grounded.** The model cannot say *why* it chose 110 bpm or a build-up at 0:19, so the creator
   cannot judge or correct it (design goal G3, "make the choice visible").
3. **Not time-aware.** Evenly spaced frames miss the one second that matters (the jump), and a
   text-to-music model does not place events at exact seconds anyway.

The pipeline separates **measuring** (deterministic code), **describing** (VLM, constrained to a schema),
**mapping** (deterministic rules with citations) and **wording** (VLM, constrained to the mapped facts).
Only the last step produces free text, and it may not contradict the mapped facts.

```
 video file ──A──▶ low-level features ──┐
                 (numpy, per second)     ├──C──▶ music spec ──D──▶ prompt / augmented instruction
 frames at peaks ─B──▶ VLM description ──┘      (rules)           (VLM, validated)
```

Stage A and C are in `video_features.py`; B and D are in `server.py` (`describe`, `write_prompts`,
`augment`). The page calls `POST /analyze` once per clip, keeps the result in `S.analysis`, and passes it
to `/suggest` (v1 prompts) and `/augment` (range edits). Everything is logged.

## 2. Stage A: low-level features (deterministic)

The clip is decoded by ffmpeg at 8 fps and 96 px wide. Per frame, numpy computes:

| Signal | Definition | Use |
|---|---|---|
| motion | mean absolute difference of consecutive grayscale frames | arousal, peaks, visual tempo |
| hist_dist | L1 distance between consecutive 8-bin RGB histograms | cut detection |
| brightness | mean gray level, 0..1 | colour valence/arousal |
| saturation | mean (max−min)/max over RGB, 0..1 | colour valence/arousal |
| warmth | mean (R−B), mapped to 0..1 | "warm/cool" wording |

Derived, per second (`low_level()`):

- **arousal curve**: motion with cut frames removed, divided by its 95th percentile, clipped to 0..1,
  smoothed with a 0.5 s box. Using a percentile instead of the max keeps one flash from flattening the curve.
- **cuts**: frames where hist_dist > 0.5 **and** motion > 0.12 (both, so a strobe flash or a fast pan
  alone is not a cut), at most one per 0.5 s.
- **peaks**: local maxima of the arousal curve at or above 0.6, at least 2 s apart, with the time refined
  to the frame.
- **visual bpm**: the autocorrelation of the motion signal is searched for its maximum between 60 and 180
  bpm; the lag is refined with a parabolic fit. The autocorrelation value at that lag is the confidence.
  On the bundled test clip, drawn at 120 bpm, this gives 119.2 bpm.

Basis. Motion intensity and shot-change rate as arousal features of video are the model of Hanjalic & Xu
(2005), who build an arousal time curve from exactly these two signals plus audio energy; we omit the
audio term because creators' clips usually have no soundtrack yet. Extracting a beat from repetitive
visible motion follows Davis & Agrawala (2018), who define "visual beats" from motion onsets; our
autocorrelation is a simpler estimator of the same quantity.

## 3. Stage B: VLM description (constrained)

The VLM sees frames at the Stage A event times (±0.5 s around each peak and cut) plus six evenly spaced
frames, and the per-second numeric summary. It is told **not to talk about music** and must answer through
a tool schema (`DESCRIBE_TOOL` in `server.py`):

```jsonc
{
  "global": {"setting": "...", "subject": "...", "people_count": 2, "activity": "...",
             "camera": "static|handheld|pan|fast-cut",
             "facial_affect": "none|neutral|smiling|laughing|focused|tense|sad",
             "valence": -1..1, "arousal": 0..1, "mood_tags": ["..."]},
  "segments": [{"start": 0, "end": 12, "description": "...", "valence": 0.4, "arousal": 0.3}],
  "key_moments": [{"t": 19.2, "event": "she jumps", "confidence": 0.9}]
}
```

Valence and arousal are rated on fixed verbal anchors written into the system prompt (−1 clearly
negative, 0 neutral, +1 clearly positive; 0 still, 0.5 ordinary activity, 1 maximal) so that ratings are
comparable across clips. A key moment is only reported when a single visible event would be a natural
place for music to react. The call runs at temperature 0 through the Anthropic API, or, without a key,
through a logged-in Claude Code CLI with the same prompt and schema (the CLI does not expose temperature).
If neither is available the stage is skipped and the pipeline runs on Stage A alone.

Why a VLM and not a face-emotion classifier: most short-form clips are about a person, and valence is read
from faces and gestures far better than from colour statistics; but dedicated face-emotion models are
brittle and useless for clips without people. The VLM gives people count, action and facial affect as
structured fields at no extra cost and degrades gracefully when nobody is in frame.

## 4. Stage C: rules from features to a music spec

`music_spec()` first fuses A and B (`fuse()`), then applies the rules below. The output is deterministic
for a given (A, B) pair.

### 4.1 Fusion

| Quantity | With VLM | Without VLM | Rationale |
|---|---|---|---|
| arousal(t) | 0.6 motion + 0.3 VLM + 0.1 colour | 0.85 motion + 0.15 colour | motion is the most reliable arousal cue (Hanjalic & Xu 2005); VLM corrects semantics; colour is weak (Valdez & Mehrabian 1994) |
| valence(t), people or a readable facial expression visible | 0.8 VLM + 0.2 colour | colour only | faces beat colour for valence (this includes drawn characters) |
| valence(t), no faces | 0.5 VLM + 0.5 colour | colour only | setting and colour carry the mood |

Colour affect uses the regression of Valdez & Mehrabian (1994): pleasure = .69 B + .22 S,
arousal = −.31 B + .60 S (brightness B, saturation S). The weights (0.6/0.3/0.1 etc.) are **design choices**.

### 4.2 Mapping rules

| Input | Output | Rule (constants in `video_features.py`) | Basis |
|---|---|---|---|
| mean arousal | tempo | bpm = 70 + 80·arousal (70 at 0, 150 at 1), rounded to 2 | tempo is the musical cue that moves arousal, not mood (Husain, Thompson & Schellenberg 2002); loudness and tempo explain most of continuous arousal ratings (Schubert 2004). The 70–150 range is a design choice covering ballad to dance tempos |
| visual bpm, confidence ≥ 0.3 | tempo (overrides) | the octave (×½, ×1, ×2) of the visual bpm closest to the arousal tempo, inside 60–180 | music whose beat matches the visible motion period reads as "fitting" (Davis & Agrawala 2018; synchrony judgements in Lipscomb & Kendall 1994) |
| mean valence | mode | > 0.3 major, < −0.3 minor, else "open" (left to the writer) | mode is the cue that moves mood (Husain et al. 2002); major/minor ↔ happy/sad is the most robust structural cue (Gabrielsson & Lindström 2010, Hevner 1936). ±0.3 is a design choice |
| arousal(t) | dynamics arc | quantise to 5 levels, merge runs shorter than 2 s, label with a fixed vocabulary (`LEVEL_WORDS`) | arousal curve → music intensity curve is the premise of the team proposal and of Hanjalic & Xu (2005); motion → note density/strength in Di et al. (2021) |
| motion peaks ∪ VLM key moments (conf ≥ 0.5) | hit points with a 3 s build-up | a motion peak within 1 s of a VLM moment is merged into it (VLM wording kept); further VLM moments near the same peak (a jump, then its landing) stay separate | musical accents aligned with visual accents are perceived as congruent (Lipscomb & Kendall 1994; Cohen 2001); shot boundaries and motion saliency map to strong beats in Di et al. (2021). The 3 s build is a design choice |
| cuts, VLM segment starts | section boundaries | union, merged within 1 s | shot change rate as arousal/structure cue (Hanjalic & Xu 2005); scene offsets as a feature in Video2Music (Kang, Poria & Herremans 2024) |
| mean arousal | density | < ⅓ sparse, < ⅔ medium, else full | note density tracks motion speed in Di et al. (2021) |
| brightness, warmth | wording ("bright/dark", "warm/cool") | 0.5 brightness threshold, ±0.02 warmth band | brightness → pleasure (Valdez & Mehrabian 1994); descriptive only |

Spec example (the bundled 5 s clip, no VLM):

```json
{"bpm": 120, "bpm_source": "visual_period", "mode": "open", "brightness": "dark", "warmth": "neutral",
 "arc": [[0.0, 5.0, 3]], "hits": [{"t": 4.19, "event": "motion peak", "build_from": 1.19}],
 "sections": [[0.0, 5.0]], "density": "medium"}
```

What the rules deliberately do **not** decide: genre, instruments and production style. Those depend on
cultural context (a product video, a travel vlog and a dance clip share arousal but not genre), a lookup
table for them would look arbitrary to participants, and they are exactly the choices the creator should
own. They are left to Stage D, with the creator's intent first.

### 4.3 Fusing a hum (optional seed)

The creator can also hum or load a recording as a seed for the first generation (the engines turn it into the
track by audio-to-audio generation). A hum is an explicit input, so where it is measurable it overrides what the
video only lets us guess, and the prompt must agree with it: the audio-to-audio engines keep the hum's pulse and
pitch material, so a prompt that names a different tempo or key would fight the seed. `hum_features.py` measures
the hum locally, numbers only (nothing is sent anywhere):

| Measure | Rule | Basis |
| --- | --- | --- |
| Tempo | Onset strength (rising short-time energy, 20 ms hop) -> the same autocorrelation picker as the visual tempo; trusted at the same confidence threshold (`BPM_CONF`). The octave (x0.5, x1, x2) nearest the video's tempo is kept. | Same estimator family as Davis & Agrawala (2018) for the video; octave choice keeps the two sources comparable. |
| Key / mode | Pitch per 40 ms frame by autocorrelation (80-1000 Hz, voiced if normalised peak > 0.6), loudness-weighted pitch-class histogram, correlated with the 24 Krumhansl-Kessler key profiles; trusted when at least 25 voiced frames exist and the best major and best minor keys differ by `MODE_MARGIN` in correlation. | Krumhansl & Kessler (1982) key-finding; the mode rule of 4.2 then applies with the hum's mode in place of the colour/face valence. |

`merge_hum(spec, hum)` returns a new spec: tempo and mode/key from the hum where confident (`bpm_source: hum`,
`key`), everything else (energy arc, hit points, sections, density, mood) from the video. What was applied is
recorded under `spec.hum.applied` and shown in the analysis line ("bpm and mode follow the hum" or "too unclear
to use; video values kept"). The page recomputes the merged spec (`POST /spec`) whenever the clip analysis or the
hum changes, and every downstream step (v1 prompts, range facts, the mock synth) uses the merged spec, so a v1
written for a hum states its tempo and key in all three prompts.

## 5. Stage D: wording, with the spec as a hard constraint

### 5.1 First prompts (v1)

`write_prompts()` receives the creator's intent, the spec summary and the controlled vocabulary, and must
return three prompts that **all** state the spec's tempo, mode (if not "open") and energy arc, and differ
only in genre, instrumentation or production. The three take fixed roles so that they are genuinely
different alternatives rather than three near-copies: **typical** (the conventional choice for this kind
of video, softly played), **organic** (a smaller, more intimate arrangement) and **contrast** (a deliberately
different mood or genre that still follows the arc). Showing a spread of alternatives side by side
supports exploration and comparison better than variants of one idea (Marks et al., 1997, Design Galleries;
Dow et al., 2010, parallel prototyping). Each prompt starts with the style, carries a 2-4 word `style`
label and a `why` that says what in the video this style fits and how it differs from the other two; the
tempo and key moments are not repeated there because they are identical across the three. If the intent
names a genre, all three follow it and differ in instrumentation and production. If the intent conflicts
with the spec, the intent wins and the `why` says so. The server checks every prompt: a number followed
by "bpm" must be within ±6 of the spec; otherwise the prompt is rejected and the call retried once.
Without a language model, `/suggest` returns three template prompts (one per role) built from the spec.
Which role the creator picks is logged (`use_suggestion.role`).

**House sound.** Pilot listening found the tracks too mechanical, so `SOUND` in `server.py` is appended to the
v1 and range-suggestion instructions: soft, human-played acoustic instruments, gentle attacks, loose timing, no
synths or programmed drums, and the excluded sounds are not named in the prompt. The creator's own words override
it. This is a design choice for the study, not a rule derived from the literature; it is the same in C1 to C3.

### 5.2 Range edits (C3)

For an edit of [start, end], `facts_for_range()` extracts the facts of that range only: energy level at
entry and exit, hit points inside it (with their offset from the range start), section changes inside it,
tempo and mode. `augment()` asks the VLM for **one** instruction consisting of the creator's words,
verbatim, followed by at most one clause that places the change in time using those facts, in relative
terms ("rise over the first four seconds, hit on the jump, then hold"). No new genre, tempo or instruments
unless the creator asked. The server verifies the creator's words are present and, on failure, falls back
to `template_instruction()`, a rule-based sentence from the same facts. That fallback is also what runs
without an API key. Example on the bundled clip, range 2.5–4.5 s, instruction "build to a peak":

> build to a peak; hit the accent on the motion peak 1.7 s into the range, building for about 2 s before
> it; keep the energy a steady groove

The augmented instruction, the facts used and the reason are shown in the Versions panel and logged, so
the creator sees what was added and the analysis can separate the creator's intent from the system's.

Before typing, the creator can ask for suggestions for the selected range (`/suggest_edit`). A pilot showed
that suggestions made from the same energy facts as v1 restate what the track already does, so the regenerated
range sounds almost unchanged. The suggestions therefore have three fixed roles, each meant to be audibly
different from the seed prompt and each justified by a fact of the range (`facts_for_range()` also carries
what is on screen, from the VLM segments, and the range's valence/arousal compared with the clip mean):

- **accent**: sound a concrete thing or action on screen in the range (the object, the move, the moment, with
  its second) through a sonic gesture that is not in the seed: an instrument, a texture, a hit, a silence.
  Basis: audiovisual accent structure, where a musical event coinciding with a visual event is perceived as
  belonging to it (Lipscomb & Kendall, 1994; Cohen, 2001).
- **contrast**: deliberately depart from the seed's mood or instrumentation (texture, density, character),
  justified by the range's own mood differing from the clip (`MOOD_SHIFT`), a scene change, or a moment; if
  nothing differs it is offered as a deliberate counterpoint. Basis: music that runs against the picture is a
  recognised expressive device, not an error (Chion's anempathetic effect, 1994; Cook's contest model, 1998),
  and offering it keeps the creator's control over fit (G3) rather than always maximising congruence.
- **follow**: the range's energy direction, in the allowed energy words (the earlier behaviour).

The language model names instruments and textures here (unlike v1 and grounding), because the point is a
change the creator can hear; it still may not set tempo or key. `template_edit_suggestions()` is the rule-based
fallback with the same roles. Picking one fills the instruction box; the grounding step above still runs on
it, and the template grounding skips a key moment or energy level the instruction already names. For the
model, the page sends the instruction first and the seed prompt after it ("…. Same track as: <seed>"), so the
change is not buried behind the seed. A contrast taken unchanged keeps only the seed's tempo and key, and its
grounding adds timing but no energy words, since the seed's instruments and arc would undo the contrast. Shown and chosen suggestions are logged (`suggest_edit`,
`use_edit_suggestion`, with the role).

### 5.3 Where consistency comes from

1. The same clip always yields the same spec (A and C are deterministic; B is schema-constrained at
   temperature 0 and only enters C through bounded weights).
2. The language model cannot add facts: the prompt restricts it to the spec and the user's words, the tool
   schema fixes the output shape, and the server validates tempo and verbatim inclusion.
3. Everything added is visible and logged (`analyze`, `suggest`, `edit.augmented` events).

## 6. Study conditions

The analysis runs in all three conditions (it is part of the system under test, like the prompt
assistant). C1 and C2 use it through `/suggest` for every generation; C3 additionally uses it through
`/augment` for range edits. If it is disabled, it must be disabled in all conditions.

## 7. Known limitations

- A text-to-music model places events only approximately; the spec's hit times are hints, and exact
  alignment is what the C3 range edit is for.
- Motion from camera movement is not separated from subject movement (a handheld pan raises arousal).
  The VLM's `camera` field is recorded so this can be checked per clip.
- The visual tempo estimator assumes one dominant periodic motion; for clips without it the confidence
  stays below the threshold and tempo falls back to the arousal rule.
- Colour affect regressions were measured on colour chips, not video; hence their small weight.
- The hum analyser assumes one monophonic voice; chords, noisy rooms or very short hums give low confidence
  and the video values are kept. A hum cannot yet guide a range edit (section 5.2 uses the video facts only).

## References

- Chion, M. (1994). *Audio-vision: Sound on screen* (C. Gorbman, Trans.). Columbia University Press.
- Cohen, A. J. (2001). Music as a source of emotion in film. In P. N. Juslin & J. A. Sloboda (Eds.), *Music and emotion: Theory and research* (pp. 249–272). Oxford University Press.
- Cook, N. (1998). *Analysing musical multimedia*. Oxford University Press.
- Davis, A., & Agrawala, M. (2018). Visual rhythm and beat. *ACM Transactions on Graphics, 37*(4), 122. (SIGGRAPH 2018)
- Di, S., Jiang, Z., Liu, S., Wang, Z., Zhu, L., He, Z., Liu, H., & Yan, S. (2021). Video background music generation with controllable music transformer. *ACM Multimedia 2021*. arXiv:2111.08380.
- Gabrielsson, A., & Lindström, E. (2010). The role of structure in the musical expression of emotions. In P. N. Juslin & J. A. Sloboda (Eds.), *Handbook of music and emotion* (pp. 367–400). Oxford University Press.
- Dow, S. P., Glassco, A., Kass, J., Schwarz, M., Schwartz, D. L., & Klemmer, S. R. (2010). Parallel prototyping leads to better design results, more divergence, and increased self-efficacy. *ACM Transactions on Computer-Human Interaction, 17*(4), 18.
- Hanjalic, A., & Xu, L.-Q. (2005). Affective video content representation and modeling. *IEEE Transactions on Multimedia, 7*(1), 143–154.
- Hevner, K. (1936). Experimental studies of the elements of expression in music. *American Journal of Psychology, 48*(2), 246–268.
- Husain, G., Thompson, W. F., & Schellenberg, E. G. (2002). Effects of musical tempo and mode on arousal, mood, and spatial abilities. *Music Perception, 20*(2), 151–171.
- Kang, J., Poria, S., & Herremans, D. (2024). Video2Music: Suitable music generation from videos using an Affective Multimodal Transformer model. *Expert Systems with Applications, 249*, 123640.
- Krumhansl, C. L., & Kessler, E. J. (1982). Tracing the dynamic changes in perceived tonal organization in a spatial representation of musical keys. *Psychological Review, 89*(4), 334–368.
- Lipscomb, S. D., & Kendall, R. A. (1994). Perceptual judgment of the relationship between musical and visual components in film. *Psychomusicology, 13*, 60–98. (Some records date this 1996.)
- Marks, J., Andalman, B., Beardsley, P. A., Freeman, W., Gibson, S., Hodgins, J., Kang, T., Mirtich, B., Pfister, H., Ruml, W., Ryall, K., Seims, J., & Shieber, S. (1997). Design Galleries: A general approach to setting parameters for computer graphics and animation. *SIGGRAPH 1997*, 389–400.
- Schubert, E. (2004). Modeling perceived emotion with continuous musical features. *Music Perception, 21*(4), 561–585.
- Valdez, P., & Mehrabian, A. (1994). Effects of color on emotions. *Journal of Experimental Psychology: General, 123*(4), 394–409.
