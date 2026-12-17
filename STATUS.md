# StableNew current state

Updated: 2026-12-08

Current state only: baseline, capabilities, decisions, next steps, holds and debt. Capped and checked by `tools/ci/ci_truth.py` and `docs/DOC_BUDGET.md`. It does not narrate pull requests; detail lives in `docs/Subsystems/` and
`docs/work_packages/`. The text before the 2026-12-07 condensation: `git show 68d10d53:STATUS.md`.

## Baseline

- Product v2.6 MVP, release proof complete. Remote `destroyer42/StableNew2`, default branch `main`.
- Canonical path: `Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr -> Handler -> Artifacts/History`. Fresh work is queued, the NJR is immutable, lifecycle belongs to the SQLite repository,
  replay makes a new NJR with lineage, and nothing creates a second runner. Authority: `AGENTS.md`, `docs/ARCHITECTURE_v2.6.md`.
- CPython 3.14 standard-GIL only. Windows pins: `constraints/windows-py314-cu130.txt`; dev/CI tools: `requirements-dev.txt`. Managed Forge Neo and managed Comfy are pinned separately and never share the application environment.
- Version is 1.1 plus the commits since `.stableNew_version.txt` changed, shown in the title bar and About box and recorded in each job's provenance.
- Single-node, same-process execution. App settings are per-user in `%LOCALAPPDATA%\StableNew\Settings`.
- Approved (production) video: native SVD XT, Wan2.2 I2V-A14B 4-step and its full-picture workflows, TI2V-5B 1.2.0 and 1.3.0, TI2V-5B 720p. Every other workflow is experimental: Queue warns and records the job's own opt-in.
- Warn, don't block: no VRAM or RAM number refuses or stops a production job; a real out-of-memory failure names the warning. Only unreadable figures, no CUDA device and `not_qualified` refuse
  (`docs/Subsystems/Video/VIDEO_PIPELINE.md` section 4.4). Unqualified checkpoints run with a warning; SDXL-only features refuse a positively identified other family.

## What `main` enforces (all PRs)

- `main` is protected: a PR is required; no force push or deletion. Required checks: `required`, `full-suite`, `windows`. Docs-only changes take a cheap path. Local run: `python tools/ci/run_pr_gate.py` (`--parity`, `--full`).
- Ratchets only allow recorded debt to shrink (baselines under `tools/ci/`; `python tools/ci/ci_truth.py --ratchets` prints the current figures).
- Live documents have byte budgets with no skip: `docs/DOC_BUDGET.md`.
- A PR skips the harness tests its change cannot reach (pushes to `main` run everything), but source-scanning harness tests run on every change under their trees (PR 891); changing or deleting tests runs a coverage guard (`docs/Subsystems/Testing/TESTING_AND_CI.md`).
- Workflows are SHA-pinned, the token is read-only, no workflow runs fork code with secrets. Flaky tests are repaired or quarantined with an owner and expiry (`tests/quarantine/README.md`).

## Capabilities

The living documents own the detail (`docs/Subsystems/README.md`). They and the code win over per-PR records.

**Image** (`docs/Subsystems/Image/IMAGE_PIPELINE.md`, `docs/Subsystems/Image/MODEL_PROFILES.md`)

- Forge is the default backend; the managed ComfyUI can be the default instead (SDXL and Qwen-Image txt2img only); A1111 is the rollback path.
- Profiles: SDXL, FLUX.2 Klein 4B, Z-Image-Turbo (FP8 and bf16, locked recipe, up to two pinned LoRAs), Qwen-Image, FLUX.1 dev/schnell, Ideogram 4. Physical qualification is mostly absent.
- Z-Image defaults: img2img denoise 0.6; re-work face and hand 0.5; the owner's packs run face 0.2 with the hand pass off.
- GPU-BATCH-1208 (2026-12-08, not rated; local `qual\gpu-batch-1208\RESULTS.md`): completed Klein 9B (still `NO_GO_RESOURCE_RISK` with a warning), FLUX.1 dev Q4_K_S at
  30 steps, Z-Image + face ADetailer (free RAM fell to 1.2 GB), Qwen-Image 1328, Ideogram 4 at 1024. Ideogram 4 at 1536 ran out of VRAM (1.85 GiB short). Z-Image refuses a weighted prompt.
