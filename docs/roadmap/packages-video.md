# Video packages (VIDEO-01 to VIDEO-15)

Open prompts only, kept word for word. State and what each one waits on: [ROADMAP.md](ROADMAP.md). A prompt leaves this
file when its row closes; git history keeps it. Every child's token line is 200,000; where a prompt says less, this wins.
Check paths and line numbers against current `main` before sending.


## Two kinds of package

- **Coding (hermetic):** a PR. Runs on any host. Tests, gates and CI stay hermetic: no GPU, no Comfy, no real job database.
- **PC run:** runs on Rob's PC (RTX 4070 Ti 12 GB, 64 GB RAM, PCIe Gen4) under the standing idle-GPU authority: start only on an empty app queue, phone submissions first, never beside a live job. Produces a local report and, where Rob has to judge, a blind sitting in the phone's To Rate tab. A PC run changes no repository file unless its prompt says so.

## What needs Rob's yes before a package starts

The orchestrator asks Rob and quotes his answer in the child's prompt. A child never takes these steps on its own judgment.

| Package | What Rob says yes to |
| --- | --- |
| VIDEO-02 | Repointing his machine-local Comfy settings to the new runtime (the old install stays as the rollback) |
| VIDEO-03B | Downloading the lightx2v 260412 I2V distill LoRAs (the 720p experts, about 30 GB, only if he asks) |
| VIDEO-04 | Merging the change from custom\_nodes "none" to an allow-list of StableNew's own nodes (owner review of the PR) |
| VIDEO-05B | Downloading the SVI 2.0 Pro LoRAs for Wan 2.2 (MIT) |
| VIDEO-05C | Going ahead after gate 2 (SVI Pro into the product) |
| VIDEO-06B | Nothing new if RIFLEx is left out; stock nodes |
| VIDEO-07B | Downloading MAGREF (about 16 GB fp8), and only after VIDEO-07A finds a licence he accepts |
| VIDEO-08 | His TRAIN-0 gate (training is still held for assessment only) |
| VIDEO-11 | The CAM-343 Fun Camera download (about 32 GB, already listed in CAM-343) |
| VIDEO-13B | Downloading the RelayVSR weights |
| Any default change | Making a winning arm the default is always a separate small PR that waits for Rob |

## Order and gates

| Wave | Packages | Gate at the end |
| --- | --- | --- |
| 1. Runtime and motion | VIDEO-01, 02, 03A, 03B, 04, 15 | Gate 1: every canary passes on the new ComfyUI (VIDEO-02) |
| 2. Continue and length | VIDEO-05A, 05B, then 05C, 05D; 06A, 06B; 13A, 13B | Gate 2: SVI Pro beats today's Continue on the CONT-6 cases by CONT-6's own pass marks (VIDEO-05B) |
| 3. Identity | VIDEO-07A, 07B, 08, 09A, 09B | Gate 3: one method holds the face in Rob's blind rating |
| 4. Control | VIDEO-10A, 10B, 11, 12 | None; each is its own pick for Rob |

- Hard order: 01 → 02. 01 → 04 (same contract file and verifier). 04 → 05A, 06A's RIFLEx part, 09A, 10A. 02 → every PC run (they measure on the new runtime). 05B passed and Rob's yes → 05C → 05D.
- Can run side by side: 03A beside 01 (different files). 07A and 12 any time (no code on shared files). 06A's stock-node part any time after 01.
- Suggested first three for the orchestrator: VIDEO-01, VIDEO-03A, then VIDEO-04 as soon as 01 merges.

## Lanes, model and merge

| Package | Kind | Model and effort | Expected usage (estimate, cache read) | Merge |
| --- | --- | --- | --- | --- |
| 01 Newest ComfyUI runtime contract | Coding plus a disposable build on the PC | Sonnet 5.5 high | 6 to 10M | Rob reviews |
| 02 Canaries, promotion, new baseline, pinned memory | PC run | Sonnet 5.5 high | 4 to 7M | No PR; promotion on Rob's yes |
| 03A Motion arms: 3-sampler schedule and 260412 | Coding | Sonnet 5.5 high | 5 to 8M | Standing rule (experimental, default unchanged) |
| 03B Motion rating | PC run | Sonnet 5.5 medium | 3 to 5M | No PR |
| 04 Owned-node path | Coding | Opus 5.5 high, plus a verify-change pass | 8 to 12M | Rob reviews |
| 05A SVI Pro node and single-clip arm | Coding | Sonnet 5.5 high | 6 to 9M | Rob reviews (new node) |
| 05B SVI Pro identity screen | PC run | Sonnet 5.5 high | 4 to 7M | No PR |
| 05C SVI Pro in Continue | Coding | Opus 5.5 high, plus a verify-change pass | 8 to 12M | Rob reviews |
| 05D SVI Pro in sequences and storyboards | Coding | Opus 5.5 high, plus a verify-change pass | 8 to 12M | Rob reviews |
| 06A Long clips with context windows | Coding | Sonnet 5.5 medium | 4 to 6M | Standing rule (experimental) |
| 06B Long clip run | PC run | Sonnet 5.5 medium | 3 to 5M | No PR |
| 07A MAGREF licence check and arm | Coding | Sonnet 5.5 high | 5 to 8M | Standing rule if the licence check passes |
| 07B MAGREF identity screen | PC run | Sonnet 5.5 medium | 3 to 5M | No PR |
| 08 Distill A/B in the character LoRA pilot | PC run, after TRAIN-0 | Sonnet 5.5 medium | 3 to 5M | No PR |
| 09A Video face detailer nodes and workflow | Coding | Sonnet 5.5 high | 7 to 10M | Rob reviews (new nodes) |
| 09B Face detailer run | PC run | Sonnet 5.5 medium | 3 to 5M | No PR |
| 10A Time-to-Move node and drag-video maker | Coding | Sonnet 5.5 high | 7 to 10M | Rob reviews (new node) |
| 10B Time-to-Move run | PC run | Sonnet 5.5 medium | 3 to 5M | No PR |
| 11 CAM-343 with Fun Camera plus Uni3C | Coding then PC run | Sonnet 5.5 high | 6 to 9M | Standing rule for the code |
| 12 Wan-Move design | Design reply, no repo change | Opus 5.5 high | 3 to 5M | Nothing to merge |
| 13A Finishing arms: RelayVSR, FILM, Deflicker | Coding | Sonnet 5.5 high | 5 to 8M | Standing rule (opt-in, defaults unchanged) |
| 13B Finishing run | PC run | Sonnet 5.5 medium | 3 to 5M | No PR |
| 15 torch.compile A/B | PC run | Sonnet 5.5 medium | 2 to 3M | No PR |

