# StableNew task map

Read the relevant `docs/Subsystems/` record before edits.
Modules: run `tools/generate_code_map.py`. Size limits: [DOC_BUDGET](DOC_BUDGET.md).
`Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr -> Handler -> Artifacts/History`

## Start here by task

| Task | Start here |
|---|---|
| Queue submission | `src/controller/app_controller.py` → `job_service.py` → `src/queue/job_queue.py`, `job_repository.py`; idle: `src/queue/idle_batch_eligibility.py`, [plan](work_packages/IDLE-GPU-100_idle_batch_inbox.md); [DB backup](runbooks/job_database_backup_restore.md) |
| NJR and compilers | `src/pipeline/njr_compiler.py` (`compile_njr` / `derive_njr` only), `src/pipeline/njr_core_v26.py` |
| Running a job | `src/pipeline/pipeline_runner.py` → `src/pipeline/executor.py` → `src/api/client.py` |
| Operator Site, Output Library | `src/app/site_queue_bridge.py`; [Site](runbooks/stablenew_operator_site.md), [Library](runbooks/stablenew_output_library.md) |
| Phone gateway (never imports `src/`) | `services/review_gateway/`, [living doc](Subsystems/ReviewGateway/REVIEW_GATEWAY.md), [runbook](runbooks/review_gateway.md), [real-phone checks](runbooks/phone_real_device_checklist.md) |
| Phone: PC side, tests, deploy | `src/app/phone_control/`, `src/app/review_gateway_sync.py`, `tests/phone_e2e/`, `tools/review_gateway_promote.py` |
| Update and restart | `src/app/live_update.py`, `scripts/update_and_restart.ps1`; [closed app](runbooks/live_update_headless.md) |
| PromptPacks, matrix | `docs/Subsystems/PromptPacks/PROMPTPACKS_AND_PROMPTING.md`; `src/pipeline/prompt_pack_job_builder.py`, `src/randomizer/` |
| Prompt adaptation | `src/prompting/`, `docs/Subsystems/Prompting/` |
| Image backends, model profiles | `docs/Subsystems/Image/IMAGE_PIPELINE.md`, `docs/Subsystems/Image/MODEL_PROFILES.md`; `src/image_backends/model_policy.py` |
| Assets | `src/assets/registry.py`, `src/assets/resource_readiness.py` |
| ControlNet, ADetailer | `src/conditioning/`, `src/pipeline/controlnet_compile.py`, `src/pipeline/adetailer_contract.py`; identity: [screen](work_packages/IDENT-SCREEN_qwen_klein_identity_screen.md) |
| WebUI process, GPU loss | `docs/Subsystems/Runtime/QUEUE_AND_RUNTIME.md`; `src/api/webui_process_manager.py`, `src/controller/gpu_loss_coordinator.py`, [fault drills](runbooks/fault_drills.md) |
| Video [adapters](work_packages/VIDEO-ADAPT_unified_video.md) | `docs/Subsystems/Video/VIDEO_PIPELINE.md`; `src/video/workflow_catalog.py`, `workflow_catalog_limit_revisions.py` → `src/video/video_workflow_njr_builder.py`; phase/ETA: `src/video/comfy_progress.py` |
| Storyboards, sequences | `docs/Subsystems/Video/STORYBOARDS.md`, [prompt or motion takes](work_packages/STORY-MIX_prompt_and_motion_takes.md); `src/controller/video_sequence_controller.py`, `src/video/storyboard_tree.py` |
| Video evaluation, clip recipes | `docs/runbooks/video_eval_kit.md`; `src/video/video_eval_catalog.py`, `src/app/clip_recipe_library.py` |
| Motion Library, driving video | `docs/Subsystems/Video/MOTION_LIBRARY.md`; `src/video/motion_library/`, `src/video/motion_conversion/`, `src/video/motion_alignment.py` |
| Movie Clips assembly | `src/controller/movie_clips_submission_service.py` → `src/video/movie_assembly_engine.py` |
| Generation profiles, defaults | `src/generation_profiles/` → `src/controller/generation_profile_controller.py` |
| Characters, training | `docs/Subsystems/Training/Character_Embedding_Workflow_v2.6.md`; [design](work_packages/CHAR-TRAIN_character_training_in_the_app.md) |
| Artifacts, replay, history | `src/pipeline/artifact_contract.py`, `src/pipeline/replay_engine.py`, `src/history/` |
| Iterate or compare from History | `src/gui/controllers/history_iterate_service.py`, `src/gui/controllers/history_compare_service.py` |
| Review, reprocess, Photo Optimize | `docs/Subsystems/GUI/PHOTO_REVIEW_REPROCESS.md`; `src/review/`, `src/controller/review_batch_service.py`, `src/photo_optimize/`; [FQ](work_packages/FACE-QUALITY_check.md) |
| Learning, Model Evidence | `docs/Subsystems/Learning/LEARNING.md`; `src/learning/`, `src/gui/controllers/learning_controller.py` |
| AI Assist | `docs/Subsystems/AiAssist/AI_ASSIST.md`; `src/ai_assist/` |
| GUI views and state | `src/gui/views/`, `src/gui/app_state_v2.py`; `docs/Subsystems/GUI/GUI_STYLE_GUIDE.md` |
| Crash-safe state files | `src/utils/atomic_io.py` (every persisted store) |
| GUI background work | `src/utils/bounded_work_pool.py`, `src/gui/view_contracts/background_work.py`, `src/utils/lru_cache.py` |
| Tests, CI, ratchets | `docs/Subsystems/Testing/TESTING_AND_CI.md`; `tools/ci/run_pr_gate.py`, `.github/workflows/ci.yml` |
| Qualification (operator-only) | `tools/qualification/`, `tools/acceptance/`, [campaign](runbooks/qual_system_840.md) |
| Host re-baseline (LIMITS-AUDIT item 5, operator-only) | `tools/qualification/limits_item5/`; [runbook](assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md) item 5 |
| Identity screen (IDENT-SCREEN, operator-only) | `tools/qualification/ident_screen/` (plan, graphs, files, run, sittings, verdict, report), `tools/qualification/qwen_edit_graph.py`; [design](work_packages/IDENT-SCREEN_qwen_klein_identity_screen.md); edit screen (proposed): [MODEL-EDIT-800](work_packages/MODEL-EDIT-800_qwen_image_edit_evaluation.md) |
| Limit records (never read by `src/`) | `tools/diagnostics/limit_records.py` |

## Controller decomposition

Controllers coordinate. Put new work in `src/controller/app_controller_services/`,
`src/controller/pipeline_controller_services/` or a service with one clear owner; runtime ports are in `src/controller/ports/`.
Ratcheted controllers may only shrink.

## Documentation authority

`AGENTS.md`, then `STATUS.md`, then this map and the relevant section of `docs/ARCHITECTURE_v2.6.md` and
`docs/StableNew_Coding_and_Testing_v2.6.md`; open work: [roadmap](roadmap/ROADMAP.md)
([video](roadmap/packages-video.md), [audit](roadmap/packages-audit.md), [phone](roadmap/packages-phone.md); its research:
[1](roadmap/research/video_pathway.md) [2](roadmap/research/video_64gb.md) [3](roadmap/research/repo_audit.md) [4](roadmap/research/phone_redesign.md) [5](roadmap/research/token_use.md) [6](roadmap/research/job_database_trim.md)). Use Git history only when these fall short.
