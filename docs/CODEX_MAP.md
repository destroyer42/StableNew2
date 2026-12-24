# StableNew task map

Read the `docs/Subsystems/` record first.
Modules, or a bare file name: run `tools/generate_code_map.py`. Size limits: [DOC_BUDGET](DOC_BUDGET.md).
`Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr -> Handler -> Artifacts/History`

## Start here by task

| Task | Start here |
|---|---|
| Queue | `app_controller.py` → `job_service.py` → `src/queue/`; idle: [plan](work_packages/IDLE-GPU-100_idle_batch_inbox.md); [DB](runbooks/job_database_backup_restore.md)/[data, off-PC](runbooks/off_pc_backup.md) |
| NJR and compilers | `src/pipeline/njr_compiler.py` (`compile_njr` / `derive_njr` only), `njr_core_v26.py` |
| Running a job | `src/pipeline/pipeline_runner.py` → `executor.py` → `src/api/client.py` |
| Operator Site, Output Library | `src/app/site_queue_bridge.py`; [Site](runbooks/stablenew_operator_site.md), [Library](runbooks/stablenew_output_library.md) |
| Phone gateway (never imports `src/`) | `services/review_gateway/`, [living doc](Subsystems/ReviewGateway/REVIEW_GATEWAY.md), [runbook](runbooks/review_gateway.md), [real-phone checks](runbooks/phone_real_device_checklist.md) |
| Phone: PC side, tests, deploy | `src/app/phone_control/`, `review_gateway_sync.py`, `tests/phone_e2e/`, `tools/review_gateway_promote.py`, contract: `docs/schemas/phone_contract/`, `tools/phone_contract.py`; [pictures](work_packages/PHONE-PICTURE-TOOLS_design.md) |
| Update and restart | `src/app/live_update.py`, `scripts/update_and_restart.ps1`; [closed](runbooks/live_update_headless.md), [close](runbooks/app_close.md) |
| PromptPacks, matrix | `docs/Subsystems/PromptPacks/PROMPTPACKS_AND_PROMPTING.md`; `prompt_pack_job_builder.py`, `src/randomizer/` |
| Prompt adaptation | `src/prompting/`, `docs/Subsystems/Prompting/` |
| Image backends, model profiles | `docs/Subsystems/Image/IMAGE_PIPELINE.md`, `MODEL_PROFILES.md`; [Ideogram 4.6](work_packages/IMG-IDEOGRAM46_comfy_text_to_image.md); [Canny/Depth](work_packages/CNET-SDXL-QUAL_canny_depth.md), [Pose](work_packages/CNET-POSE-QUAL_openpose.md); [Klein](work_packages/KLEIN-COMFY-1_comfy_text_to_image.md) |
| Qwen edit of one picture | [Qwen edit](work_packages/QWEN-EDIT-APP_one_picture_edit.md) |
| Assets | `src/assets/registry.py` |
| ControlNet, ADetailer | `src/conditioning/`, `controlnet_compile.py`, `adetailer_contract.py` |
| WebUI process, GPU loss | `docs/Subsystems/Runtime/QUEUE_AND_RUNTIME.md`; `webui_process_manager.py`, `gpu_loss_coordinator.py`, [fault drills](runbooks/fault_drills.md) |
| Video [adapters](work_packages/VIDEO-ADAPT_unified_video.md) | `docs/Subsystems/Video/VIDEO_PIPELINE.md`; `src/video/workflow_catalog.py` → `video_workflow_njr_builder.py`; `comfy_progress.py`; [timing](work_packages/MATRIX-M5_video_stage_timings.md); [LTX-2.5 LoRA](work_packages/VIDEO-LORA-LTX25_ltx25_lora.md) |
| Storyboards | `docs/Subsystems/Video/STORYBOARDS.md`, [takes](work_packages/STORY-MIX_prompt_and_motion_takes.md), [scenes](work_packages/MOTION-SCENE_design.md); `video_sequence_controller.py`, `storyboard_tree.py` |
| Video evaluation, clip recipes | `docs/runbooks/video_eval_kit.md`; `video_eval_catalog.py`, `clip_recipe_library.py` |
| Motion Library, driving video | `docs/Subsystems/Video/MOTION_LIBRARY.md`; `src/video/motion_library/`, `motion_conversion/`, `motion_alignment.py` |
| Movie Clips assembly | `src/controller/movie_clips_submission_service.py` → `movie_assembly_engine.py` |
| Generation profiles, defaults | `src/generation_profiles/` → `generation_profile_controller.py` |
| Characters, steps | `src/generation_profiles/characters.py`, `src/characters/step_runs.py` → `character_training_frame.py` |
| Artifacts, replay, history | `src/pipeline/artifact_contract.py`, `replay_engine.py`, `src/history/` |
| Iterate or compare from History | `src/gui/controllers/history_iterate_service.py`, `history_compare_service.py` |
| Review, Photo Optimize | `docs/Subsystems/GUI/PHOTO_REVIEW_REPROCESS.md`; `src/review/`, `review_batch_service.py`, `src/photo_optimize/`; [FQ](work_packages/FACE-QUALITY_check.md) |
| Learning, Model Evidence | `docs/Subsystems/Learning/LEARNING.md`; `src/learning/`, `learning_controller.py` |
| AI Assist | `docs/Subsystems/AiAssist/AI_ASSIST.md`; `src/ai_assist/` |
| GUI views and state | `src/gui/views/`, `app_state_v2.py`; `docs/Subsystems/GUI/GUI_STYLE_GUIDE.md` |
| Crash-safe state files | `src/utils/atomic_io.py` (every store) |
| GUI background work | `src/utils/bounded_work_pool.py`, `lru_cache.py`, `background_work.py` |
| Tests, CI, ratchets | `docs/Subsystems/Testing/TESTING_AND_CI.md`; `tools/ci/run_pr_gate.py`, `.github/workflows/ci.yml` |
| Qualification (operator) | `tools/qualification/`, `tools/acceptance/`, [campaign](runbooks/qual_system_840.md) |
| Host re-baseline (operator) | `tools/qualification/limits_item5/`; [runbook](assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md) item 5 |
| Identity screen (operator) | `tools/qualification/ident_screen/`, `qwen_edit_graph.py`; [design](work_packages/IDENT-SCREEN_qwen_klein_identity_screen.md); proposed [edits](work_packages/MODEL-EDIT-800_qwen_image_edit_evaluation.md) |
| Limit records (never read by `src/`) | `tools/diagnostics/limit_records.py` |

## Controller decomposition

Controllers coordinate. New work goes in `src/controller/`: `app_controller_services/`,
`pipeline_controller_services/` or a service with one owner; runtime ports: `ports/`.
Ratcheted controllers may only shrink.

## Documentation authority

`AGENTS.md`, `STATUS.md`, this map, then the right section of `docs/ARCHITECTURE_v2.6.md` and
`docs/StableNew_Coding_and_Testing_v2.6.md`; open: [roadmap](roadmap/ROADMAP.md)
([video](roadmap/packages-video.md), [audit](roadmap/packages-audit.md), [phone](roadmap/packages-phone.md); research:
[1](roadmap/research/video_pathway.md) [2](roadmap/research/video_64gb.md) [3](roadmap/research/repo_audit.md) [4](roadmap/research/phone_redesign.md) [5](roadmap/research/token_use.md)
[6](roadmap/research/job_database_trim.md) [7](roadmap/research/phone_upload.md) [8](roadmap/research/settings_only_tests.md) [9](roadmap/research/gap_experiments.md) [10](roadmap/research/deep_dives_2026-12.md)). Git history: last resort.