- No package uses extra high effort, following the token rules of 13 December. The three risky coding packages (04, 05C, 05D) use Opus 5.5 high with a separate verify-change pass instead.
- Each package is sized for one worker. A child that sees it will not fit stops and reports with a proposed split, rather than going on.

## Overlap with work already running

- **POSE-CACHE-64 and WARM-FAMILY-64:** both touch how A14B and Fun Control models load and stay warm. VIDEO-02 measures after they merge or notes which of them was on. VIDEO-15 waits for WARM-FAMILY-64, since compile and keep-warm interact.
- **Direct-runner checks (LTX, TI2V keep-warm, pinned memory):** VIDEO-02's pinned memory A/B runs only if the direct-runner pinned check has not already answered it on the new runtime. Do not run both.
- **CAM-343:** VIDEO-11 extends the existing CAM-343 evaluation; it is not a second camera package. If a CAM-343 child is running, VIDEO-11 waits.
- **STORY-MIX and storyboard work:** VIDEO-05D edits the sequence and storyboard hand-off. Before it starts, the orchestrator checks for open PRs on src/video/sequence\_*.py and src/video/storyboard\_*.py and waits.
- **AUDIT-28 (video tab test driver):** any package that adds a control to the desktop video tab (05C, 06A, 07A, 10A, 13A) uses the driver if AUDIT-28A has merged, and checks for an open AUDIT-28 PR on the same test files first.
- **AUDIT-29 (executor split):** image path only. No VIDEO package touches src/pipeline/executor.py.
- **PHONE-UX packages:** 05C and 05D need phone parity for Continue. Check for open PHONE-UX PRs on the phone Continue screens before they start.
- **Workflow registry:** 03A, 05A, 06A, 07A, 11 and 13A each register new experimental versions in src/video/workflow\_registry.py or a catalog module. Run at most two of them at once and rebase the second; the conflict is one registration line.

## Shared rules (append to every package prompt, word for word)

```
Rules for this session (shared by every VIDEO package):
- AGENTS.md governs. Where this prompt and the repository's rules disagree, the repository wins: stop and report.
- Read AGENTS.md by section: grep its headings and read sections 5, 7 and 8 only. Do not read it whole.
- Never read a file over about 400 lines whole. Grep for the name you need, then read that line range. Read each file once and keep notes in your reply instead of re-reading. src/video/workflow_catalog_wan_a14b.py is over 1,000 lines.
- Make your own fresh worktree from current origin/main, on a branch named claude/<package id in lower case>. Never work in or touch the owner's running checkout, his job database, his packs or his output folders, except where a PC-run prompt names the step.
- Record the start time and session id before any discovery, as docs/AI_MODEL_SELECTION.md asks. Record the Model / usage line from python tools/usage_report.py at closeout, so it covers the whole session.
- A "Needs" line names earlier work. Check that each item is on main before you start (git log --oneline origin/main, searched for its id). If one is missing, stop and report. Do not build around it.
- A "Rob's yes" line names a step only the owner can approve. Take that step only if this prompt quotes his yes. Without it, do everything else and stop before that step.
- Open the files named under "Open first" before anything else. Line numbers are from 13 December 2026 (commit 6daf9e6) and may have moved, so find things by name.
- Docs: docs/doc_budget.json lists frozen docs. They may shrink and never grow. STATUS.md is at its 150-line cap: add no line. Write no new work-package document. Evidence goes in the PR body or the PC-run report. If you touched a document, run python tools/ci/doc_budget.py before the gate.
- Baselines (tools/ci/*_baseline.json and tools/ci/census_timings.json) change only through their own tool's update command, never by hand. Never raise a ceiling to make the work fit: stop and report.
- New workflow versions are experimental with per-job opt-in, hash-pinned, and leave every existing version byte-identical. No default changes in a VIDEO package: a default change is its own PR for the owner.
- Our own ComfyUI nodes: write them from the method's paper or from code under a permissive licence (MIT, Apache 2.0, BSD), with attribution in the file header. Never copy GPL code (KJNodes is GPL-3.0). Never vendor, install or load a third-party node pack.
- Tests, gates and CI stay hermetic. In a coding package, run nothing on a GPU, start no Forge, Comfy or AI worker, and open no real job database.
- PC runs: only on an empty app queue, phone submissions first, never beside a live job. Stop at the first sign of GPU device loss or host commit above 90% and report; do not retry. Downloads only where this prompt quotes Rob's yes, from the named repository, checked against the pinned SHA-256. Put the report under reports/<package id in lower case>/ in the owner's checkout (not committed). Anything Rob has to judge goes to him as one blind sitting through register_rating_task (src/video/video_eval_rating_task.py), so it lands in the phone's To Rate tab.
- Validation for coding packages: the focused tests named here first, then one run of python tools/ci/run_pr_gate.py in the foreground with its output sent to a file. Wait for it in the same turn. Read only the verdict and the failures. Hosted CI is the full-suite verdict. No local full suite.
- If the work needs a decision this prompt did not settle, a wider scope than it names, or a third repair pass, stop and report. Accept no new scope in this session: an extra piece needs its own package.
- Push the branch and open a PR from the repository template. Merge only if this prompt says the standing rule applies, and then only as AGENTS.md section 5 allows: the required, full-suite and windows checks green, plain gh pr merge, never --auto, --admin or a CI skip.
- Send no interim messages. Report once, when the PR is open, the run is done or you are blocked, in at most 150 words: PR number or report path, gate verdict or measured result, any decision you need, and files you changed that were not named here.
```