- Not re-run on the GPU since MODEL-FIX: juggernautZ fp8. flux3Klein int8 is an unsupported layout.
- Approved image limits warn instead of refusing: Z-Image masked edits and outpaint, other FLUX.1, Ideogram 4 and Qwen-Image sizes, other FLUX.1 steps and guidance, Diffusers low VRAM. Only FLUX.1
  30 steps (passed) and Ideogram 4 1536 (out of VRAM) have run on the GPU.
- Default upscaler `4xUltrasharp_4xUltrasharpV10`; the host-RAM unsafe band starts at 4.3 MP.
- SDXL ControlNet (OpenPose, Canny, Depth; real-model output unqualified). New ADetailer jobs change only detected regions and need the Forge companion extension (`-SyncOwnedExtensions`).
- Review workspace: Retain / Discard / Re-work, lanes, mask editing and outpaint; Discard is reversible (`output/_archive`). Smart Review is opt-in, suggestions only, unqualified (`docs/Subsystems/GUI/PHOTO_REVIEW_REPROCESS.md`).
- PromptPacks, Photo Optimize, History browser, Iterate from History, Compare with Parent, batch operations.
- Learning (`docs/Subsystems/Learning/LEARNING.md`): designed experiments, ratings, comparisons and guided findings. Nothing is published or applied without an explicit action; observed evidence proposes tests, never defaults.

**Phone** (`docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md`, `docs/runbooks/review_gateway.md`)

- Self-hosted review gateway (Proxmox, Tailscale, outbound-only PC sync, keepers to Immich) is deployed and in use; last recorded deploy `7bd48cc5` (staging and production, 2026-12-16). The Operator Site (`docs/runbooks/stablenew_operator_site.md`) is to
  retire.
- Review, Lanes, Create (packs, clips, recipes, movements, Learning tests, AI help), Queue and rating; requests wait for an away PC. Queueing is on per phone by default with no quota. The AI buttons say whether the AI would answer, and an answer outlives its sheet (REVIEW_GATEWAY 20). Motion ideas follow saved and kept phrases (section 26).
- The phone makes a Storyboard from a picture or clip (nothing is queued) and branches a take. Do ▾ continues or redoes selected clips (BATCH-CONTINUE, REVIEW_GATEWAY 54). Batch motion lines (65). Run again replays or varies an image job (PHONE-RERUN, 55). Not tried on a phone.
- Make a clip's About this engine sheet shows an engine's state, warnings, length, last 10 results and ratings, and offers Align on the Follow engine (PHONE-ENGINE, REVIEW_GATEWAY 60).
- Many phone features had hermetic and headless-browser tests only at merge; the gateway document records which.
- Update and restart of the live checkout (desktop and phone) has not yet updated the owner's real checkout.

**Video** (`docs/Subsystems/Video/VIDEO_PIPELINE.md`)

