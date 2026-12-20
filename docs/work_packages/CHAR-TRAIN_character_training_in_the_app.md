# CHAR-TRAIN: create and train a character in the app (design)

Status: open

Design of 2026-12-20, written from `origin/main` `5ee2162ac`. Nothing here is built, and no GPU run is authorized by it.
It builds on CHAR-LIB (`CHAR-LIB_character_library_design.md`, sections 4.1 and 4.6) and on the trainer contract in
`docs/Subsystems/Training/Character_Embedding_Workflow_v2.6.md` (section 3).

## 0. Summary

1. The Character Training tab becomes a list of characters. Each character has its own steps, from first picture to trained LoRA.
2. The steps are: set up, reference sheet, training stills, training clips, training, test and use.
3. A step can be stopped, resumed, and repeated with the same inputs. Its state survives a restart of the app.
4. There is one Character record, shared with the character library and the approved views. No second system.
5. Face scores only sort pictures. The owner's blind ratings in To Rate decide.
6. PC and phone show the same characters and steps.
7. Trainers stay in their own environments at pinned commits. The free-text trainer command goes away.
8. **Not proven yet:** no character LoRA has been trained and passed so far. Everything up to the approved data set can be built
   now; the training packages wait for a result from LORA-ID-06 or LORA-ID-07.
9. **Not known yet:** whether training can run while the app is open. The Wan trial that passed had the app closed.
10. First packages: the record and the tab (2A), and the data-set planner (3A). They touch different files and can run together.

## 1. Fixed rules

- Characters are AI-generated adults only. Never a real person's likeness, and nothing involving minors. A character cannot leave
  the set-up step until both points are confirmed on its record.
- Users choose their own data-set pictures. The app does not inspect or judge what a picture shows; scores measure the face only.
- The presets that come with the app are clothed; their body shots use fitted, thin, opaque sportswear. They are a starting point.
- Nothing in this feature deletes pictures, clips or checkpoints, and no existing default changes.
- The face models used for scoring (InsightFace) are licensed for non-commercial research only.

## 2. What exists today

| Part | State |
|---|---|
| The tab (`src/gui/views/character_training_frame.py`) | A form that queues a user-supplied trainer command. No trainer is bundled; the tab is labelled on hold |
| Job path | `video_actions.py` -> `training_njr_compiler.py` -> `pipeline_runner.py` -> `CharacterEmbedder`, which guesses the weight path |
| `LoRAManager.register` | Keyed by lower-case character name: a second training replaces the first entry. Its folder is not Forge's LoRA folder |
| Character record (CHAR-LIB CL-1) | Approved 2026-12-06, not built |
| Record storage | `src/generation_profiles/video_recipes.py` over `store.py`: numbered revisions, refuse on a changed revision, archive, restore |
| Data-set planner (`tools/qualification/lora_dataset`) | Plan, caption check, cull, export, verify. Mix is 20/50/30 and 4 pictures are held out; section 5 changes both |
| Face score (`tools/qualification/ident_score`) | Works as a sort. Calibrated for front and three-quarter views; there is no usable cut for side views |
| Still rendering | The tested recipe is a Klein edit on a separate ComfyUI started by a script. The app's own Klein edit goes through Forge |
| Ratings | `register_rating_task` and the To Rate sync work. An answer that changes a character's step is new |
| Trainers | sd-scripts for SDXL stills: installed, not yet run. musubi-tuner for Wan clips: passed a small trial with the app closed |

## 3. The steps

| Step | What happens | Who decides | GPU |
|---|---|---|---|
| 1. Set up | Name, trigger word, class word, neutral build phrase, confirmations, reference pictures chosen in StableNew | Owner | no |
| 2. Reference sheet | Edits from the reference at several head angles, sorted by score | Owner approves pictures | yes |
| 3. Training stills | Plan, render, sort, blind rating, export of 40 training and 10 held-out pictures with captions | Owner rates in To Rate | yes |
| 4. Training clips | Short clips for Wan video, because the image-to-video model learned nothing from stills | Owner keeps or rejects | yes |
| 5. Training | SDXL on stills, or Wan on clips, with progress, cancel and checkpoints | Owner starts it | yes, alone |
| 6. Test and use | Same prompts over the checkpoints, blind pick, then the LoRA and its strength are registered to the character | Owner picks blind | yes |