## Work packages

### VIDEO-01B. New workflow versions for ComfyUI v0.48.2 (report item 1, part B)

Part A (the pinned runtime contract, PR 877) is on main. Part B registers one new version of each Wan, TI2V and Animate-2
workflow for v0.48.2, changing only version identity and qualification provenance; older versions stay byte-identical and
`picker_default` stays false until VIDEO-02 passes. Branch `claude/video-01b`. The owner reviews the pull request.

### VIDEO-02. Canaries, promotion, new baseline and pinned memory (report items 1 and 2; gate 1)

```
Work package VIDEO-02: canary runs on the new runtime, promotion, a new baseline, and the pinned memory A/B. Class: PC run. Model recommendation: Claude Code Sonnet 5.5, high effort. Expected usage: about 4 to 7M cache read.
Needs: VIDEO-01 merged. POSE-CACHE-64 and WARM-FAMILY-64 merged, or name which was on in the report.
Rob's yes: repointing his machine-local managed-Comfy settings to the new runtime. Quote it here: <orchestrator pastes Rob's answer>. Without it, run the canaries on the candidate through STABLENEW_COMFY_COMMAND and stop before promotion.
Why: VIDEO-01 proves the build, not the output. This is gate 1 for every later PC run.
Outcome: the new runtime is accepted or rejected on the owner's PC with measured figures, and promoted only on his yes. The pinned memory question is answered once.
Open first: docs/Subsystems/Video/PR-COMFY-RUNTIME-100_Managed_Comfy_Runtime.md sections Physical evidence, Resource gate and Machine-local production promotion. docs/Subsystems/Video/PR-VID-191_Comfy_v037_Runtime_and_Wan_Animate_2.md section Runtime switch (the uncommitted launch overrides).
Design:
- Canaries, each on v0.38.0 and on the candidate, same seeds: A14B lightx2v 4-step 81 frames 480p, cold and warm (the owner's figures on 64 GB were 129 s cold and 77 s warm); TI2V-5B 121 frames; Animate-2 121 frames; one existing SVI 2.0 sequence. Record wall time, peak VRAM, lowest free RAM, frames out, owned PID released, endpoint free.
- Check that fp8 fast compute now runs as fp8 (the v0.44 fix): note what the log or a timing difference shows.
- Output is not expected to be bit-identical. Put each canary pair, side by side, in one blind sitting so the owner can say whether anything got worse.
- Pinned memory: only if the direct-runner pinned memory check has not already answered it on this runtime. Three warm A14B runs with --disable-pinned-memory removed from a local, uncommitted launch only, against three with it. Watch commit charge; stop above 90% or at any device-loss sign.
- Promotion, on the owner's yes only: repoint his uncommitted presets/settings.json, keep the old file beside it, launch once through ComfyProcessManager, stop it, confirm no orphan. The v0.38.0 install stays as the rollback.
Done looks like: a report with the table above, the sitting registered, gate 1 pass or fail stated, and a recommendation on pinned memory (a separate owner PR would change the required flag).
Risk: medium. Pinning once took a 32 GB host to 98% commit and lost the GPU; the 64 GB host and Gen4 link change that, but stop early.
Own node: no.
Merge: no PR.
```

### VIDEO-03B. Motion rating (report items 3 and 4)

