# CHAR-TRAIN-WALKTHROUGH: a stepped, coached character training workflow (design)

Status: open

Design of 2026-12-22, written from `origin/main` `7b8ec7091`. Nothing here is built and no GPU run is authorized by it.
It builds on [CHAR-TRAIN](CHAR-TRAIN_character_training_in_the_app.md) (record, step runs, six steps, packages 2A to 7) and
does not replace it. CHAR-TRAIN says what each step stores and runs. This paper says how the owner is led through the steps.
Amended 2026-12-26 by [CHAR-STILLS-EDIT-FIRST](CHAR-STILLS-EDIT-FIRST_design.md): stills come from the edit model first
(steps 4, 5 and 8). Steps 1 to 5 are built since this was written (CTW-1 to -3, CHAR-TRAIN-3B).

## 0. Summary

1. Training becomes a walkthrough: one screen per step, one clear next action, and a coach card that says what good looks like.
2. It starts with "What are you training?". Character is built in full. Face only, outfit, setting and style are sketched.
3. The walkthrough is a new face on the six steps that exist. Same record, same step runs, same queue, same To Rate.
4. Every step has a gate shown as a checklist ("38 of 50 kept"). A gate warns; it blocks only for missing files or confirmations.
5. The face score sorts and flags. It never passes or fails a picture. The owner's keep or reject decides.
6. After training, a test sitting asks "what is wrong?". Each answer maps to one recommended fix, and the fix is one tap.
7. PC and phone show the same steps, text and gates, from one table in `src/`. Rating is always in To Rate.
8. First package: the coach itself (text, checklist, next action, type and focus) on both screens. No GPU, no new jobs.

## 1. What exists today

| Owner's idea | State | Where |
|---|---|---|
| Choose the LoRA type | Lacks. A LoRA has a kind `stills` or `video` only | `src/generation_profiles/characters.py:45` |
| Choose parts (face, body, hands) | Half. Data-set groups and weights are designed, not built | CHAR-TRAIN section 5, decision 9 |
| Character record, trigger word, confirmations | Has | `src/generation_profiles/characters.py:101`, `:192` |
| Choose reference pictures | Half. PC only, from files; up to 8 | `src/gui/character_dialog.py:119`, `characters.py:42` |
| Make a reference picture in the flow | Lacks | - |
| Guidance on a good reference picture | Lacks. Steps show a state word only | `src/gui/views/character_training_frame.py:38`, `:51` |
| Six steps with stored runs, repeat, state after restart | Has | `src/characters/step_runs.py:63`, `:157`, `:349` |
| The steps on the PC tab | Has, list only. Five steps say "not available yet" | `character_training_frame.py:255` |
| The steps on the phone | Has, read only | `src/app/phone_control/characters.py:75`, `static/features/characters/feature.js:28` |
| Variations that keep the face | Half. Qwen and Klein edit graphs are tools, not app jobs. Rated 19 Dec: Klein 7 of 8, Qwen 6 of 8 "same person" | `tools/qualification/ident_screen/graphs.py`, `tools/qualification/qwen_edit_graph.py` |
| Face reference on SDXL (FaceID, weight 0.8) | Has, in pack runs | `src/conditioning/identity_unit.py:33`, `src/app/phone_control/refpack.py:120` |
| Pose set, img2img, masked edit, Klein edit of a picture | Has, each on its own screen | `src/app/phone_control/pose_set.py`, `src/pipeline/klein_edit_reprocess.py:53` |
| Plan of what pictures to make (mix, outfits, angles) | Has in `src/`, not wired to a step | `src/characters/dataset/plan.py:16`, `:180` |
| Sort and cull by face size and balance | Has in `src/`, not wired | `src/characters/dataset/cull.py:36`, `:85`, `:111` |
| Similarity (face score) | Half. A tool in Forge's environment; `src/` only holds its names | `tools/qualification/ident_score/score.py:232`, `src/characters/dataset/faces.py` |
| Queue and submit the jobs | Has (the normal path). No character step queues anything yet | `AGENTS.md` section 2 |
| Rate, keep or reject | Has. Rating sittings with kinds and a per-item checklist | `src/video/video_eval_rating_task.py:44`, `:236`, `:430` |
| Threshold reached, then export the set | Half. Export and verify exist, no gate, no step | `src/characters/dataset/export.py:37`, `:103` |
| Train | Lacks in the app. Old path cannot train | `src/training/character_embedder.py:209`, `:287` |
| Stills LoRA proven | Yes: LORA-ID-06 passed its gate on 21 Dec | `docs/roadmap/ROADMAP.md:462` |
| Video LoRA proven | No: LORA-ID-07 gave no gain on 21 Dec | `docs/roadmap/ROADMAP.md:463` |
| Test, diagnose, recommend a fix | Lacks | - |
| Keep the LoRA in the face pass | Has (opt-in) | `src/pipeline/adetailer_character_lora.py` |
| Register and use the LoRA | Half. Old registry replaces by name; record has a list | `src/training/lora_manager.py:56`, `characters.py:82` |

