# Audit packages (AUDIT-15 to AUDIT-29)

Open prompts only, kept word for word. State and what each one waits on: [ROADMAP.md](ROADMAP.md). A prompt leaves this
file when its row closes; git history keeps it. Every child's token line is 200,000; where a prompt says less, this wins.
Check paths and line numbers against current `main` before sending.


## Shared rules for AUDIT-15 to AUDIT-26 (append to every package prompt, word for word)

```
Rules for this session (shared by every AUDIT-15 to AUDIT-26 package):
- AGENTS.md governs. Where this prompt and the repository's rules disagree, the repository wins: stop and report.
- Make your own fresh worktree from current origin/main, on a branch named claude/<package id in lower case>. Never work in or touch the owner's running checkout, his job database, his packs or his output folders.
- Record the start time and session id before any discovery, as docs/AI_MODEL_SELECTION.md asks. End with the Model / usage line from python tools/usage_report.py.
- A "Needs" line names earlier work. Check that each item is on main before you start (git log --oneline origin/main, searched for its id). If one is missing, stop and report. Do not build around it.
- Open the files named under "Open first" before anything else. Line numbers are from 12 December 2026 and may have moved, so find things by name. Search docs/CODE_MAP.md and docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md for what you need and never read them whole. If docs/CODE_MAP.md is not in the checkout, make it with python tools/generate_code_map.py.
- Docs: docs/doc_budget.json lists frozen docs. They may shrink and never grow, and several have no room left. STATUS.md is at its 150-line cap: add no line, and edit a line only where this package changes what it states. Write no new work-package document unless this prompt names one. If you touched a document, run python tools/ci/doc_budget.py before the gate.
- Baselines (tools/ci/*_baseline.json and tools/ci/census_timings.json) change only through their own tool's update command, never by hand, and only where this prompt says so.
- Tests, gates and CI stay hermetic. Run nothing on a GPU, start no Forge, Comfy or AI worker, send nothing to a model, and open no real job database. Where a step needs the owner's PC, write it as numbered steps for him and say so in the PR.
- Deploy nothing. Delete no user data. Rename no required check.
- Validation: focused tests first (the ones named here plus those for what you touched), then one run of python tools/ci/run_pr_gate.py with its output sent to a file. Read only the verdict and the failures. Hosted CI is the full-suite verdict. No local full suite.
- If the work needs a decision this prompt did not settle, a wider scope than it names, or a third repair pass, stop and report.
- Push the branch and open a PR from the repository template. Merge only if this prompt says the standing rule applies, and then only as AGENTS.md section 5 allows: the required, full-suite and windows checks green, plain gh pr merge, never --auto, --admin or a CI skip.
- End with a report of at most 150 words: PR number, gate verdict, what only the owner's PC can confirm, any decision you need, and files you changed that were not named here.
```

## Packages AUDIT-15 to AUDIT-26

### AUDIT-15B. Pull requests run affected tests only (recommendation 15, part 2)

```
Work package AUDIT-15B: pull requests run affected tests only. Class: Architectural, CI configuration. Model recommendation: Claude Code Opus 5.5, high effort.
Needs: AUDIT-15A merged, at least two weeks of its miss reports, and a line the orchestrator adds below that begins "Owner answers:". Without that line, stop.
Outcome: pull request shards run only the selected tests, everything still runs on main each day and whenever the selector falls back, and the rule texts say so.
Open first: the files AUDIT-15A names, tools/ci/census_shards.py, tools/ci/census_timings.json, tools/ci/tree_evidence.py, tools/ci/run_pr_gate.py, tests/system/test_pr_gate.py, tests/tools/test_ci_harness_policy.py, tests/tools/test_ci_census_shards.py, tests/tools/test_ci_tree_evidence.py.
Design:
- This reverses PR-DEVEX-CI-160. Three texts state the opposite today and change in this PR: TESTING_AND_CI.md section 15 item 3, docs/StableNew_Coding_and_Testing_v2.6.md near line 132 ("There is no per-lane routing"), and tests/tools/test_ci_validation_plan.py (test_the_plan_has_no_lane_routing_left_to_rot and the check that "affected:" is not in the workflow).
- Open the PR as a draft first, with a plan in its description: each pinned test you will change and why, the fall-back list, and the miss rate AUDIT-15A measured. Then build.
- One routing policy only: selection is decided in tools/ci/validation_plan.py, never by paths in the workflow file.
- The full-suite check keeps its name and stays required. Renaming a required check changes branch protection, which is the owner's.
- The owner's answers decide: whether tests that import tools/operator_journey join the harness lane, whether the phone browser tests run on every change or only for gateway changes, and what miss rate is acceptable.
- tools/ci/census_timings.json is refreshed from full runs only, never from a selected run. A push to main may reuse pull request evidence (AUDIT-04, tools/ci/tree_evidence.py) only when that evidence was a full run.
- When the selector falls back, the run is the full set. Never an empty or partial run that reports green.
Tests: every test file named above stays green with its pins changed on purpose, plus tests for each fall-back case.
Merge: the owner reviews. Do not merge under the standing rule.
```