```
Work package VIDEO-03B: blind motion rating of the three arms against today's A14B. Class: PC run. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 3 to 5M cache read.
Needs: VIDEO-02 (gate 1 passed) and VIDEO-03A merged.
Rob's yes: downloading the 260412 distill LoRAs named in VIDEO-03A. Quote it here: <orchestrator pastes Rob's answer>. Without it, run arm (a) only.
Outcome: the owner's blind ratings of motion and detail, with timings, for today's version and arms (a), (b) and (c).
Open first: src/video/video_eval_suite.py, src/video/video_eval_motion.py and src/video/video_eval_motion_metrics.py by grep for how a suite and its metrics run; src/video/video_eval_rating_task.py (register_rating_task).
Design:
- Six start pictures from the existing motion eval suite, two seeds, 81 frames 480p: 4 arms x 6 x 2 = 48 clips. Same prompt per picture across arms.
- Record wall time and peak VRAM per clip and the suite's motion metrics.
- One blind sitting: per picture, which clip moves best and which looks best.
Done looks like: a report with the table, the ratings applied, and a recommendation. Making an arm the default is a separate owner PR.
Risk: low.
Own node: no.
Merge: no PR.
```

### VIDEO-04. The owned-node path (enabler for report items 5, 6, 9, 10 and 14)

```
Work package VIDEO-04: a path for StableNew's own ComfyUI nodes. Class: Architectural, runtime policy. Model recommendation: Claude Code Opus 5.5, high effort, with an independent verify-change pass (.claude/skills/verify-change) before the PR is marked ready. Expected usage: about 8 to 12M cache read.
Needs: VIDEO-01 merged (same contract file and verifier).
Rob's yes: this changes custom_nodes.policy from "none". The owner lifted the restriction for nodes we write ourselves; the PR still waits for his review.
Why: five recommendations need a small node of our own (SVI Pro conditioning about 50 lines, RIFLEx about 30, Time-to-Move about 150, face detailer, StoryMem). CONT-5 and CONT-6 already loaded an owned node through a private paths file; this makes that a governed product path instead.
Outcome: owned nodes live in the repository, are installed into the managed runtime by hash, are checked by the verifier, are declared by the workflows that use them, and have CPU tests. Any other node file still fails verification.
Open first: tools/runtime/verify_managed_comfy.py (check_custom_nodes, near line 149, and the policy check near line 81), config/managed_comfy_runtime.json (custom_nodes), src/video/comfy_runtime_setup.py, src/video/managed_comfy_runtime.py by grep for custom_nodes, src/video/comfy_dependency_probe.py, tools/qualification/cont5_identity/comfy_node/ and the part of tools/qualification/cont5_identity/README.md that explains how it was loaded.
Design:
- New folder comfy_nodes/stablenew/, one file per node, importing only torch and comfy. A header in each file names the source method and its licence.
- Contract: a policy value for owned nodes with an allow-list of owned files and their SHA-256. The verifier fails on any file not listed or with another hash. The runtime setup copies the listed files into the runtime's custom_nodes at install or launch and nothing else.
- Workflow specs declare the owned node classes they need, so ComfyDependencyProbe reports a missing or stale node before a job is admitted.
- A CPU test harness that imports an owned node with a stub of the comfy modules it uses and checks tensor shapes, following the CONT-5 node's tests.
- First tenant: move the CONT-5 hold-frames node into comfy_nodes/stablenew/ unchanged and point the CONT-5 harness at it, proving the path end to end. CONT-5's own tests keep passing.
- Write the licence rule (paper or permissive code with attribution, never GPL, never a third-party pack) in docs/runbooks/managed_comfy_runtime.md within its budget.
Done looks like: verifier and runtime tests cover allowed, unlisted and wrong-hash files; the probe reports a missing owned node; CONT-5 tests pass; verify-change pass done; PR open.
Tests: tests/system/test_managed_comfy_runtime.py, new tests for the owned-node policy and probe, and the cont5_identity tests.
Risk: medium. It is a security boundary: keep the allow-list strict and loopback launch unchanged.
Own node: this is the path for them.
Merge: wait for the owner's review.
```

### VIDEO-05A. SVI 2.0 Pro conditioning node and a single-clip arm (report item 5)

```
Work package VIDEO-05A: an owned SVI 2.0 Pro conditioning node and an experimental A14B workflow that uses it. Class: Standard, coding. Model recommendation: Claude Code Sonnet 5.5, high effort. Expected usage: about 6 to 9M cache read.
Needs: VIDEO-04 merged.
Why: CONT-3 lost the person in 8 of 8 Continue clips, and in CONT-6 (57 jobs) no method passed. SVI 2.0 Pro conditions every segment on the original picture plus the last latents of the previous segment, with no decode and re-encode in between.
Outcome: StableNewSVIProConditioning in comfy_nodes/stablenew/, and an experimental A14B SVI Pro workflow version that can take an optional file of previous-segment latents and writes its own last latents for the next segment.
Open first: src/video/workflow_catalog_wan_a14b_svi.py (svi_prompt_template, the adapter constants near line 88, build_wan_a14b_svi_spec), tests/video/test_vid_a14b_375_svi_sequence.py, comfy_nodes/stablenew/ as VIDEO-04 left it.
Read list: the SVI repository's description of SVI 2.0 Pro conditioning (MIT). Do not open KJNodes' WanImageToVideoSVIPro (GPL-3.0).
Design:
- Node inputs: anchor latent (the encoded start picture), optional previous latents (last N latent frames), length, optional motion_gain. Output: conditioning whose concat latent is anchor, then previous latents, then zero padding, with the mask set on latent frame 0 only, plus an empty latent of the right length.
- Save and load latents with core SaveLatent, LoadLatent and TrimVideoLatent where they fit; add no node for that.
- SVI 2.0 Pro LoRA files for Wan 2.2: pin the SHA-256 Hugging Face lists; the download is VIDEO-05B's.
- CPU tests: shapes for first segment and continuation, mask only on frame 0, padding length, motion_gain off is identity.
Done looks like: node and version registered, CPU and graph tests pass, PR open.
Tests: the new node tests, tests/video/test_vid_a14b_375_svi_sequence.py, the version tests.
Risk: medium. A still camera, colour drift and how hard the 4-step distill fights the SVI LoRA are the known failure modes; 05B measures them.
Own node: yes.
Merge: wait for the owner's review.
```