Open roadmap rows this touches: CHAR-TRAIN-3B, -4, -5, -6, -7, REFPACK-FACE-SCREEN, IDENT-SCREEN-VRAM-PROBE, CHAR-VIEWS-1 to
-4 and -SCENE (waiting on the owner), LORA-BASE-MODEL-CHECKPOINTS, V64-LORA-LIBRARY, DOC-CHAR-TRAIN-STATUS.

## 2. Rules kept

- All CHAR-TRAIN section 1 rules hold: AI-generated adults only, never a real person, both confirmed before any step past set-up.
- One execution path: `Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr -> Handler ->
  Artifacts/History`. The walkthrough only captures intent and shows state. No second queue, runner or history.
- Warn, don't block (N1). A gate that is not met shows a warning and what it costs. Real blocks stay: confirmations, missing or
  changed files, a trainer that is not installed, the GPU in use by something the app did not start.
- The face score is a flag and a sort order. It never keeps or rejects.
- Anything the owner must look at or rate goes to the phone's To Rate. The PC shows the same sitting in Review.
- No PC-only step. A package that adds an action adds it on both screens.

## 3. The workflow

Eight screens over the six stored steps. The stored step is in brackets.

### Step 1. What are you training? (`set_up`)

- **Decide:** type. Character (full). Face only, Outfit, Setting, Style show "later" with one line on what each is for.
- **Decide:** focus for a character: Face (always on), Body, Hands. Feet and other anatomy are an add-on group, off at first.
- **Decide:** use. Pictures (SDXL stills LoRA: proven) or Clips (Wan video LoRA: warned, "the last trial gave no gain").
- **Coach:** "A character LoRA teaches one person: face first, then body. Start with face and body. Add hands later only if
  the test shows hand problems. One LoRA with more pictures of a weak part works better than several small LoRAs."
- **App does:** stores `lora_type`, `focus` and `use` on the record. Focus sets the data-set groups and their shares in step 4.
- **Gate:** a type is chosen.

### Step 2. The character and its reference picture (`set_up`)

- **Decide:** name, trigger word, `woman` or `man`, the two confirmations. Then the reference pictures, from three sources:
  **Choose** from kept pictures, **Upload** from the phone (PHONE-UPLOAD), or **Make one** (a normal pack run of 8, then choose).
- **Coach, "A good reference picture":**
  - One person. Face to the camera, or turned a little. Eyes open, neutral or light smile.
  - Sharp, even light. No hard shadow across the face. No sunglasses, hands or hair over the face.
  - The face is at least 300 pixels wide. Head and shoulders is best; add one waist-up and one full-body if Body is on.
  - Plain clothes and a plain background. What is in the picture can leak into the LoRA.
  - 3 pictures are better than 1. They must clearly be the same person.
- **App does:** copies the pictures to the character (exists). Checks each one: size, one face found, face width, head angle.
  Shows a tick or a plain reason ("face is 180 pixels wide: too small"). Checks warn; the owner may keep the picture.
- **Gate:** both confirmations (block). At least 1 front reference (warn below 3). At most 8.
- **Problems:** no face found -> choose another or crop closer. Pictures score as different people -> "these two look unlike
  the rest", with Remove.

### Step 3. Angles: the reference sheet (`reference_sheet`)

