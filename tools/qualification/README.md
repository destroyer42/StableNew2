# Qualification and acceptance harnesses

Offline-by-default, operator-only tooling that produced the qualification verdicts recorded under `docs/Subsystems/`.
It is never part of the production path and never runs in CI against a GPU, Forge, Comfy or SVD. The owner resolved the
GPU device-loss fault on 2026-11-22 ([DIAG-GPU-160](../../docs/Subsystems/Runtime/DIAG-GPU-160_PCIe_Gen4_Resolution.md)). Physical runs of a harness here or of a SYSTEM-840 arm follow the GPU rule in `AGENTS.md` section 5 (one GPU job at a time,
no per-plan go-ahead); the runbook's plan and typed-launch steps (`docs/runbooks/qual_system_840.md` section 2) still apply. This file grants none. It covers `tools/qualification/` and `tools/acceptance/`.

Resource numbers are recorded, never stops (owner rule 2026-11-28, `docs/Subsystems/Testing/TESTING_AND_CI.md`
section 11d): every harness here records peak VRAM, the host-RAM low, peak commit and time near maximum, and a run stops
or fails only on out-of-memory or another error, a crash or exit, device loss, or its wall-clock timeout.

## Retention rule

A harness stays only while it has a named reason. Valid reasons: (1) retained code or a supported test imports it,
(2) it serves a named unresolved qualification, (3) it is the documented offline check for a supported feature,
(4) the owner has decided to keep it. When the reason ends the harness is removed in a PR that keeps the verdict record
under `docs/Subsystems/`, deletes the harness-specific tests, and lowers the ruff ratchet baseline with
`python tools/ci/run_ruff_ratchets.py --update`. Git history preserves the source; no tags. Extract a shared primitive
only when doing so lets an origin harness be deleted.

Before deleting, find importers of every form, not only `from tools.qualification.X import`: also
`from tools.qualification import X`, `from tools.acceptance import X`, `python -m` invocations and string paths.

## Retained inventory (reason -> retirement condition)

