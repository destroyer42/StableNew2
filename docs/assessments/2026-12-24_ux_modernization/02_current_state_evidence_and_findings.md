# 02 — Current-state evidence and findings crosswalk

StableNew UX modernization assessment, 24 December 2026. Part 2 of 7.
Report label under `docs/assessments/README.md`: **PARTIAL** (section 1.3 says why).

## 1. Source lock and evidence limits

### 1.1 What was assessed

| Item | Value | How known |
|---|---|---|
| Repository | `destroyer42/StableNew2`, branch `main` | `git` in `C:\Users\rob\projects\StableNew-main` |
| Assessed commit | `a3d868eb1` (#1423), 24 Dec 2026 20:28 UTC, clean, level with `origin/main` | `git status`, `git log` |
| The tester's baseline | `ca16ec57d` (#1398), 17 commits older | His audit; `git log` |
| Live PC app | version 1.1.643 = `a3d868eb1`; updated from `ca16ec57d` at 20:39 UTC on 24 Dec | `logs/stablenew.log.jsonl`, live-update `last_result.json` |
| Phone gateway | Last *recorded* deploy `1127ce623`, 22 Dec. Main is 212 commits ahead. Actual live build not checked | `docs/status/phone.md:7` only |
| Open PRs touching this area | #1418 Recipes tabs on PC, #1424 phone recipe LoRA list, #1419 CTW-2, #1420 and #1422 FARM-2A | `gh pr list` |

The tester's baseline was the build that was live until 20:39 UTC on 24 December, so his harness looked at the same
code Rob was using that day. None of the 17 later commits changes a mechanism behind his 20 findings.

### 1.2 Kinds of evidence, and what each one proves

| Label | Meaning | Proves |
|---|---|---|
| **Read** | Code read at `a3d868eb1`, with path and line | What the code does on that path. Not that it runs that way on Rob's PC |
| **Read (mine)** | Same, re-read by me after a subagent reported it | As above, checked twice |
| **Measured** | Counts from the live job database, read-only | Real use, within the limits stated |
| **Observed (the tester)** | Seen by the tester in the isolated harness at `ca16ec57d` | Behaviour with fake services. The harness has no live engine status and its own data folders |
| **Documented** | A repository document says so | Intent, or a past state |
| **Hypothesis** | My inference | Nothing yet. Each one names the test that would settle it |

**Nothing was run for this assessment.** No test, no app, no engine, no phone. Every "confirmed" below means
"the code read agrees with the tester", not "re-observed on the live app". Section 4 of part 6 gives the tester the tests that
close that gap.

Claims I re-read myself: the phone pack compile (`src/app/site_phone_preview_host.py:141-177`), favourite pinning
(`src/generation_profiles/store.py:345-352`, `src/learning/proposal_decisions.py:470-481`), the Preview precedence
sentence (`src/gui_v2/effective_settings.py:27-30, 278-288`), the Motion Library total
(`src/gui/view_contracts/motion_library_contract.py:479-516`), the batch file recipe intent
(`src/app/batch_inbox/schema.py:209-222`) and the test harness (`tests/helpers/gui_harness_v2.py`). All other
path:line citations come from eight read-only subagent reads, saved unedited in `evidence/`.

### 1.3 Why the label is PARTIAL

The framework wants eight control surfaces checked for a Comprehensive report. This one checked them as follows.

| Surface | Checked? |
|---|---|
| Repository governance | Yes: AGENTS.md, branch and PR state, roadmap rules |
| CI truth | **No.** No CI run was inspected |
| Production composition | Partly: live build identity only |
| Process ownership | **No** |
| Every durable store | Partly: inventoried by reading (job DB, recipe store, Learning log, packs, UI state, Motion Library). No integrity check |
| Dispatch, cancel, replay | Partly: replay and worker choice read; nothing exercised |
| Security and trust | **No.** The phone gateway's trust model was not reviewed |
| Operator feature reachability | Partly: the tester's register plus the navigation contract; not exercised on the live app |

This is a product and UX assessment. It does not claim the app is safe, correct or healthy in the surfaces marked No.

## 2. What the use data says

Source: `state/jobs.sqlite3`, read-only, 66,727 jobs in total, 11,224 created since 24 November 2026.
Full queries are in `evidence/L1_deployed_versions.md` and `evidence/L2_usage_baselines.md`.

### 2.1 Jobs in the last 30 days

| Source | Jobs | Share | Failed | Cancelled |
|---|---|---|---|---|
| PromptPack pictures | 7,565 | 67.4% | 1.4% | 5.1% (389) |
| Video Workflow clips | 3,354 | 29.9% | 1.6% | 0.1% |
| Review edits and rework | 165 | 1.5% | 1.8% | 0 |
| Learning | 138 | 1.2% | 0 | 0 |
| History replay | 2 | 0.02% | 0 | 0 |
| Photo Optimize page | 0 | 0 | | |

### 2.2 Other measured facts

| Fact | Value | Limit |
|---|---|---|
| Wait from queued to started, median | 6,547 s pictures, 6,783 s clips (about 1.8 hours) | Completed jobs, 30 days |
| Run time, median | 18 s per picture, 154 s per clip | Same |
| PromptPack groups in 30 days | 15 packs; median 207 jobs per pack, largest 3,040 | Grouped by pack id; there is no usable batch id column |
| Clips asked from the phone | 242 of the newest 300 clip jobs | Newest 300, not a random sample |
| Pictures asked from the phone | 14 of the newest 300 PromptPack jobs | Same |
| Clips on one workflow | 261 of 300 on A14B 4-step full picture; 224 of 300 on version 1.3.0 | Same |
| Clips with an experimental opt-in | 19 of 300 | Same |
| Jobs with a parent job (lineage) | 208 in 30 days | Whole window |
| Learning jobs per month | October 678, November 318, December 138 (to the 24th) | Whole months |
| Saved recipes | 75 picture recipes (81 revisions), 36 clip recipes (133 revisions), 3 Learning profiles | Live recipe folder, counted by a subagent |
| Picture recipes written by a script | 73 "Recommended" recipes, one per model, set as each model's favourite on 24 December. No picture made with them yet | `C:/Users/rob/qual/roadmap-inbox.md`, line of 24 Dec |
| Favourites that pin a revision | 0 of 73 | Live recipe folder |
| Controlled Learning ratings | 17, all on 27 October, none later as of 30 November | `docs/work_packages` LEARN-LOOP design, not recounted |

### 2.3 What I take from it

1. **Most work is routine output, not formal experiment.** 97% of jobs are pack pictures and clips. Formal experiments
   are 1.2% and falling. How many of the 97% were informal trials cannot be told: no job records it.
2. **Clips are a phone activity; big picture runs are not.** Most clip jobs carry phone keys, few picture jobs do. I
   could not tell how many picture jobs come from the PC's Generate page and how many from batch files.
3. **Waiting, not clicking, is where the time goes.** A job waits about 1.8 hours and runs for seconds. No screen
   redesign changes that; only more capacity or less wasted work does.
4. **About 1 picture job in 20 is cancelled.** Cause unknown. Hypothesis: runs are started at full size before a small
   proof run, then cut short. Cancel reasons are not recorded, so this cannot be checked today.
5. **Methods reach production without a recorded basis.** The strict evidence path has produced 3 Learning profiles
   in total. Clip recipes are saved and revised by hand (36 recipes, 133 revisions). Picture recipes are a different
   case: 73 of the 75 were written by a script on 24 December and set as each model's favourite, before any picture
   was made with them. So every picture model's default changed in one day, with no publish step and no record of why.
   That may well be the right call; the point is that the product has no place to say so.
6. **The Photo Optimize page had no jobs in 30 days.** Edits now go through Review (165 jobs) and the phone.

## 3. The tester's 20 findings, classified

Classes: **Confirmed**, **Partly confirmed**, **Needs evidence**, **Contradicted**, **Already resolved**.
Count: 12 confirmed, 6 partly confirmed, 2 need evidence (one of them contradicted by the code), 0 resolved since his
baseline. Bands are mine: P0 wrong result or wrong belief about what will run; P1 misleads on a main path; P2 friction;
P3 polish. "Unchanged" means no commit touched the cited files between `ca16ec57d` and `a3d868eb1`.

### Video side

**UX-01. Footer says "Queue is off" and "Ready to queue" together. Confirmed (read). P1.**
- `status_var` starts as "Ready to queue a workflow-driven video job." and nothing clears it
  (`src/gui/views/video_workflow_tab_frame_v2.py:489`). The block reason comes from a different place
  (`_refresh_queue_gate`, `:1972-1987`; `src/video/workflow_preflight.py:108`). The bar prints both side by side
  (`video_workflow_run_summary_v2.py:218-223`).
- The Queue button itself is right. Only the words disagree. No test pins the two together. Unchanged.

**UX-02. Add Shot adds a row; the summary stays at 2 shots. Confirmed (read). P1.**
- The shot panel only marks the draft changed (`storyboard_panel_actions.py:124`). It has no callback to the tab that
  builds the summary (`video_workflow_tab_frame_v2.py:1842-1851`; `video_workflow_cards_v2.py:167-185`).
- Add, remove, reorder, duplicate and length edits all leave the summary stale. What is queued follows the draft, so the
  summary understates the job. No test. Unchanged.

**UX-04. SVD default "Recommended 12GB / XT 25f" against text recommending 14 frames. Confirmed (read). P2.**
- 25 frames: preset and default (`svd_tab_frame_v2.py:69, 76-91, 209`; `src/controller/svd_controller.py:61`).
- 14 frames: page text (`svd_tab_frame_v2.py:375`), the readiness panel
  (`operator_readiness_panel_v2.py:138`) and `operator_readiness_service.py:757`.
- An old "XT 14f" default is migrated to 25f (`:156`), so the preset looks deliberate and the text stale.
- Roadmap row RETIRE-VIDEO-LOW-YIELD (waiting on Rob) would hide native SVD. Answer that first.

**UX-13. Continue asks you to pick a clip somewhere else. Partly confirmed (read). P2.**
- True: the page has no clip picker. The clip arrives from "Continue this clip" in Recent outputs or Job History.
- Mitigated on purpose: the source entry is read-only with a hint, and two tests cover it
  (`tests/gui_v2/test_v1_6_continue_panel.py`). Whether a new user understands it needs a person.

**UX-14. Motion, Storyboard, Multi-shot and Movie Clips overlap; "parallel" reads as worker concurrency. Partly
confirmed. P2.**
- The four things are different in code: Multi-shot plans a chain from one picture (one job); the Storyboard page grows a
  tree of takes from finished clips; Motion Library holds movements and queues nothing; Movie Clips joins files.
- "Parallel" and "Sequential" are radio buttons on Storyboard (`storyboard_tab_frame_v2.py:735-752`). The tooltip says
  "one job per row" but never that jobs run one at a time.
- `docs/Subsystems/Video/STORYBOARDS.md:34-36` admits the two meanings of "Storyboard" are "a known wording overlap".
- Whether people are confused is untested.

**UX-16. Motion Library shows more rows than its total. Confirmed (read, mine). P2. A real bug.**
- Rows include the ready-made movements and the library assets; the total counts only the assets
  (`motion_library_contract.py:479-484, 515`). The "hidden" count mixes both sets (`:516`). No test.

**UX-17. SVD page freezes briefly. Needs evidence. P3.**
- Plausible cause: the first open runs `import diffusers`, `import torch` and a CUDA probe on the screen thread
  (`src/video/svd_capabilities.py:119-148`). Not measured. Also waits on the SVD retire decision.

### Picture and settings side

**UX-03. Engine Settings taller than the screen. Needs evidence; contradicted by the code. P1 if real.**
- The dialog has a scrolling body and a pinned Restore/Cancel/Save row, and its height is capped at the monitor's work
  area minus 48 (`src/gui/engine_settings_dialog.py:185-202, 455, 616-626`). That fix (#1312) was already in the tester's
  baseline, so "fixed since" does not explain what he saw.
- The one test of the cap fakes the work area (`tests/gui_v2/test_engine_settings_scroll.py`). Nothing tests Windows
  scaling. No DPI-awareness call was found in the app, and the earlier 760 assessment says real 125 to 175% scaling was
  never run.
- Two explanations fit: the harness measured the natural content height (1,376) and not the window, or the cap uses a
  different pixel unit from the window at a scaled display. Test RT-01 in part 6 separates them.
- No Escape key binding was found. Roadmap row ENGINE-SETTINGS-WINDOWS covers four fixed-height dialogs nearby.

**UX-05. Nobody can tell which settings win. Confirmed, and wider than reported. P0.** See section 5.

**UX-06. A pack saved in Prompt does not appear in Generate after Refresh. Confirmed (read). P1.**
- Not a harness artefact. Generate's "Refresh lists" copies the Pipeline sidebar's list in memory and never rescans the
  folder (`src/gui/batch_builder_dialog.py:357`). Saving in Prompt refreshes only Prompt's own list
  (`prompt_tab_frame_v2.py:1701, 1979-2008`).
- The new pack appears after the Pipeline card's Refresh, or a restart. No test covers Prompt save to Generate list.

**UX-07. Forge status shown on ComfyUI work; stale help. Partly confirmed. P2.**
- The live status bar shows Forge and ComfyUI on separate lines (`status_bar_v2.py:210-226`;
  `src/controller/backend_status.py:319`). The harness does not attach that source, so the tester saw one "WebUI" line.
  That part is a harness artefact.
- Still true: the status is per engine, never per task; Engine Settings opens with a "WebUI status" line (`:193`); its
  image-backend help names only SDXL and Qwen-Image for ComfyUI (`:72`); the Readiness window labels its record
  "A1111 / WebUI" (`operator_readiness_service.py:428, 475`) and its support list still names "A1111 still-image"
  (`:96`).

**UX-08. Photo Optimize batch edit shows config keys. Confirmed (read). P2.**
- Labels are the raw keys: `text=key` (`src/gui/photo_optimize_editors.py:62-65, 222-224`). The page had no jobs in
  30 days.

**UX-09. Generate and Pipeline, Review and Photo Optimize, and "recipe" overlap. Confirmed (read). P1.**
- Generate is a packs-by-models batch that borrows packs, models and stage switches from the Pipeline sidebar.
  Pipeline is the full settings page. Both embed the same queue and history panel.
- "Recipe" names at least six things: clip recipes (Recipes page), picture settings profiles (called "profiles" on the
  strip and "recipes" in Generate), recipe text and LoRAs, the batch-file recipe intent, a fixed SDXL Turbo recipe, and
  per-row storyboard recipes.

**UX-10. Analytics tells you to run a command though a setting exists. Confirmed (read). P2.**
- The message (`src/analytics/model_catalogue.py:168-175`) never mentions Engine Settings, Paths, "Model catalogue
  folder" (`engine_settings_dialog.py:288-293`), which sets the same key.

**UX-11. Actions enabled with nothing to act on. Partly confirmed (read). P2.**
- Movie Clips Build is never disabled (`movie_clips_tab_frame_v2.py:513, 724`). Storyboard preview starts enabled
  (`storyboard_tab_frame_v2.py:783`). Review disables Retain, Discard and Re-work correctly, but not Compare or Make
  Video.

**UX-12. Nested scrolling hides Base Generation and the Learning baseline. Confirmed in structure. P2.**
- Pipeline has three separately scrolling columns (`pipeline_tab_frame_v2.py:126-240`), pinned by a test. Base
  Generation sits under the tall pack selector. The Learning baseline is row 8 of the design panel
  (`experiment_design_panel.py:243`). What is visible at Rob's real window size needs a person.

**UX-15. A Learning winner is not visibly promoted. Partly confirmed. P1.**
- Three exits exist: "Apply to Pipeline" (changes the draft only), "Publish Learning Profile", and accepting a Learned
  card, which sets the model's favourite and can be undone (`src/learning/proposal_decisions.py:464-505`). The phone
  uses the same service.
- They are narrow: text-to-picture settings only, at least 2 tested values and 3 controlled ratings per field, a proven
  model hash. Grid, model-comparison and stage findings cannot publish. Result: 3 profiles in total.

**UX-18. Crowded action bars. Confirmed (read). P3.**
- Recent outputs offers about 17 actions; the Review picture row 9 plus a decision bar.

**UX-19. White fields in a dark UI; small controls. Partly confirmed. P3.**
- The theme darkens the standard fields. Plain text, list and canvas widgets need an extra call that some dialogs skip.
  Two hard-coded white areas are known: Analytics charts and the phone-pairing QR. Size and contrast need a person.

**UX-20. Engine Settings mixes unrelated controls. Confirmed (read). P2.**
- One dialog, in order: WebUI status, image backend, WebUI, paths, content visibility, health checks, prompt optimizer,
  ComfyUI runtime (labelled "Video", but it also runs pictures), review reasons, Mac pilot.

## 4. Structural findings beyond the audit

Status letters follow the framework: V verified by reading, D documented, H hypothesis, U unknown.

| Id | Finding | Status | Band |
|---|---|---|---|
| S-01 | A phone PromptPack request is compiled with the PC's live page state | V (mine) | P0 |
| S-02 | Generate and Pipeline decide settings by different rules | V | P0 |
| S-03 | Preview explains three layers; the code has ten | V (mine) | P0 |
| S-04 | A favourite follows the newest revision, so an edit changes later work with no publish step | V (mine) + measured | P0 |
| S-05 | Not every job records which recipe it used | V | P1 |
| S-06 | There is no Queue page; the same panel sits inside two pages | V | P1 |
| S-07 | One word, several meanings (recipe, storyboard, workspace, advanced) | V | P2 |
| S-08 | No single answer to "can this job run now?" | V | P1 |
| S-09 | Page-to-page handoffs fail silently | V | P1 for any regroup |
| S-10 | Three surfaces submit, list and review jobs: PC, phone, Operator Site | D | P2 |
| S-11 | Some limits are written twice, on the phone and the PC | V | P2 |
| S-12 | "Is this qualified?" has five partial answers and no single one | V | P1 |
| S-13 | A published video workflow version can still change | V | P1 |
| S-14 | Documents disagree with the code in at least 20 places | V | P2 |
| S-15 | Queue wait dominates; 5% of picture jobs are cancelled | Measured; cause H | P1 |
| S-16 | Methods become defaults with no recorded basis: 3 Learning profiles, hand-saved clip recipes, 73 picture favourites set by a script in one day | Measured + D | P1 |
| S-17 | The live phone build is unknown and may be 212 commits behind | D / U | P1 for phone acceptance |
| S-18 | Phone can make a storyboard but not run it, and cannot join a film | V | P2 |

Detail for the ones the recommendation rests on:

**S-01.** `PhonePreviewHost.compile_pack` captures `app._capture_pack_draft_config()`, `app._build_stage_flags()` and
`app._build_randomizer_metadata()` from the running desktop window, then calls the same `decide_run_settings` as the
Pipeline page. Stage switches sent by the phone are laid over the PC's. So the same tap on the phone can give a
different job depending on how the PC's stage cards, override box and randomizer were left. How much it matters depends
on the override box. For an owner who works mainly from the phone, this is the largest hidden input in the product.
What would falsify it: two phone "check with the PC" summaries, with the PC's override box off and on, that are
identical (test RT-02).

**S-02.** Pipeline uses `decide_run_settings` (`src/controller/app_controller_services/pack_run_settings.py:174`).
Generate uses `decide_settings` (`pack_model_batch_settings.py:118`). They differ in four ways: Generate applies the
saved recipe over the pack for ordinary SDXL when its box is ticked, Pipeline applies none when the model is the pack's
own; the override box covers any model on Pipeline and only ordinary SDXL on Generate; with no known settings Generate
drops the model and Pipeline keeps the pack's values; and "override off" still lets the PC's stage switches win.

**S-03.** The Preview text reads "Resolved in this order: code defaults, then the PromptPack's saved settings, then
the job's stage-card snapshot", and adds that a job "records the resolved values, not which layer supplied each one".
Section 5 lists the ten real layers. The developer document repeats the three-layer story
(`docs/Subsystems/PromptPacks/PROMPTPACKS_AND_PROMPTING.md:80-86`).

**S-04.** `GenerationProfileStore.load` returns "the latest valid one when the reference does not pin a revision".
The store can pin; nothing does. All 73 live favourites have no revision. Jobs already queued are frozen and safe.
The hazard is the next job after someone edits a recipe.

**S-05.** Four partial stamps exist: clips (`video_workflow.recipe`), packs-by-models cells
(`batch.cell.recipe.ref`), phone actions (`phone_control`), and recipe text and LoRAs (`model_recipe_extras.ref`).
Ordinary Pipeline jobs do not record the profile applied by choosing a model, and batch-file recipe jobs record no
revision stamp. Without one stamp, "how well does recipe X revision 4 do?" cannot be answered.

**S-06.** The tester's register shows about 30 identical queue and history buttons on Generate and on Pipeline. The code
agrees: both embed the same panels over one state, each refreshing only while visible. The queue chip on the navigation
bar opens Pipeline, a page hidden in Simple mode.

**S-09.** Handoffs call `center_notebook.select(tab)` and swallow any failure
(`src/gui/controllers/video_workspace_handoff.py:13-19`; `learning_tab_frame_v2.py:2578-2584`). Any design with nested
or duplicated pages would make "nothing happened" bugs. About 37 test files pin today's page registry.

**S-12 and S-13.** The pieces are: the video catalog's `approved / experimental / disabled`; model policy evidence
tiers; `limit_records.json` (nothing in `src/` reads it); the qualification ledger (4 of 59 capabilities USABLE;
nothing in `src/` reads it); and the Mac approval pins. A catalog status changes only by a code edit, and published
versions have been re-pinned in place (A14B 1.0.0 when approved, and again when its frame limit rose from 81 to 121).
So "workflow id plus version" does not prove an unchanged graph; the spec digest does.

## 5. Where a setting comes from

### 5.1 A picture job from a pack, weakest layer first

| # | Layer | Kept where |
|---|---|---|
| 1 | Program defaults | Code |
| 2 | Application defaults | `settings.json` |
| 3 | Run options from the page (LoRA strengths, optimizer, randomizer) | Page state |
| 4 | The pack's saved settings | Pack file |
| 5 | The pack's settings for the model's family, or the model's recipe when another model is chosen | Pack file; recipe store |
| 6 | Stage cards, only when "override pack configs" is on | Page state |
| 7 | Values typed on the phone | The phone request |
| 8 | Stage on/off switches, always from the PC page | Page state |
| 9 | Global positive and negative text | App setting |
| 10 | Model rules (for example Klein's fixed steps and scheduler) | Code; always win |

Before layer 6, the stage cards themselves are filled from the last run, then startup defaults, then the profile of
whichever model was last chosen. The job keeps the final values only.

### 5.2 A clip job

The versioned workflow supplies length, frame rate and control defaults. The page start state, engine suggestions and
the motion preset fill what the user has not pinned. A clip recipe copies its values into the form; it is not a layer
at compile time, so whichever of "recipe" and "typed" was written last wins. The builder then validates and freezes.
An illegal value is refused, never quietly changed.

### 5.3 The three save and load actions

| Action | Changes | Can it be undone? |
|---|---|---|
| Save Current Settings as Startup Defaults | One per-user file | No. Replaced in place |
| Load Pack Settings | The page only | No. Asks first if edits would be lost |
| Apply to PromptPack | The pack files, for each selected pack | No backup found. Asks first |

Saved recipes, by contrast, are numbered revisions that are never rewritten. That is the model to build on.

### 5.4 What a user can see before queueing

Preview has a "Show effective settings" box, off by default. It reads the compiled jobs, so the values are true. It
cannot say which layer gave each value. The phone summary is better in one respect: it lists what changed, with old and
new values and what was clamped.

## 6. The ten journeys today

Each block: what the person wants, the route on PC and phone, what they must decide, and where it goes wrong.

**J1. Pictures or a batch from a PromptPack.** 7,565 jobs in 30 days.
- PC: Generate (packs by models, Preview, queue) or Pipeline (pack, stage cards, Add to Job, Preview, Add to Queue).
  Phone: Create, Prompt packs, rows, set up, check with the PC, queue.
- Decisions: pack, rows, model, recipe box, stages, count, override box.
- Hidden: section 5; S-01; S-02. Redundant: settings can be stated in the pack, the recipe, the cards and startup
  defaults. A new pack needs a Refresh on a different page (UX-06).
- Success is shown in Recent outputs and on the phone receipt.

**J2. Try a model, LoRA, prompt or setting, and compare.** 138 Learning jobs.
- PC: Learning (design, preview, run, compare, rate); or History "Iterate" and "Re-run with tweaks", which allow only
  prompt, negative, seed, steps and CFG. Phone: Create, Learning tests (one variable from a picture), then To rate and
  Learned.
- Hidden: the baseline sits below the fold (UX-12); the rules for what counts as evidence are not on screen.
- The phone's one-variable test is the simplest working experiment in the product.

**J3. Edit or improve an existing picture, keeping its history.** 165 jobs.
- PC: Review ("Edit image…", "Use this picture…"), Photo Optimize, History "Iterate". Phone: fixes, rework, Qwen and
  Ideogram edit, paint a part.
- Lineage is a parent job id. A rework resolves settings again and always takes the current ADetailer card, so a
  rework is not a pure replay.

**J4. A clip from a picture; movement; continue; several shots.** 3,354 jobs, mostly from the phone.
- PC: Video Workflow (four tasks, engine chosen for you, recipes, run summary), Motion Library, Multi-shot, Storyboard,
  SVD. Phone: From a picture or clip, Clips, Movements, continue one or many.
- Wrong today: UX-01, UX-02, UX-13, UX-14. One workflow carries 87% of sampled clips, so most of the page's choices
  are rarely used.

**J5. Assemble a finished video.**
- PC: Movie Clips, or "Create Storyboard from Sequence". Phone: nothing (row PHONE-FILM-JOIN).
- No job source for assembly appears in the job table, so use is unknown.

**J6. A reusable character: define, collect pictures, train, apply.**
- PC: Character Training (in the Advanced group). Phone: Characters (focus, coach, plan and queue pictures, rate).
- The end is missing: the app cannot train yet (STATUS hold; rows CHAR-TRAIN-6 and 7). Today it ends at an exported
  training folder.

**J7. Turn a good result into a method you can rely on.**
- Routes: "Save as Custom" and "Favorite for this model" on the PC strip; "Save as recipe…" for clips; the three
  Learning exits; recipes on the phone.
- Missing: a state (tried, proven, retired), a pin (S-04), a full stamp (S-05), a list of what may vary, and any record
  of why it was trusted.

**J8. A large unattended run or a multi-stage product, with recovery.**
- PC: Generate batches, "Hold all batches", batch operations (retry failed with parent links), batch files. Phone: up
  to 250 jobs per request, approve or cancel idle batches, "Needs you" in Queue.
- There is no project or order record. A multi-stage product is a storyboard chain or a series of hand-made handoffs.
- Fail rate is low (1.4 to 1.8%). The cost is waiting and cancelled work (S-15).

**J9. Review, rate, request and approve from the phone.** The strongest journey.
- Review, Lanes, To rate, Learned, idle batch approval, Mac holds, and requests that wait for an absent PC.
- Gaps: S-17 and S-18; no searchable history; no grid experiments.

**J10. Set up models, engines, workers and storage.**
- PC: Engine Settings (UX-20), Mac pilot, model pages, the Readiness window. Phone: engine state, About engine,
  Models, Update.
- The Mac is off by default and chosen per job on the PC only. Nothing schedules. Storage is fixed folders plus a
  backup runbook.

## 7. PC and phone: which differences are meant

Of 17 tasks compared (`evidence/S5_phone_and_parity.md`), 9 exist on both, 6 are partial on the phone, 1 is missing on
the phone, 1 is partial on both.

| Difference | Verdict |
|---|---|
| Phone only: upload, push notice, requests that wait for the PC | Meant. Form factor |
| PC only: grid and matrix experiments, engine settings, writing packs | Plausibly meant. Rob should confirm, since he wants the two in step |
| Phone can make a storyboard but not open or run it | Accidental. Its roadmap row waits on rows that are closed |
| No film join on the phone | Accidental. Same |
| Phone history is a short tail | Unfinished |
| "Pick the keepers" four-up is phone only | Accidental (row PHONE-KEEPERS-PC) |
| Phone has an undo countdown; the PC saves at once | Accidental (row PC-HELD-COUNTDOWN, waiting on Rob) |
| The phone summary lists what changed; the PC Preview does not | Accidental. The PC should gain it |
| Limits written twice (250 jobs, 64 variations, sweep rule, 300 characters) | Accidental. Row LIMITS-ONE-TABLE covers part |

The phone already has the cleaner shape: five areas, one flow (set up, check with the PC, queue), and an "Improve"
group holding To rate, Learned and Recipes. That shape was Rob's decision of 12 December and is largely built.

## 8. Capability and use map

Six questions per capability: does it exist, can a user reach it, is it right, is it useful, is it used, can it be
kept up. "Used" is jobs in 30 days out of 11,224.

| Capability | Exists | Reachable | Right | Used | Note |
|---|---|---|---|---|---|
| Pictures from packs | Yes | PC and phone | Settings truth: S-01 to S-03 | 7,565 | Core |
| Packs-by-models batch | Yes | PC (Simple default) | S-02 | Inside the figure above | Share unknown |
| Clips | Yes | PC and phone | UX-01, UX-02 | 3,354 | Core; phone-led |
| Review and rework | Yes | PC and phone | Rework re-resolves settings | 165 | Healthy |
| Photo Optimize page | Yes | PC, Advanced only | UX-08 | 0 | 146 controls, no use |
| Learning experiments | Yes | PC full; phone one-variable | Narrow publish rules | 138, falling | 281 controls |
| Recipes | Yes | PC and phone | S-04, S-05 | 36 clip; 75 picture, 73 of them scripted on 24 Dec | Clip recipes are the working promotion path |
| Storyboard and multi-shot | Yes | PC; phone part | UX-14 | Unknown | Two record types |
| Movie Clips | Yes | PC only | UX-11 | Unknown | |
| Native SVD | Yes | PC, Advanced only | UX-04, UX-17 | Unknown; no source row | Retire decision pending |
| Character training | Part | PC and phone | Cannot train | Unknown | In flight (CTW, CHAR-TRAIN) |
| Queue and history | Yes | Inside two PC pages; phone tab | S-06 | All jobs | No PC page of its own |
| Mac worker | Pilot | PC only, off by default | Cancel of a sent job not built | 3 of 300 sampled carry consent | Not qualified |
| Operator Site | Yes | Web | Duplicates three areas | Unknown | Retirement held (AUDIT-30) |

## 9. What would change these conclusions

| If this turned out true | Then |
|---|---|
| RT-02 shows identical phone summaries whatever the PC's state | S-01 drops from P0, and package UXM-06 is not needed |
| Most cancelled picture jobs are duplicates or mistakes, not cut-short runs | The proof-run idea in UXM-30 loses its reason |
| Rob does most picture batches from the PC by choice | PC layout matters more than this report assumes |
| The live phone build is current | S-17 closes |
| A real person finds the trial and proven paths faster in a two-room layout (RT-05) | Course B in part 3 gains ground |