- **Decide:** approve or reject each angle picture.
- **Coach:** "The LoRA needs the face from several sides. We turn the head and keep the person. Keep only pictures where you
  would say 'same person' at once. Reject a nice picture of a different face."
- **App does:** queues edit jobs from the best front reference: front, three-quarter left and right, side left and right,
  slightly up and down; 2 tries each (14 jobs). Tool: the Klein edit (7 of 8 "same person"); Qwen edit as "Try the other
  editor". Finished pictures go to To Rate as one sitting, sorted by face score. Side views are not sorted: no usable score.
- **Gate:** 6 approved, with at least one three-quarter each side and one side view (warn).
- **Problems:** an angle has no approved picture -> "Make 4 more of the left side". All rejected -> switch editor, or go back
  and pick a better front reference.
- Approved angles are stored as the character's views, so CHAR-VIEWS-1 needs no second approval flow (question 7).

### Step 4. Variations: make the training pictures (`training_stills`, state `running`)

- **Decide:** how many (default: 100 made for 50 kept), and review the plan: a small table of framing x angle x outfit x
  setting x light. The owner may switch rows off or edit the outfit and setting lists.
- **Coach:** "The LoRA learns what stays the same. Keep the person the same and change everything else: clothes, place, light,
  expression, distance. If every picture has the same outfit, the outfit becomes part of the character."
- **App does:** `build_plan` makes the list (20% close-up, 35% waist-up, 45% body; focus shifts the shares; Hands adds a hands
  group). Each row is an ordinary queue job. The tool is chosen per row and shown:

| Change wanted | Tool | Why |
|---|---|---|
| New outfit, setting or light, same face | Klein edit from an approved angle | Best rated at keeping the person |
| New head angle or pose | Klein edit from the approved angle nearest to it; Qwen edit as the second try | No SDXL picture enters the set |
| Small change (expression, crop) | Klein edit | The same route for every picture |
| Face too small in a body shot | Three-quarter length instead of full length | A face pass without the LoRA pulls to the checkpoint's face |
| Hands | Hand close-ups by Klein edit; reject wrong fingers | The LoRA learns wrong fingers too |

- Jobs are queued in batches of 25, so rating stays short and a bad plan is seen early.
- **Gate:** all jobs of the batch ended. Failed jobs are listed with the queue's own reason and a Retry.

### Step 5. Rate: keep or reject (`training_stills`, state `waiting_for_owner`)

- **Decide:** Keep or Reject per picture, in To Rate. Optional reason chips: face off, bad hands, blurry, odd body, duplicate.
- **Coach:** "Keep: clearly the same person, sharp, right number of fingers. Reject when in doubt. 50 good pictures beat 80
  mixed ones."
- **App does:** sorts by face score, flags outliers ("scores far below your other keeps: look again"), counts keeps per
  group, and after each sitting says what is missing: "Need 6 more body shots and 4 more side views". **Make the missing
  ones** queues exactly those rows (back to step 4). Reject reasons steer the next batch: many "face off" in body shots ->
  the next body rows are three-quarter length.
- **Gate (the threshold):** 50 kept (40 train, 10 held out) and the mix within 5 points (`balance_problems`). Train early is
  allowed from 25 kept, with a warning. At the gate the app exports the set with captions and verifies it.
- **Problems:** fewer than 30% kept after two batches -> "The reference may be the problem", with links to steps 2 and 3.

### Step 6. Clips (`training_clips`, only when use is Clips)

Sketch only: short clips from kept stills, keep or reject in To Rate, gate by count. The owner keeps clips in the
walkthrough beside pictures (decision 3, 23 Dec). The coach says what is known: the first Wan LoRA changed a clip by only 1
to 2.5% of the pixel range (LORA-ID-07, measured 23 Dec), so the clip trainer takes its settings from WAN-LORA-RETRAIN.

### Step 7. Train (`training`)

- **Decide:** the base model family (shown from the checkpoint; a mismatch warns, see LORA-BASE-MODEL-CHECKPOINTS), and a
  preset: Standard (recommended), Gentle (fewer steps), Strong (more steps). No free-text command.