### VIDEO-05B. SVI Pro identity screen on the CONT-6 cases (report item 5; gate 2)

```
Work package VIDEO-05B: SVI Pro against today's Continue on the CONT-6 cases. Class: PC run. Model recommendation: Claude Code Sonnet 5.5, high effort. Expected usage: about 4 to 7M cache read.
Needs: VIDEO-02 (gate 1 passed) and VIDEO-05A merged. VIDEO-03B's result, if done, picks the motion arm.
Rob's yes: downloading the SVI 2.0 Pro LoRAs pinned in VIDEO-05A. Quote it here: <orchestrator pastes Rob's answer>.
Outcome: a pass or fail on gate 2, by CONT-6's own pass marks.
Open first: tools/qualification/cont6_three_in_a_row/README.md, plan.json, face.py and sittings.py. tools/qualification/cont5_identity/README.md for how CONT-5 chained jobs.
Design:
- Reuse the CONT-6 cases, pass marks and face scoring unchanged. Arms: today's Continue, and SVI Pro chaining latents directly in the harness (not through the app). If VIDEO-03B picked an arm, add SVI Pro with it as a third.
- Three segments in a row per case, the same seeds as CONT-6 where it recorded them.
- Write the harness as a new folder beside cont6_three_in_a_row, reusing its modules by import, not copy. This is the one repository change; it goes in a PR under the standing rule only if it has CPU tests and changes nothing under src/.
- One blind sitting: same person or not, per segment.
Done looks like: a report with pass marks per arm, timings, the face scores and the owner's ratings, and a clear gate 2 verdict.
Risk: medium.
Own node: uses VIDEO-05A's.
Merge: standing rule for the harness PR if it has one; otherwise no PR.
```

### VIDEO-05C. SVI Pro in Continue (report item 5)

```
Work package VIDEO-05C: Continue hands the next clip latents and the anchor, not a frame. Class: Architectural, lifecycle and persistence. Model recommendation: Claude Code Opus 5.5, high effort, with an independent verify-change pass before the PR is marked ready. Expected usage: about 8 to 12M cache read.
Needs: VIDEO-05B passed gate 2, and the owner's go-ahead. Quote it here: <orchestrator pastes Rob's answer>.
Outcome: when the SVI Pro version is chosen, Continue saves the clip's last latents as an artifact and the next job loads them with the original anchor picture. Other versions keep the frame hand-off unchanged. Replay records the latent artifact's hash.
Open first: src/video/follow_clip.py, src/video/handoff_frame.py, src/video/frame_retention.py, src/video/continuity_models.py, by grep for the hand-off. The phone Continue path: grep src/app/review_gateway_*.py for the Continue request.
Design:
- A latent artifact type beside the hand-off frame, written atomically, with its hash in the job record. Missing or stale latents fall back to the frame hand-off with a visible warning, never silently.
- The anchor is the first clip's start picture, carried through the chain.
- Phone and PC take the same path.
- If it will not fit one worker, stop after the PC path and report.
Done looks like: tests for save, load, fallback and replay; phone parity test; verify-change pass; PR open.
Tests: the follow_clip, handoff_frame and frame_retention tests, the phone Continue parity tests, the new tests.
Risk: medium to high: persistence and replay.
Own node: uses VIDEO-05A's.
Merge: wait for the owner's review.
```

### VIDEO-05D. SVI Pro in sequences and storyboards (report item 5)

```
Work package VIDEO-05D: sequence and storyboard shots hand over latents and the anchor. Class: Architectural, lifecycle and persistence. Model recommendation: Claude Code Opus 5.5, high effort, with an independent verify-change pass. Expected usage: about 8 to 12M cache read.
Needs: VIDEO-05C merged. No open PR on src/video/sequence_*.py or src/video/storyboard_*.py.
Outcome: sequences and storyboard takes built on the SVI Pro version use VIDEO-05C's latent hand-off between shots, including resume after a stop.
Open first: src/video/sequence_frames.py, sequence_job_build.py, sequence_resume.py, sequence_ledger.py, storyboard_frame_cache.py, by grep for the hand-off frame. docs/Subsystems/Video/STORYBOARDS.md by section.
Design: follow VIDEO-05C's artifact and fallback exactly. A resumed sequence reloads the saved latents or falls back with a warning. Cuts and two-shot clips keep the frame hand-off.
Done looks like: tests for build, resume and fallback; verify-change pass; PR open.
Tests: the sequence and storyboard tests that name the hand-off, the new tests.
Risk: medium to high.
Own node: uses VIDEO-05A's.
Merge: wait for the owner's review.
```