### AUDIT-17. Removal rule for phone feature flags (recommendation 17, the part the phone redesign does not cover)

```
Work package AUDIT-17: removal rule for phone feature flags. Class: Standard, compatibility policy. Model recommendation: Claude Code Sonnet 5.5, high effort.
Needs: PHONE-UX-29 merged (the phone contract from one source, from the phone redesign), and a line the orchestrator adds below that begins "Owner answers:" giving the age in days after which a rollout flag is retired and what the PC does when the gateway is too old to list a retired flag. Without both, stop.
Outcome: every phone feature flag has an added date and a kind, a test fails when a rollout flag outlives its age while the PC still branches on it, and the first batch of old flags is retired on the PC.
Open first: the single contract source PHONE-UX-29 created, services/review_gateway/review_gateway/sync_app.py (FEATURES, near line 108), tests/review_gateway_service/test_sync_api.py, src/app/phone_control/sections.py (the without= variants near line 207), src/app/review_gateway_sync.py (the receipt strippers near line 838).
Design:
- On 12 December 2026 there were 46 flag names, all added within 16 days and none ever removed, about 37 constants in 18 PC files, about 42 membership checks and 12 legacy variants.
- Each flag gets an added date and a kind, rollout or permanent, in the one contract source. Nothing else holds a second copy.
- A service test fails when a rollout flag is older than the owner's age and the PC still has a branch for a gateway without it. Its message says: retire it or mark it permanent.
- Retiring a flag means removing the PC's check, its legacy variant and its stripper. The gateway keeps listing every name, so an older PC keeps working.
- What the PC does with a gateway too old to list a retired flag is the owner's answer. Build exactly that and nothing wider.
- Retire at most ten flags here, oldest first. List the rest in the PR.
- The rule's text goes where PHONE-UX-30 put the as-built pages, or in REVIEW_GATEWAY.md if those do not exist yet. docs/runbooks/review_gateway.md has no room.
Tests: tests/review_gateway_service/test_sync_api.py, the phone control tests for each retired flag, and the new age test.
Merge: the owner reviews. Deploy nothing.
```

Owner answers: 30 days; the PC asks for a gateway update. A rollout flag retires 30 days after it is added; when the gateway is too old to list a retired flag, the PC shows "Phone gateway out of date, update it" and the affected phone features stay off. (20 Dec 2026)

### AUDIT-26. Move the two shared state modules to a leaf package (recommendation 26)

```
Work package AUDIT-26: move the two shared state modules to a leaf package. Class: Architectural, package boundaries. Model recommendation: Claude Code Sonnet 5.5, high effort.
Needs: AUDIT-03 merged (same ratchet tool and baselines). Run alone: it rewrites imports in about 160 files, so no other package may be open while it is.
Outcome: src/controller/runtime_state.py and src/gui/learning_state.py live in src/state/, every importer points there, and a ratchet stops src/state from importing the rest of src.
Open first: the two modules, the contents of src/state/, tools/ci/run_architecture_ratchets.py, tools/ci/architecture_baseline.json, tools/ci/ruff_ratchet_baseline.json (one of the two files has an entry near line 425), AGENTS.md section 2 (compatibility layers) and section 4.
Design:
- Both modules use only the standard library. On 12 December 2026 runtime_state was imported by about 30 statements in 29 source files, and outside controller and gui only CancelToken and CancellationError were used. learning_state was imported by 26 statements in 24 files, 17 of them in src/learning. Tests add about 40 statements in 37 files and 86 in 74.
- No shim and no re-export stays behind: AGENTS.md section 2 forbids a compatibility layer without a removal condition. Rewrite every importer, tests included, in this one PR.
- Be honest about the gain. By a static estimate this move does not shrink the 26-package import cycle. The PR promises removed edges (pipeline to controller, queue to controller, image backends to controller, most of learning to gui) and no new ones. Do not claim a smaller cycle unless the tool shows it.
- Ratchets: record the removed edges with python tools/ci/run_architecture_ratchets.py --update, because an unrecorded improvement also fails. Add the rule that src/state imports nothing from src outside itself. Update the ruff baseline through its own tool.
- docs/Subsystems/Learning/LEARNING.md names the old path (near lines 66 and 1261) and is frozen with 24 bytes of room. The new path is two characters longer in each place: check the budget.
- If docs/CODE_MAP.md is still committed, regenerate it in the same PR.
Tests: the architecture and ruff ratchets, and the focused tests for controller, gui and learning. Hosted CI is the verdict for the rest.
Merge: the owner reviews.
```