- **Coach:** "Training takes about N minutes and uses the whole GPU. The queue is paused and continues after. It saves
  several checkpoints. You pick the best one next; the last one is often not the best."
- **App does:** one queue job that runs alone (CHAR-TRAIN decision 5), with progress, cancel and checkpoints. Resumes the
  queue when it ends or fails.
- **Gate:** the job ended and at least 2 checkpoints exist.
- **Problems:** out of memory -> the Gentle preset or lower resolution, stated on the card. Trainer missing -> a block with
  the install note.

### Step 8. Test, fix and use (`test_and_use`)

- **App does:** renders a test grid: 4 checkpoints x 3 strengths (0.6, 0.8, 1.0) x 4 held-out prompts (close-up, body,
  new outfit, new setting), plus one row without the LoRA. All ordinary queue jobs. Then the pick meets the edit model on
  6 new prompts, blind (CHAR-STILLS-EDIT-FIRST section 5).
- **Decide:** in To Rate, blind: pick the best column per prompt. Then one checklist: "What is still wrong?"
- **Coach:** "Pick the one that is the same person and still follows the prompt. A LoRA that only repeats the training
  pictures is trained too far."
- **The fix table.** Each checklist line gives one recommended fix with a button:

| What you see | Likely cause | Recommended fix |
|---|---|---|
| Not the same person at any strength | Trained too little, or too few close-ups | Train longer (Strong); add 10 close-ups |
| Right only at strength 1.0 or more | Trained too little | Pick a later checkpoint; else Strong |
| Stiff, same pose, ignores the prompt | Trained too far | Earlier checkpoint; strength 0.6 to 0.7 |
| Burned colours, harsh skin | Trained too far | Earlier checkpoint; else Gentle |
| The same outfit or background keeps showing | Too little variety; captions miss it | Add 10 pictures with other outfits; lower strength |
| Good close up, wrong at a distance | Face too small in body shots | Turn on "keep LoRA in the face pass"; add three-quarter length body shots |
| Hands wrong | Wrong fingers in the set, or no hand pictures | Remove flagged pictures; add a hands group of 10 |
| Body shape drifts | Too few body shots, vague build phrase | Add body shots; fix the build phrase |
| Side view wrong | Too few side views | Add 8 side views |
| A few test faces differ a lot | Outliers in the set | Show the 5 lowest-scoring keeps; drop and retrain |
| Fine on one checkpoint, wrong on others | Base model differs | Use with the trained family only; or retrain on that family |

- A fix that needs pictures opens step 4 with only those rows. A fix that needs training opens step 7 with the preset set.
  Each round is a new step run and a new LoRA version; the earlier one stays (CHAR-TRAIN decision 9).
- **Gate to use:** the owner chose a checkpoint and a strength. The app registers the LoRA on the character with that
  strength, puts the file where the backend loads it, and offers it in packs and in the face pass.
- The card then shows "Version 2, strength 0.8, 3 problems fixed, 1 open" and **Improve again**.

### Other types (sketch)

| Type | Differs from character |
|---|---|
| Face only | Same flow; close-up and waist-up groups only; about 30 kept; no Body or Hands focus |
| Outfit | Reference is the garment. Variations change the wearer, pose and setting and keep the outfit. No face score; similarity is the owner's eye. Captions name the wearer, not the outfit |
| Setting | Reference is a place. Variations change the time of day, weather and camera, with no people. Test: put a character in it |
| Style | 30 to 100 pictures in one style with varied subjects. No single reference; choose from kept pictures. Test: a new subject in that style |

Each needs its own plan presets and coach text. The shell, gates, rating and training steps are shared.

## 4. How it fits the code

- **One coach table.** New `src/characters/coaching.py`: for each step, the coach text, the checklist lines and the fix
  table, as data. The PC tab and the phone section both read it, so the words cannot drift apart.
- **Gates as data.** `gate(character, step, run) -> [{label, have, need, ok, blocks}]`, pure, tested. Screens only draw it.
- **Next action.** `next_action(character, views)` returns one action id and label. Both screens show it as the main button.
- **Record fields** (new revision each change): `lora_type`, `focus`, `use`. Old records read as character, face and body, stills.
- **Step runs** unchanged. Steps 4 and 5 are one run of `training_stills`: `running` while jobs render, `waiting_for_owner`
  while a sitting is open. A top-up batch adds job ids to the same run; a fix round is a new run.
