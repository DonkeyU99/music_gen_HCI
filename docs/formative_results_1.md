# Formative study 1: what we found and what changed

This page reads the results of the first formative study against the project's goals. It lists the small set of
changes on the branch `formative-adaptation`, the follow-up listening checks, and four points to discuss.

**Sources.** All numbers are cited from two PDFs that the team shares outside the repo:

- **[R]** *형성 연구 결과 1차.pdf* (results of formative study 1, 7 pages). It was run remotely on 2026-12-04 and
  12-05 with 8 participants: the researchers put 4 in a "music knowledge" group and 4 in a "no music knowledge"
  group [R p1]. In part 1, people had 10 minutes to make music with the C3 editor and then filled in a
  questionnaire. Odd participant numbers got the bike clip and even numbers the capybara clip [R p2]. Part 2 was
  a listening test of the energy wordings A, B and C [R p5].
- **[S]** *HCI_slides (1).pdf* (project proposal, 24 slides): the research question, design goals, conditions
  and measures.

"Musicians" and "non-musicians" below mean the researchers' groups in [R], unless a section says otherwise.

## 1. What the study found

| # | Finding | Evidence |
|---|---|---|
| 1 | Picking a range was easy, but the edited range did not do what was asked. | "Easy to pick the range" 6.9 of 7, "the range changed the way I wanted" 3.3 (musicians 1.8, non-musicians 4.8) [R p1, p3]. People asked for things the model cannot do: a new tempo or key, mixing ("120 Hz boost"), sound effects, silence, screams, music on every footstep. P23 and P26 repeated a similar request on the same range 2 to 5 times [R p1]. |
| 2 | Musicians edited the whole track; non-musicians edited short ranges. | Musicians: 5 of 14 edits changed 85% or more of the track, and they changed 71% of the track on average. Non-musicians: all 17 edits were range edits, 22% on average [R p1, table p2]. |
| 3 | Writing the feeling first helped non-musicians more, but the suggestions only partly fit the video. | "Feeling first, then suggestions helped": 6.3 for non-musicians vs 4.0 for musicians (3 and 4 answers). "The suggested prompt fit the video": 4.4 [R p1, p3]. P24 wrote three time spans and got one theme [R p4]. P26 skipped the suggestions because they were in English [R p5]. |
| 4 | The tool was easy to use, but people were not satisfied with the music. | SUS 78.4 (the usual average is 68), but "I like the final music" 3.4 and "I could change it the way I wanted" 3.4 [R p1, p2–p4]. The researchers' reading: generation, not the UI, is the bottleneck [R p1]. |
| 5 | Wording A (every energy change in order) was worst; B and C tied. | Mood fit: Friedman χ²(2) = 9.25, p = .010, W = .58. Post hoc tests: B > A (p = .031), C > A (p = .023), B vs C p = .64. For flow there was no significant difference (χ²(2) = 4.84, p = .089) [R p6]. Non-musicians picked a C track as their best track 8 times out of 12, and an A track never [R p6]. |
| 6 | The comic clip scored low with every wording. | The flying squirrel clip got a mean flow of 2.2 (A 1.9, B 2.3, C 2.4). People asked for a "comedic big band" and for reactions like sound effects [R p2, p6]. |
| 7 | People preferred editing a range to regenerating everything. | 5 people preferred range edits, 2 wanted both and 1 wanted to regenerate the whole track [R p6]. P24: "just adding a 'ching' can make an impact"; P90 (wanted the whole track): fixing the seams of a changed part is tiring [R p6–p7]. |
| 8 | Smaller UI problems. | "Compare" helped musicians little (3.0, 1 answer) and non-musicians a lot (6.0) [R p3]. P23 wanted v1 and v2 side by side; P24 saw *How much to change* too late; "How it comes in" was the least clear slider (4.9) [R p3, p5]. P21's playhead stopped after v2 and they heard nothing; the logs show playback events and no server error, so the cause is probably the browser [R p5]. |

## 2. How much the results depend on P24's group