### VIDEO-06A. Long single clips with core context windows (report item 6)

```
Work package VIDEO-06A: an experimental A14B version for 161 and 241 frame clips using core context windows with retain_first_frame. Class: Standard, coding. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 4 to 6M cache read.
Needs: VIDEO-01 merged. The optional RIFLEx part needs VIDEO-04 merged.
Why: past 81 frames today's clips loop and drift. Core WanContextWindowsManual (in v0.38.0's nodes_context_windows.py) has retain_first_frame, which keeps the start picture in every window. No one has published Wan 2.2 I2V results, so this is a test.
Outcome: one experimental version with frame count 161 or 241 and controls for window length and overlap with safe ranges.
Open first: src/video/workflow_catalog_wan_a14b.py (the current version's graph builder), src/video/workflow_frame_count.py, .claude/skills/add-video-workflow.
Design: stock nodes. retain_first_frame on. If VIDEO-04 is merged, add StableNewRiflexPatch (about 30 lines, from the RIFLEx paper) as an off-by-default control; otherwise leave it out and say so.
Done looks like: version registered, graph and frame-count tests pass, PR open.
Tests: the A14B catalog tests, workflow_frame_count tests, new graph tests.
Risk: low in code; time grows with each window.
Own node: optional (RIFLEx).
Merge: standing rule applies.
```

### VIDEO-06B. Long clip run (report item 6)

```
Work package VIDEO-06B: 161 and 241 frame clips against today's 81. Class: PC run. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 3 to 5M cache read.
Needs: VIDEO-02 (gate 1) and VIDEO-06A merged.
Design: six start pictures, one seed, 81 (today), 161 and 241 frames, RIFLEx off and on if present. Record wall time, peak VRAM, lowest free RAM. One blind sitting: loops, drift, identity at the end of the clip.
Done looks like: a report and the owner's ratings, with a recommendation on the longest length worth offering.
Risk: medium: watch host commit at 241 frames.
Own node: optional.
Merge: no PR.
```

### VIDEO-07A. MAGREF licence check and arm (report item 7)

```
Work package VIDEO-07A: check MAGREF's licence, then add an experimental reference-to-video version. Class: Standard, coding. Model recommendation: Claude Code Sonnet 5.5, high effort. Expected usage: about 5 to 8M cache read.
Needs: nothing for the licence check; VIDEO-01 merged for the version.
Why: MAGREF (a Wan 2.1 I2V-14B fine-tune, standard I2V path) scores 0.595 identity in its paper against Phantom 0.492. Its model page showed no licence on 13 December.
Outcome: first, the licence as the model's own repository and paper state it. If there is no licence, or it bars the owner's use, stop and report that alone. If it allows it: an experimental workflow version and a small reference-canvas composer in StableNew's own Python that lays out the reference pictures and mask before upload.
Open first: the MAGREF model page and repository (licence files and README). Then src/video/workflow_catalog_wan_a14b.py for the I2V graph pattern, src/video/workflow_source_preparation.py, .claude/skills/add-video-workflow.
Design: pin the fp8 weights' SHA-256 (about 16 GB); the download is VIDEO-07B's. The composer is pure Python with unit tests. No own node.
Done looks like: a licence finding, and if allowed a registered version with tests and a PR.
Tests: new composer and graph tests, the version tests.
Risk: medium: Wan 2.1 motion is weaker than 2.2.
Own node: no.
Merge: standing rule applies if the licence check passed.
```

### VIDEO-07B. MAGREF identity screen (report item 7)

```
Work package VIDEO-07B: MAGREF as the start of a segment against today's start. Class: PC run. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 3 to 5M cache read.
Needs: VIDEO-02 (gate 1) and VIDEO-07A merged with a licence the owner accepted.
Rob's yes: the MAGREF download, about 16 GB. Quote it here: <orchestrator pastes Rob's answer>.
Design: the CONT-6 cases' first segments, scored with the CONT-6 face module; arms today's start and MAGREF with the case's reference pictures. Timings and VRAM. One blind sitting: same person, and motion quality.
Done looks like: a report and ratings, feeding gate 3.
Risk: medium.
Own node: no.
Merge: no PR.
```

### VIDEO-08. Distill A/B in the character LoRA pilot (report item 8)

```
Work package VIDEO-08: when the TRAIN-0 pilot has a first low-noise character LoRA, test how the distill LoRA interacts with it. Class: PC run. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 3 to 5M cache read.
Needs: the owner's TRAIN-0 gate passed and a first character LoRA trained (training stays held for assessment only until he says otherwise). Quote his yes here: <orchestrator pastes Rob's answer>.
Why: the 4-step distill LoRA may wash out a character LoRA's face. musubi rates image-only Wan training as possible at 12 GB.
Open first: docs/Subsystems/Training/Character_Embedding_Workflow_v2.6.md (TRAIN-0; frozen, do not edit it).
Design: arms on the low-noise expert: character LoRA with distill off (more steps), distill at 1.0, distill reduced (about 0.6 to 0.8) with the character LoRA at 1.0 to 1.3. Six prompts, two seeds, CONT-6 face scoring, one blind sitting.
Done looks like: a report naming which setting holds the face, feeding gate 3.
Risk: medium.
Own node: no.
Merge: no PR.
```