## How the two lanes run (AUDIT-28 and 29)

| Lane | Packages, in order | Model and effort | Merge |
|---|---|---|---|
| 28, video tab test interface | 28A, then 28B, then 28C | Sonnet 5.5 medium | Standing rule (tests only, low risk) |
| 29, executor split | 29A, then 29B, then 29C | 29A Opus 5.5 high, 29B Sonnet 5.5 high, 29C Opus 5.5 high | Rob reviews each (core image path) |

- The two lanes touch different files (tests/gui_v2 and tests/helpers against src/pipeline and tests/pipeline), so one child from each lane can run at the same time. Inside a lane, run one child at a time: each package lowers a ceiling or moves code that the next one builds on.
- Expected usage (estimates, cache read): 28A 4 to 6M, 28B 4 to 6M, 28C 3 to 5M, 29A 8 to 12M, 29B 6 to 10M, 29C 8 to 12M.
- No package uses extra high effort, following the token rules of 13 December. The CODE-HEALTH plan suggested extra high for slice 8's thread work; 29A asks for Opus 5.5 high and a separate verify-change pass instead.

## Overlap with work already running (AUDIT-28 and 29)

- **AUDIT-26 (layering, 15 to 26 set):** it moves src/controller/runtime_state.py into src/state, and src/pipeline/executor.py imports CancellationError from it (line 114). Do not run a 29 package while AUDIT-26 is open. Whichever merges second rebases; the conflict is one import line.
- **AUDIT-15A and 15B (test routing):** 28 adds one helper imported by many video tab tests. No shared files, but if 15B's affected-test selection is live, a change to that helper selects all video tab tests. That is correct behaviour, not a conflict.
- **AUDIT-23C (lazy tabs):** the video tab stays built at startup, so no overlap.
- **PHONE-UX packages:** none touch src/pipeline/executor.py or the desktop video tab tests. tests/gui_v2/test_phone_clip_parity.py (in 28C) is the one shared-looking file; it is a PC-side test.
- **Video feature work (STORY-MIX, CAM-343 and others):** these regularly edit the same video tab tests that 28 migrates (STORY-MIX-1 edited test_v1_6_continue_panel.py). Before each 28 child starts, the orchestrator checks for an open PR on the files in its list and waits if there is one.
- **Image work on executor.py:** 28 commits touched it in the last month. Before each 29 child starts, the orchestrator checks for an open PR that changes src/pipeline/executor.py and waits if there is one.
- **The CODE-HEALTH plan:** 29A is slice 8 of docs/work_packages/CODE-HEALTH_appcontroller_executor_review.md, which Rob approved for later on 28 November 2026 ("PRs 1–6 now, 7–8 later"). Slices 1 to 6 are merged. Slice 7 (the AppController sidebar contract) is not part of this and stays unstarted.

## Shared rules for AUDIT-28 and AUDIT-29 (append to every package prompt, word for word)

```
Rules for this session (shared by every AUDIT-28 and AUDIT-29 package):
- AGENTS.md governs. Where this prompt and the repository's rules disagree, the repository wins: stop and report.
- Read AGENTS.md by section: grep its headings and read sections 5, 7 and 8 only. Do not read it whole.
- Never read a file over about 400 lines whole. Grep for the name you need, then read that line range. Read each file once and keep notes in your reply instead of re-reading. src/pipeline/executor.py and src/gui/views/video_workflow_tab_frame_v2.py are each over 4,000 lines.
- Make your own fresh worktree from current origin/main, on a branch named claude/<package id in lower case>. Never work in or touch the owner's running checkout, his job database, his packs or his output folders.
- Record the start time and session id before any discovery, as docs/AI_MODEL_SELECTION.md asks. Record the Model / usage line from python tools/usage_report.py at closeout, after the PR is open, so it covers the whole session.
- A "Needs" line names earlier work. Check that each item is on main before you start (git log --oneline origin/main, searched for its id). If one is missing, stop and report. Do not build around it.
- Open the files named under "Open first" before anything else. Line numbers are from 13 December 2026 (commit 2b027ed3) and may have moved, so find things by name.
- Docs: docs/doc_budget.json lists frozen docs. They may shrink and never grow. docs/work_packages/CODE-HEALTH_appcontroller_executor_review.md is frozen. STATUS.md is at its 150-line cap: add no line. Write no new work-package document. If you touched a document, run python tools/ci/doc_budget.py before the gate.
- Baselines (tools/ci/*_baseline.json and tools/ci/census_timings.json) change only through their own tool's update command, never by hand, and only where this prompt says so. Never raise a ceiling to make the work fit: if it does not fit, stop and report.
- Behaviour does not change. Where a test's assertion would have to change for reasons other than how it reaches the code, stop and report.
- Tests, gates and CI stay hermetic. Run nothing on a GPU, start no Forge, Comfy or AI worker, and open no real job database.
- Validation: the focused tests named here first, then one run of python tools/ci/run_pr_gate.py in the foreground with its output sent to a file. Wait for it in the same turn. Read only the verdict and the failures. Hosted CI is the full-suite verdict. No local full suite.
- If the work needs a decision this prompt did not settle, a wider scope than it names, or a third repair pass, stop and report. Accept no new scope in this session: an extra piece needs its own package.
- Push the branch and open a PR from the repository template. Merge only if this prompt says the standing rule applies, and then only as AGENTS.md section 5 allows: the required, full-suite and windows checks green, plain gh pr merge, never --auto, --admin or a CI skip.
- Send no interim messages. Report once, when the PR is open or when you are blocked, in at most 150 words: PR number, gate verdict, any decision you need, and files you changed that were not named here.
```