- **Phone contract.** `steps` stays at six. Each step gains `coach` (text), `gate` (list) and `action` (one). A character gains
  `next`. The first package keeps the section read only apart from choosing type and focus.
- **Rating.** `register_rating_task` with the existing kinds: `choice` for keep or reject and for the blind pick, its
  per-item checklist for reasons and for "what is still wrong". Answers update the step run by one hook (CHAR-TRAIN 10).
- **Face score in the app** is REFPACK-FACE-SCREEN. Until it lands, pictures are unsorted and the outlier flag is absent;
  nothing else waits for it.

## 5. Screens

### PC: the Character Training tab

```text
Characters      | Character A                         Version 1 in work
----------------| (1 Type)-(2 Reference)-(3 Angles)-[4 Pictures]-(5 Rate)-(7 Train)-(8 Test)
+ New           |
> Character A   | Step 4 of 8: Make the training pictures
  Character B   | +-- Coach ---------------------------------------------+
                | | Keep the person the same and change everything else: |
  Show archived | | clothes, place, light, expression, distance.         |
                | +------------------------------------------------------+
                | Plan: 100 pictures -> keep 50     Tool: Klein edit
                |   close-up 20   waist-up 35   body 45   [Edit plan]
                | Gate:  [x] 8 references   [x] 6 angles   [ ] batch 2 of 4 running (19/25)
                |
                | [ Queue next batch ]     [Open queue]   [Back]
```

The bar at the top shows all steps; done steps are clickable. One main button, the next action. Step 5 shows
**Open in Review** and the same counts the phone shows.

### Phone: Characters

```text
Characters                       Character A   (step 5 of 8)
 Character A  Rate 25 pictures > ------------------------------
 Character B  Choose a reference  Rate: keep or reject
 + New character                  Keep: same person, sharp,
                                  right fingers. Reject when
                                  in doubt.
                                  Kept 38 of 50
                                   close-up  10/10  ok
                                   waist-up  14/17
                                   body      14/23
                                  [ Rate 25 pictures ]   -> To Rate
                                  [ Make the missing 12 ]
                                  Steps  1 2 3 4 (5) 7 8
```

Step by step, both screens carry the same parts: coach card, inputs, gate checklist, one main button.

| Step | PC | Phone |
|---|---|---|
| 1 Type | Five tiles (four say "later"); focus ticks; use | The same as a list with ticks |
| 2 Reference | Fields; picture row with tick or reason; Choose, Upload, Make one | The same; Choose opens kept pictures, Upload uses the phone's upload |
| 3 Angles | Angle grid with approved counts; Queue; Open in Review | Angle list with counts; Queue; Rate in To Rate |
| 4 Pictures | Plan table, tool, batch progress | Plan as short lines; Queue next batch; progress |
| 5 Rate | Counts per group, missing list; Open in Review | Counts, missing list; Rate in To Rate |
| 7 Train | Preset, time estimate, progress, Cancel | The same; progress as one line |
| 8 Test | Grid result, chosen checkpoint and strength, fix cards | Blind pick and checklist in To Rate; fix cards with one button each |

To Rate shows each sitting with the character's name and step ("Character A: training pictures, batch 2"). The Characters
row on the phone shows the next action as its state line, so the owner sees what waits without opening it.

## 6. Build order

Sizes: S under 300 lines with tests, M 300 to 800, L over 800.