- Make Video default: A14B full picture with Comfy Kitchen attention (`wan22_i2v_a14b_4step_full_picture_v1` 1.3.0, the ComfyUI 0.48.2 copy of 1.2.0); `wan22_i2v_a14b_4step_full_picture_standard_v1` is the fallback. Neither is ledger-qualified.
- Driving video: Wan-Animate-2 (experimental, per-job consent) at 1.6.0 (the 0.48.2 copy of 1.4.0), 121 frames, by owner pin (PR #741). TI2V-5B is 1.7.0 in the picker (the 0.48.2 copy of 1.6.0); the two-shot driven shot stays 81 frames. Follow a whole driver (PR #742) is opt-in, not GPU-verified. ComfyUI 0.48.2 is live (2026-12-16) and its run copies are the picker versions (COMFY-0482-PICKER, 2026-12-17; GPU check pending); the 0.38.0 versions stay selectable as the rollback.
- GPU-BATCH-1208 (not rated): TI2V-5B 1.5.0 at 121 frames (152 s), Animate-2 at 121 frames (553 s), A14B 4-step at 832x832 (267 s) and 720x1280 (398 s) through batch-only candidate
  workflows; all completed, peak VRAM 11.7 GB or less.
- Fun Control Canny and Pose are experimental; in blind rating pose beat Canny and Animate-2 beat both. Wan-Move (PR 896): drawn paths compile to point tracks; a hidden experimental workflow, never run.
- LTX-2.5 (silent) is an option, never the default; each Queue asks to confirm the content is not sexually explicit (licence). HunyuanVideo 1.5 is retired. SVI stays experimental (ranked last).
- Multi-shot sequences, Storyboard takes and two-shot clips: `docs/Subsystems/Video/STORYBOARDS.md`. Motion-driven takes: PC and phone controls built, not run on the GPU; four mixed clips made through the Storyboard code on 2026-12-13 were all kept, joins "partly" in 3 ([STORY-MIX](docs/work_packages/STORY-MIX_prompt_and_motion_takes.md)).
- Smoothing (RIFE) is on by default for every job; an explicit off wins. Trim, loop and SeedVR2 upscale are off by default.
- Limits warn (LIMITS-VIDEO): TI2V-5B, A14B, SVI and LTX-2.5 take up to 241 frames, Animate-2 121, and a batch over 25 sources queues. Copied versions warn too (PR 895): TI2V 1.8.0, Animate-2 prompt 1.5.0, Fun canny 1.3.0, A14B 1.9.0; not run on a GPU.
- Up to two helper LoRAs on A14B single clips; the phone's Continue can change or clear them (none means none), and a phone pack run can set the global prompts for that run only. Motion Library, Harvest Motion and conditioning preview. A phone run can add per-row prompt variations, by hand or AI, for that run only (GW 21).
- Align Motion is on by default where supported; "Queue without lining up" turns it off, and a failed line-up warns and queues unaligned. Its effect on motion is unverified: `docs/runbooks/motion_alignment.md`.
- Video jobs show the ComfyUI phase, sampling step and ETA on the desktop and phone (UX-315); fake-socket tested, not yet seen on a live ComfyUI.
- The eval kit (`docs/runbooks/video_eval_kit.md`, headless: `tools/acceptance/eval_suite_acceptance.py`) gives review evidence, never a promotion.

**Runtime and AI** (`docs/Subsystems/Runtime/QUEUE_AND_RUNTIME.md`, `docs/Subsystems/AiAssist/AI_ASSIST.md`)

- Single-flight endpoint lifecycle, backend-scoped outage containment, GPU-loss quarantine, shutdown fence, crash-safe writes.
- External A1111/Comfy processes are never adopted or killed. Ambiguous dispatched POSTs are never replayed, except that a normal app close re-queues the running job.
- A runtime-fault admission refusal returns the job to the queue and holds claims until a fresh check passes, instead of failing every queued job.
- A lost GPU now holds queued ComfyUI video jobs too: the job in flight fails, the rest stay queued (GPU-LOSS-HOLD); tested with fakes, not on a real GPU loss.
- AI Assist is advisory: it applies only on a press and saves or queues nothing. Model quality is unverified.

## Owner decisions of 2026-12-07

Decisions 2–10 and the retire walk are approved. Built (recorded above): document budget, usable bar, versioning, test overhaul W0 and W1, image limits, Align default, phone storyboards.

- Standing idle-GPU authority (replaces "GPU runs need the owner's go-ahead"): "whenever the queue is empty if there is stuff that needs to be run, go ahead and start on it. Inbetween runs, check if there is anything that's been
  sent from the phone that's waiting to be queued, run that first"
- Idle-GPU runner: IG-1 to IG-5, IG-7, IG-8 built; IG-9 first live batch ran 2026-12-11 (4 jobs completed, one at a time; phone Hold, Resume, mid-batch fix not yet checked by the owner; no batch Cancel on the phone); IG-6 next (`docs/work_packages/IDLE-GPU-100_idle_batch_inbox.md` 9.1). RG-145 follows
  (`docs/work_packages/RG-145_touchup_lane_rule.md`); its live check includes the restart check.
- Limits: image and video done. Left: sequence end images and finishing (V23, V24), an A14B 720p size (V8), Animate-2 driven over 121, and the audit's GPU-test rows.
- Phone order: rating loop and batch visibility, storyboards, matrix, RG-145, then ControlNet after a desktop qualification.
- Smart Review: the worker's vision model looks at each new picture by itself (a switch that starts on; a quarter held back until rated; a declined picture goes once to the uncensored model). The look, its record, `tools.ai_look_report` and the phone chip and Delete offer are built (SMART-REVIEW-200). Not done: the uncensored model's live picture check, the findings dialog.
- Qt (P3-2B) is parked. There is no work-in-progress cap. The repository stays all rights reserved.

Retire walk:

- Closed or retired: the QUAL-CAMPAIGN-920 plan (the ledger stays), MEC-900 (D2 and D5 defaults accepted), UX-312, P5-6, GUI-UX-590, GUI-UX-600, IMG-EMBED-730, ARCH-951B (done by `a989c425`), DEVEX-CONTEXT-100 (its router is
  deleted).
- Kept: Intelligent review priorities 2–7, Gemma/LFM3, AI-WORKER-110, CONTEXT-120, WAN-323, VUX-9c, P4-6.
- To build: P4-7 (pool, LRU and four lazy tabs done; the D5 items left), CAM-343 (field hidden; evaluation plan written, run pending), P5-8 and MODEL-EDIT-800 (Qwen-Image-Edit; design proposed). AUDIO-344 is folded into the LTX-2.5 candidate.

## Next

- IMG-BAKEOFF analysed ([stage B results](docs/work_packages/IMG-BAKEOFF_stage_B_results.md)); its extra screens await the owner. ANIM-LONG join sitting is invalid ([result](docs/work_packages/ANIM-LONG_follow_whole_driver.md)); CONT-3 not shown; [CONT-4](docs/work_packages/CONT-4_continue_returns_to_original_picture.md) rejected; CONT-5: driven clips pass; CONT-6 (section 10): none passed.
- CL-1 character record on InstantID; InstantID colour check; IDENT-SCREEN (stage I rated: Qwen-Edit Q1; A14B clips rated 2026-12-13: Q1 and A3 tie, 6 of 6 each); helper screen D rating; LIM-VIDEO contact sheets.
- GPU checks: Klein two-reference edit (needs a package first); Z9 BF16 LoRA host-RAM margin (passed 2026-12-07, free RAM 0.01 GB once).
- LEARN-LOOP remainder. Not run: LIM-IDEO part 2. LIMITS-AUDIT item 5: A14B and TI2V-5B measured at 64 GB RAM (2026-12-13); open: LTX, TI2V keep-warm, pinned memory, image floors. A14B's free-RAM warning is now 20 GB (owner).
- LEARN-PHONE-RATE/PROBE (REVIEW_GATEWAY 49.1-49.2): live since the 2026-12-11 deploy and restart; browser tests CI-only.
- Limit register: 129 listed of 190 records; 127 depend on host RAM and wait for a 64 GB check (`python -m tools.diagnostics.limit_records`).
- Qualification ledger (`tools/qualification/system840/ledger.v1.json`): 4 of 59 capabilities USABLE (a canonical-path run with VRAM and RAM peaks plus an owner PASS or keep). Tools write it; count with `python -m
  tools.qualification.system840 usable`.
- Open proposed work, one row each: `docs/roadmap/ROADMAP.md`. Older roadmaps: `docs/audits/2026-10-26_product_capability_roadmap.md`, `docs/audits/2026-10-20_video_experience_roadmap.md`. Structural phases 4 and 5 remain candidates; each needs a contract check and an owner decision.

## Open owner decisions

Numbers are kept because other documents cite them.

1. Closed: version 1.1 plus a commit count; no LICENSE (all rights reserved).
2. Further retirement of the retained qualification harnesses, at the conditions in `tools/qualification/README.md`.
3. Closed: [DIAG-GPU-160](docs/Subsystems/Runtime/DIAG-GPU-160_PCIe_Gen4_Resolution.md) closes the device-loss diagnosis.
4. Closed: the fallback path honours batch size and batch runs.
6. Closed: Character Training hold lifted 2026-12-11 for assessment (TRAIN-0); AnimateDiff execution, old LTX specs, story-plan code, AI settings stub and cluster scaffolding retired.
7. Closed: Ideogram 4 (PR-IMG-120) authorized and licence accepted; not physically qualified.
8. Product order after safety work: inpainting and ControlNet.
9. Learning snapshots are stored once, forward-only. Open: backfill or prune, after the owner reads `python tools/job_repository_report.py`; and the `.git` cleanup (`docs/work_packages/KEEP-SPACE_storage.md` section 3).
10. Closed: Movie Clips assembly is a queued CPU job; approved Comfy workflows are production backends.
11. Closed: no durable CANCELLING status ("Stopping..." is display only); one runtime composition site, `src/app/runtime_stack.py`, Tk host only; moving the executor into `image_backends` comes later.
12. Open: LEARN-PAIR Stage 2 (OD-P5; recommended: wait); a back-button repro (CLIP-BACK); the cause of the Z-Image `options_unavailable` failures. Owner action: run `-SyncOwnedExtensions` with Forge stopped after the Z-Image
    update.

## Holds and safety constraints

- GPU device loss: resolved by PCIe Gen4 (2026-11-22); the quarantine stays in effect on recurrence. Tests, gates and CI stay hermetic. Physical runs need no per-plan go-ahead under the idle-GPU authority (2026-12-07): start only on an empty app queue, phone submissions first, never beside a live job.
  (`docs/runbooks/qual_system_840.md` section 2).
- Character Training: hold lifted 2026-12-11 for assessment; TRAIN-0 is the current step and it still cannot train. LoRA consumption stays supported.
- Forge-vs-Comfy still-image qualification is offline only (inconclusive); the Comfy image slice needs resource clearance. Qwen-Image 2.1 on `comfyui` runs but is not qualified.
- Z-Image-Turbo clean shutdown and repeated-run stability are unresolved; no repeat physical attempt is authorized.
- No AI vision or text model is qualified. Qualification inference awaits owner licence and egress prerequisites (`docs/runbooks/ai_visual_evaluation.md`). The Smart Review hold is lifted (above).
- Never push to `main`, merge, publish or mutate secrets without explicit owner approval (`AGENTS.md`).

## Known debt

- The ratchet baselines; `AppController` and the executor are god objects (`docs/work_packages/CODE-HEALTH_appcontroller_executor_review.md`, 6 of 8 slices done); model-family branches in generic code; untyped stage configuration.
- 11 modules under `src/` have no production path; the retained qualification harnesses are most of `tools/`.
- History text search covers only the first 64 prompt characters and the model.
- Two Tcl callback-noise messages appear after an otherwise clean shutdown.

## Keeping this file true
Update it only when direction, active work, a hold, an owner decision or a verified baseline changes, and edit the existing line instead of adding one. No per-PR bullets, "local" status labels or test counts. When the budget check
fails, condense the whole file as `docs/DOC_BUDGET.md` says.
