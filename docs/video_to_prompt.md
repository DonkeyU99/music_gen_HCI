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
| **D. Write** | How do we say that to the music model? | Claude: the creator's feeling first, then the spec and the contact sheets | prompts for the first track, instructions for a range |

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

**A. Measure.** Code sees only pixels, with the same settings and scale for every clip.

| Second | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| Grey change per frame | 0.032 | 0.035 | 0.037 | 0.052 | 0.064 |
| Motion on the fixed scale (0 to 1) | 0.60 | 0.73 | 0.74 | 0.81 | 0.85 |

No cuts. One motion peak at 4.19 s. The motion repeats at 119.2 bpm (confidence 0.51). Dancing cartoon tigers
read as busy on the shared scale: 0.60 to 0.85.

**B. Describe.** Claude sees the frames and the measurement block, and fills in a form (this run used the earlier
sampling of six frames; it now sees contact sheets, see [step B](#step-b-describe)):

- Face: smiling. Valence 0.8. Arousal 0.7. Mood: playful, energetic, festive, cheerful, showy.
- 0 to 3 s: the tigers dance side by side (arousal 0.5).
- 3 to 5 s: both jump high, then land as confetti falls (arousal 0.85).
- Key moments: the jump at 3.7 s, the landing at 4.2 s.

**C. Decide.** Each value in the spec can be traced back:

| Spec | Value | Why |
|---|---|---|
| Tempo | 120 bpm | the motion repeats at 119.2 bpm and the confidence passes 0.3 |
| Mode | major | mean valence 0.56 is above 0.3 |
| Energy arc | "driving and building" for the whole clip | mixed arousal is 0.57 to 0.82: level 4 in every second |
| Density | full | mean arousal 0.70 is above ⅔ |
| Playing cues | high register, detached staccato playing | positive valence and arousal of at least 0.5 is the "happy" quadrant ([why](#emotion-to-how-the-music-is-played)) |
| Key moments | jump at 4.19 s, landing at 4.2 s | the jump was joined to the motion peak ([a known weakness](#known-limitations)) |

**D. Write, first track.** Three prompts. The part in bold (tempo, mode, energy, scene) comes from the spec and is
the same in all three. The sound before it differs, and each one works the playing cues (high register, staccato)
into it in its own words:

| Role | Prompt |
|---|---|
| typical | Playful big-band pop with staccato brass, piano, upright bass, brushed drums, claps, bright high-register playing, warm room. **120 bpm, major, driving and building through the whole clip, for a scene of two cartoon tigers dancing and jumping.** |
| organic | Intimate fingerpicked nylon guitar and upright bass with light hand percussion, high-register detached plucks, natural room. **120 bpm, major, driving and building through the whole clip, for a scene of two cartoon tigers dancing and jumping.** |
| contrast | Festive Latin carnival ensemble with marimba, bright flute, staccato trumpets, congas, shakers, upright bass, high register, live and warm. **120 bpm, major, driving and building through the whole clip, for a scene of two cartoon tigers dancing and jumping.** |

**D. Write, range edit.** The creator selects 2.5 to 4.5 s and asks for ideas:

| Role | Suggested instruction | Fact from the video |
|---|---|---|
| accent | Soft shaken tambourine and light felt-piano flutter as confetti falls, then a gentle held glockenspiel-like high note | confetti falling, 1.7 s into the range |
| contrast | At the scene change, drop brass; let fingerpicked nylon guitar and soft hand claps play lightly | scene change, 0.5 s into the range |
| follow | Driving and building: high-register, detached staccato piano and clarinet, more players joining toward the end | energy stays at "driving and building"; "happy" cues |

If the creator types "build to a peak" instead, the system keeps those words and adds only the timing:

> **build to a peak**, landing the peak about 1.7 seconds in when the tigers leap, then keep it going through the confetti.

**What step B added here.** Without it, the same clip gives 120 bpm, mode "open", the same flat energy level, a
key moment called only "motion peak", and only the cue shared by happy and tense music (detached playing), because
colour alone reads this dark stage as slightly negative.

## What actually reaches the music model

The music model never receives the spec itself. The video affects the sound **only through the text below**.

| What the creator does | Text sent to the music model |
|---|---|
| Types a prompt and/or a feeling and presses *Write the script*, then *Generate* | the script: the words and feeling fused with the spec and contact sheets by the language model (see [Script at Generate](#script-at-generate)), as the creator left it after reading or editing it |
| Picks a suggestion, maybe adds words, and does the same | the script, which keeps the suggestion's wording and adds what the words or the video require |
| Regenerates the whole track (C2) | a new script from the new words, the previous script and the video |
| Any of the above without a language model | the words as typed, plus the spec's tempo, arc and scene when the words state no tempo |
| Adds a hum | the prompt, plus the hum as audio |
| Presses *Regenerate a–b* (C3) | the grounded instruction, then "In the style of:" and the seed prompt, plus the range and 1 s around it as audio |
| Applies a *contrast* suggestion unchanged (C3) | the grounded instruction, then only the seed's tempo and key, plus the same audio |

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

The clip is read at 8 frames per second, 96 pixels wide, with the same settings for every clip. Every frame is
compared with the one before it.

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

**One scale for every clip.** Motion is put on a fixed logarithmic scale: a grey change of 0.002 per frame (a
still shot, sensor noise) is 0, and 0.10 (fast action, a whip pan) is 1. Every clip uses the same two numbers,
so a calm clip reads calm next to a busy one; the logarithm keeps a calm clip's own ups and downs visible. On the
five clips measured so far, the top 5% of frames reached 0.02 (slow fog, *Spring*) to 0.19 (fast cuts, *Big Buck
Bunny*). An earlier version divided each clip by its own busiest moments, which made every clip's peak read 1.

**Recorded with the result.** Every analysis stores the settings it was measured with (`low.measure`: version,
frame rate, width, scale). A saved analysis whose measurement version differs from the code's is not reused; the
clip is analysed again.

## Step B. Describe

**In:** contact sheets of the clip and the numbers from A. **Out:** a filled-in form. **Code:** `describe()` in `server.py`.

**Which frames does Claude see?** The whole clip as **contact sheets** (`contact_sheets()` in `video_features.py`):
one frame every 0.5 s (`SHEET_STEP`), 256 px on the long edge (`SHEET_TILE`, e.g. 144×256 for a vertical clip), each
labelled with its time, tiled into as few JPEGs as stay under the size the API would downscale. At most 70 frames
(`SHEET_MAX`), so clips longer than 35 s get a wider step (60 s: 0.86 s); that is about 49 image tokens per frame
and at most about 3,500 in all. The motion peaks are given only as hints: camera movement (a moving car, a shaky
shot) raises them too, so a key moment is reported only where the frames show an event. A motion peak that Claude
does not confirm as a key moment is dropped from the spec (`music_spec`).

Why contact sheets (measured December 2026 on a 31 s vertical phone clip; one run per setting): the earlier
sampling (six evenly spaced frames plus two around each of up to six events, 512 px wide) found 2 of the clip's
4 meaningful moments and reported a camera-motion peak as a moment. At the same pixel budget, frames every 0.5 s
at 146×259 found all 4 with no spurious ones; every 1 s found all 4 plus 3 spurious; every 2 s and 3 s missed 2 to
3. Over four repeated runs, contact sheets found 2.5 of 4 on average against 1.25 for the earlier sampling. A
resolution ladder by eye: actions read from about 160 px on the long edge, faces from about 256.

Claude is told to treat the numbers as a reference, not the truth: start from them, double-check them against the
frames at the same times, go by the frames where they clearly differ, and keep the numbers where the frames do
not clearly say otherwise. Step D is told the same about the spec.

The sheets stay on the local server (up to 8 clips, `SHEETS`), keyed by the clip's sha256 (`clip_id` in the
analysis), so step D can show them to Claude again without the page sending the video twice.

**What numbers does Claude get?** One block in the same format for every clip, with its definitions, so the model
reads the same quantities the same way each time (`measurement_block()`):

```text
MEASUREMENTS (computed by code with the same settings for every clip; version m2)
clip length: 25.0 s, analysed at 8 frames per second
motion: how much the picture changes per second, 0 to 1 on a FIXED logarithmic scale shared by all clips
  (0 = a still shot, 0.5 = slow drift or gentle movement, 1 = fast action or a whip pan); ... do not rescale them
brightness: mean grey level, 0 dark to 1 bright; colourfulness: mean saturation, 0 grey to 1 vivid
cuts (s): 0.75, 2.50, 3.12, ...
motion peaks (s): 10.69
second | motion | brightness | colourfulness
  0 | 0.81 | 0.33 | 0.47
  ...
```

The frame times and this block are stored with the analysis (`vlm_input`), so it is always clear what Claude saw.
Claude's segments are then tidied by code (`clean_segments()`): kept inside the clip, put in time order, and a
segment that starts inside the previous one ends that one there.

**What may Claude say?** Only what is visible. It is told not to mention music, and must answer in this form:

```jsonc
{
  "global": {"setting": "...", "subject": "...", "people_count": 2, "activity": "...",
             "camera": "static|handheld|pan|fast-cut",
             "facial_affect": "none|neutral|smiling|laughing|focused|tense|sad",
             "valence": -1..1, "arousal": 0..1, "mood_tags": ["..."]},
  "segments": [{"start": 0, "end": 12, "label": "2 to 5 words", "description": "...", "valence": 0.4, "arousal": 0.3}],
  "key_moments": [{"t": 19.2, "event": "she jumps (at most 8 words)", "confidence": 0.9}]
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
| valence and arousal together | how it is played: register, loudness, articulation, timbre |
| brightness and warmth | the words bright or dark, warm or cool |

The exact numbers are in the [rule reference](#rule-reference). Which paper backs each rule is in
[the research behind each choice](#the-research-behind-each-choice).

**What the rules leave open.** Genre, instruments and production. A travel vlog and a dance clip can share the same
arousal but not the same genre, and these are choices the creator should own.

### The five energy words

| Level | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| Words | sparse and quiet | soft and laid back | a steady groove | driving and building | full and climactic |

Step D is told to use only these words for energy, so the same level is always described the same way.

### How the energy is computed

"Energy" in this pipeline means **arousal over time**: how much is going on in each second of the clip. It is
computed in six steps. The figure shows each step on the *Spring* demo clip, with the real numbers.

![The six steps on the Spring demo clip. 1: motion per second. 2: motion, Claude's scene rating and colour as three estimates of arousal. 3: their weighted sum. 4: that sum as a level from 1 to 5 per second. 5: runs of the same level, with runs shorter than 2 s merged. 6: the main shape, where short runs within one level of a neighbour are merged too.](energy_pipeline.svg)

1. **Motion (code).** At 8 frames per second, each frame is compared with the one before it: the mean absolute
   difference of their grey values. Frames at a cut take the value of the frame before, because a cut is not
   movement. The values go on the fixed logarithmic scale shared by every clip (0.002 is 0, 0.10 is 1), are
   smoothed over 0.5 s and averaged per second. In the figure, the motion stays near 0.1–0.3 in the dark forest
   and rises to 0.60 at 22 s, when the cloud surges at the child; slow fog never reaches the busy end of the scale.
2. **Three estimates (code and Claude).** Motion is one estimate of arousal. The second is Claude's rating of
   each scene on fixed anchors (0 still, 0.5 ordinary activity, 1 maximal), spread over the seconds of that
   scene: 0.25–0.35 for the forest, 0.1 for the calm meadow, 0.8 for the cloud surge. The third is colour:
   0.5 + 0.5 × (−0.31 B + 0.60 S) / 0.91, with brightness B and saturation S rescaled to −1..1
   (Valdez & Mehrabian, 1994).
3. **Mix.** mixed(t) = 0.6 × motion + 0.3 × Claude + 0.1 × colour. Without Claude it is 0.85 × motion +
   0.15 × colour. Motion measures how much moves; Claude's rating adds what it means (a slow but threatening
   cloud is rated 0.8 although it moves little).
4. **Levels.** level(t) = 1 + round(4 × mixed(t)), so mixed values below 0.125 give level 1, 0.125–0.375 level 2,
   0.375–0.625 level 3, 0.625–0.875 level 4, and above that level 5.
5. **Energy arc.** Seconds with the same level form runs. A run shorter than 2 s joins the neighbour with the
   closer level, so second 15 (level 2, one second) joins 12–15 (level 3). The calm meadow, 16–18 s at level 1,
   lasts two seconds and stays. Each run gets its energy word. This arc is what the first-track prompts list today.
6. **Main shape.** For wording that a music model can follow, runs shorter than 20% of the clip join a
   neighbour that is at most one level away; a jump of two levels or more always stays. Here the short ups and
   downs before 19 s fold into one soft run, and 19–25 s becomes one run at level 4: soft, then driving and
   building near the end. `arc_phrase()` words this shape in relative positions.

Tempo and density come from the mean of the same mixed curve (or from the visual beat for tempo).
Key moments are separate: they are motion peaks and Claude's key moments, marked ▲ above the strip.

### Adding a hum

A hum is a direct statement by the creator, so it replaces what the video only suggests. `hum_features.py` measures
its tempo and key. Where the measurement is confident, they replace the spec's tempo and mode. The energy arc, key
moments and scenes still come from the video. If the hum is unclear, the video's values stay. The analysis line
says which happened. This keeps the prompt from asking for a tempo that the hum contradicts.

## Step D. Write

### First track

The creator first types **how the music should feel** (required for suggestions), then presses *✨ Turn into
prompts for my clip*. `write_prompts()` gives Claude three things, in this order of authority:

1. **the creator's feeling**, which decides mood, character and any genre or instrument they name;
2. **the music spec** from step C (tempo, mode, energy arc, key moments, playing cues);
3. **the contact sheets** from step B, to check the spec against what is on screen, to time the arc and to write
   the scene clause.

Claude refines the feeling into three prompts that fit this video. The spec describes the video, not what the
creator wants, so the feeling is applied to it first (`WRITE_SYSTEM` in `server.py`): a request for more energy
raises every level of the arc (none below "a steady groove"), a request for less lowers it (none above); where the
arc rises and falls stays the video's. "Faster" or "slower" moves the tempo 15 to 25 percent. Playing cues that do
not fit the feeling are replaced (calm: legato; busy: detached, accented). Found on the funny-video test: without
these rules a "more busy" request still got the video's "soft and laid back" opening at the video's tempo. All three keep the feeling and carry the spec's
tempo, mode, energy arc and playing cues; where the feeling and the spec disagree (calm against a driving arc),
the feeling wins, the spec's timing is kept, and "why" says so. They differ in style, by fixed roles:

| Role | Shown as | Meaning |
|---|---|---|
| **typical** | closest | the most natural way to play the creator's feeling for this kind of video, softly played |
| **organic** | intimate | a smaller, more intimate arrangement with the same feeling |
| **contrast** | bolder | a less obvious genre or production that keeps the feeling and follows the arc |

Why the feeling first: a prompt written only from the video picks a mood for the creator, and the creator then
has to argue with it. Starting from their own words and refining them with the video keeps the direction theirs
and adds only what the video knows (tempo, timing, scene).

**Without a language model** the same order holds, by keyword rules (`read_preference` and `apply_preference` in
`video_features.py`, `template_prompt` in `server.py`). The text is read first:

- energy words ("loud", "intense" / "calm", "gentle") raise or lower every level of the arc, the same rule as above;
- tempo words ("faster" / "slower", "not too fast") move the tempo by 20 percent;
- named instruments or a genre become the arrangement: the creator's sentence opens all three prompts, which only
  vary it (full, stripped back to the first two instruments, bolder production);
- otherwise a mood word picks the arrangements from a small table (playful, tense, dreamy, cinematic, energetic;
  calm keeps the house rows) and the creator's words follow as the mood; if the words name no mood either, the
  clip's own mood does (`clip_family`: its first mood tag with a family, else its expressive-cue emotion);
- the mood also sets the playing cues.

The video then only fits that: tempo base, where the arc rises and falls (its main changes, `arc_shape`, each with
the scene on screen as it starts: "driving and building (squirrel gliding over forest), then soft and laid back (tiny
squirrel in sky)"), the first key moment and the scene. Each card's reason says what came from the words, or which
of the clip's moods picked the arrangement. The cards name the style and instruments in everyday words
(`PLAIN_INSTRUMENT`); the prompt keeps the model's terms. Above the cards, `follow_steps` lists what the music does
when, in plain words (`PLAIN_LEVEL`: very quiet, soft, steady, lively, biggest), with the scenes and key moments,
after the creator's energy words; the language model path shows the same line, since the times and levels are the
rules'. Keyword rules cannot understand a sentence the way the language
model does, so they are a fallback, not a replacement. The earlier version glued the words in front of three fixed
styles, so the video's part ignored them.

Fixed roles keep the three from being near-copies. Seeing different options side by side supports exploration
(Marks et al., 1997; Dow et al., 2010). If the creator's intent disagrees with the spec, the intent wins.

**The scene.** Each prompt ends with "for a scene of …" in at most 12 words: who is on screen and what they do,
taken from step B. It gives the music model the context, not only musical terms. Sound effects are not asked for.
Whether the music model makes use of it has not been measured.

**On the page.** Each card shows the style, its role, its instruments and a short reason, with the full prompt
folded underneath. Picking a card puts the full prompt into the *Prompt for v1* box, where it can still be edited;
that text, with the feeling, is what the script step below starts from. If the button is pressed while the clip is
still being analysed, it waits for the analysis instead of falling back to frames only.

### Script at Generate

Whatever the creator ends up with (their own words, a picked suggestion, a suggestion they edited, or only a
feeling) is fused once more with the video before any music is made, in every condition and on every whole-track
take. *Write the script* sends `compose()` four things, in this order of authority:

1. **the creator's words and feeling**: every concrete request in them (mood, genre, instruments, faster or slower,
   more or less energy, a moment they name) must survive;
2. **the previous script**, only for another whole-track take (C2): the new words may be a change to it ("more
   drums", "calmer at the end"); the change is applied and everything else is kept;
3. **the music spec**, applied to the feeling with the same energy and tempo rules as the first-track prompts;
4. **the contact sheets**, to check the spec and to tie the arc and the scene clause to what is on screen.

The result is one script of at most 60 words (`COMPOSE_SYSTEM` in `server.py`). If the words are already a full
prompt, its wording is kept and only corrected or extended. The page shows the script in an editable box with a
short reason; the creator reads it, may edit it, and the second click sends it to the music model. Changing the
words or feeling afterwards discards it, so a script never outlives the words it came from. The log keeps the
words, the feeling, the script, who wrote it and whether the creator edited it.

Why a second fusion: a picked suggestion was written before the creator added their own words, and in C2 the
creator's later words are often relative to the previous take. Sending them as typed would drop the video
("more drums" alone has no tempo, arc or scene) or the earlier take. Showing the script before the music is made
keeps the creator in control of what the model gets (explaining how a prompt was interpreted, one of the
strategies surveyed in the DIS '26 review). Without a language model the script is the words as typed plus the
spec's tempo, arc and scene when the words state no tempo.

**House sound.** `SOUND` in `server.py` asks for soft, human-played, acoustic music with no synths or programmed
drums, because early listening by the team found the tracks too mechanical. The creator's own words override it.
This is a design choice, not a finding from the literature.

### Range edit (C3)

First, `facts_for_range()` collects what the spec says about the selected seconds only: energy at the start and
end, key moments and scene changes with their offset, what is on screen, and whether the mood differs from the
whole clip. Two things use these facts.

**Frames of the range.** Both also get the frames of the selected range plus 1 s on each side (`range_sheets()` in
`server.py`: one frame every 0.5 s, 256 px, labelled in clip time), made from the clip the server keeps per
`clip_id`, and are told to treat the facts as a reference and double-check them against the frames. Found on the
funny video (24 to 31 s, two takes each): the analysis had missed the mailbox gag and recorded only "catches the
bike by a mailbox". With the facts alone, the ideas placed a stumble and a "bike caught by the mailbox" knock that
do not happen there; with the frames, both takes put the accent on the mailbox being swung about 2 s in, which
is what happens. On 6 to 16 s and 18 to 24 s both versions placed the key moments correctly.

**Suggest edits for this range** offers three ideas. Early listening showed that ideas based only on energy repeat
what the track already does, so each role must give an audible change and quote its reason:

| Role | What it does | Why this is reasonable |
|---|---|---|
| **accent** | gives a sound to one thing on screen | sound that coincides with a visible event is heard as belonging to it (Lipscomb & Kendall, 1994; Cohen, 2001) |
| **contrast** | departs from the track on purpose | music against the picture is a known expressive device (Chion, 1994; Cook, 1998) |
| **follow** | follows the energy of the range, played with the range's own cues | same idea as the energy arc and the playing cues |

Accent and contrast may name instruments. None of the three should set tempo or key.

**The creator's words come first** (as for the first track). The ideas button waits until the creator has typed
what should change in the range (a chip counts). `suggest_edit()` then gets those words ahead of the seed prompt and
the range facts (`EDIT_WORDS_FIRST` in `server.py`), and the three roles become three ways of fitting the words to
the range: *accent* ties them to the on-screen moment, *contrast* takes them further from the track, *follow*
shapes them along the range's energy, moved up or down by the words' own energy words. Every concrete request in
the words is kept. Without a language model, `words_first_edit_suggestions()` in `video_features.py` does the same
by rules: each idea opens with the words, then adds the moment ("landing 1.6 s in, as …"), the contrast or the
energy shape; a sound is added to the accent only when the words name none, and instruments the words drop
("no drums") are never added back. Without words (only possible through the API) the ideas come from the facts
alone, as before.

**Apply to range** grounds the instruction. `augment()` keeps the creator's words first and unchanged, and adds at
most one clause about timing. If the words already set the energy, or a contrast was chosen, no energy is added.
The *Grounded* line in the Versions panel shows the result and the reason.

## The research behind each choice

Papers are cited in two ways. **Basis** means a rule or a number in this system follows the paper. **Related** means
a similar system or idea, cited to show where this design sits; nothing was copied from it.

| Choice in this system | Papers | Kind |
|---|---|---|
| Describe mood with valence and arousal | Russell (1980); Eerola & Vuoskoski (2011) | basis |
| Motion, cuts and colour as mood signals | Hanjalic & Xu (2005); Valdez & Mehrabian (1994) | basis |
| Tempo and mode from arousal and valence | Husain et al. (2002); Gabrielsson & Lindström (2010); Hevner (1936); Schubert (2004) | basis |
| How the music is played (register, loudness, articulation, timbre) | Eerola, Friberg & Bresin (2013); Juslin & Laukka (2003) | basis |
| Instruments as carriers of mood | Eerola, Ferrer & Alluri (2012) | basis |
| No fixed emotion-to-genre table | Hu & Downie (2007); Rentfrow et al. (2011) | basis |
| Visual beat, motion peaks and key moments | Davis & Agrawala (2018); Lipscomb & Kendall (1994); Cohen (2001); Di et al. (2021); Kang et al. (2024) | basis |
| What a music prompt describes | Agostinelli et al. (2023) | related |
| Prompts as keyword slots: a fixed part and a varied style part | Liu & Chilton (2022) | related |
| A layer of musical attributes between words and music | Lu et al. (2023) | related |
| Picture to caption to music prompt with language models; naming the scene in the prompt | Li et al. (2024) | related |
| Three different alternatives side by side | Marks et al. (1997); Dow et al. (2010) | basis |
| Contrast as a deliberate choice | Chion (1994); Cook (1998) | basis |

### Describing emotion: valence and arousal, not full VAD

Russell (1980) places feelings on two axes, pleasant to unpleasant (valence) and calm to excited (arousal).
Eerola & Vuoskoski (2011) compared emotion models on 110 film music excerpts. Ratings of discrete emotions such as
happy or sad lined up with two dimensions, valence and arousal, and the discrete labels did worst on ambiguous
excerpts. So the pipeline uses two dimensions, and it says "open" instead of guessing when valence is near zero.
A third dimension, dominance (the D in VAD), is not used. Valdez & Mehrabian (1994) also give a dominance formula
for colour, but nothing downstream would use it. In music research the third dimension that does appear is
tension (Eerola, Ferrer & Alluri, 2012).

### Emotion to how the music is played

Eerola, Friberg & Bresin (2013) built 200 versions of short melodies in which six cues varied independently of
each other: mode, tempo, register, dynamics, articulation and timbre. 46 listeners rated the versions as happy,
sad, peaceful or scary. The cues worked mostly additively, and mode mattered most, then tempo, register, dynamics, articulation
and timbre. Their Table 3 lists, for each emotion, the level that earlier literature predicts for each cue and
the level their listeners preferred. Juslin & Laukka (2003) show in a review of 41 music studies that emotions are
communicated through such cues in a consistent way.

The pipeline puts each clip, and each selected range, in one of four quadrants and adds that quadrant's cue words.
Tempo and mode are set by their own rules. **Only cues where the prediction and the result agree are used.**

| Quadrant | Example in a video | Cue words used | What Eerola et al. (2013) report |
|---|---|---|---|
| happy: valence > 0.3, arousal ≥ 0.5 | a jump, a celebration | high register, detached staccato playing | happy music was major, fast, high and staccato, as predicted |
| peaceful: valence > 0.3, arousal < 0.5 | a calm meadow | soft dynamics, legato, soft dull timbre (flute, felt piano) | soft, slow, legato as predicted; a duller timbre had its largest effect here; register went against the prediction, so it is left out |
| sad: valence < −0.3, arousal < 0.5 | someone alone at dusk | low register, soft dynamics, legato, dark timbre | almost the reverse of happy, plus darker timbre and softer dynamics |
| tense: valence < −0.3, arousal ≥ 0.5 | a chase, a threat | strong dynamics, brighter and sharper timbre (brass, bowed strings) | minor and loud as predicted; a brighter timbre raised "scary" ratings; register went against the prediction, so it is left out |
| unclear valence | | active: detached playing; calm: soft dynamics, legato | only the cues the two neighbouring quadrants share |

Eerola, Ferrer & Alluri (2012) had listeners rate single instrument notes matched in pitch, length and loudness.
The ratings of valence and arousal still differed by instrument, so timbre alone carries mood. That is why the
cue words name instrument families.

**Limits of this evidence.** The listening studies used short Western melodies played by sampled instruments.
Whether a text-to-music model turns these words into the matching playing has not been tested here.

### Emotion and genre: why there is no genre table

There is no rule like "sad means jazz". Hu & Downie (2007) studied mood labels and genre labels on AllMusic,
epinions and Last.fm. Each genre was significantly linked to about 10 moods on average, and moods cut across
genres, so the authors conclude that genre and mood are largely independent. Some links are typical, for
example Soundtrack with "atmospheric", Easy Listening and New Age with "soothing", Folk with "earnest" and
"wistful", and Latin with "spicy". Rentfrow et al. (2011) found that people's music preferences group into five
factors that are not genres but mostly reflect emotional qualities.

So the system fixes what the evidence supports: tempo, mode, energy and playing cues. Genre and instruments stay
open. Claude chooses them within the three roles, and they must be able to play the cues. The creator's own
words override everything. The soft acoustic house sound is a design choice, not a research finding.

### Writing the prompt

- **What a music prompt describes (related).** MusicCaps (Agostinelli et al., 2023) has 5.5k music clips with
  written descriptions and aspect lists such as genre, mood, tempo and instrumentation. Each prompt here covers
  the same aspects: style and instruments, mood and playing cues, tempo, energy over time.
- **Keyword slots (related).** Liu & Chilton (2022) studied text-to-image prompts of the form "subject in the
  style of style" over more than 5000 generations and derived design guidelines. Here, the spec part is fixed
  across the three suggestions and only the style part changes.
- **An attribute layer (related).** MuseCoco (Lu et al., 2023) turns text into musical attributes, then attributes
  into music. The music spec is such an attribute layer, built in the other direction, from video to text.
- **Closest prior pipeline (related).** Mozart's Touch (Li et al., 2024) captions images or video frames, has a
  language model turn the captions into a music prompt, and generates with MusicGen, without training. This
  pipeline adds measured timing, fixed rules for the numbers, and per-range editing.

## Demo clips with mood changes

Three 25-second excerpts from Blender open movies, chosen because the mood clearly changes within the clip. They
are in `samples/demo/`, each with its reviewed analysis (`<clip>.analysis.json`), and they are the demo clips the
page offers. The same three clips, with six generated tracks each, are the stimuli of the formative study. The
frame scan that found them compared the two halves of every 25-second window in motion, brightness and colour,
then the candidates were checked by eye.

| Clip | Source | What changes | What the analysis found |
|---|---|---|---|
| `spring_forest_to_dawn.mp4` | *Spring* (2019) 5:30–5:55, CC BY 4.0 | dark spirit forest, then a sunrise over a mountain meadow | scene valence −0.3 to +0.4, arousal 0.1 to 0.8; the calmest clip on the shared scale (mean 0.35); energy rises to level 4 from 19 s; whole-clip mode "open" because the halves average out |
| `sintel_sunset_to_anger.mp4` | *Sintel* (2010) 5:36–6:01, CC BY 3.0 | alarm, a still sunset, then a hard, determined stare and a dark landscape | scene valence −0.2, −0.6, 0.0, −0.5, −0.2, −0.5; minor; busy throughout, so "tense" cues and a flat main shape |
| `bbb_glide_to_trap.mp4` | *Big Buck Bunny* (2008) 7:13–7:38, CC BY 3.0 | a playful glide, a fall, then a dark branch above a row of spikes | scene valence +0.3 down to −0.2; the fall at 9–12 s is level 5, the only one in the three clips |

Credit line for all three: © Blender Foundation, blender.org, under the licence above; excerpted, scaled,
re-encoded, sound removed. To recreate them from the sources:

```bash
curl -L -o spring.webm "https://commons.wikimedia.org/wiki/Special:FilePath/Spring_-_Blender_Open_Movie.webm"
curl -L -o sintel.ogv "https://commons.wikimedia.org/wiki/Special:FilePath/Sintel_movie_720x306.ogv"
curl -L -o bbb.zip https://download.blender.org/peach/bigbuckbunny_movies/BigBuckBunny_320x180.mp4.zip && unzip bbb.zip
enc="-an -c:v libx264 -crf 22 -pix_fmt yuv420p -movflags +faststart"
ffmpeg -ss 330 -t 25 -i spring.webm -vf scale=1280:-2 $enc spring_forest_to_dawn.mp4
ffmpeg -ss 336 -t 25 -i sintel.ogv -vf scale=1280:-2 $enc sintel_sunset_to_anger.mp4
ffmpeg -ss 433 -t 25 -i BigBuckBunny_320x180.mp4 -vf scale=640:-2 $enc bbb_glide_to_trap.mp4
```

## Does the music follow the energy? A measurement

The first test with Stable Audio 3 asked whether a music model follows the energy words at all, and which
wording works best. For each of the three demo clips, the same instruments were kept and only the energy
wording changed:

| Wording | Example (*Spring*) |
|---|---|
| A: every run in order, no times (the current prompts) | "Soft and laid back, then a steady groove, then soft and laid back, then a steady groove, then driving and building." |
| B: main shape, relative positions | "Starts soft and laid back, a steady groove from about the middle, ends driving and building." |
| C: main shape, in seconds | "Soft and laid back from 0 s to 12 s, a steady groove from 12 s to 20 s, driving and building from 20 s to the end." |

Each wording was generated twice per clip, 18 tracks in all. The music's energy was measured as **loudness per
second**: 20 × log10 of the RMS over each one-second window, in dB. The figure compares it with the clip's mixed
arousal. The number under each panel says how much louder the music is in the clip's strongest part (the
highest run of the main shape) than in the rest, as the mean of two takes. The test ran before the fixed motion
scale, so the grey curve and the strongest parts are those of the earlier, clip-relative measurement.

![Music loudness per second for wordings A, B and C against the video's mixed arousal, on the three demo clips.](energy_test.svg)

- **Rising to the end (*Spring*):** every wording followed it, B most clearly (+11.6 dB in the last 5 s).
- **Strongest at the start (*Sintel*):** no wording worked. Every track started quietly and grew, so the
  strongest part was 3 to 7 dB quieter than the rest. This clip's cues ("soft dynamics, legato") may also hold
  the opening down.
- **Short peak in the middle (*Big Buck Bunny*):** no wording placed the 3-second peak.
- Seconds (C) did no better than relative positions (B).

So the prompt can carry the overall direction of energy, mostly a rise, but not a peak at a given second. This
is the gap the C3 range edit is for. Loudness is only a stand-in for energy, and two takes per cell is too few
for a firm conclusion. A formative study (`docs/formative_study.md`) has people rate the same 18 tracks blind.
The prompts still use wording A until that study is in.

## What is guaranteed, and what is not

| Claim | Status |
|---|---|
| The same A and B always give the same spec | **Guaranteed.** Step C is plain code. |
| The same clip always gives the same spec | **Not guaranteed** for a new clip: step B is a language model. **Guaranteed** once an analysis is saved for the clip: the server returns that file for the same video content. |
| The creator's words stay in a grounded instruction | **Checked** by the server, ignoring case and closing punctuation. On failure a template is used. |
| A first-track prompt has the right tempo | **Checked once.** A stated bpm more than 6 off causes one retry, and the second answer is used as is. Not enforced when the creator typed an intent. |
| Prompts state the right mode, arc, energy words and playing cues, and name the scene | **Asked for, not checked.** |
| Suggestions quote real facts and sound different | **Asked for, not checked.** |
| The music model does what the text says | **Not guaranteed.** |

How much does step B vary? Five analyses of the sample clip through the Claude Code CLI gave the same tempo, mode,
energy arc and density each time. Mean valence moved between 0.56 and 0.63, the scene change between 3.0 and 3.2 s,
and the event wording changed. This is one easy clip, so it is an illustration, not a reliability test.

**Which Claude.** The Anthropic API at temperature 0 if a key is set, otherwise the logged-in Claude Code CLI, which
has no temperature setting, otherwise templates. `MUSIC_GEN_LLM=api|cli|none` fixes one. Use one for a whole study.

**What leaves the computer.** With Claude available: the contact sheets (in step B and again in step D), the numbers, the creator's words and the
instructions. The video file goes only to the local server and is deleted after the analysis. Hum analysis is local.
With `--engine stability`, prompts and the current track or hum also go to Stability AI.

## In the study

- The analysis runs in all three conditions. Switch it on or off for all of them together.
- Save one reviewed analysis per study clip (*Save for this clip*), so every participant gets the same scenes,
  moments and spec. The three demo clips have one each.
- C1 and C2 use it through the first-track suggestions. C3 also uses it for range suggestions and grounding.
- The log keeps the analysis, every suggestion shown, which one was picked and its role, and the text added to each
  edit (`analyze`, `suggest`, `use_suggestion`, `suggest_edit`, `use_edit_suggestion`, `edit.augmented`).

## Known limitations

- **Timing is approximate.** First-track prompts give the order of energy changes, not exact seconds. Placing
  something at an exact time is what the range edit is for.
- **A joined key moment takes the motion peak's time.** In the example Claude saw the jump at 3.7 s, but it was
  joined to the peak at 4.19 s, almost the same time as the landing.
- **Slow but dramatic scenes read calm in motion.** A rolling cloud moves little per frame; only Claude's rating
  lifts it, at 0.3 weight.
- **Small frames.** Contact sheet frames are 256 px on the long edge: actions and faces read, small text and
  far-away details may not. Clips longer than 35 s get a frame less often than every 0.5 s.
- **Image calls.** Steps B and D both send the contact sheets (about 3,500 image tokens each); every range
  suggestion and every range edit with an analysis sends the frames of its range too (about 49 tokens per frame).
- **The motion scale's two ends are a design choice.** 0.002 and 0.10 were set from five clips (cartoon, film,
  phone video). A clip far outside them, such as a static slideshow or a strobing music video, sits at an end.
- **Camera movement counts as motion.** A shaky clip looks more energetic. The `camera` field helps to spot this.
- **One visual beat is assumed.** Without a clear repetition, tempo comes from arousal.
- **A clip that changes mood averages out.** Whole-clip mode and cues come from the clip's mean, so a dark-to-bright
  clip can come out "open" (the *Spring* demo). Range suggestions use the range's own mood and cues.
- **Colour is a weak mood cue.** The formulas come from colour samples, not video, so colour has a small weight.
- **The hum must be one voice.** Chords, noise or very short hums give low confidence. A hum cannot guide a range edit.

## Rule reference

When a rule changes, update its row here. Constants are in `video_features.py` and `hum_features.py`. Numbers
without a source are **design choices** to tune in the pilot.

### A. Signals

| Signal | Exact definition | Basis |
|---|---|---|
| motion | mean absolute difference of consecutive grayscale frames | motion as an arousal cue: Hanjalic & Xu (2005) |
| arousal per second | log(max(motion, 0.002) / 0.002) / log(0.10 / 0.002), clipped to 0..1, cut frames removed, 0.5 s smoothing; the same for every clip | as above; the log scale and its ends (`MOTION_FLOOR`, `MOTION_REF`) are design choices from five clips |
| cut | L1 distance of 8-bin RGB histograms > 0.5 **and** motion > 0.12, at most one per 0.5 s | shot changes as an arousal cue: Hanjalic & Xu (2005) |
| peak | local maximum of arousal ≥ 0.75 on that scale, at least 2 s apart | design choice |
| measurement version | `MEASURE_VERSION`, stored in every analysis; bump it when anything in this table changes | |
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
| mean valence and arousal (clip or range) | playing cues (`CUES`) | quadrant by valence beyond ±0.3 and arousal ≥ 0.5 (`CUE_AROUSAL`) | Eerola, Friberg & Bresin (2013), Table 3; only cues where prediction and result agree. The 0.5 split is a design choice (0.5 = ordinary activity on the step B anchors) |

### Hum

| Measure | Rule | Basis |
|---|---|---|
| tempo | rising loudness every 20 ms, same beat finder as the video, same 0.3 confidence; ×½, ×1 or ×2, closest to the video's tempo | Davis & Agrawala (2018) |
| key | pitch per 40 ms by autocorrelation (80 to 1000 Hz, voiced above 0.6), pitch classes weighted by loudness, matched to 24 key profiles; needs 25 voiced frames and a margin of 0.05 between the best major and best minor key | Krumhansl & Kessler (1982) |

### Where to find it in the code

| Part | File | Functions | Route |
|---|---|---|---|
| A, C | `video_features.py` | `low_level`, `fuse`, `music_spec`, `expressive_cues`, `arc_shape`, `arc_phrase`, `facts_for_range` | `POST /analyze` |
| Figures | `docs/figures/make_energy_figures.py` | draws `energy_pipeline.svg` and `energy_test.svg` from a saved analysis and the test results | |
| B | `server.py` | `describe` | `POST /analyze` |
| D, first track | `server.py` | `write_prompts`, `template_prompt` | `POST /suggest` |
| D, range | `server.py`, `video_features.py` | `suggest_edit`, `augment`, `template_edit_suggestions`, `template_instruction` | `POST /suggest_edit`, `POST /augment` |
| Hum | `hum_features.py` | `hum_features`, `merge_hum` | `POST /analyze_hum`, `POST /spec` |

## References

- Agostinelli, A., Denk, T. I., Borsos, Z., Engel, J., Verzetti, M., Caillon, A., Huang, Q., Jansen, A., Roberts, A., Tagliasacchi, M., Sharifi, M., Zeghidour, N., & Frank, C. (2023). MusicLM: Generating music from text. arXiv:2301.11325.
- Chion, M. (1994). *Audio-vision: Sound on screen* (C. Gorbman, Trans.). Columbia University Press.
- Cohen, A. J. (2001). Music as a source of emotion in film. In P. N. Juslin & J. A. Sloboda (Eds.), *Music and emotion: Theory and research* (pp. 249–272). Oxford University Press.
- Cook, N. (1998). *Analysing musical multimedia*. Oxford University Press.
- Davis, A., & Agrawala, M. (2018). Visual rhythm and beat. *ACM Transactions on Graphics, 37*(4), 122. (SIGGRAPH 2018)
- Di, S., Jiang, Z., Liu, S., Wang, Z., Zhu, L., He, Z., Liu, H., & Yan, S. (2021). Video background music generation with controllable music transformer. *ACM Multimedia 2021*. arXiv:2111.08380.
- Dow, S. P., Glassco, A., Kass, J., Schwarz, M., Schwartz, D. L., & Klemmer, S. R. (2010). Parallel prototyping leads to better design results, more divergence, and increased self-efficacy. *ACM Transactions on Computer-Human Interaction, 17*(4), 18.
- Eerola, T., & Vuoskoski, J. K. (2011). A comparison of the discrete and dimensional models of emotion in music. *Psychology of Music, 39*(1), 18–49.
- Eerola, T., Ferrer, R., & Alluri, V. (2012). Timbre and affect dimensions: Evidence from affect and similarity ratings and acoustic correlates of isolated instrument sounds. *Music Perception, 30*(1), 49–70.
- Eerola, T., Friberg, A., & Bresin, R. (2013). Emotional expression in music: Contribution, linearity, and additivity of primary musical cues. *Frontiers in Psychology, 4*, 487.
- Gabrielsson, A., & Lindström, E. (2010). The role of structure in the musical expression of emotions. In P. N. Juslin & J. A. Sloboda (Eds.), *Handbook of music and emotion* (pp. 367–400). Oxford University Press.
- Hanjalic, A., & Xu, L.-Q. (2005). Affective video content representation and modeling. *IEEE Transactions on Multimedia, 7*(1), 143–154.
- Hevner, K. (1936). Experimental studies of the elements of expression in music. *American Journal of Psychology, 48*(2), 246–268.
- Hu, X., & Downie, J. S. (2007). Exploring mood metadata: Relationships with genre, artist and usage metadata. *Proceedings of ISMIR 2007*, 67–72.
- Husain, G., Thompson, W. F., & Schellenberg, E. G. (2002). Effects of musical tempo and mode on arousal, mood, and spatial abilities. *Music Perception, 20*(2), 151–171.
- Juslin, P. N., & Laukka, P. (2003). Communication of emotions in vocal expression and music performance: Different channels, same code? *Psychological Bulletin, 129*(5), 770–814.
- Kang, J., Poria, S., & Herremans, D. (2024). Video2Music: Suitable music generation from videos using an Affective Multimodal Transformer model. *Expert Systems with Applications, 249*, 123640.
- Krumhansl, C. L., & Kessler, E. J. (1982). Tracing the dynamic changes in perceived tonal organization in a spatial representation of musical keys. *Psychological Review, 89*(4), 334–368.
- Li, J., Xu, T., Chen, X., Yao, X., & Liu, S. (2024). Mozart's Touch: A lightweight multi-modal music generation framework based on pre-trained large models. arXiv:2405.02801.
- Lipscomb, S. D., & Kendall, R. A. (1994). Perceptual judgment of the relationship between musical and visual components in film. *Psychomusicology, 13*, 60–98. (Some records date this 1996.)
- Liu, V., & Chilton, L. B. (2022). Design guidelines for prompt engineering text-to-image generative models. *Proceedings of CHI 2022*. doi:10.1145/3491102.3501825.
- Lu, P., Xu, X., Kang, C., Yu, B., Xing, C., Tan, X., & Bian, J. (2023). MuseCoco: Generating symbolic music from text. arXiv:2306.00110.
- Marks, J., Andalman, B., Beardsley, P. A., Freeman, W., Gibson, S., Hodgins, J., Kang, T., Mirtich, B., Pfister, H., Ruml, W., Ryall, K., Seims, J., & Shieber, S. (1997). Design Galleries: A general approach to setting parameters for computer graphics and animation. *SIGGRAPH 1997*, 389–400.
- Rentfrow, P. J., Goldberg, L. R., & Levitin, D. J. (2011). The structure of musical preferences: A five-factor model. *Journal of Personality and Social Psychology, 100*(6), 1139–1157.
- Russell, J. A. (1980). A circumplex model of affect. *Journal of Personality and Social Psychology, 39*(6), 1161–1178.
- Schubert, E. (2004). Modeling perceived emotion with continuous musical features. *Music Perception, 21*(4), 561–585.
- Valdez, P., & Mehrabian, A. (1994). Effects of color on emotions. *Journal of Experimental Psychology: General, 123*(4), 394–409.