## Packages AUDIT-28 and AUDIT-29

### AUDIT-29C. Move ADetailer into its own module and break up run_adetailer (recommendation 29, part 3)

```
Work package AUDIT-29C: ADetailer in its own module, with run_adetailer broken into phases. Class: Architectural, behaviour-preserving. Model recommendation: Claude Code Opus 5.5, high effort, with an independent verify-change pass before the PR is marked ready. Expected usage: about 8 to 12M cache read.
Needs: AUDIT-29B merged, and no open PR that changes src/pipeline/executor.py or ADetailer.
Outcome: run_adetailer (782 lines, complexity 123 in the audit) and run_adetailer_stage live in src/pipeline/stages/adetailer.py. run_adetailer is a short function that calls a few named phase functions, and no function in the module passes about 200 lines. Pipeline keeps one-line forwards with the same signatures.
Open first: src/pipeline/stages/ as AUDIT-29B left it (follow its pattern), run_adetailer (near line 2297 of executor.py) and run_adetailer_stage (near 4790), read by line range. tests/pipeline/test_adetailer_progress_semantics.py and the other tests that name run_adetailer (10 files).
Design:
- Characterization first, as in AUDIT-29B: for each branch of run_adetailer the tests can reach (face and hand passes, Z-Image's locked shift, the built-in face mask minimum, skip and failure paths), record the payloads sent to the fake client and the artifacts written. Commit and pass them on the old code.
- Then move both functions to the new module, looking up patched executor names at call time as AUDIT-29B did.
- Then, in a separate commit, split run_adetailer along its natural phases (for example: prepare inputs, per-detector pass, merge and write). Pass state between phases as arguments and return values, not new attributes on the Pipeline. Keep the order of every call to the client, the status sink and the artifact writer exactly as before; the characterization tests prove it.
- Recent ADetailer fixes are behaviour to keep, not to tidy: 3f79d466 (Z-Image passes at the locked shift) and 54d0072c (face minimum mask ratio 0.0).
- The module must stay at or under 800 lines. If it cannot without changing behaviour, stop after the move and report.
- Lower the executor's ceilings and record the new module's entries through each check's own update command. Complexity entries for the new module will be lower than the old one; record them, do not copy the old number.
- Docs: no change.
Tests: the new characterization tests, the ten files that name run_adetailer, test_adetailer_progress_semantics.py, test_stage_artifact_characterization_ch2.py and test_stage_admission_sequence_characterization_ch5.py, all unchanged.
Merge: wait for the owner's review.
```

## Left out on purpose

- Test interfaces for tabs other than the video tab. The video tab tests hold about a quarter of the private reaches in tests/gui_v2 (356 of about 1,426) and are the ones recommendation 27 needs. Other tabs can follow the same pattern later as their own packages.
- CODE-HEALTH slice 7 (AppController's sidebar and stage-card state). Rob approved it for later, it is not part of recommendation 29, and its plan says it may not be worth its risk.
- Moving the image family branches out of run_txt2img_stage (CODE-HEALTH decision 14 and P4-5). 29B moves them with the body and changes nothing in them.

## Not pinned down

- Whether a 29 package can keep every moved module under 800 lines. txt2img and ADetailer are close, and the packages stop rather than raise a ceiling.
- The exact count of private reaches, since tests that name the tab something other than tab were not counted. 28C widens the count.
- Expected usage figures are estimates from the first 14 packages' measured runs, not measurements.
