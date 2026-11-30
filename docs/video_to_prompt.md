# From video to music prompt

A music model cannot watch a video. It mostly works from text. This pipeline turns a short clip into that text,
first for the whole track and later for one selected time range.

![Overview. The video goes to A (code measures motion) and B (Claude describes the scene). C (fixed rules) combines them into a music spec. D (Claude) words the spec together with the creator's own words. The text goes to the music model, for the first track or for a range edit.](video_to_prompt.svg)

**The one idea to remember:** code decides the numbers (tempo, energy, times). Claude only describes what is
visible and turns the decided numbers into sentences.

## The short version

| Step | Question it answers | Done by | What comes out |
|---|---|---|---|
| **A. Measure** | How much moves, and when? | code | motion, cuts, colour and visual beat over time |
| **B. Describe** | What happens, and what mood is it? | Claude, in a fixed form | scenes, people, faces, mood ratings, key moments |
| **C. Decide** | What should the music do? | code, fixed rules | the **music spec**: tempo, mode, energy over time, key moments |
| **D. Write** | How do we say that to the music model? | Claude, following the spec | prompts for the first track, instructions for a range |

Steps A to C run once, when the clip is loaded. Step D runs each time the creator asks for suggestions or edits
a range. If no language model is available, B is skipped and D uses fixed sentence templates.

### Words used in this document

| Word | Meaning |
|---|---|
| **arousal** | How much is going on, from 0 (still) to 1 (maximal action). Becomes tempo and energy. |
| **valence** | How pleasant it feels, from −1 (negative) to +1 (positive). Becomes major or minor. |
| **mode** | Major, minor, or "open" when the video gives no clear answer. |
| **music spec** | The decisions of step C. Everything step D writes starts from here. |
| **energy arc** | Energy over time in five levels (see [the five words](#the-five-energy-words)). |
| **key moment** | One visible event the music could react to, such as a jump. Called `hits` in the code. |
| **seed prompt** | The prompt that made version 1 of the track. |
| **grounding** | Adding one clause that says when a change should happen, taken from the video. |
| **C1, C2, C3** | The study conditions: one shot, full regeneration, timeline range editing. |

## One clip, start to finish

This is a real run on the bundled clip `samples/tigers_dancing.mp4`: 5 seconds, two cartoon tigers dance, jump,
and land in confetti. Step B and D wording changes a little from run to run.

**A. Measure.** Code sees only pixels.

| Second | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| Motion (0 to 1) | 0.35 | 0.42 | 0.43 | 0.62 | 0.71 |

No cuts. One motion peak at 4.19 s. The motion repeats at 119.2 bpm (confidence 0.51).

**B. Describe.** Claude sees six frames and these numbers, and fills in a form:

- Face: smiling. Valence 0.85. Arousal 0.7. Mood: playful, joyful, energetic, festive, cheerful.
- 0 to 3.2 s: the tigers dance side by side (arousal 0.55).
- 3.2 to 5 s: both jump, then land as confetti falls (arousal 0.85).
- Key moments: the jump at 3.7 s, the landing at 4.2 s.

**C. Decide.** Each value in the spec can be traced back:

| Spec | Value | Why |
|---|---|---|
| Tempo | 120 bpm | the motion repeats at 119.2 bpm and the confidence passes 0.3 |
| Mode | major | mean valence 0.63 is above 0.3 |
| Energy arc | "a steady groove" 0 to 3 s, then "driving and building" 3 to 5 s | mixed arousal is 0.43 to 0.48 at first, then 0.68 to 0.74 |
| Density | medium | mean arousal 0.56 is between ⅓ and ⅔ |
| Key moments | jump at 4.19 s, landing at 4.2 s | the jump was joined to the motion peak ([a known weakness](#known-limitations)) |

**D. Write, first track.** Three prompts. The tempo, mode and energy are the same; the style differs:

| Role | Prompt |
|---|---|
| typical | Playful acoustic pop with upright bass, brushed drums, nylon guitar, felt piano and hand claps, warm room. **120 bpm, major key. A steady groove, then driving and building** with fuller playing. |
| organic | Fingerpicked nylon guitar and upright bass with light hand percussion, intimate and warm room. **120 bpm, major key. A steady groove, then driving and building** with stronger strumming. |
| contrast | Festive Latin-flavored ensemble with flute, clarinet, upright bass, hand percussion, brushed kit and Rhodes, loose human timing. **120 bpm, major key. A steady groove, then driving and building.** |

**D. Write, range edit.** The creator selects 2.5 to 4.5 s and asks for ideas:

| Role | Suggested instruction | Fact from the video |
|---|---|---|
| accent | At the tigers' jump, add a bright cello pizzicato leap, then a one-beat silence before landing. | jump, 1.7 s into the range |
| contrast | Right at the scene change, thin to solo fingerpicked guitar and soft clarinet, dropping drums and bass briefly. | scene change, 0.7 s into the range |
| follow | Driving and building: add more players, fuller brushes, louder claps, and upright bass pushing forward. | energy rises to "driving and building" |

If the creator types "build to a peak" instead, the system keeps those words and adds only the timing:

> **build to a peak**, reaching it at the leap about 1.7 seconds in, then letting it ring through the landing.

**What step B added here.** Without it, the same clip gives 120 bpm, mode "open", one flat energy level, and a key
moment called only "motion peak".

## What actually reaches the music model

The music model never receives the spec itself. The video affects the sound **only through the text below**.

| What the creator does | Text sent to the music model |
|---|---|
| Types a prompt and presses *Generate* | exactly what was typed, **nothing from the video is added** |
| Picks a suggested prompt and presses *Generate* | that prompt |
| Adds a hum | the prompt, plus the hum as audio |
| Presses *Apply to range* (C3) | the grounded instruction, then "Same track as:" and the seed prompt, plus the current track as audio |
| Applies a *contrast* suggestion unchanged (C3) | the grounded instruction, then only the seed's tempo and key, plus the current track as audio |

The instruction comes before the seed so that the change is not buried. A contrast drops the seed's instruments
and energy because they would undo it. The built-in mock synth is the one exception: it reads the spec directly. Without a video analysis, a range edit sends the instruction ungrounded.

## Why not just send frames to a language model?

That was the first version: eight evenly spaced frames and the creator's intent. It had three problems.

1. **Hard to repeat.** Tempo and structure came from free text, so they could change on every call. A difference
   between conditions could come from the assistant instead of the interface.
2. **Hard to explain.** It could not say why it chose 110 bpm, so the creator could not judge or correct it.
3. **Blind to time.** Evenly spaced frames can miss the one second that matters.

So the work is split: measure and decide in code, describe and write with Claude.

## Step A. Measure

**In:** the video. **Out:** signals over time. **Code:** `low_level()` in `video_features.py`.

The clip is read at 8 frames per second, 96 pixels wide. Every frame is compared with the one before it.

| Signal | In plain words | Used for |
|---|---|---|
| motion | how different this frame is from the last one | arousal, peaks, visual beat |
| cut | the colours and the picture both change suddenly | scene changes |
| brightness, saturation | how light and how colourful the picture is | a small part of mood |
| warmth | more red than blue, or the reverse | "warm" or "cool" |
| motion peak | a local high point of motion | key moments |
| visual beat | a regular repetition in the motion, as bpm | tempo |

A cut needs both signs, so a flash or a fast pan alone does not count. Cut frames are removed from the motion
signal because a cut is not movement.

## Step B. Describe

**In:** selected frames and the numbers from A. **Out:** a filled-in form. **Code:** `describe()` in `server.py`.

**Which frames does Claude see?** Not all of them:

- six frames spread evenly over the clip, and
- for up to six events from step A (motion peaks, then cuts), one frame 0.5 s before and one 0.1 s after.

Frames less than 0.3 s apart are merged, so a clip gives at most 18 frames, each 512 pixels wide. Each one is
labelled with its time, and Claude also gets motion and brightness for every second.

**What may Claude say?** Only what is visible. It is told not to mention music, and must answer in this form:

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

The ratings have fixed anchors so that clips can be compared. Valence: −1 clearly negative, 0 neutral, +1 clearly
positive. Arousal: 0 still, 0.5 ordinary activity, 1 maximal.

**Why Claude and not a face-emotion classifier?** Faces say more about mood than colour does, but many clips show
no face. Claude reports people, actions and faces in one call and still works when nobody is visible.

## Step C. Decide

**In:** A and B. **Out:** the music spec. **Code:** `fuse()` and `music_spec()` in `video_features.py`.

First, A and B are mixed into one arousal curve and one valence curve. Motion counts most for arousal. Faces count
most for valence when a person or a readable expression is visible, including drawn ones. Then each rule turns one
property of the video into one property of the music:

| In the video | In the music |
|---|---|
| overall arousal | tempo, 70 to 150 bpm |
| a clear visual beat | tempo, replaces the line above |
| overall valence | major, minor or open |
| arousal over time | energy arc |
| motion peaks and key moments | key moments, with a 3 s build-up |
| cuts and new scenes | scene changes |
| overall arousal | density: sparse, medium or full |
| brightness and warmth | the words bright or dark, warm or cool |

The exact numbers and the literature behind each rule are in the [rule reference](#rule-reference).

**What the rules leave open.** Genre, instruments and production. A travel vlog and a dance clip can share the same
arousal but not the same genre, and these are choices the creator should own.

### The five energy words

| Level | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| Words | sparse and quiet | soft and laid back | a steady groove | driving and building | full and climactic |

Step D is told to use only these words for energy, so the same level is always described the same way.

### Adding a hum

A hum is a direct statement by the creator, so it replaces what the video only suggests. `hum_features.py` measures
its tempo and key. Where the measurement is confident, they replace the spec's tempo and mode. The energy arc, key
moments and scenes still come from the video. If the hum is unclear, the video's values stay. The analysis line
says which happened. This keeps the prompt from asking for a tempo that the hum contradicts.

## Step D. Write

### First track

`write_prompts()` gives Claude the spec and the creator's intent and asks for three prompts. All three should carry
the spec's tempo, mode and energy arc. They differ in style, by fixed roles:

| Role | Meaning |
|---|---|
| **typical** | the usual genre for this kind of video, softly played |
| **organic** | a smaller, more intimate arrangement |
| **contrast** | a deliberately different mood or genre that still follows the arc |

Fixed roles keep the three from being near-copies. Seeing different options side by side supports exploration
(Marks et al., 1997; Dow et al., 2010). If the creator's intent disagrees with the spec, the intent wins.

**House sound.** `SOUND` in `server.py` asks for soft, human-played, acoustic music with no synths or programmed
drums, because early listening by the team found the tracks too mechanical. The creator's own words override it.
This is a design choice, not a finding from the literature.

### Range edit (C3)

First, `facts_for_range()` collects what the spec says about the selected seconds only: energy at the start and
end, key moments and scene changes with their offset, what is on screen, and whether the mood differs from the
whole clip. Two things use these facts.

**Suggest edits for this range** offers three ideas. Early listening showed that ideas based only on energy repeat
what the track already does, so each role must give an audible change and quote its reason:

| Role | What it does | Why this is reasonable |
|---|---|---|
| **accent** | gives a sound to one thing on screen | sound that coincides with a visible event is heard as belonging to it (Lipscomb & Kendall, 1994; Cohen, 2001) |
| **contrast** | departs from the track on purpose | music against the picture is a known expressive device (Chion, 1994; Cook, 1998) |
| **follow** | follows the energy of the range | same idea as the energy arc |

Accent and contrast may name instruments. None of the three should set tempo or key.

**Apply to range** grounds the instruction. `augment()` keeps the creator's words first and unchanged, and adds at
most one clause about timing. If the words already set the energy, or a contrast was chosen, no energy is added.
The *Grounded* line in the Versions panel shows the result and the reason.

## What is guaranteed, and what is not

| Claim | Status |
|---|---|
| The same A and B always give the same spec | **Guaranteed.** Step C is plain code. |
| The same clip always gives the same spec | **Not guaranteed.** Step B is a language model. It runs once per loaded clip and the result is kept. |
| The creator's words stay in a grounded instruction | **Checked** by the server, ignoring case and closing punctuation. On failure a template is used. |
| A first-track prompt has the right tempo | **Checked once.** A stated bpm more than 6 off causes one retry, and the second answer is used as is. Not enforced when the creator typed an intent. |
| Prompts state the right mode, arc and energy words | **Asked for, not checked.** |
| Suggestions quote real facts and sound different | **Asked for, not checked.** |
| The music model does what the text says | **Not guaranteed.** |

How much does step B vary? Three analyses of the sample clip through the Claude Code CLI gave the same tempo, mode,
energy arc and density each time. Mean valence moved between 0.60 and 0.63, the scene change between 3.0 and 3.2 s,
and the event wording changed. This is one easy clip, so it is an illustration, not a reliability test.

**Which Claude.** The Anthropic API at temperature 0 if a key is set, otherwise the logged-in Claude Code CLI, which
has no temperature setting, otherwise templates. `MUSIC_GEN_LLM=api|cli|none` fixes one. Use one for a whole study.

**What leaves the computer.** With Claude available: the selected frames, the numbers, the intent and the
instructions. The video file goes only to the local server and is deleted after the analysis. Hum analysis is local.
With `--engine stability`, prompts and the current track or hum also go to Stability AI.

## In the study

- The analysis runs in all three conditions. Switch it on or off for all of them together.
- C1 and C2 use it through the first-track suggestions. C3 also uses it for range suggestions and grounding.
- The log keeps the analysis, every suggestion shown, which one was picked and its role, and the text added to each
  edit (`analyze`, `suggest`, `use_suggestion`, `suggest_edit`, `use_edit_suggestion`, `edit.augmented`).

## Known limitations

- **Timing is approximate.** First-track prompts give the order of energy changes, not exact seconds. Placing
  something at an exact time is what the range edit is for.
- **A joined key moment takes the motion peak's time.** In the example Claude saw the jump at 3.7 s, but it was
  joined to the peak at 4.19 s, almost the same time as the landing.
- **Busy clips lose detail.** Only six events get close-up frames: the earliest motion peaks first, and cuts only
  if there is room.
- **Camera movement counts as motion.** A shaky clip looks more energetic. The `camera` field helps to spot this.
- **One visual beat is assumed.** Without a clear repetition, tempo comes from arousal.
- **Colour is a weak mood cue.** The formulas come from colour samples, not video, so colour has a small weight.
- **The hum must be one voice.** Chords, noise or very short hums give low confidence. A hum cannot guide a range edit.

## Rule reference

When a rule changes, update its row here. Constants are in `video_features.py` and `hum_features.py`. Numbers
without a source are **design choices** to tune in the pilot.

### A. Signals

| Signal | Exact definition | Basis |
|---|---|---|
| motion | mean absolute difference of consecutive grayscale frames | motion as an arousal cue: Hanjalic & Xu (2005) |
| arousal per second | motion without cut frames ÷ its 95th percentile, clipped to 0..1, 0.5 s smoothing | as above; the percentile keeps one flash from flattening the curve |
| cut | L1 distance of 8-bin RGB histograms > 0.5 **and** motion > 0.12, at most one per 0.5 s | shot changes as an arousal cue: Hanjalic & Xu (2005) |
| peak | local maximum of arousal ≥ 0.6, at least 2 s apart | design choice |
| visual beat | strongest autocorrelation of motion between 60 and 180 bpm; its value is the confidence | visual beat from motion: Davis & Agrawala (2018), simplified |
| brightness, saturation, warmth | mean gray; mean (max−min)/max over RGB; mean (R−B) mapped to 0..1 | see colour below |

Hanjalic & Xu also use sound energy. It is left out because these clips usually have no soundtrack yet.

### C. Mixing

| Quantity | With step B | Without step B | Basis |
|---|---|---|---|
| arousal(t) | 0.6 motion + 0.3 Claude + 0.1 colour | 0.85 motion + 0.15 colour | motion: Hanjalic & Xu (2005); weights are design choices |
| valence(t), person or expression visible | 0.8 Claude + 0.2 colour | colour only | design choice |
| valence(t), otherwise | 0.5 Claude + 0.5 colour | colour only | design choice |
| colour | pleasure = .69 B + .22 S; arousal = −.31 B + .60 S (B brightness, S saturation) | same | Valdez & Mehrabian (1994); rescaling is a design choice |

### C. Video to music

| In | Out | Rule | Basis |
|---|---|---|---|
| mean arousal | tempo | 70 + 80 × arousal, rounded to an even number | tempo affects arousal: Husain et al. (2002); loudness and tempo track arousal: Schubert (2004). The 70 to 150 range is a design choice |
| visual beat, confidence ≥ 0.3 | tempo (replaces) | ×½, ×1 or ×2, whichever is closest to the arousal tempo and within 60 to 180 | Davis & Agrawala (2018); synchrony: Lipscomb & Kendall (1994) |
| mean valence | mode | > 0.3 major, < −0.3 minor, else open | mode affects mood: Husain et al. (2002); Gabrielsson & Lindström (2010); Hevner (1936). ±0.3 is a design choice |
| arousal(t) | energy arc | 5 levels, runs shorter than 2 s merged | Hanjalic & Xu (2005); motion and note strength: Di et al. (2021) |
| peaks and key moments (confidence ≥ 0.5) | key moments | within 1 s of a motion peak they are joined: Claude's words, the peak's time. Further ones near the same peak stay separate. Build-up 3 s | aligned accents: Lipscomb & Kendall (1994); Cohen (2001); Di et al. (2021). The 3 s is a design choice |
| cuts, segment starts | scene changes | a segment start within 1 s of an existing boundary is dropped | Hanjalic & Xu (2005); Video2Music, Kang et al. (2024) |
| mean arousal | density | < ⅓ sparse, < ⅔ medium, else full | motion speed and note density: Di et al. (2021) |
| brightness, warmth | words | brightness 0.5; warmth above 0.52 warm, below 0.48 cool | brightness and pleasure: Valdez & Mehrabian (1994) |
| range vs clip mean | "brighter", "darker", "calmer", "more agitated" | difference > 0.15 (`MOOD_SHIFT`) | design choice |

### Hum

| Measure | Rule | Basis |
|---|---|---|
| tempo | rising loudness every 20 ms, same beat finder as the video, same 0.3 confidence; ×½, ×1 or ×2, closest to the video's tempo | Davis & Agrawala (2018) |
| key | pitch per 40 ms by autocorrelation (80 to 1000 Hz, voiced above 0.6), pitch classes weighted by loudness, matched to 24 key profiles; needs 25 voiced frames and a margin of 0.05 between the best major and best minor key | Krumhansl & Kessler (1982) |

### Where to find it in the code

| Part | File | Functions | Route |
|---|---|---|---|
| A, C | `video_features.py` | `low_level`, `fuse`, `music_spec`, `facts_for_range` | `POST /analyze` |
| B | `server.py` | `describe` | `POST /analyze` |
| D, first track | `server.py` | `write_prompts`, `template_prompt` | `POST /suggest` |
| D, range | `server.py`, `video_features.py` | `suggest_edit`, `augment`, `template_edit_suggestions`, `template_instruction` | `POST /suggest_edit`, `POST /augment` |
| Hum | `hum_features.py` | `hum_features`, `merge_hum` | `POST /analyze_hum`, `POST /spec` |

## References

- Chion, M. (1994). *Audio-vision: Sound on screen* (C. Gorbman, Trans.). Columbia University Press.
- Cohen, A. J. (2001). Music as a source of emotion in film. In P. N. Juslin & J. A. Sloboda (Eds.), *Music and emotion: Theory and research* (pp. 249–272). Oxford University Press.
- Cook, N. (1998). *Analysing musical multimedia*. Oxford University Press.
- Davis, A., & Agrawala, M. (2018). Visual rhythm and beat. *ACM Transactions on Graphics, 37*(4), 122. (SIGGRAPH 2018)
- Di, S., Jiang, Z., Liu, S., Wang, Z., Zhu, L., He, Z., Liu, H., & Yan, S. (2021). Video background music generation with controllable music transformer. *ACM Multimedia 2021*. arXiv:2111.08380.
- Dow, S. P., Glassco, A., Kass, J., Schwarz, M., Schwartz, D. L., & Klemmer, S. R. (2010). Parallel prototyping leads to better design results, more divergence, and increased self-efficacy. *ACM Transactions on Computer-Human Interaction, 17*(4), 18.
- Gabrielsson, A., & Lindström, E. (2010). The role of structure in the musical expression of emotions. In P. N. Juslin & J. A. Sloboda (Eds.), *Handbook of music and emotion* (pp. 367–400). Oxford University Press.
- Hanjalic, A., & Xu, L.-Q. (2005). Affective video content representation and modeling. *IEEE Transactions on Multimedia, 7*(1), 143–154.
- Hevner, K. (1936). Experimental studies of the elements of expression in music. *American Journal of Psychology, 48*(2), 246–268.
- Husain, G., Thompson, W. F., & Schellenberg, E. G. (2002). Effects of musical tempo and mode on arousal, mood, and spatial abilities. *Music Perception, 20*(2), 151–171.
- Kang, J., Poria, S., & Herremans, D. (2024). Video2Music: Suitable music generation from videos using an Affective Multimodal Transformer model. *Expert Systems with Applications, 249*, 123640.
- Krumhansl, C. L., & Kessler, E. J. (1982). Tracing the dynamic changes in perceived tonal organization in a spatial representation of musical keys. *Psychological Review, 89*(4), 334–368.
- Lipscomb, S. D., & Kendall, R. A. (1994). Perceptual judgment of the relationship between musical and visual components in film. *Psychomusicology, 13*, 60–98. (Some records date this 1996.)
- Marks, J., Andalman, B., Beardsley, P. A., Freeman, W., Gibson, S., Hodgins, J., Kang, T., Mirtich, B., Pfister, H., Ruml, W., Ryall, K., Seims, J., & Shieber, S. (1997). Design Galleries: A general approach to setting parameters for computer graphics and animation. *SIGGRAPH 1997*, 389–400.
- Schubert, E. (2004). Modeling perceived emotion with continuous musical features. *Music Perception, 21*(4), 561–585.
- Valdez, P., & Mehrabian, A. (1994). Effects of color on emotions. *Journal of Experimental Psychology: General, 123*(4), 394–409.
