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
- Same-process execution, one job at a time; a setting for two, one on each computer, is off and refused until FARM-2C-3. Each job runs on its named worker: this PC (default) or the approved Mac (off by default, never a fallback). Windows solely owns queue, SQLite, History and final media (architecture 5.1). App settings are per-user in `%LOCALAPPDATA%\StableNew\Settings`.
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

- **Image:** [docs/status/image.md](docs/status/image.md)
- **Video:** [docs/status/video.md](docs/status/video.md)
- **Phone:** [docs/status/phone.md](docs/status/phone.md)
- **Review and library:** [docs/status/review.md](docs/status/review.md)
- **Learning:** [docs/status/learning.md](docs/status/learning.md)
- **AI assist and Smart Review:** [docs/status/ai.md](docs/status/ai.md)
- **Runtime, queue and limits:** [docs/status/runtime.md](docs/status/runtime.md)
- **Tooling and qualification:** [docs/status/tooling.md](docs/status/tooling.md)

## Owner decisions of 2026-12-07

Decisions 2–10 and the retire walk are approved. Built (recorded above): document budget, usable bar, versioning, test overhaul W0 and W1, image limits, Align default, phone storyboards.

- Standing idle-GPU authority (replaces "GPU runs need the owner's go-ahead"): "whenever the queue is empty if there is stuff that needs to be run, go ahead and start on it. Inbetween runs, check if there is anything that's been
  sent from the phone that's waiting to be queued, run that first"
- Phone order: rating loop and batch visibility, storyboards, matrix, RG-145, then ControlNet after a desktop qualification.
- Qt (P3-2B) is parked. There is no work-in-progress cap. The repository stays all rights reserved.

Retire walk:

- Closed or retired: the QUAL-CAMPAIGN-920 plan (the ledger stays), MEC-900 (D2 and D5 defaults accepted), UX-312, P5-6, GUI-UX-590, GUI-UX-600, IMG-EMBED-730, ARCH-951B (done by `a989c425`), DEVEX-CONTEXT-100 (its router is
  deleted).
- Kept: Intelligent review priorities 2–7, Gemma/LFM3, AI-WORKER-110, CONTEXT-120, WAN-323, VUX-9c, P4-6.
- To build: P4-7 (pool, LRU and four lazy tabs done; the D5 items left), CAM-343 (field hidden; evaluation plan written, run pending), P5-8 and MODEL-EDIT-800 (Qwen-Image-Edit; design proposed). AUDIO-344 is folded into the LTX-2.5 candidate.

## Next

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
- Forge-vs-Comfy still-image qualification is incomplete (`docs/roadmap/ROADMAP.md` KLEIN-COMFY-PARITY and COMFY-SDXL-T2I-RUN). Open: speed, other families, work on existing pictures. Qwen-Image 2.1 on `comfyui` runs but is not qualified.
- Z-Image-Turbo clean shutdown and repeated-run stability are unresolved; no repeat physical attempt is authorized.
- No AI vision or text model is qualified. Qualification inference awaits owner licence and egress prerequisites (`docs/runbooks/ai_visual_evaluation.md`). The Smart Review hold is lifted (above).
- Merge, publish and GPU runs: `AGENTS.md` section 5; push to `main`, deploy and secrets need the owner.

## Known debt

- The ratchet baselines; `AppController` and the executor are god objects (`docs/work_packages/CODE-HEALTH_appcontroller_executor_review.md`, 6 of 8 slices done); model-family branches in generic code; untyped stage configuration.
- 11 modules under `src/` have no production path; the retained qualification harnesses are most of `tools/`.
- History text search covers only the first 64 prompt characters and the model.
- Two Tcl callback-noise messages appear after an otherwise clean shutdown.

## Keeping this file true
Update it only when direction, active work, a hold, an owner decision or a verified baseline changes, and edit the existing line instead of adding one. No per-PR bullets, "local" status labels or test counts. When the budget check
fails, condense the whole file as `docs/DOC_BUDGET.md` says.
The area files under `docs/status/` follow the same rule: edit the existing line for your area.