| Harness | Reason retained | Retire when |
|---|---|---|
| `qualification/gui_port_740` | Explicit `python -m tools.qualification.gui_port_740.run --allow-gui` synthetic Qt/Tk proof in a disposable environment; ordinary CI does not need PySide6 | A separately approved Qt package replaces its contract tests, or the owner closes the Qt option; preserve the dated assessment and evidence |
| `qualification/gui_seam_743` (with the `gui_port_742`/`gui_port_740` it imports) | Explicit `python -m tools.qualification.gui_seam_743.run --allow-gui` Tk dispatcher-budget qualification; imports the 742 workspace, fixture, measurements and launcher; ordinary CI runs only `tests/tools/test_gui_seam_743.py` | The dispatcher-budget verdict is accepted and no production-scheduling work package cites it; preserve the dated assessment and evidence |
| `qualification/ident_score` | LORA-ID-01A face identity score for pictures and clips (cosine to the centroid of 1 to 8 references, kept per head-angle bucket; a flag and pre-sort, never the verdict): `python -m tools.qualification.ident_score`, CPU only, three hash-pinned buffalo_l files, no download; LORA-ID-01B, 02 and 03 call it; tested by `tests/tools/test_ident_score.py` | The LORA-ID work is closed, or a product likeness check replaces it |
| `qualification/owned_tree.py` | QUAL-927 shared, observation-only primitive (new code, not extracted from a retired harness): bounded teardown verification and owned worker-tree memory sampling, imported by `img154b/runtime.py`, `wan321f/physical.py` and `tools/operator_journey/golden/physical.py`; tested by `tests/tools/test_qual927_owned_tree.py` | No harness or golden-path lane imports it |
| `qualification/wan321f` | A14B feasibility proposal, safety/evidence controls and the one-shot physical adapter (one session run 2026-10-23, research closure accepted by the owner; frozen verdict INCONCLUSIVE, teardown unverified); its two known defects (teardown wait, worker-process memory) are fixed by QUAL-927 through `qualification/owned_tree.py`; the full WAN-321 implementation will reuse these controls | WAN-321 integration is implemented with its own verified teardown and process-tree memory sampling, or the A14B plan is rejected; preserve the verdict note |
| `qualification/ai111` | Offline AI Assist qualification: historical screening plan, separate final-corpus freeze, verified artifact staging, baselines/scoring and blind pairing; physical driver refuses without an ACTIVE operator-run ETW capture (`capture_control.py`, protected copy on a system-wide Python, Administrator terminal, start/stop only; `capture_session.py`/`capture_analysis.py` standard-user; procedure `docs/runbooks/ai_qualification_etw_capture.md`) plus a prior passing canary capture (process and teardown evidence is owned-container-bound), and D12b (Python-child tests only; no model run) | The Offline AI Assist model and runtime are qualified or rejected and no test imports it; preserve the verdict record |
| `qualification/vl220` | Offline AI Assist visual candidate (LFM3-VL-2B) record admission, operator staging/import workflow, read-only evaluation contract and scoring on synthetic data (`docs/Subsystems/AiAssist/PR-AI-VL-220_Visual_Evaluation_Contract.md`); its one launcher (`driver.py`, behind `evaluate` and the owner's plan digest) uses `run_bounded` only, has no process, thread or socket code of its own and has never been run; tested by `tests/tools/test_ai_vl220_*.py` | The visual candidate is evaluated and accepted or rejected, or the owner declines the image invocation contract; preserve the verdict record |
| `qualification/vl240` | Read-only exporter of operator-confirmed Review evidence into the real-image evaluation set (AI-VL-240; operator procedure `docs/runbooks/ai_visual_real_set.md`; tested by `tests/tools/test_ai_vl240_export.py`) | The visual candidate is accepted or rejected, or the owner closes the real-image evaluation; preserve the verdict record |
| `qualification/vl242` | Two-tier `eval/2` analysis, gates, plan and report for that real-image set (`docs/Subsystems/AiAssist/PR-AI-VL-242_Two_Tier_Evaluation_Contract.md`); synthetic fixtures only so far, no model run, gates pending owner approval; tested by `tests/tools/test_ai_vl242_*.py` | As for `vl240`; preserve the verdict record |
| `qualification/ai230` | AI-230f operator-run case set and scorer for AI Assist slot suggestions (slot variety and new-slot proposals): frozen synthetic cases scored with the production validator and judges, plus a loopback-only Ollama driver (`python -m tools.qualification.ai230 run --model ... --out ...`) that records counts and codes only; never runs in CI; tested by `tests/tools/test_ai230_slot_cases.py`; a run needs the owner to start the model and name it (`docs/work_packages/AI-230_ai_assist_workbench_DESIGN.md`) | The owner has compared the candidate models and prompt framings, or AI-230 slot suggestions are retired |
| `qualification/vid_cand382` | VID-CAND-382 offline evaluation tooling for the experimental HunyuanVideo 1.5 candidate: frozen design (suites, fairness rules, thresholds, plan digest), the documented read-only run verifier that reproduces the VID-CLIP-371 checks and the blind pairwise helper (`docs/Subsystems/Video/PR-VID-CAND-382_HunyuanVideo15_Candidate_Eval.md`); issues no authorization, queues nothing; tested by `tests/tools/test_vid_cand382_eval.py` | The candidate is promoted, rejected or the owner closes the evaluation; preserve the verdict record |
| `qualification/vid_cand_ltx25` | VID-CAND-LTX25 offline tooling for the experimental LTX-2.5 candidate: suites derived from the frozen VID-CAND-382 cases, plan digest and the blind three-way ranking sheet across runs (`docs/work_packages/VID-CAND-LTX25_ltx25_candidate.md`); issues no authorization, queues nothing; tested by `tests/tools/test_vid_cand_ltx25_eval.py` | The candidate is promoted, rejected or the owner closes the evaluation; preserve the verdict record |
| `qualification/vid110` | Shared monitor, Comfy client and metrics for the video and acceptance harnesses; `build_lane_a` parity test in `tests/video/test_wan22_experimental_workflow.py` | Its dependents retire; then move the parity graph into a test fixture |
| `acceptance/vid190_queue_recycling_acceptance` | Comfy runtime recycling acceptance, to re-run after P3-3/P3-4 change the managed Comfy process | P3-3 and P3-4 are accepted |
| `qualification/vid160b`, `vid160c` | `win_memory` and telemetry imported by `img154`, `img154b`, `vid170`, `vid181`, `vid184r` | Those retire |
| `qualification/vid170`, `vid181`, `vid184`, `vid184r`, `vid184s`, `vid192` | Wan-Animate-2 is experimental and not promotion-ready (PR-VID-185); `vid184s` imports `vid184` and `vid184r`; `vid181` and its tests are live (its frozen 480x832 envelope is asserted as a literal) | Wan-Animate-2 is promoted or rejected |
| `qualification/img115` | Frozen Klein spec and owned-Forge driver imported by `img154b`, `img_backend_qual_100`, `img_116` | Z-Image and Comfy still-image qualification close |
| `qualification/img151`, `img153` | Feasibility gates (`img153` and `img154` import `img151`); Z-Image physical qualification is inconclusive | Z-Image qualification closes |
| `qualification/img154`, `img154b`, `acceptance/img_156_zimage_acceptance`, `acceptance/img_116_klein_acceptance` | Z-Image safety, fence and acceptance; `img_156` imports `img_116` | Z-Image qualification closes |
| `qualification/fun354`, `acceptance/seq330_sequence_acceptance`, `acceptance/seq330_sequence_verification` | Fun Control 5B Canny qualification plan (1.0.0 default; a separate 1.1.0 trial plan, PR-VID-MOTION-430) and owner-authorized executor (tested by `tests/video/test_pr_vid_motion_354_fun_*.py`; Fun Control stays experimental) and the multi-segment sequence acceptance driver and verifier (`tests/video/test_pr_vid_seq_330_acceptance_tool.py`; `docs/Subsystems/Video/PR-VID-SEQ-330_Acceptance.md`) | Fun Control is promoted, rejected or retired; the sequence is re-accepted through the GUI golden path or retired. Preserve the verdict records |
| `acceptance/vid324_frames_out_acceptance` | Wan2.2 TI2V-5B 1.3.0 frames-out driver imported by `seq330_sequence_verification` and tested by `tests/video/test_pr_vid_wan_324_frames_out_integrity.py`; it is the ledger harness for VID-Q0 | 1.3.0 is requalified through the golden-path VID-01 and the sequence acceptance retires |
| `qualification/system840` | PR-QUAL-SYSTEM-840 campaign control: source-backed ledger, frozen per-arm plans, owner-authorization and typed-launch gates, immutable evidence archives, verdicts and the read-only comparator (`docs/runbooks/qual_system_840.md`); it only reads the retained harnesses' records and delegates nothing physical (no adapter is wired) | The campaign is closed or replaced by a production qualification subsystem; preserve the ledger and the verdict records |
| `qualification/img_backend_qual_100` | Forge-vs-Comfy still-image qualification is CONDITIONAL / INCONCLUSIVE | A Comfy image slice is decided |
| `qualification/img_forge_100`, `acceptance/img_forge_100_acceptance` | `tests/integration/test_pr_img_155_*` and `_159_*` import `build_stack` / `_await_terminal` | Those tests get their own helper |
| `acceptance/img_forge_120_default_acceptance` | Owner decision to keep (wave 1 exclusion); `tests/tools/test_img_forge_100_acceptance_driver.py` imports it | Owner decides, then retire it with that test |
| `qualification/gpu_batch_1208` | One-shot GPU-BATCH-1208 drivers; the tests ran on 2026-12-08 (#764). Nothing imports it and it has no test. Kept (AUDIT-16A) only because its results have no record under `docs/Subsystems/` or in a work-package document (`STATUS.md` only) | The owner accepts the `STATUS.md` record as the verdict, or one is written |
| `qualification/adetailer_study` | ADS-1 face pilot of the ADetailer fix-strength study (`docs/work_packages/ADETAILER-STUDY_fix_strength_design.md`): safe-for-work base set, metadata-only selection of the owner's flaw-tagged pictures, Stage A/B arms through `JobService` and the queue with its own repository, phone sittings through the `answer_file` adapter and a counts report; writes no Learning evidence and no preset; GPU commands start nothing without the exact plan digest; imports `_await_terminal`, `DefaultManagedRuntime`/`build_default_stack` and the `vid110` monitor; tested by `tests/tools/test_adetailer_study_ads1.py` | The pilot's go or no-go is recorded and ADS-2 replaces it, or the study is stopped; preserve the counts and the verdict note |
| `qualification/limits_item5` | LIMITS-AUDIT item 5 re-baseline: `--dry-run`, `--emit-batch` (inbox arms), `--report`, and `--run-direct --plan-digest D --bindings FILE [--attest-ltx-licence]` for the pinned-memory, TI2V keep-warm and LTX arms (`live.py`: launches its own ComfyUI, queues through the canonical video path, a GPU run that needs the owner's approval); tested by `tests/tools/test_limits_item5_harness.py` and `tests/tools/test_limits_item5_live.py` | The re-baseline report is decided; preserve the report |
| `qualification/anim_long` | ANIM-LONG GPU test plan, offline compile, guarded run and blind sittings for whole-driver clips, the pose cache, reference strength, pose end and the join blend (`docs/work_packages/ANIM-LONG_follow_whole_driver.md`; tested by `tests/tools/test_anim_long_harness.py`); imports the sitting builders of `cont3_svi_ref`, `vid_cand382` and `acceptance/eval_suite_acceptance`, `vid190_queue_recycling_acceptance` | The owner has rated its sittings and the results are recorded in that work package (and `cont3_svi_ref` stays or the builders move) |
| `acceptance/eval_suite_acceptance` (`--to-inbox`, `--read-results`) and `acceptance/inbox_batch` | IG-8 idle-GPU conversion (`docs/work_packages/IDLE-GPU-100_idle_batch_inbox.md` section 9): `--to-inbox` plans a suite and writes one `eval_suite_run` batch into the app's `batch-inbox/incoming/` through the app's own validator (`src/app/batch_inbox/`), with no preflight, GPU, GUI or stack; `--read-results BATCH_ID` reads job status and recorded peaks by job id from the jobs database, read-only. Direct mode is unchanged. Tested by `tests/tools/test_inbox_batch.py`. Writing a batch grants no run: the app's inbox setting and the batch's authorization decide that | IG-9 proves a live batch, then the direct run mode is retired suite by suite |
| `qualification/cont3_svi_ref` inbox mode (`--to-inbox parent` or `arms`, `--collect parent` or `arms`) | CONT-3 reference screen as two inbox batches (parent, then arms, because the arms need hand-off frames chosen from finished parents); `--collect` reads the app's manifests and job rows (read-only snapshot) and writes the same `stage.json` and hand-off records the direct run does, so `--build-sittings` and `--verdict` are unchanged. Tested by `tests/tools/test_cont3_svi_ref.py` | The CONT-3 verdict is recorded |
| `qualification/refine150` | Documented offline YuNet check (`docs/StableNew_Coding_and_Testing_v2.6.md`) | The testing guide stops naming it |

## Retired (audit P2-6, wave 1)

Source remains in Git at commit `bfdeb493` (last commit containing it): `qualification/gui110`, `img110`, `vid175`,
`vid180`, `vid183`, `acceptance/img_117_klein_lora_acceptance.py` and `tools/archive_reference`. Verdicts are in the
matching `PR-*` records under `docs/Subsystems/`, each of which carries a retirement note.

## Retired (2026-11-25 cleanup)

Source remains in Git at commit `dbdfa2a3`: `qualification/vid150` and `acceptance/vid130_wan_acceptance.py` with their two
harness tests (Wan2.2 TI2V-5B 1.2.0/1.3.0 were promoted on 2026-10-20/21 and the SYSTEM-840 ledger names neither as a next
test). Verdicts: `docs/Subsystems/Video/PR-VID-130_Wan22_Experimental_Vertical_Slice.md` and
`docs/Subsystems/Video/PR-VID-150_Wan22_Motion_Characterization.md`. `reports/vid150/...` paths recorded in `vid192` are
historical evidence locators, not imports.

## Retired (TEST-OVERHAUL, 2026-12-07)

Source remains in Git at commit `68d10d53`: `qualification/img110r` and its test (the PR-IMG-120 Diffusers slice is
merged). Its GPU telemetry and fault-event query live on in `qualification/img115/probes.py`. Verdict:
`docs/Subsystems/Image/PR-IMG-110R_Ideogram4_Requalification.md`.

## Retired (AUDIT-16A, 2026-12-13)

Source remains in Git at commit `a8e99404`: `qualification/zimage_bf16_lora` and its test. It ran the Z9 check that
Forge applies the two pinned LoRAs on `z_image_turbo_bf16` v5: all eight pictures completed on 2026-12-07 (mechanics
only; the profile stays `not_gpu_qualified`). Verdict: `docs/work_packages/Z9_bf16_lora_slot.md`.