Step 4 is needed only for a video LoRA. A character may have a stills LoRA, a video LoRA or both.

## 4. The record and the step runs

**Character** is one new kind, `character`, in the generation-profile store, with a new revision for each change. Fields used here,
beside those CHAR-LIB 4.1 already lists:

| Field | Meaning |
|---|---|
| `trigger`, `class_word` | The trigger word and `woman` or `man` for captions |
| `traits`, `build_phrase` | Fixed caption traits and one fixed, neutral build phrase |
| `confirmed_adult`, `confirmed_ai_generated` | Both must be true before step 2 |
| `references` | Approved pictures: app-owned copies, named by content, with SHA-256 and source job |
| `views` | Approved views (CHAR-VIEWS), added by that package; absent until then |
| `loras` | Registered LoRAs: kind, file, SHA-256, strength, step run that made it. A list, so a new training never replaces an old one |

**Step runs** are kept apart from the record, because they change often:
`characters/<id>/steps/<step>/<run>/run.json`, written in one place with an atomic write.

| Field | Meaning |
|---|---|
| `state` | `not_started`, `running`, `waiting_for_owner`, `done`, `failed`, `cancelled` |
| `inputs` | Character revision, file SHA-256s, plan, seeds, recipe or trainer commit and settings |
| `job_ids`, `rating_task_id`, `outputs` | Where the work and its results are |
| `reason` | Plain text for a failure |

- **After a restart**, `running` is worked out again from job history. A run whose jobs have ended or vanished never stays `running`.
- **Repeat** makes a new run with the same `inputs`. An input file that changed or is missing is refused by name. The old run stays.
- **Same inputs do not promise the same pixels or weights.** The app says "same inputs", not "same result".

## 5. Decisions

1. **One record.** CHAR-TRAIN-2A is the first part of CL-1. CHAR-VIEWS and the library add fields to it.
2. **What moves into `src/`:** the planner, cull, export and verify to `src/characters/dataset/`; the face score in 3B. The tools keep
   thin commands over the same code, so scripts and app cannot drift apart. Calibration and contact sheets stay tools.
3. **Data-set numbers:** 20% close-up, 35% waist-up, 45% three-quarter and full body; 40 training and 10 held out; twice as many
   rendered as needed. Side views have no score cut: they go to the owner unsorted.
4. **Rendering stills (3B):** use the tested ComfyUI Klein graph as a normal queue job. The Forge edit is a different route with no
   evidence for this use; it may replace the graph only after a small blind comparison.
5. **GPU work goes through the queue.** Render steps are ordinary jobs. Training is one job that runs alone: the app stops its own
   ComfyUI and Forge first, and refuses if one it did not start is using the GPU.
6. **Training with the app open is not promised.** Package 6 starts by measuring memory for SDXL with the app open and both backends
   stopped. If a trainer needs the app closed, a separate runner that outlives the app does the work, and the app imports the
   result when it next starts.
7. **Trainer contract** as already written in section 3 of the workflow document. `trainer_command`, its environment variable and path
   hints leave new jobs; old job records stay readable.
8. **What the earlier "contract code only after a pass" decision holds back:** packages 6 and 7. The record, tab, reference sheet, data
   set and clips do not contain trainer code (question 1).
9. **Extra pictures and weight per group (package 6).** A character's data set can get more pictures later, marked by group: face
   close-ups, waist-up, body, hands, feet. Each group has a weight, which the trainer adapter turns into repeats. The adjusted set
   is a new step run and trains a new version from the start; the earlier LoRA stays registered beside it. The first training uses
   the plain mix, so that it shows what needs fixing. Added pictures go through the same blind rating. The owner should
   reject hand and foot pictures with wrong fingers or toes, because the LoRA would learn them. Continuing a finished LoRA, or stacking a
   second small one, is not part of this package.

## 6. Screens

PC, the Character Training tab:

```text
+ New character            | Character A            trigger: chr_a
---------------------------| 1 Set up            done
> Character A   step 3     | 2 Reference sheet   done, 8 approved       [Open] [Repeat]
  Character B   step 1     | 3 Training stills   waiting for you: 41/100 [Open To Rate]
                           | 4 Training clips    not started            [Start]
                           | 5 Training          not available yet: waits for the trainer
  Show archived            | 6 Test and use      not started
```

Phone, the same data:

```text
Characters
  Character A   3 of 6   Waiting for you  >
  Character B   1 of 6   Set up           >

Character A
  Training stills   41 of 100 rated   [Rate]
  Training clips    Not started       [Start]
```

| Action | PC | Phone |
|---|---|---|
| See characters, steps and state | 2A | 2B |
| Create, edit, choose references | 2A | 4 |
| Start, stop and repeat a step | with each step's package | with each step's package |
| Rate and pick blind | To Rate | To Rate |

A step that is not built yet is shown as "not available yet" with the reason, never as a button that does nothing.

## 7. Packages

| # | Package | Main files | Size | Gate |
|---|---|---|---|---|
| 2A | Character record, step-run store, new PC tab: list, create, open, archive | `src/generation_profiles/characters.py`, `src/characters/step_runs.py`, the tab | 600 + 500 tests | Question 1 |
| 2B | The same list and steps on the phone, read-only | phone control, gateway sync and screens | 350 + 300 | 2A, PR 1048 |
| 3A | Data-set planner, cull, export and verify in `src/`, with the new numbers | `src/characters/dataset/`, the tool | 300 + 250 | Question 1 |
| 3B | Training-stills step: render through the queue, score, To Rate, export | queue job, score, rating hook, both screens | 700 + 500 | 2A, 2B, 3A, the LORA-ID-04 result |
| 4 | New-character start on the phone, and the reference-sheet step | both screens, the same queue job | 450 + 350 | 3B |
| 5 | Training-clips step | clip recipe, both screens | 400 + 300 | 3B |
| 6 | Memory measurement, trainer adapter, runner and training step, with extra pictures and weight per group | `src/training/`, runner | 800 + 600 | **A LORA-ID-06 or -07 pass** |
| 7 | Checkpoint test, blind pick, register and use in packs and clips | LoRA registry, packs, clip recipes | 600 + 500 | 6 |

2A and 3A can run at the same time. The old training form and its job path stay readable until package 6 replaces them; 2A only
takes the form off the tab. Packages 3B to 7 each need the owner's go for their GPU runs.

## 8. Tests

- 2A: revisions, refusal on a changed revision, archive and restore; a run's state after a restart with finished, failed and missing
  jobs; repeat with a changed input file; no step past set-up without both confirmations; the tab opens with none, one and many.
- 3A: the mix for 40 of 100, held-out pictures never in the training set, side views passed through unsorted, the caption word check,
  and the same plan from the tool and the app.
- 3B onward: a fake backend in CI, then one real run on the PC with the owner's go.

## 9. Risks

| Risk | Answer |
|---|---|
| Training never passes | Packages 6 and 7 are not started. The record, references and data set still serve the library and reference-based clips |
| The score misleads | It sorts only; the owner's blind rating decides |
| Training starves the PC of memory | Measure first (package 6); alone on the GPU; a separate runner if needed |
| Scripts and app drift apart | One copy of the code in `src/`, used by both |
| Archiving moves a character's pictures | 3B checks the review archive's behaviour; character copies live in the character's own folder |
| The tab looks finished before it is | Unbuilt steps say "not available yet" and why |

## 10. Still to check in the code

- Whether the face score runs in the app's own environment; so far it ran in Forge's (3B).
- How the end of a queue job updates a step run without a second source of truth (3B; 2A works it out when the tab opens).
- The outcome of LORA-ID-04, which tests the data-set numbers in section 5.

## 11. Questions for the owner

1. Does "contract code only after a pass" hold back only packages 6 and 7, so that the record, tab and data set can start?
   Recommended: yes.
2. May a character keep up to 8 approved reference pictures, plus its views? CHAR-LIB said 3. Recommended: yes.
3. May the app close itself for a Wan training run and come back afterwards? Recommended: decide after the measurement in package 6.