### VIDEO-09A. Video face detailer nodes and workflow (report item 9)

```
Work package VIDEO-09A: owned nodes that track a face, crop it, run a low-denoise pass and paste it back. Class: Standard, coding. Model recommendation: Claude Code Sonnet 5.5, high effort. Expected usage: about 7 to 10M cache read.
Needs: VIDEO-04 merged.
Why: repairs a drifted face in a finished clip, and pairs with VIDEO-08's character LoRA.
Outcome: StableNewFaceDetail (two or three nodes in comfy_nodes/stablenew/) and an experimental finishing workflow version that takes a finished clip.
Open first: comfy_nodes/stablenew/ as VIDEO-04 left it, src/video/clip_finishing.py, src/video/restoration/temporal.py, tools/qualification/cont6_three_in_a_row/face_box.py.
Design:
- Face boxes from a core ComfyUI face detection node in the pinned runtime. If the runtime has none, stop and report; do not add a third-party detector.
- Smooth the box over time, crop to a fixed square, run a low-denoise pass on the low-noise expert with an optional character LoRA, paste back with a feathered mask.
- CPU tests for box smoothing, crop and paste geometry and feathering.
Done looks like: nodes and version registered, tests pass, PR open.
Tests: new node tests, clip_finishing tests.
Risk: medium: seams and flicker at the paste.
Own node: yes.
Merge: wait for the owner's review.
```

### VIDEO-09B. Face detailer run (report item 9; gate 3)

```
Work package VIDEO-09B: the face detailer on drifted clips. Class: PC run. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 3 to 5M cache read.
Needs: VIDEO-02 (gate 1) and VIDEO-09A merged. VIDEO-08's LoRA if it exists.
Design: the CONT-6 clips that failed on identity, detailer off, on, and on with the character LoRA. CONT-6 face scores, timings, one blind sitting for identity and for seams or flicker.
Done looks like: a report and ratings; with VIDEO-07B and VIDEO-08, a gate 3 verdict.
Risk: medium.
Own node: uses VIDEO-09A's.
Merge: no PR.
```

### VIDEO-10A. Time-to-Move node and a drag-video maker (report item 10)

```
Work package VIDEO-10A: an owned Time-to-Move node and a rough drag-video maker. Class: Standard, coding. Model recommendation: Claude Code Sonnet 5.5, high effort. Expected usage: about 7 to 10M cache read.
Needs: VIDEO-04 merged.
Why: directed motion (drag a subject or move the camera) on the existing A14B with no new weights.
Outcome: StableNewTimeToMove (about 150 lines, dual-clock mask blend during sampling) from the Time-to-Move paper and code (Apache 2.0), and a small StableNew Python tool that makes a rough drag video and mask from a picture, a cut-out and a path.
Open first: comfy_nodes/stablenew/, src/video/workflow_catalog_wan_a14b.py, src/video/workflow_motion_guidance.py, src/video/motion_alignment_preparation.py.
Design: experimental version; the drag-video maker is pure Python with unit tests. If the method needs a sampler hook that core does not offer, stop and report what it needs.
Done looks like: node, maker and version registered with tests, PR open.
Tests: new node and maker tests, graph tests.
Risk: medium: untested with 4-step distills.
Own node: yes.
Merge: wait for the owner's review.
```

### VIDEO-10B. Time-to-Move run (report item 10)

```
Work package VIDEO-10B: does the drag move what it should. Class: PC run. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 3 to 5M cache read.
Needs: VIDEO-02 (gate 1) and VIDEO-10A merged.
Design: six pictures, one subject drag and one camera move each, at 4 steps and at the VIDEO-03B pick if any. Timings, one blind sitting: followed the path, and looks right.
Done looks like: a report and ratings, and whether it is worth a UI.
Risk: medium.
Own node: uses VIDEO-10A's.
Merge: no PR.
```

### VIDEO-11. CAM-343 with Fun Camera, plus a Uni3C arm (report item 11)

```
Work package VIDEO-11: run the existing CAM-343 camera evaluation, with Uni3C added from core. Class: coding, then PC run. Model recommendation: Claude Code Sonnet 5.5, high effort. Expected usage: about 6 to 9M cache read.
Needs: VIDEO-02 (gate 1). VIDEO-03B's result if done. No CAM-343 child running.
Rob's yes: the Fun Camera download listed in CAM-343 (about 32 GB). Quote it here: <orchestrator pastes Rob's answer>.
Why: pans, zooms and free camera paths. Uni3C is already in core (comfy_extras/nodes_model_patch.py at v0.38.0 and later); the repository's EDIT-CAM research note says it needs WanVideoWrapper, which is out of date.
Open first: docs/work_packages/CAM-343_camera_control_evaluation.md (frozen), src/video/join_camera.py and join_camera_step.py, tools/qualification/join_camera/, grep docs for EDIT-CAM-RESEARCH and Uni3C.
Design: add a Uni3C arm to the CAM-343 harness with core nodes; correct the one out-of-date sentence in the EDIT-CAM research doc within its budget; then run CAM-343's plan with both arms and one blind sitting.
Done looks like: a harness PR under the standing rule, and a report with ratings.
Risk: medium: heavy offload on 12 GB.
Own node: no.
Merge: standing rule applies for the code.
```