P24 had 4+ years of instrument training, does not know AI music tools and edits video at most once a month [R p2].
P24 was still put in the "no music knowledge" group. The PDF does not state the grouping rule ("the groups are
the researchers' classification", [R p2]). The proposal's own criterion is different: "non-musicians only, with
limited composing, arranging, or music production experience" [S p19]. Under it, instrument training alone does
not make someone a musician, so P24 could fall in either group. Recomputing with P24 in the musician group gives:

| Claim | As reported (P24 = non-musician) | With P24 = musician | Does it hold? |
|---|---|---|---|
| SUS by group [R p3] | 81.3 vs 75.6 | 78.5 vs 78.3 | **No.** The gap disappears. |
| Edits by group [R p2] | musicians 14 edits (5 whole), 71% changed; non-musicians 17 edits (0 whole), 22% | musicians 17 edits (5 whole), 62%; non-musicians 14 edits (0 whole), 21% | **Partly.** Non-musicians still only edit ranges. But all 5 whole-track edits came from 3 people (P90, P11, P21), and the musician group now also has two range-only editors (P14, P24). The strategy differs by person more than by group. |
| "The range changed the way I wanted" [R p3] | 1.8 vs 4.8 | P24's own rating is not in the PDF. Any rating from 1 to 7 gives musicians 1.6–2.8 and non-musicians 4.0–6.0 | **Yes**, whatever P24 answered. |
| "Feeling first helped" [R p3] | 4.0 vs 6.3 (4 and 3 answers) | If P24 answered, only 2 non-musician answers are left | **Too few answers either way.** |
| Part 2 by group: non-musicians picked C 8 of 12 times, and their ratings rose from A to B to C [R p5–p6] | as reported | P24's three picks are not in the PDF: the non-musicians' C share would lie between 5 of 9 and 8 of 9 | **Needs the raw session files** (the researcher export) to recompute. The overall result (A < B, C) does not depend on the groups. |

What this means for the main study. The main study recruits only non-musicians [S p19]. If the proposal's
criterion is applied, this study has 3 or 4 people from that population: P22, P23, P26, and P24 depending on how
the criterion is read. Before the main study:

- Write the criterion as a screening question: years of composing, arranging or production. Record instrument
  training separately.
- Classify P24 with that question before reporting any group difference.

## 3. Is this still what we want? (checked against the proposal)

| Proposal | What the results say | What this branch does |
|---|---|---|
| **RQ**: can a timeline-based iterative editing interface help non-musician creators make music that fits their video and its key moments, and feel more able to steer it, than naive prompting [S p5] | Supported in part. Non-musicians used range edits only and liked the editor (findings 2, 7). Steering was the weak point: 3.3 and 3.4 [R p1]. | Aims at steering. It says up front what the model cannot do, and when a request is repeated on the same part it suggests raising *How much to change*. |
| **G1** the creator supplies the seed (video plus words) [S p6] | Writing the feeling first helped non-musicians (6.3), but Korean input was lost: P26 skipped the suggestions because they were in English, and P14 typed in Korean. | Korean is translated to English before it reaches the music model. |
| **G2** adjust, don't regenerate: select a range and only that part changes [S p6] | Most people preferred range edits (5 of 8). Tempo and key requests do not fit a range edit. | C3 stays range-only. Tempo and key requests get an explanation and an alternative within the range. |
| **G3** make the choice visible: which range changed, what changed, why, revertible [S p6] | "Compare" helped non-musicians (6.0). People wanted to compare versions side by side and to see the slider before typing. | Compare switches at the same moment. *How much to change* comes first. Every turn can be rated ("Did it do what you asked?"). |
| **Conditions**: main comparison C2 vs C3; same model, initial input and playback; C2 and C3 share the version review controls [S p17–p18] | Only C3 was used in this study, so it says nothing yet about C2 vs C3. | The warnings apply to the words of every condition. The rating and Compare apply to C2 and C3 alike. |
| **Measures**: fit to video, music quality, satisfaction and control, revision process from the edit history [S p22]; trace each revision against the requested change [S p23] | The edits' compliance was the weak point. | The log now has a per-turn rating (`edit_rating`), the request check (`request_check`, `check`), and repeated requests (`repeatOf`). |

**Conclusion.** The results support the premise: people want to change a part, not everything. They also show
that it fails when the edit does not do what was asked. This branch targets that without changing what each
condition can do.

## 4. What this branch changes

| Finding | Change | Where |
|---|---|---|
| 1: requests the model cannot do [R p1, p7] | While the creator types, rules (Korean and English, no model call) mark requests the model **cannot do**, each with something it can do instead: a voice or scream, sound effects, music on every step, silence, and mixing such as a 120 Hz boost or volume. They also mark requests that belong to the **whole track** (tempo, key) and explain that a range keeps them so its edges join. In C3 this happens under the range's words; in every condition, under the seed's words. | `edit_requests.py` (`classify`); `POST /classify_edit`; page: `checkText`, `renderReq`, `renderSeedReq` |
| 1: edits that did not change enough, repeats (P23, P26) | When the same request comes again on the same part, a line under the words says so and, while *How much to change* is below 80%, suggests raising it. It counts as "the same request" when an earlier model edit on the way to this version covers more than half of the shorter range, and when at least half of the shorter request's own words appear in the other. Filler and generic words ("more", "fit", "잘", "어울리게", "하기") do not count. The default stays 50%: the creator decides. Every C3 edit and C2 retake can also be rated 1–5 ("Did it do what you asked?") for the analysis. | page: `repeats`, `similar`, `renderReq`, `rateRow` |
| 1: contradictory edit prompts (found in the follow-up) | An edit prompt was `<instruction>. In the style of: <the whole v1 prompt>`, energy, times and scene included: "loud horns ... soft dynamics ... from 16 s". The grounding step (`/augment`) now also returns `style`: the seed's genre, instruments, tempo and key only, with nothing that contradicts the request. A rule-based version is used without a model. | `server.edit_style`, `augment`; page: `serverBackend.edit` |
| 3, 5: Korean (P14, P26) | Korean reaches the music model in English: translated by the language model (cached), or by a small glossary without one. This covers scripts, range words and every prompt sent to `/generate`, `/edit` and `/hum`. | `server.to_english`, `ENGLISH`; `edit_requests.gloss` |
| 8: slider order and name (P24) | *How much to change* comes before the words. "How it comes in" (4.9, the least clear slider) is now "Edges: how the new part joins the music around it" (Smooth join ↔ Sharp switch). | `index.html` edit card |
| 8: compare (P23) | While one version plays, *Compare* switches to the other at the same moment. | page: `listen` |
| 8: silent playback (P21) | If the audio clock stops for 1.5 s while playing, the page starts a new AudioContext at the same position. After three failures it stops and says so. | page: `watchdog` |

New log events: `request_check`, `use_instead`, `edit_rating`, `compare_switch`, `audio_stall`, `audio_state`. On `edit`: `style`, `check`, `repeatOf`. Exported versions carry
`rating`. Nothing was renamed or removed. Tests: `tests/test_formative_1.py`.

## 5. Follow-up checks, and what was left out

After the study we tried more changes on the branch `feat/formative-1-fixes` (local, not pushed). One researcher
(Jian) rated the tracks blind from 1 to 5. These are checks of the material, not study data. Files:
`/home/jian/ckpt/ai618/formative-1-fixes/`.

**Takes vary more than methods.** On the forest clip, eight tracks were mixed on one blind page. Four were the
originals from the 12-02 listening check, which had scored 5, 5, 1 and 1. Four were new takes, made the same day
from exactly the prompt of an original that had scored 5.

| Tracks | Score on 12-02 | Score now (blind) |
|---|---|---|
| Original B2, C1 | 5, 5 | 5, 4 |
| Original C2, B1 | 1, 1 | 2, 2 |
| Same prompt as C1, new takes (4) | – | 1, 1, 1, 1 |

The rater is consistent, and so are the code and the audio's measured properties. What differs is the take: one
prompt gives a 5 or a 1, and good takes are rare. Comparisons with two takes per method show a direction at most.

**C3 helps where whole-track generation fails.** The flying squirrel clip has six events in 25 s. Every
whole-track method scored 1–2: one generation, parts cut at the scene changes, parts cut at events with one
ensemble. Starting from a first take whose beginning fit, two C3 range edits after the fall scored **5 and 4**.
These used the current edit method (audio-to-audio from the original) at the strongest setting. Making the range
fresh and splicing it in scored 2 and 2. This supports the premise on the hardest clip, and it is why this branch
keeps the edit method and suggests a stronger setting when a request is repeated.

**Left out of this branch** (on `feat/formative-1-fixes` if wanted later):

- **Energy wording C in the first-track prompt** (finding 5). Its "main shape" merged away changes at key moments.
  On the forest clip it gave "soft from 0 s to 19 s" and dropped the cliff reveal at 12 s. Fixed there, not
  checked enough.
- **Cartoon scoring for comic clips** (finding 6): no better on the squirrel clip.
- **Parts generated separately for a feeling written per time span** (P24): costs one generation per part. The
  squirrel versions scored 1–2.
- **Exact edits made by the page without the model** (silence, fades, gain, bass boost, one hit). This is
  decision 2 below.
- **Frame-level event detection for the vision model.** It catches events shorter than a second, such as the
  squirrel's crash into a branch at 3.0 s. It is a bigger change to the analysis, and the demo analyses would have
  to be saved again.

## 6. Points to discuss

1. **Luck in every take: should each request give two takes to pick from?** The same prompt gave a 5 and a 1
   (section 5). Each participant makes their own first take, so part of every result is luck: the first take and
   every edit. Two takes per Generate and per edit, with the participant picking one, would cut that roughly in
   half, at twice the credits. It has to be the same in C1–C3; for C1 it means "describe once, pick one of two".
   Example: on the forest clip, one of four takes of the same prompt would likely have been worth keeping.
2. **What to do with requests the model cannot do: warn, or also do them exactly?** Silence, a 120 Hz boost, a
   fade or one "ching" are plain audio operations [R p1, p7]. This branch only warns. The page could also do them
   exactly on the selected range, with no model and no credits. The proposal lists "local audio edits" as one of
   our capabilities [S p7], but it makes C3 stronger in a way that is not the model. Example: P24 said just adding
   a "ching" can make an impact [R p6–p7]. If we add exact edits, log them apart from model edits.
3. **Keyword chips chosen per clip.** The quick-word chips are the same for every clip: "playful, calm, bouncy, warm,
   tense, dreamy, cinematic" for the feeling, and "lift it up, build up, calmer, brighter…" for a range. "The
   suggested prompt fit the video" scored only 4.4 [R p3], and P26 skipped the suggestions because of the English
   [R p5]. The best track in the follow-up came from a short prompt with concrete instruments ("cinematic chamber
   ensemble with felt piano, cello, strings, flute"). Chips could come from the clip's analysis (mood tags, scenes,
   key moments), shown in Korean and sent in English. Examples:
   - forest clip: "신비로운", "웅장한 오케스트라", "새벽처럼 밝아지게", "호른", "팀파니"
   - squirrel clip: "슬랩스틱", "피치카토", "튜바"
   - a range around a key moment: "지팡이 순간에 호른", "구름이 덮칠 때 고조"
   *Update:* chips now come from the clip's summary (seed) and from the selected range (edit), by rules on the
   local server (`clip_chips`, `range_chips`, `POST /chips`), when the creator asks (*Suggest keywords from my
   clip*, *Suggest new keywords from the timeline*); until then the fixed chips show. They are in English; Korean labels are still open.
4. **Who counts as a non-musician (P24)?** The proposal recruits people with "limited composing, arranging, or
   music production experience" [S p19]. The study grouped P24, who has 4+ years of instrument training, as
   having no music knowledge. Moving P24 changes the SUS gap from 81.3 vs 75.6 to 78.5 vs 78.3 (section 2). Before
   recruiting, write the criterion as a screening question (years of composing, arranging or production; record
   instrument training separately) and apply it to P24.

## 7. Limits of this reading

- Only 8 people took part, and the numbers come from the PDF, not from the raw sessions. Group comparisons in
  part 2 need the session files.
- The request check matches keywords. It will miss rephrasings and can misfire; its decisions are logged
  (`request_check`) so that misses can be counted.
- The page changes were checked by syntax, by tests of their logic and by server tests. They have not yet been
  clicked through in every browser.