| # | Id | Outcome | Depends on | Size |
|---|---|---|---|---|
| 1 | CTW-1 | The coach on both screens: step bar, coach text, gate checklist, next action; type, focus and use on the record. No jobs | - | M |
| 2 | CTW-2 | Step 2 on both screens: Choose from kept pictures, Upload, Make one; picture checks without the face score (size, format) | CTW-1 | M |
| 3 | REFPACK-FACE-SCREEN | Face score in the app, flag only; adds face checks to step 2 and the sort to To Rate | existing row | M |
| 4 | CTW-3 | Step 3: angle edits as queue jobs, To Rate, approved angles stored (the reference-sheet half of CHAR-TRAIN-4) | CTW-2; owner's go for GPU | M |
| 5 | CHAR-TRAIN-3B | Steps 4 and 5: plan, batches of 25, keep or reject, missing list and top-up, gate, export | CTW-1; CTW-3 helps | L; split render+rate / top-up+export |
| 6 | CHAR-TRAIN-6 | Step 7: memory measurement, trainer adapter, presets, runs alone | 3B; LORA-ID-06 pass (met) | L |
| 7 | CHAR-TRAIN-7 | Step 8 first half: test grid, blind pick, register and use | 6 | M |
| 8 | CTW-4 | Step 8 second half: "what is wrong" checklist, fix table, one-tap fix rounds, versions | 7 | M |
| 9 | CTW-5 | Face only type (smallest second type) | 5 | S |
| 10 | CHAR-TRAIN-5 | Step 6 clips | 3B; trainer settings from WAN-LORA-RETRAIN | M |
| 11 | CTW-6 | Outfit, setting, style: one design note each, then build | 8 | L |
| 12 | CTW-7 | Design note: where AI Assist advice fits the coach (reads the reference, names what the set lacks, proposes the fix after the test). The coach table gets an empty advice field in CTW-1 | CTW-1; AI-LOOK-AGREEMENT | S |
| 13 | EDIT-TOOL-COMPARE | Klein edit against Qwen edit by kind of change, rated; says when the coach offers which | idle GPU, about 2 h | S |
| 14 | QWEN-EDIT-APP | Qwen Image Edit as an app queue job. Klein edit has one (`comfy_klein_edit.py`); Qwen edit runs only in test scripts | EDIT-TOOL-COMPARE | M |

CTW-1 is useful at once: the tab and the phone page stop being a bare list, the owner sees the whole path and what a good
reference is before choosing one, and every later package only fills in a step. The phone half of CHAR-TRAIN-4 ("new
character start on the phone") moves into CTW-2.

## 7. Tests

- CTW-1: the coach table has text, gate and action for every step; gates for none, some and all met; next action for each
  state; old records read with the defaults; the phone section validates against the contract; PC and phone text are equal.
- Later packages: a fake backend in CI, then one real run on the PC with the owner's go, as CHAR-TRAIN section 8 says.

## 8. Decisions (the owner, To Rate, 23 December 2026)

1. Build the walkthrough on the six steps that exist, not as a new flow: **yes**.
2. One LoRA per character with weighted groups (face, body, hands), not separate part LoRAs: **yes**. "Face only" stays
   as its own type.
3. Pictures first and clips on hold: **no**. "Keep both image and video clips." Step 6 stays in the build (section 6, row 10).
4. Gates warn, and "train early" is allowed from 25 kept: **yes**.
5. The face score stays a flag and a sort order: **yes**.
6. Default numbers (100 made for 50 kept, batches of 25, 3 references advised, 6 angles): **yes**; LORA-ID-04 may change the mix.
7. Approved angles from step 3 count as the character's views (decides CHAR-VIEWS-1): **yes**.
8. Coach text is fixed text, improved by hand: **yes**. "But look for opportunities to utilize AI assist and plan for that
   eventuality." CTW-1 leaves an advice field in the coach table; CTW-7 is the plan.
9. Klein edit as the default variation tool, Qwen as the alternative: **yes**. "Keep both as options, and let's do more
   testing to see when and where one is better than the other." Ratings so far: Klein 7 of 8 and Qwen 6 of 8 "same person"
   (19 Dec); a Qwen edit 12 of 12 (LORA-ID-10, 22 Dec). The work is rows 13 and 14 of section 6.
10. The app may close itself for a training run: **yes**.

## 9. Not checked

- Checked 23 Dec: Klein edit runs as an app queue job; Qwen edit does not (row 14). CTW-3 starts with Klein.
- Whether a `choice` sitting fits keep or reject over 25 pictures as it stands, or needs a small extension.
- Which trainer settings LORA-ID-06 passed with; the presets in step 7 come from that run's record.
- The fix table is from general LoRA practice, not from this app's results. CTW-4 should record which fix helped.