### VIDEO-12. Wan-Move design (report item 12)

```
Work package VIDEO-12: a design for drawn point-track control through core WanTrackToVideo. Class: Design, no repository change. Model recommendation: Claude Code Opus 5.5, high effort. Expected usage: about 3 to 5M cache read.
Needs: nothing.
Why: Wan-Move reports FVD 83.5 against Tora 100.4 in its paper; the node is core, but StableNew has no way to draw tracks.
Outcome: one design reply (no file in the repository): the weights to use, their size and licence, WanTrackToVideo's inputs at the pinned runtime, a track editor for the PC video tab and what the phone needs, the work split into packages, and the risks.
Open first: comfy_extras/nodes_wan.py WanTrackToVideo at the pinned tag, src/video/alignment_gestures.py, the desktop video tab's public methods (grep "^    def [a-z]" src/gui/views/video_workflow_tab_frame_v2.py).
Done looks like: the design reply, for the owner to pick from.
Risk: low.
Own node: no (UI work).
Merge: nothing to merge.
```

### VIDEO-13A. Finishing arms: RelayVSR, FILM and Deflicker (report item 13)

```
Work package VIDEO-13A: opt-in finishing options for RelayVSR upscaling, FILM interpolation and Deflicker. Class: Standard, coding. Model recommendation: Claude Code Sonnet 5.5, high effort. Expected usage: about 5 to 8M cache read.
Needs: VIDEO-01 merged and its tag shown to contain RelayVSRConditioning, VSRDecode and the Deflicker node.
Why: RelayVSR reports 29 to 36 fps at 1080p against SeedVR2's 0.79 (paper, A100). FILM has been core beside RIFE for a long time. Deflicker is core from v0.46.
Outcome: three opt-in options beside today's SeedVR2 and RIFE, defaults unchanged.
Open first: src/video/seedvr2_upscale.py, src/video/rife_runtime.py, src/video/video_interpolation.py, src/video/clip_finishing.py, by grep for how an option is chosen.
Design: core nodes only. RelayVSR uses TI2V-5B, which StableNew already has; pin the RelayVSR network weights' SHA-256 for VIDEO-13B. Tiling controls where the nodes offer them.
Done looks like: options registered with tests, PR open.
Tests: the seedvr2, rife and interpolation tests, new graph tests.
Risk: low in code; RelayVSR's 13.8 GB peak may not fit 12 GB.
Own node: no.
Merge: standing rule applies.
```

### VIDEO-13B. Finishing run (report item 13)

```
Work package VIDEO-13B: RelayVSR against SeedVR2, FILM against RIFE, Deflicker on and off. Class: PC run. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 3 to 5M cache read.
Needs: VIDEO-02 (gate 1) and VIDEO-13A merged.
Rob's yes: the RelayVSR weights download. Quote it here: <orchestrator pastes Rob's answer>.
Design: first, one RelayVSR fit test at 1080p with tiling; if it runs out of memory, report that and run the rest without it. Six finished clips: upscale arms, interpolation arms, deflicker on and off. Wall time, peak VRAM, one blind sitting.
Done looks like: a report and ratings, with a recommendation per option.
Risk: low.
Own node: no.
Merge: no PR.
```

### VIDEO-15. torch.compile A/B (report item 15)

```
Work package VIDEO-15: torch.compile on the A14B, measured. Class: PC run. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 2 to 3M cache read.
Needs: VIDEO-02 (gate 1) and WARM-FAMILY-64 merged.
Design: core TorchCompileModel on both experts, local uncommitted graph only. Cold first run (compile time), then five warm runs, against five without. Then one LoRA change to see the recompile cost.
Done looks like: a report with times; worth a version only if warm runs save more than a LoRA change costs.
Risk: low.
Own node: no.
Merge: no PR.
```

## Held, not written

- **VIDEO-14, StoryMem (report item 14):** waits for VIDEO-05B. If SVI Pro passes gate 2, StoryMem may not be needed. Its licence is CC BY-NC (non-commercial), and it would be a port of a wrapper node.

## Left out on purpose

- Anything the report ruled out (MiniMax H3, HoloCine, causal distills, SageAttention, GGUF and block swap, Lynx, BindWeave, SkyReels, FlashVSR).
- Work already running: POSE-CACHE-64, WARM-FAMILY-64 and the direct-runner checks.
- Changing any default. Each winning arm becomes a separate small PR for the owner.

## Not pinned down

- The exact ComfyUI tag (VIDEO-01 picks it) and whether it keeps Torch 2.14.
- File sizes and SHA-256 values for the 260412, SVI Pro and RelayVSR files; each coding package pins them from Hugging Face.
- Whether RelayVSR fits in 12 GB.
- MAGREF's licence.
- Usage figures are estimates from the earlier packages' measured runs, not measurements.
