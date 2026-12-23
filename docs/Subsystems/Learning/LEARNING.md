# Learning subsystem

Status: living document, edit in place
Owner area: designed experiments, ratings, recommendations, discovered-output review, staged curation (`src/learning/`, `src/curation/`, `src/gui/controllers/learning_controller.py`, the Learning tab under `src/gui/views/`)

How to keep this true:
- Change this file in the same PR that changes Learning behavior, ownership, a record kind, a persisted location or a safety rule. Edit the existing row or sentence.
- Do not append per-PR sections, dates or test counts. History lives in `git log` and the per-PR records listed at the end.
- Labels: **[V]** read in the code when this was written; **[A]** taken from `docs/audits/2026-10-16_repo_audit_and_roadmap.md`, not re-checked.

## 1. Scope and the canonical path

Learning is a post-execution subsystem plus a thin experiment designer. It designs controlled one-variable image experiments, turns them into ordinary queued jobs, collects ratings and review/curation decisions as evidence records, and derives advisory parameter recommendations. It also reviews outputs that were not produced by an experiment (Discovered Outputs) and advances chosen candidates through derived stages (Staged Curation). Video Workflow experiments are reviewed by hand and the review is kept as separate evidence (section 3.3) that never feeds recommendations. One bounded multi-variable study exists, the exploratory Two-Axis Grid (section 3.7); automated video learning, three-axis sweeps and automatic tuning do not exist.

Learning adds no queue, runner, history or compiler authority. Every job it creates is an NJR submitted through `JobService.submit_njrs`:

| Step | Learning-specific reality | Where |
|---|---|---|
| Intent | An experiment definition (`LearningExperiment`: stage, variable, values, images per value, prompt source) frozen by Build Preview into canonical JSON; or a staged-curation advancement; or a Model Comparison study | `src/gui/learning_state.py`, `src/learning/experiment_execution.py`, `src/learning/model_comparison.py` |
| Compiler | txt2img variants: `LearningController._build_variant_njr` builds the NJR itself (section 9, debt). img2img/adetailer/upscale variants: `ReprocessJobBuilder.build_reprocess_job(source="learning")`. Model Comparison: `materialize_njr`. Curation: `CurationWorkflowBuilder` plus `ReprocessJobBuilder`. All call the canonical `apply_model_compile_policy` seam (via `compile_variant`) | `src/gui/controllers/learning_controller.py`, `src/pipeline/reprocess_builder.py`, `src/learning/model_comparison.py`, `src/curation/curation_workflow_builder.py` |
| NJR | `SourceKind.LEARNING`, `LearningJobContext` in `NJRProvenance` (experiment id/name, variant index, variable, value) | `src/pipeline/njr_core_v26.py` |
| JobService | Experiments: one `submit_njrs(records, SubmissionPolicy())` per Run through `LearningExecutionController.submit_experiment_jobs`. Curation: `submit_reprocess_njrs` (whole-batch operation preflight, then one `submit_njrs`) | `src/learning/execution_controller.py`, `src/controller/reprocess_admission.py` |
| Queue/Repository, Runner, Handler | Unchanged. The runner only reads `learning_context` to choose the output folder and file prefix (`build_learning_folder_label`, `build_learning_filename_prefix`) | `src/pipeline/pipeline_runner.py`, `src/learning/experiment_naming.py` |
| Artifacts/History | Images and manifests as for any job; Learning adds evidence records (section 4) and never rewrites a historical artifact or NJR | section 4 |

Compile first, then admit once: `ExperimentAdmissionService.compile_all` builds every NJR before the single `submit_njrs`, so a compile or validation failure admits no variant. Learning checks the returned IDs against the compiled NJRs before marking them queued and immediately checkpoints their variant associations through the existing atomic session stores. An exception or inconsistent admission response triggers exact-ID repository reads: proven absence leaves the compiled draft pending, while existing or unreadable records retain their IDs with visible attention guidance and no automatic retry. After admission each NJR has the normal independent SQLite lifecycle [V: `LearningController.run_plan`, `LearningExecutionController.submit_experiment_jobs`].

## 2. Where things live

### 2.1 `src/learning/` (about 8.4k lines; no Tk widgets)

| Concern | Module (key symbols) |
|---|---|
| Frozen preview and admission | `experiment_execution.py` (`freeze_snapshot`, `thaw_snapshot`, `snapshot_digest`, `ExperimentAdmissionService`); `experiment_freeze.py` (`freeze_prompt_pack_source`, `freeze_seed_policy`, `apply_frozen_seed_policy`, `seed_vector_matches`); `ordinary_prompt_freeze.py` (`freeze_ordinary_prompt_source`, `freeze_preview_global_policy`, `validate_ordinary_prompt_snapshot`, `apply_executor_base_prompts`) |
| Controlled prompt slots | `prompt_slot_experiment.py` (typed authoring, canonical substitution/adaptation, frozen candidate proof, readback and local conclusion); `learning_controller_services/prompt_slot.py` (snapshot/ordinary NJR coordination); `src/gui/views/prompt_slot_design_frame.py` (ordered authoring) |
| Controlled LoRA composition | `lora_composition.py` (`learning_lora_composition/1`: typed design, operation rules, canonical structured-intent freeze, asset admission, full-set readback, rating metadata, local conclusion); `lora_inventory.py` (registry/discovery identity and compatibility projection, browse rows); `learning_controller_services/lora_composition.py` (snapshot/ordinary NJR coordination, run-time asset preflight); `src/gui/views/lora_composition_design_frame.py` (thin authoring adapter over the existing LoRA discovery worker pattern) |
| Controlled embedding experiments | `embedding_experiment.py` (`learning_embedding/1`: typed design, operation rules, canonical structured-intent freeze, asset admission, readback, backend `TI` consumption evidence, rating metadata, local conclusion); `embedding_inventory.py` (registry identity plus header-only safetensors compatibility, browse rows, worker-only discovery); `controlled_study_display.py` (review captions); `learning_controller_services/embedding_experiment.py` and `controlled_studies.py` (snapshot/NJR coordination, study dispatch); `src/gui/views/embedding_experiment_design_frame.py` (thin authoring adapter) |
| Model/profile validation | `model_policy_service.py` (`validate_experiment`, `compile_variant`, `frozen_definition`, `recommendation_query`, `validate_recommendation_apply`); `model_capabilities.py` (`policy_context`, `project_learning_capabilities`, `compatible_context`). Canonical `ModelPolicy` (`src/image_backends/model_policy.py`) owns every capability fact; Learning only projects it |
| Stage and variable catalogue | `stage_capabilities.py` (`get_stage_capability`, `list_supported_stages`: txt2img, img2img, adetailer, upscale); `variable_metadata.py` (`VariableMetadata`, `get_variable_metadata`: config path, type, resource key); `variable_selection_contract.py` (stable internal values vs display labels); `resource_access.py` (reads the live `AppStateV2.resources` projection, never the WebUI); `lora_variant.py`, `lora_variable_service.py` (LoRA strength/identity variants, executed-prompt proof) |
| Independent baseline (PR-LEARN-STAGE-650) | `baseline_authoring.py` (per-stage `FieldSpec` tables, `seed_from_pipeline`, `baseline_problems`, `finalize_for_stage`, `variant_projection`, `parity_mismatches`, alias alignment); `baseline_draft.py` (the editable draft's lifecycle over `LearningState.baseline_draft`); `ordinary_snapshot.py` (snapshot layout); `ordinary_njr.py` (`materialize_njr`: the txt2img and single-stage reprocess NJR construction, strict vs legacy); `baseline_exclusions.py` (the settings each controlled study refuses, detected in and turned off in the draft only; section 3.8). The Tk editor is `src/gui/views/learning_baseline_editor.py` |
| Model Comparison | `model_comparison.py` (`build_comparison_snapshot`, `verify_arms_admissible`, `frozen_arm`, `materialize_njr`, `rating_classification`, `runtime_prompt_readback`, `RECORD_KIND`); `model_evidence_readiness.py` (`prepare_comparison_evidence`: refresh checkpoint evidence through `AssetRegistry`) |
| Prompt x Model Matrix | `prompt_model_matrix.py` (`learning_prompt_model_matrix/1`: bounds, `build_matrix_snapshot`, `frozen_cell`, `materialize_njr`, aesthetic/excluded-conditioning refusals, per-cell readback, descriptive `conclusion`, `RECORD_KIND`); `prompt_model_matrix_results.py` (`build_matrix_model`, the existing `GridModel`); `learning_controller_services/prompt_model_matrix.py` (plan/variant coordination); `src/gui/views/prompt_model_matrix_design_frame.py`; arm sealing and envelope preparation are the shared helpers in `model_comparison.py` (`prepare_arm_envelope`, `build_arm`, `verify_arm`, `arm_njr`) |
| Two-Axis Grid | `two_axis_grid.py` (`parse_axis`, `plan_cells`, `build_grid_snapshot`, `frozen_cell`, `materialize_njr`, `rating_classification`, limits); `grid_results.py` (`build_grid_model`: exact cell/job/artifact projection, placeholders, visibility); `grid_contact_sheet.py` (`render_contact_sheet`, `export_contact_sheet`, bounded `load_thumbnail`); `learning_njr.py` (`assemble_txt2img_njr`, the one assembly Model Comparison and the grid share) |
| Phone tests (PHONE-CONTROL P6; no Tk) | `phone_experiment.py` (`picture_recipe`, `checked_values`, `picture_payload`, `prepare_picture_test`, `prepare_proposal_test`, `admit_test`: a test from the phone through the catalog's own compiler and `QualificationBatchService.admit_entry`); `learning_rating.py` (the RG-170 `learning_rating` result adapter: blind phone scores through `record_rating`); section 3.21 |
| Execution tracking and recovery | `execution_controller.py` (`LearningExecutionController`: sole job-to-variant callback owner, admission integrity, serialized restore/completion); `experiment_reconciliation.py` (exact repository lookup, immutable Learning identity/snapshot checks, evidence and status projections) |
| Study eligibility (LEARN-NAV-871; pure, no Tk) | `study_eligibility.py` (`eligible_studies`, `EligibleStudies`, `StudyEligibility`, `describe`: each study available or unavailable for the Learning baseline's model with the study's own refusal, plus the testable variables; delegates to each descriptor's `target_check_ref`, adds no rule); section 3.18 |
| Study catalog and outcome (LEARN-OUTCOME-870) | `study_catalog.py` (one frozen `StudyDescriptor` per study: objective, evidence class, eligibility/target-check/conclusion/exclusion references, objective group and navigation tier, rating record kind, feeds-recommendations flag, plus `OBJECTIVES`; data and references only); `experiment_outcome.py` (`derive_outcome`, `closure_blocker`, `build_closure`, `close_experiment`, `reopen_experiment`: a pure derivation that delegates to each study's own rule, plus the operator's closure); section 3.17 |
| Digest and proposals (LEARN-LOOP LOOP-1; read-only) | `learning_digest.py` (`build_digest`, `load_digest`, `Digest`, `Proposal`, `DigestFinding`); `decision_rates.matched_model_rows`; section 3.22 |
| Sitting outcomes (LEARN-LOOP LOOP-4; `record-outcome`) | `sitting_outcomes.py`, `video_eval_rating_task.sitting_outcome`, `tools/review_gateway_rating.py`; section 3.25 |
| Evidence intelligence (AI-LEARN-830; read-only) | `evidence_intelligence.py` (`assess`, `load_sources`), `intelligence_contracts.py` (finding/action/report values), `intelligence_sources.py` (tolerant rating-log and experiment loaders), `intelligence_findings.py`, `preference_evidence.py`, `next_actions.py` (classification and ranking), `ai_evidence_summary.py` (bounded AI-facing summary), `next_test_pick.py` (shared list and AI pick); section 3.16 |
| Evidence records and ratings | `learning_record.py` (`LearningRecord`, `LearningRecordWriter`, `extract_rating_detail`); `rating_schema.py`; `learning_record_builder.py` (record from a pipeline run result); `learning_profile_sidecar.py` |
| Recommendations | `recommendation_engine.py` (`RecommendationEngine.recommend`, `RecommendationSet`, evidence tiers); `staged_recommendations.py` (`build_derived_recommendation_patch`, `apply_derived_recommendation_patch`); `model_profiles.py` (style priors, not `ModelPolicy`; the name-substring GUI defaults and `model_defaults_resolver.py` were removed. Generation recommendations now live in `src/generation_profiles/`, whose `GenerationProfileStore.publish_learning_profile` is the narrow seam a later Learning package uses to publish immutable Learning profile revisions) |
| Persistence | `experiment_store.py` (`LearningExperimentStore`), `discovered_review_store.py` (`DiscoveredReviewStore`), `learning_paths.py`, `learning_controller_services/experiment_persistence.py` (resume payload helpers), `experiment_lifecycle.py` (Draft/Queued/Review Needed/Complete classification), `library_status.py` (the Library's read-only projection of saved open jobs by exact ID; section 5) |
| Discovered outputs | `output_scanner.py` (`OutputScanner.scan_incremental`), `output_scan_models.py`, `discovered_scan_service.py` (`apply_scan`), `discovered_grouping.py` (`GroupingEngine`), `discovered_review_models.py` |
| Guided workflow presentation (PR-LEARN-UX-590; pure, no Tk, no persistence) | `guided_workflow.py` (`project_guided_workflow`: Design/Preview/Run/Compare/Rate step states, the one primary action and notices, derived each refresh from experiment/plan/rating facts; `build_rating_progress`); `preview_summary.py` (`build_preview_summary`: counts and rows read from the frozen snapshot); `design_estimate.py` (`estimate_design`: variants x images before any Preview); `recommendation_summary.py` (`build_recommendation_summary`, `apply_availability`: setting, scope, tier, confidence and why Apply is or is not offered). They restate facts other modules computed and add no gate |
| Review and analytics | `review_workspace.py` (`build_review_projection`), `experiment_conclusion.py`, `learning_analytics.py` (`LearningAnalytics`, JSON/CSV export), `experiment_naming.py` |
| Guided qualification review | `qualification_review.py` (verified artifact/seed pairs and read-only findings), `qualification_followup.py` (explicit create-only follow-up); `src/gui_v2/qualification_review_session.py` (existing rating/draft presenter), `src/gui/views/qualification_review_window.py`, `qualification_rating_card.py`; source validation `src/gui/controllers/qualification_review.py` |
| Legacy plan runner | `learning_plan.py` (`LearningPlan`, `LearningMode`), `learning_runner.py` (`LearningRunner`, a stub that fabricates pending artifacts), `learning_execution.py` (`LearningExecutionRunner`), `learning_adapter.py`, `learning_contract.py` (placeholder optimizer presets). Not the experiment path; see section 9 |
| Other | `run_metadata.py` (`write_run_metadata`, called by the runner), `feedback_manager.py` and `learning_feedback.py` (no callers in `src`), `dataset_builder.py` (`build_learning_dataset`; its former `src/ai` consumer was retired) |

### 2.2 GUI and controller layers

| Concern | Location |
|---|---|
| The coordinator | `LearningController` in `src/gui/controllers/learning_controller.py` (about 4k lines). Experiment design/plan, Run, ratings and drafts, recommendations and Apply, review feedback from the Review tab, discovered inbox, staged curation, resume state, background scan |
| UI state | `LearningState`, `LearningExperiment`, `LearningVariant` in `src/gui/learning_state.py` (dataclasses with `to_dict`/`from_dict`; `review_drafts` live here) |
| The live tab | `LearningTabFrame` in `src/gui/views/learning_tab_frame_v2.py`, three notebook tabs: Designed Experiments (`ExperimentDesignPanel` in `experiment_design_panel.py`, `LearningPlanTable` in `learning_plan_table.py`, `LearningReviewPanel` in `learning_review_panel.py`), Discovered Outputs (`discovered_review_inbox_panel.py`, `discovered_review_table.py`), Staged Curation |
| Design objective chooser (LEARN-NAV-871) | `ExperimentDesignPanel` (`_build_objective_chooser`, `choose_study`, `current_study_slug`, `_refresh_objective_availability`) in `experiment_design_panel.py`; the Compatibility Probe entry opens `ModelEvidenceWindow`; section 3.18 |
| Two-Axis Grid views | `grid_design_frame.py` (`TwoAxisDesignFrame`: axes, values or ranges, fixed LoRA, live cell/image totals) inside `ExperimentDesignPanel`; `learning_grid_view.py` (`LearningGridView`: the Comparison Grid pane, lazy thumbnails on a tracked worker, Export Contact Sheet) added to the workspace panes by `LearningTabFrame` only while a grid experiment is open |
| Guided workflow widgets | `LearningWorkflowBar` (`learning_workflow_bar.py`: five step buttons, status, headline, the single primary button) and `LearningPreviewCard` (`learning_preview_card.py`) render the projections above; `LearningTabFrame` owns the tab-local viewed step and the pane layout per step |
| Analytics window | `learning_analytics_panel.py` opened from the review panel's View Analytics |
| Next-test surface | `src/gui_v2/next_test_view.py` (view and route), `src/gui/views/next_test_dialog.py`, `src/gui/controllers/model_evidence_next_test.py` (service capture, revalidation); opened from `ModelEvidenceWindow` and the Learning header |
| Recommendation target map | `src/gui_v2/recommendation_targets.py` (`recommendation_target`, `checkpoint_for_stage`, `prepare_recommendation_patch`) |
| Curation domain | `src/curation/` (`models.py`, `curation_workflow_builder.py`, `curation_manifest.py`, `workflow_summary.py`, `learning_bridge.py`: `CurationLearningBridge` turns a `SelectionEvent` into a `staged_curation_event` record) |
| Review tab entry | `src/gui/views/review_tab_frame_v2.py` calls `save_review_feedback`/`undo_review_feedback` on the learning controller; `src/review/workflow_adapter.py` hands curation selections to Review |
| Completion routing | `src/controller/app_controller_services/learning_completion_router.py` |

## 3. Workflows

### 3.1 Designed experiment (txt2img, img2img, adetailer, upscale)

1. `ExperimentDesignPanel` collects stage, variable, value spec and prompt source and calls `LearningController.update_experiment_design`, then `build_plan` (Build Preview).
2. `build_plan` freezes Learning's own baseline (section 3.9; the live stage cards are not read), applies the current Global Prompt policy, freezes the prompt source, validates against `ModelPolicy` (`validate_experiment`), refuses an incomplete baseline (`baseline_problems`), freezes the seed policy, and stores everything as canonical JSON in `LearningExperiment.execution_snapshot_json` (schema 2, includes `model_policy_context` and `seed_policy`; the independent-baseline keys are additive). The plan is one `LearningVariant` per value.
3. `run_plan` compiles every pending variant without an existing job association from the snapshot (`_build_variant_njr` -> `_variant_config`: variable override via `_apply_variant_override_with_metadata`, `compile_variant` proves the model compile policy did not erase the tested value, `apply_frozen_seed_policy`; the NJR itself is built by `ordinary_njr.materialize_njr`), then submits all NJRs at once. Confirmed IDs are recorded against the correct variants and checkpointed immediately. A completion that arrives before the submission response stays terminal. A failed checkpoint retains admitted IDs and reports action required with explicit no-retry guidance.
4. Completion arrives through `LearningExecutionController._handle_job_finished` (a `JobService` `job_finished` callback; `AppController` sets `job_service.set_event_dispatcher(self._run_in_gui_thread)` so it runs on the Tk thread) and calls `LearningController._on_variant_job_completed`. That validates seed read-back and LoRA execution; a variant whose readback is missing or inconsistent becomes `uncontrolled` and is excluded from recommendation inference.
5. Review: `LearningReviewPanel` shows completed samples grouped by variant (`build_review_projection`), Next Unrated, side-by-side compare. Ratings are saved with `record_rating` (see 3.3).

Rules that hold [V]: Run never reads live stage cards (only the snapshot); a programmatic caller that skips Build Preview gets a legacy-mode snapshot frozen on first compile (an experiment that already carries a baseline) and an experiment with no baseline at all is refused with "Build Preview before Run"; model identity, policy id, family and exact profile are frozen at preview and independently re-validated at Run; changing a live stage-card model does not reinterpret a saved experiment. Saved previews that predate the frozen Global Prompt policy are refused with Rebuild Preview guidance (`validate_ordinary_prompt_snapshot`).

### 3.2 Model Comparison Study

A separate `study_type == "model_comparison"` experiment (`study_type()` in `src/learning/model_comparison.py`): image txt2img, PromptPack-only, at least two distinct SDXL targets (section 3.19) or exact qualified targets. `build_comparison_snapshot` freezes one row and the first canonical Matrix vector, and every effective arm (policy, structured prompt adaptation, compile policy, path-free `checkpoint_evidence`). Preview first prepares evidence for the exact served checkpoint files (`prepare_comparison_evidence`, cancellable worker, no directory scan or startup hashing). Run validates frozen arms (`verify_arms_admissible`) and builds NJRs with `materialize_njr` without reopening the PromptPack, reading live model evidence or re-running adaptation; all arms compile before one atomic admission. Ratings use record kind `learning_model_comparison_rating` and the claim is `target_envelope_preference` with `causal_one_variable=false`. These ratings and snapshots are excluded from ordinary parameter recommendations and automatic Model selection.

### 3.7 Two-Axis Grid

A `study_type == "two_axis_grid"` experiment compares two of CFG Scale, Steps and LoRA Strength (one fixed LoRA, only its weight varies) on one frozen prompt, one model and one seed set. Supported target: image txt2img on an SDXL target (section 3.19; decided from `ModelPolicy` evidence, observed runs and the policy's own control modes, never a name); an unclassified or conflicting model runs with a frozen warning; fixed/restricted controls, a positively identified other family, extra stages, hires, refiner (every spelling, including `txt2img.use_refiner`), ControlNet, aesthetic/hypernetwork, unresolved or policy-blocked LoRAs, and PromptPack rows with structural conditioning are refused, never silently disabled.

- **Bounds** (`two_axis_grid.py`): 2-4 distinct canonical values per axis (Decimal ranges; Steps whole numbers; CFG 1-30 and LoRA weight above 0 up to 2, two decimals), at most 16 cells, 1-3 images per cell, at most 36 images. An oversized or malformed design is refused with its reason; nothing is truncated or repaired.
- **Cells**: each cell is one `LearningVariant`; `param_value` is the frozen coordinate `{cell_id, x_variable, x_value, y_variable, y_value}` and `cell_id` hashes `(experiment_id, x variable/value, y variable/value)`. Row-major order (X across columns, Y down rows, selected order kept) lives in the frozen `two_axis_grid` block of the snapshot, so row and column are never inferred from job order, completion time or file names.
- **Build Preview** (`build_grid_snapshot`): freezes the baseline and Global Prompt policy, prompt source, model-policy context, both ordered axes, the common seed vector and every cell's effective configuration (`effective`: CFG, steps, LoRA, seed, prompt digests), sealed by `grid_sha256`. It compiles every cell, proves both axis values survive `apply_model_compile_policy` and (for LoRA) the executed prompt, and queues nothing. Any failure refuses the whole grid.
- **Run**: `LearningController.run_plan` is unchanged: every pending cell compiles through `two_axis_grid.materialize_njr` (via `learning_njr.assemble_txt2img_njr`) and is compared with its Preview `effective` block before the single `submit_njrs`; a double click admits nothing more. Cell N of sample k uses the same frozen requested seed/subseed as every other cell, and the existing completion rules (`observed_seed_vector`, launch profile, LoRA executed-prompt proof) mark a cell `uncontrolled` when read-back is missing or inconsistent.
- **Review**: the Comparison Grid pane (`LearningGridView`) shows each cell at its coordinate with status, expected/completed images, thumbnails, ratings summary and explicit placeholders (Pending, Queued, Running, Failed, Cancelled, Artifact missing, Uncontrolled evidence, Hidden by content-visibility policy). Selecting a cell opens it in the existing review panel; ratings use the existing controls and writer. Images come only from the variant that owns the admitted job (`grid_results.build_grid_model`); a missing file is a placeholder, never a neighbouring image. SFW mode withholds thumbnails and prompt-derived text when the frozen prompt classifies as explicit.
- **Contact sheet**: Export Contact Sheet (`grid_contact_sheet.export_contact_sheet`) renders a labeled PNG (title, model/prompt identity, axis names and values, per-sample seed and manual rating, legend) from recorded artifacts only, with bounded output (8192 px per side, 40 MP), bounded source decode (50 MP; corrupt, oversized and decompression-bomb images become placeholders) and an optional JSON manifest of coordinates, jobs, statuses and artifact references. It refuses to overwrite without confirmation, never writes over a recorded artifact, and publishes through `atomic_write_bytes`/`atomic_write_json`. A contact sheet is not an NJR, rating or job.
- **Evidence**: grid ratings use record kind `learning_grid_rating` (`study_type=two_axis_grid`, `causal_one_variable=false`, `grid_cell` with experiment/cell/sample/seed identity). `RecommendationEngine` and `LearningAnalytics.get_experiment_summary` exclude them; the conclusion shows no winner. They never change recommended settings, never reach Apply to Pipeline and are separate from one-variable, Model Comparison, Review-tab and video evidence.
- **Save and reopen**: the existing schema-1 session carries the grid (experiment metadata `grid`, frozen snapshot, cell-coordinate variants, selected variant, drafts). Restoring reconciles exact job IDs through `JobRepository` (section 5) and never rebuilds, recompiles or resubmits.

### 3.3 Ratings and review evidence

Designed-result, discovered and staged selected previews use `MediaInspector` for local Show, bounded still zoom/pan and
detach/return. Still comparison cards have independent inspector state. The existing sample selection and rating controls
remain authoritative: looking at a picture neither saves a rating nor advances the sample or curation decision. The detached window
stays open across selections and carries Previous / Next and the panel's own rating or decision controls, with the panel's
existing draft-on-navigation and advance behaviour. A hidden workspace
suspends its detached rendering, and content visibility remains higher priority than local Show. The frozen Two-Axis Grid
retains its specialized bounded contact-sheet layout; selecting a cell opens its sample in the shared result inspector.

| Source | Entry point | Record kind (`metadata.record_kind`) |
|---|---|---|
| Designed experiment image | `LearningController.record_rating` (aggregate rating, subscores, context flags, notes; embeds the frozen snapshot, executed config, seed read-back) | `learning_experiment_rating` |
| Phone test image (PHONE-CONTROL P6) | the RG-170 `learning_rating` adapter calls the same `record_rating` on the saved experiment (Overall only); section 3.21 | `learning_experiment_rating` |
| Model Comparison image | same method; `rating_classification` picks the kind | `learning_model_comparison_rating` |
| Two-Axis Grid image | same method; `two_axis_grid.rating_classification` | `learning_grid_rating` |
| Review tab | `LearningController.save_review_feedback` (digest-bound record via `src/review/review_evidence.py`; the image file is never rewritten) | `review_tab_feedback` |
| Review tab decision (Retain / Discard) | `review_evidence.save_disposition` from the Review workspace. The record keeps the image's digest, its generation settings (model, sampler, scheduler, steps, CFG and stage, read from the embedded metadata of the bytes before any archive move) and a soft `user_rating` of 4.0 for Retain and 2.0 for Discard (`DISPOSITION_SOFT_SCORES`, owner decision 2026-11-17). Re-work and the clearing row written by Undo and Restore carry neither. Observational only | `review_disposition` |
| Staged curation decision | `record_staged_curation_selection` -> `CurationLearningBridge.build_learning_record` | `staged_curation_event` |
| Video experiment clip review and manual preference | Review Experiment window -> `VideoReviewService` (`src/learning/video_review_service.py`, `video_quality_review.py`) | `video_workflow_quality_rating` |

`record_rating` raises when `LearningRecordWriter.append_record` returns `False`, so a failed write is shown and not cached as saved. Once the append succeeds the rating is saved: each derived refresh after it (draft discard, recommendations, plan averages, grid, workflow state, resume checkpoint) runs separately through `refresh_saved_feedback`, and any failure comes back as a warning string. The review panel then shows "Rating saved; some displays could not refresh: ..." and Save & Next still advances; the qualification review reports the same. Before `fix/learn-evidence-consistency`, a refresh failure after a successful append was shown as "Error saving rating", which stopped Save & Next and invited a duplicate re-save. Review drafts (`save_review_draft`) are resumable UI state in `LearningState.review_drafts`, not evidence, until they are committed: Save Rating / Save & Next, leaving the image (navigation commits a rated draft), **Save All Drafts** in the review panel, or **Save Stored Drafts...** in the tab header (the drafts left in other saved sessions, with a preview first; `learning_stored_drafts.py`). `src/learning/draft_commit.py` is the one rule: only a draft with an overall rating, only for an image with no saved rating (replacing a saved rating stays an explicit, confirmed Save Rating); everything else stays a draft. Viewing an image with untouched controls, or with controls equal to its saved rating, creates no draft, and a resumed session keeps its drafts. Controlled experiment ratings and observational review/curation records stay semantically distinct; only the former can reach the `experiment_strong` tier.

Guided rating behavior (PR-LEARN-UX-590) [V]: saving a rating that is identical to the saved one appends nothing; replacing a different saved rating asks first; Save & Next moves to the next unrated sample after the current one in stable variant/sample order (wrapping), skipping results whose file is unavailable. Saved, draft, unrated and unavailable counts are kept distinct and an unavailable file is never counted as rated. The plan table's average rating reads records by `experiment_id` through `build_review_projection` (it previously compared the experiment name and showed nothing).

**Video review evidence is isolated by construction.** `video_workflow_quality_rating` records keep every field inside `metadata.video_quality_review` (schema `stablenew.video-quality-review.v1`) and carry none of the image keys other readers use (`user_rating`, `image_path`, `experiment_id`, `experiment_name`, `learning_context`, `variant_value`, `variable_under_test`), so the recommendation engine (unknown kind), `LearningAnalytics` and the `LearningRecordWriter` per-experiment readers ignore them even at 5 stars. A clip review is identified by `(job_id, artifact_sha256)`, edits append a higher `revision` (readers resolve the latest valid one), an unchanged save appends nothing and a failed write raises (`ReviewSaveError`) so no UI reports a save that did not happen. The rubric separates the overall 1 to 5 rating from the requested-action outcome (achieved, partially, not, cannot assess); a manual preference is the operator's own pick, not a computed winner. Detail: `docs/Subsystems/Video/PR-VID-QUALITY-211_Experiment_Review.md`.

Review Feedback also raises on an unconfirmed append before recommendation refresh. It no longer
annotates the image (PR-REVIEW-EVIDENCE-620); an explicit "Write rating into file" export does.
Its inline status reports the exact successful and unconfirmed batch
paths; only confirmed record identities enter Undo. An unconfirmed append is not automatically replayed;
inspect the log before retrying because a late filesystem error can leave an uncertain append.
Successful operator repetition appends a fresh identity and preserves earlier rating lines. Existing
Undo semantics remain scoped to the selected saved identities; no historical migration is performed.
Recommendation or prior-summary refresh failures after the append remain saved outcomes, retaining
the identity and Undo entry while advising a refresh. They cannot be counted as failed writes.
The status reserves no initial workspace height. An outcome reveals it through the existing
scroll owner so the result is visible without displacing the initial laptop layout.

### 3.4 Discovered Outputs

The scan is on demand only: nothing starts it at launch, on a timer, on job completion or when a view opens. Discovered Outputs (Advanced) has Rescan and Rebuild; Staged Curation has a Rescan for the same store. `LearningController.trigger_background_scan` runs `OutputScanner.scan_incremental` over the output root in a thread spawned through `get_thread_registry().spawn`, groups artifacts (`GroupingEngine`), and writes groups with `apply_scan` into `DiscoveredReviewStore`. Artifacts that carry a `learning_context.experiment_id` are skipped (they have their own Experiment Review). The scan also skips Photo Optimize's workspace and Review's archive (`<output root>/_archive`, where Review's Discard moves images; `docs/Subsystems/GUI/PHOTO_REVIEW_REPROCESS.md` section 3.7.1), so an archived image is not rediscovered. The completion callback is marshalled to the Tk thread through `app_controller._run_in_gui_thread` (audit B6 is fixed here [V]). Items are rated in the table (`save_discovered_item_rating`); groups can be closed, ignored, reopened, pruned or reset.

### 3.5 Staged Curation

Discovered items, Review selections, History entries or controlled artifacts are imported into a staged-curation group (`import_review_images_to_staged_curation`, `send_controlled_artifacts_to_staged_curation`, `import_history_entry_to_staged_curation`). The operator records a decision per candidate with reason tags and a face-triage tier. "Queue Refine/Face/Upscale Now" calls `submit_staged_curation_advancement`: `CurationWorkflowBuilder` builds derived reprocess NJRs with lineage, then `submit_reprocess_njrs` admits them. **Refine starts from the picture's own recorded settings** (REFINE-RECIPE): when the picture recorded how it was generated, `inherit_recorded_img2img` (the helper Review's re-work uses) puts its sampler, scheduler, steps, CFG and actual pixel size above the desktop Pipeline card's img2img values; denoise is the refine pass's own and is not inherited. The operator's confirmed "Apply to Derived Job" choices sit above both. A picture that recorded nothing keeps the Pipeline card's values. The candidate's effective-settings Preview (`preview_staged_curation_advancement`) comes from the same builder method, fallback and patch as the submitted job, so what it shows is what runs; Face and Upscale are unchanged (the confirmed patch is merged into their stage block under the recorded settings). "Edit ... in Review" builds a `ReviewWorkspaceHandoff` without queueing. "Preview Suggested Changes" / "Apply to Derived Job" run the recommendation engine for that candidate and apply a bounded stage-local patch (`apply_derived_recommendation_patch`) to the derived job only, after a confirmation dialog. This is the one place a recommendation can influence generation from the current UI.

### 3.6 Recommendations and the Apply path

`RecommendationEngine.recommend(prompt, stage, ...)` reads `learning_records.jsonl` (cached by nanosecond modification/creation time and size), filters by stage and compatible frozen model-policy context, computes weighted optimal settings (rating-detail adjustment bounded at +/-0.15, floor 0.05), and tags the set with an evidence tier.

**Each sample counts once, at its current rating.** The records file is append-only history, and replacing a rating appends a new row. Before scoring, `learning_record.current_rating_revisions` keeps only the latest `learning_experiment_rating` or `review_tab_feedback` row per (kind, experiment, image), in append order. A replaced rating adds no volume, and a latest revision that is unusable (no rating, out of range) removes the sample rather than falling back to the rating it replaced. Curation events are separate observations and are not collapsed. Nothing on disk is rewritten. Profile publication already counted the latest rating per experiment/job/artifact.

**A Review decision is observational evidence, counted once per image** (PR-REVIEW-LEARN-622). `RecommendationEngine` counts a `review_disposition` row only when it is a Retain or Discard whose generation settings were readable (Re-work, a clearing row and a row with no settings are stored and ignored). An image counts once: by its current `review_tab_feedback` rating when it has one (matched by digest, or by path for an old rating with no digest), otherwise by its latest decision for the same bytes, in append order, so a latest `cleared` row removes the contribution. A decision supports only the settings it recorded, is never controlled evidence and so never produces `experiment_strong` or `experiment_sparse_plus_review` on its own, and is left out of the evidence entirely when a strong controlled experiment exists. The settings come from the bytes, never from wherever the file is now: Discard writes its record before the archive move, and a later decision for the same bytes made when the file is not readable at its path carries over the settings already recorded for them. Removing a rating makes its image's decision count again. The engine takes the score from the decision (`learning_record.DISPOSITION_SOFT_SCORES`: Retain 4.0, Discard 2.0), never from a number stored in the row. `LearningAnalytics` leaves `review_disposition` rows out of its totals and averages, so a superseded or undone decision is not summed as a rating; `review_inspection` rows are never evidence. Nothing on disk is rewritten.

**Quality first** (owner decision, 2026-11-07). Within a setting, the value with the highest mean rating wins, with each rating weighted by how closely its context matches the query (equal contexts give the plain mean). Confidence (`recommendation_confidence`: sample volume and variance) breaks ties, then sample count. Confidence still decides nothing else: the tier below is unchanged. Before `fix/learn-evidence-consistency`, confidence ranked first, so six 1-star ratings could beat three 5-star ratings.

| Tier | Condition | `automation_eligible` |
|---|---|---|
| `experiment_strong` | one durable experiment with at least `MIN_CONTROLLED_VARIANTS` (2) distinct tested values and `MIN_CONTROLLED_RATINGS` (3) controlled ratings | yes |
| `experiment_sparse_plus_review` | controlled rows below the bar, merged with review rows | no |
| `review_only` | only review/curation rows | no |
| `no_evidence` | nothing usable; no recommendation returned | no |

Incomplete historical rows (no durable id, snapshot or executed config) stay readable and are excluded; unknown record kinds are ignored. Exact-profile recommendations need compatible frozen profile evidence (`recommendation_applicable`).

The Recommendations summary shows usable controlled rating and experiment counts, the count of
experiments meeting the unchanged threshold, tier, stage, model and per-setting samples. Sparse
and observational suggestions are insufficient for automatic application or profile publication;
explicit manual Apply retains its existing behavior. Profile findings explain missing executed
readback and incompatible model/version exclusions. Engine-produced Apply proposals retain the
source revision and target policy context: changed records, model or profile version require
fresh recommendations before any setting changes. This revision token detects normal file edits;
it is not a cryptographic integrity claim about externally rewritten history.

**Apply to Pipeline** (`LearningController.apply_recommendations_to_pipeline`, button in `LearningReviewPanel`): refuses in `suggest_only`; revalidates the whole patch against the current model/stage policy (`validate_recommendation_apply`); resolves every target and rollback value before any Tk mutation (`prepare_recommendation_patch`), rolls back on a setter failure (`rollback_last_recommendation_apply`). It mutates only current Pipeline draft stage cards, never prior jobs, artifacts or PromptPacks. In `auto_micro_experiment` mode it also submits one preview job via `pipeline_controller.submit_preview_jobs_to_queue(source="learning_auto_micro")`, gated by `can_enqueue_learning_jobs` (queue cap), which is still the canonical queue path.

**Reachability [V]:** the Learning tab header has a **Recommendations** selector (`LearningTabFrame.automation_mode_box`; modes and labels in `src/learning/automation_modes.py`) that defaults to `apply_with_confirm`, with `suggest_only` and `auto_micro_experiment` still selectable. A saved mode counts only when it carries `automation_mode_user_set` (an older saved `suggest_only` was the hard-coded value, so it reads back as the default). Changing the mode refreshes the recommendations so `LearningReviewPanel` enables or disables Apply at once; Apply still asks in a confirmation dialog first. The review status line shows how many more ratings a recommendation needs (`get_evidence_progress`, the engine's own thresholds). `tests/controller/test_learning_automation_modes.py` drives the controller directly.

### 3.8 Guided workflow (PR-LEARN-UX-590)

The Designed Experiments tab is presented as Design, Preview, Run, Compare, Rate. This is presentation only [V]: the step state is projected from the experiment, plan and rating facts on every refresh (`guided_workflow.project_guided_workflow`) and is never persisted, so restore and restart reopen at the step the facts imply (a queued experiment reopens at Run and never resubmits). The viewed step is tab-local; only explicit actions (Build Preview, Run, restore, a new experiment, a step button) move it, never a timer refresh.

- Design defaults to Controlled Variable with an estimate line (variants x images). The other studies are one disclosure away under *Study objective* (LEARN-NAV-871, section 3.18): the operator picks an objective, not a study type. Every choice opens the study's existing design frame, which keeps its own form, validation and ratings isolation; the old Study Type combobox and the three shortcut buttons (Prompt Slot Experiment, LoRA Composition, Embedding) are gone.
- **Readiness says why.** When Build Preview is unavailable, the Design panel shows the exact refusal under the button (`ExperimentDesignPanel.readiness_reason`), and the guide bar shows the same text. Examples: the LoRA operation rule that was broken, a missing named slot, the number of models still to choose, a baseline setting still needed, or an inherited setting the study refuses. These are the existing checks (`require_target`, the design frames' `validation_error`, `baseline_problems`, and for the Matrix the same `require_matrix_baseline` that Preview applies). No new rule is added. Before PR `fix/learn-design-readiness` the panel computed these and discarded them.
- **Not used by this study.** A Pipeline copy can carry settings that a controlled study refuses but that have no baseline field: the prompt optimizer, Style Consistency, hires fix, the refiner (every spelling, including `txt2img.use_refiner`), stage LoRA settings, extra stages, a hypernetwork, aesthetic conditioning and ControlNet. The baseline editor lists those it finds for the selected study (`baseline_exclusions.STUDY_EXCLUSIONS`). **Turn Off for This Study** turns them off in the Learning draft only (`LearningController.clear_baseline_exclusions`, recorded as Learning edits) and never writes the Pipeline. Ordinary sweeps keep these settings as fixed settings and show no such control.
- Build Preview freezes the snapshot and queues nothing. The Preview card reads counts from that frozen snapshot. The design inputs are fingerprinted at Preview; editing them afterwards marks the Preview out of date and blocks Run until it is rebuilt. A Preview built elsewhere has no fingerprint and is not called stale. Staleness only blocks Run before admission.
- Run is the existing `run_plan` path: compile every variant, admit once through `JobService.submit_njrs`, all or none. A second click while admitting does nothing. The message reports what the repository confirmed; an ambiguous admission stays *Requires attention* and is never retried automatically.
- Compare and Rate open the review panel in a results-first or rating-first layout (`LearningReviewPanel.set_mode`, `show_results`). Rate shows the image, the star rating and Save & Next; sub-scores, context flags and notes are under *Rating details*.
- Recommendations remain the outcome of ratings. The summary names the setting, value, stage/model scope and evidence tier, and lists what Apply would change (current -> recommended, read-only dry run through `recommendation_targets.describe_apply_changes`). The tiers, the thresholds (2 distinct tested values, 3 controlled ratings), the three automation modes, `automation_mode_user_set`, the all-or-none Apply with rollback and the model/stage revalidation are unchanged. The mode selector lives with the recommendations (`LearningReviewPanel.mode_host`).

### 3.9 Independent baseline and frozen stage configuration (PR-LEARN-STAGE-650)

Learning owns an editable experiment baseline: model, VAE, sampler, scheduler, steps, CFG, geometry and seed policy for txt2img, plus each other stage's own settings (img2img denoise; ADetailer refinement model, detector, confidence, sampling and denoise; Upscale upscaler, factor and optional refinement), the target stage and the source image. The Design step shows it as the *Learning baseline* section (`LearningBaselineEditor`): essentials first, the rest under *Advanced baseline settings*, a visible origin line and any "still needed" list. A setting the sweep owns is shown disabled with that note; a setting the model profile fixes is annotated. Nothing here is a new store: the draft lives in `LearningState.baseline_draft` (persisted additively with the session) and each experiment keeps its own copy in `LearningExperiment.baseline_config` plus the small `baseline_authoring` record (origin `pipeline_copy`, `learning_authored`, `cloned` or `legacy_frozen`, the copy time and which settings Learning changed).

- **Seeding, once.** The Pipeline is read in exactly two places: the explicit **Copy Current Pipeline Settings** button (confirmed when it would replace edits) and a one-time seed of a brand-new experiment the first time the Design step is displayed or Build Preview is pressed (`LearningController.ensure_baseline`; a panel built at startup does not capture startup defaults). Afterwards a Pipeline change cannot reach the draft, a Preview or a Run, and a Learning edit cannot reach the Pipeline. Apply to Pipeline (section 3.6) stays the one deliberate Learning -> Pipeline direction.
- **Capabilities follow Learning's model.** `live_capabilities`, the panel's policy projection and the stage/variable lists resolve the model from the Learning baseline, never from the Pipeline's model projection.
- **No invented intent.** `baseline_problems` refuses Build Preview (with the missing or unavailable settings named) when a required setting is absent, out of range or not in the current resources, or a non-txt2img source image is missing; a profile-fixed setting is not demanded from the operator. Model titles match their resource entry ignoring only the trailing `[hash]`. Unknown stages are refused, never mapped to txt2img.
- **One effective configuration.** `finalize_for_stage` makes the target stage the only enabled stage in every flag spelling (`pipeline.*_enabled`, `adetailer.enabled`, `adetailer_enabled`), and `align_aliases` keeps every spelling of a stage setting equal (for example ADetailer `steps` / `adetailer_steps` / `ad_steps`, Upscale `upscale_factor` / `upscaling_resize`), because the reprocess builder resolves flat aliases ahead of the stage section.
- **Preview = Run.** Build Preview projects every variant through the same `_variant_config` Run uses and freezes `variant_effective_settings`, `effective_settings`, `stage_chain`, `input_image` (path, size, mtime) and the draft signature. Run recomputes each variant and refuses ("no longer matches its Preview", "Source image changed after Preview") instead of misrepresenting it; the NJR's compiled stage values are checked against the frozen projection (`materialize_njr(..., expected=...)`). `compile_variant` still refuses the whole experiment when model compile normalization would overwrite the tested value. Editing the baseline after Preview changes the design signature, so the Preview is out of date and Run is blocked until rebuilt.
- **Legacy.** A snapshot without the `baseline_authoring` key is legacy: it restores read-only and compiles exactly as before (`tests/learning_v2/test_learning_legacy_snapshots_650.py` replays golden output produced by the pre-650 code), keeping its historical defaults and fallbacks. Retirement condition: delete the legacy branch of `_build_variant_njr` / `ordinary_njr` once no stored experiment lacks the key (check the `index.json` sessions) and the owner agrees. Nothing migrates, rebuilds or re-reads the Pipeline for such an experiment; an unfinished draft with no baseline shows what is missing.
- **Unchanged.** Admission (`compile_all` then one `JobService.submit_njrs`), Model Comparison, Two-Axis Grid, ratings and recommendation evidence rules and the explicit Apply flow are untouched. Preview does not promise an output geometry for Upscale, and Learning stage runs on a real backend are not qualified by this package.
- **Also fixed.** A stepped range keeps its end value despite float error (`design_estimate.range_values`: `0.2..0.6` by `0.2` is three values, not two).

### 3.10 Explicit publication of evidence-qualified generation profiles

Recommendations includes **Save Findings as Generation Profile**. Review Profile Findings
reads durable ratings in background work; opening the section or saving a rating writes no
profile. The review shows the exact checkpoint/profile version, tested values, saved sample
and experiment counts, mean/variability, exclusions and differences from a selected Learning
lineage. **Publish Learning Profile** requires a separate confirmation. Success refreshes the
existing Base Generation selector; it does not select, apply or favorite the result.

`src/learning/profile_publication.py` owns eligibility. Only ordinary txt2img
`learning_experiment_rating` rows qualify. Every field needs an experiment with the shared
`MIN_CONTROLLED_VARIANTS` and `MIN_CONTROLLED_RATINGS` thresholds, consistent frozen
snapshot/policy, actual seed readback, executed tested values and explicit controlled validity.
Latest saved ratings count once per experiment/job/artifact. Other rating kinds and drafts
remain available to their existing consumers but cannot promote fields. Fixed baseline values
are not recommendations; geometry has no independently tested variable in this publication
scope. Resource recommendations also need the existing offered catalog and policy guards.
The isolated controlled projection ranks the values of a qualified cohort quality first (highest mean
rating, then the engine's volume/variance confidence, with equal exact context weights; `_rank_value`).
Whole-number settings (Steps, width, height) that older sweeps saved as floats (`30.0`) are read as the
integer they are; a fractional value (`30.5`) is still refused, and saved ratings are not rewritten. It it does not change broad recommendation tiers or Apply semantics. Findings
describe their tested context, not a universal optimum or a probability of improvement.

New ordinary snapshots add a cached `model_identity` binding without changing snapshot schema
or execution authority. Registry hashes must still match the file's size/mtime fingerprint;
no checkpoint scan or hashing is started. Historical snapshots missing this proof are readable
but ineligible. Model-backed findings require registry family evidence and matching SHA-256;
exact-profile findings require matching canonical ID/version and executed profile reference.
Changing the model, experiment, policy or saved evidence requires a fresh review. Stage-specific,
Model Comparison and Two-Axis Grid findings cannot publish Base Generation settings.

The publication adapter (`src/gui/controllers/learning_profile_publication.py`) delegates
background work to the existing runner and ratings-file lock. It rechecks current durable
evidence before the store call, drops stale callbacks and closes callbacks with the panel.
`GenerationProfileStore.publish_learning_profile` alone writes the new immutable revision.
Its same-lineage no-replace publication cannot overwrite a competing revision. Repeated identical
findings are refused. No ratings, experiment state, jobs, favorites or startup defaults are written.

### 3.11 Controlled Prompt Slot experiments

Design offers **Prompt Slot** under the *Which do I prefer* objective (section 3.18). The initial
target is SDXL txt2img (section 3.19). Choose Custom Template or a native PromptPack row
(write each slot as `[[slot_name]]`; the named-slot list follows the prompt as it is edited), choose exactly one to vary and explicitly fill every other slot.
Repeated occurrences and normalized aliases of the selected slot share one candidate value.
Add, replace, remove or reorder 2–8 distinct candidates; choose 1–3 images each (maximum 24).
The independent Learning baseline owns all fixed settings. The optional prompt optimizer
must be disabled. Preview refuses it rather than changing Pipeline settings, and the baseline editor's
**Turn Off for This Study** turns it off in the Learning baseline (section 3.8).

`learning_prompt_slot/1` is an additive experiment extension inside the existing schema-2
snapshot, not a PromptPack schema or a new database. It freezes source/row identity, template,
fixed slot selections, ordered candidate labels/values, authored intent, canonical structured
intent/adaptation, compiled executor-base prompts, expected execution prompts, negative
channel, model/policy and seed/subseed cohort. Compact digests seal each executable input
projection and the complete ordered plan; full per-candidate configurations are not duplicated.
Canonical Matrix substitution and structured adaptation/rendering remain authoritative;
there is no Cartesian expansion. Unsupported features, structural directives introduced by
candidates, unresolved slots, malformed placeholders and collapsed effective alternatives
refuse Preview. This target slice does not add exact-profile or cross-model support.

Build Preview queues nothing. Run reads only the frozen plan, verifies ordinary NJRs against
it and compiles every variant before one `JobService.submit_njrs` admission. A changed or
deleted PromptPack cannot affect Run. Editor, candidate order or explicit fixed-slot edits
make an unpublished Preview stale. Ordinary Matrix experiments keep their first canonical
vector. Native row negatives/embeddings remain row-owned; the selected negative display
is not a second contribution. Global Positive/Negative policy is frozen and executor-owned.

Completion extends existing seed, exact-job and launch-profile reconciliation with positive
**and** negative execution prompt readback. The recorded executed config must match its
frozen digest and observed prompts must match the frozen expected strings. Requested authored,
compiled and observed prompts remain distinct evidence. Missing/contradictory readback leaves
images available for manual review/rating but makes causal evidence uncontrolled/unverified.
No observed prompt is fabricated from the NJR. Existing recovery preserves job IDs, artifacts,
drafts, saved ratings, selection and Requires Attention without recompiling or resubmitting.

Compare/Rate retain the existing inspectors and rating controls. Candidate captions and the
scrollable frozen prompt details respect content visibility. Labels A–H remain safe summary
identities; private candidate text is kept in the frozen contract and typed rating metadata.
The local conclusion shows completed/valid rated counts, means, variability and evidence
status. Only saved explicitly controlled ratings support a unique **Highest rated in this
experiment** candidate; ties, drafts or unverified results produce no winner. No significance
or universal optimum is claimed. Prompt Slot is deliberately outside the executable-setting
variable registry; the recommendation engine additionally excludes its study type, Apply
returns no parameter recommendations and generation-profile publication remains ineligible.

### 3.12 Controlled LoRA Composition experiments

Design offers **LoRA Composition** under the *Is this adapter worth using* objective (section 3.18) (target: SDXL
txt2img (section 3.19), one frozen Learning baseline, optimizer and Style Consistency off). One experiment tests
**one designated LoRA position**; every other LoRA, the prompt text (trigger words included),
negative prompt, settings and seed cohort stay fixed. Operations: **Add / Remove** (one LoRA at
different strengths, including *No LoRA*; strength 0 means absent, never `<lora:x:0>`),
**Replace** (the baseline's *original* LoRA is the control arm; every other arm removes it and holds
the replacement at the same strength) and **Compare Candidates** (No LoRA and/or several LoRAs at
one common strength). Two to eight distinct candidates, 1-3 images each (maximum 24). The existing
LoRA Strength sweep and the exploratory Two-Axis Grid are separate paths and are unchanged.

`effective_loras = fixed_loras + tested_slot_assignment`. The source (custom prompt or one native
PromptPack row; Matrix slots need explicit fixed values) is split into structured LoRA declarations
(row `loras` plus inline `<lora:...>` tokens), reconciled with baseline stage LoRA settings, and
rendered through the canonical `resolve_pack_intent` / `adapt_pack_intent` / `render_pack_intent`.
The tested contribution keeps the original's execution position (or is appended). Duplicate names
across sources (even identical or differently cased), a candidate already fixed in the prompt, an
original absent from the baseline, stage settings naming a tested LoRA, LyCORIS tags, malformed
tags and any adaptation that changes the set refuse Preview; nothing is silently deduplicated.
Trigger text is never inserted or removed.

Asset identity comes from `AssetRegistry` evidence: the explicitly refreshed in-memory discovery
(a tracked background read-only scan) if present, else the cache-only registry snapshot. Every LoRA
in any effective set must be available, unambiguous, compatible-or-uncertain (never filename-hint
only; uncertain is disclosed) and carry a verified SHA-256; `ModelPolicy` support and its LoRA
limit apply to the whole effective set. Hashing/scans never run on the Tk thread. Run re-resolves
every frozen asset and refuses (admitting nothing) if identity changed or vanished.

The frozen section (`lora_composition`, sealed by a digest inside the schema-2 snapshot) holds
operation, original, position, fixed set, ordered candidates with stable A-H labels, expected
ordered LoRA lists and multiset digests, asset identities, structured intent/adaptation and
expected execution prompts. NJR LoRA provenance and `txt2img.lora_strengths` equal the expected
set; Run compiles every variant against sealed digests, then `JobService.submit_njrs` admits once.

Completion extends seed/job/launch reconciliation with full-set prompt readback. A variant is
**uncontrolled** when readback is missing, an excluded/replaced LoRA is present, an unexpected or
duplicate token appears, a fixed or candidate strength differs, or the full execution prompt differs.
Readback proves the requested LoRA intent only; it is not independent proof that the backend
loaded the intended LoRA bytes, and no runtime-load evidence is fabricated. Ratings carry typed
`lora_composition` metadata; the conclusion is experiment-local (unique highest rating among
saved controlled samples, ties and drafts give no winner, no universal LoRA claim). The study is
excluded from `RecommendationEngine`, Apply and profile publication.

### 3.13 Controlled Textual Inversion Embedding experiments

Design offers **Embedding** under the *Is this adapter worth using* objective (section 3.18) (target: SDXL txt2img (section 3.19) on
the Forge backend, one frozen Learning baseline, optimizer and Style Consistency off). One
experiment tests **one designated embedding position** in **one channel** (positive or negative);
every other embedding, the prompt text, the other channel, settings and seed cohort stay fixed.
Operations: **Presence** (exactly *No embedding* versus the embedding present), **Weight** (one
embedding at several attention weights, optionally with an absent control) and **Identity** (a
native row's *original* embedding, or several embeddings, at one common weight, with at most one
*No embedding* control). Two to eight distinct candidates, 1-3 images each (maximum 24). Weight is
bounded to 0-1.5 and rounded to two decimals; 0 means absent. The existing Prompt Slot, LoRA
Composition, aesthetic-embedding and Two-Axis Grid paths are separate and unchanged.

*Invocation is not the authoring notation.* The pinned Forge Neo removes every unregistered
`<name:args>` tag from the positive prompt before tokenization (only `lora` is registered), so
`<embedding:Name>` never reaches the text encoder. A textual inversion is invoked by its filename
token and weighted with ordinary prompt attention. `render_embedding_invocation` renders `Name` at
weight 1 and `(Name:w)` otherwise; every PromptPack and Learning compile path uses it.
`render_embedding_reference` (`<embedding:Name>`) remains the PromptPack TXT/JSON authoring and
storage notation, parsed unchanged. Names that prompt syntax would split (`:,()[]{}<>|\`) cannot be
tested or fixed. Weight 0 does not remove an embedding in Forge, so an absent candidate omits the
token entirely.

`effective_embeddings = fixed_embeddings + tested_slot_assignment` per channel. The source (a
custom prompt or one native PromptPack row; Matrix slots need explicit fixed values) is rendered
through the canonical `resolve_pack_intent` / `adapt_pack_intent` / `render_pack_intent`. The
tested contribution keeps the original's execution position (or is appended). Preview refuses
(nothing is deduplicated or truncated) inline `<embedding:>` references, a candidate already fixed
or present in the opposite channel, duplicate declarations, a name that also appears in ordinary
prompt text, conditioned rows, any adaptation that changes the set, an opposite channel or other
prompt text that differs between candidates, and candidates that collapse to the same executable
prompt.

Asset identity comes from `AssetRegistry` evidence plus a header-only safetensors inspection
(`embedding_inventory.py`): the explicitly refreshed in-memory discovery (a tracked background
read-only scan, never persisted) if present, else the cache-only registry snapshot, which can
prove identity but never structure. `.pt`/`.bin` files are never deserialized, so they stay
*unverified*; filenames never decide compatibility. Every embedding in any effective set must be
available, unambiguous, structurally SDXL (`clip_l` + `clip_g`) and carry a verified SHA-256. Run
re-resolves every frozen asset and refuses (admitting nothing) if identity changed.

The frozen section (`embedding_experiment`, sealed by a digest inside the schema-2 snapshot) holds
operation, channel, original, position, fixed set, ordered candidates (A-H) with expected
embedding multisets, asset identities, structured intent/adaptation and expected execution
prompts; `compiled_embedding_plan` seals the compiled NJR inputs. NJR provenance embeddings equal
the expected set; Run compiles every variant against the sealed digests, then
`JobService.submit_njrs` admits once.

*Evidence has three separate levels.* (1) Authored: the design and frozen intent. (2) Request
verified: the observed final prompts contain exactly the expected embedding set (readback); a
mismatch makes the variant **uncontrolled**. (3) Consumption reported by name: the backend's
`extra_generation_params["TI"]` lists the embedding names it used, captured by the executor as
`backend_textual_inversion`. The backend reports names only (no hash, polarity or applied
weight), and an absent or empty report proves nothing because conditioning can be served from the
backend's cache, so it stays "request verified; consumption unverified". Only a report that names
embeddings and disagrees with the expectation contradicts the variant. Ratings carry typed
`embedding_experiment` metadata; the conclusion is experiment-local and is worded as an
*exploratory preference* unless every variant is controlled **and** reported its embeddings by name.
The study is excluded from `RecommendationEngine`, Apply and profile publication.

### 3.14 Prompt x Model Matrix (PR-LEARN-PROMPT-MODEL-710)

A `study_type == "prompt_model_matrix"` experiment (contract `learning_prompt_model_matrix/1`) compares 2-4 prompt candidates for ONE named `[[slot]]` across 2-4 qualified models. Rows are prompts (labels A-D), columns are models ("Model 1"...), at most 16 cells, 1-3 images per cell and 36 images in all. Only txt2img is supported: no embeddings, LoRAs, ControlNet, ADetailer, upscale, hires/refiner, img2img, video or training. The prompt source is a custom template containing `[[slot]]` or one native PromptPack row; every other slot needs a fixed value.

- **Settings**: each model uses its own validated execution settings, and prompt candidates are compared within those settings. All cells of one model share identical effective settings; settings may differ across models. All cells share one requested seed cohort, recorded as `seed_interpretation = "same requested seed cohort; latent and noise semantics may differ between models"`.
- **Reuse, no new authority**: model eligibility, per-model envelopes, adaptation and sealed arms are Model Comparison's (`prepare_arm_envelope`, `build_arm`, `verify_arm`, `arm_njr`); prompt authoring and validation are Prompt Slot's; the canonical `resolve_pack_intent`/`adapt_pack_intent`/`render_pack_intent`/`apply_model_compile_policy`/`prepare_candidate_baseline` path, Global Prompt policy and CompileEvidence apply as for those studies. Evidence is prepared once per selected model (`prepare_comparison_evidence`).
- **Build Preview** freezes the whole matrix and queues nothing. It refuses, with the offending model or candidate named and nothing truncated or transformed: an unsupported negative prompt, two candidates that collapse to the same prompt under one model, a candidate whose distinguishing content is lost in adaptation, an oversized design, an unsupported per-model image count, an unqualified model, LoRAs, embeddings, structured `<...>` text, secondary stages, hires fix, the refiner (including `txt2img.use_refiner`, the spelling the executor honours; before `fix/learn-design-readiness` that spelling passed and the refiner ran in every cell) and the prompt optimizer. The inherited-setting refusals are reported in Design before any evidence work and can be cleared in the Learning baseline (section 3.8). The model-count line follows the model checklist.
- **Aesthetic conditioning is refused for every model** (`aesthetic_conditioning_requested`, fail-closed over top-level, txt2img and pipeline sections: an enabled aesthetic section, a non-dict truthy value, `aesthetic_enabled`, `aesthetic_gradient_enabled`). It is enforced at Preview, again when a frozen cell is verified (a resealed forgery is still refused) and when an NJR is materialized, so the executor's `_apply_aesthetic_to_payload` fallback (section 9) is unreachable from a matrix. The executor was not changed.
- **Run** uses only frozen inputs, compiles every cell into an ordinary NJR first (all-or-none) and makes one `JobService.submit_njrs` call through the existing admission (duplicate-click suppression, admitted-ID association, session checkpoint, Requires Attention, restart reconciliation, no retry of ambiguous dispatch). Snapshot `variant_values` are cell coordinates (`cell_id`, prompt label, model label, row, column), never prompt text or model paths.
- **Evidence**: per cell, reconciliation requires cell and job identity, prompt readback, model readback (`override_settings.sd_model_checkpoint` or `model` in the executed request), the requested seed and the launch profile. A mismatch or unproven readback makes the variant `uncontrolled` with a named reason (`matrix_identity_unverified`, `matrix_compiled_context_conflict`, `matrix_prompt_readback_unavailable`/`_mismatch`, `matrix_model_readback_unavailable`/`_mismatch`, `matrix_frozen_evidence_invalid`).
- **Review**: the Comparison Grid pane and contact sheet are reused (`build_matrix_model` returns the Two-Axis `GridModel`); SFW mode withholds thumbnails and prompt text. The conclusion is descriptive and scoped to each model: "Highest rated within this study (Model N): Prompt X.", ties and insufficient samples are reported, uncontrolled ratings are excluded, and there is no global winner and no significance or causal claim.
- **Ratings** use record kind `learning_prompt_model_matrix_rating`, `comparison_claim="prompt_by_target_envelope_preference"`, `causal_one_variable=false` and compact cell evidence references. They are excluded from one-variable inference, `RecommendationEngine`, `LearningAnalytics.get_experiment_summary`, profile publication, automatic model selection, Apply, PromptPack rewrite and Auto Micro-Experiments. Persistence uses the existing stores and session; there is no new database.

Limits: physical GPU behaviour of a matrix was not qualified (no generation was run); model readback depends on the request payload the executor records, and its absence makes a cell uncontrolled rather than assumed.

### 3.15 Catalog qualification proposals

The Learning header's **Model Evidence Catalog** (one window per Learning tab; a
second request brings it forward with its state) lists every cached checkpoint once
(a file reached through a link and its real folder is one row) with its saved
identity, family, past queue runs, last run, experiments ready and one plain
**Next step**, filled by a read-only background assessment; a summary line gives
totals and columns sort.Selecting a
model shows its **page**: five short blocks (is it worth keeping, its best settings,
speed and LoRA support, why it fails and whether that is over, what to test next),
each fact with its source and date, "not known" where nothing is recorded, both sides
where sources disagree, and "about the model family" where a fact is not about this
file; **More** shows the rest of a block. The sentences come from
`src/gui_v2/model_page_view.py` (no Tk) over the model facts reader, which runs on a
worker and is cancelled on close; `src/gui/views/model_page_panel.py` draws them. The
last block shows the answer of *What Should I Test Next?* and opens it; it has no
logic of its own. **Advanced…** opens the technical part: Proposed Experiments,
Compatibility Probe, Civitai Lookup, Raw Evidence (JSON), the Identity column and the
text with identity, policy, catalog experiments with the reason each blocked one is
blocked, run history beside the catalog's claims and the `Not Working` folder hint.
Run history (`src/learning/model_run_history.py` over
`JobRepository.read_run_evidence_page`) is observational only: counts, settings of
completed runs and path-stripped failure messages, never a recommendation, proposal
input or publication input. **Proposed Experiments (N)** derives the ordered
proposals offline from catalog claims, ModelPolicy, current resources and baseline;
discovery requires no prompt dialog or network lookup. **Scan & Verify Library**
hashes the whole library in one cancellable pass (each finished file is persisted,
so a later session reuses it); **Verify Selected** hashes one file, and the
*Verify this checkpoint* next action runs it. **More…** holds the header-only quick
scan, import/export, Civitai/Hugging Face lookup and raw data. AssetRegistry remains
the sole scanner/hash cache; an entry hashed under a path that later became a link
is reused (and re-keyed) only while it names the same file and matches its
size/mtime fingerprint. Legacy `models/embeddings` is inactive. Worker
progress/results return through Tk polling with cancellation and closed/stale-delivery
suppression; selecting a row supersedes only stale per-selection planning, never a
scan, verification, save, preview, queue preparation, lookup or import/export.
Merely opening the window starts no scan, hash or lookup. Follow-up slices and owner
decisions: `docs/work_packages/MEC-900_Model_Evidence_Catalog_Usability.md`.

**Compatibility Probe…** (MEC-901) answers "does this checkpoint run here, and what
kind of model is it?" for a verified checkpoint without a fixed executable profile,
including unqualified and unknown families (owner decision D1). It is the
`compatibility_probe` controlled study (`src/learning/compatibility_probe.py`,
`learning_controller_services/compatibility_probe.py`): one prompt and one seed
cohort under 2–4 source-cited lineage recipes (sampler, scheduler, steps, CFG, size),
txt2img only, with the model's own VAE and no adapters, secondary stages, global
prompt additions or prompt optimizer. The policy (policy id, family, evidence) and
the byte identity are frozen at Preview and re-verified per NJR. Admission is
`QualificationBatchService.prepare_probe` → `admit` after the confirmation. Ratings
are experiment-local (`LOCAL_ONLY_STUDIES`; `RecommendationEngine` excludes the
study). "Your usual settings" (MEC-905, `recipe_from_history`, at least 3 agreeing
completed runs) is offered as an explicit recipe, never applied silently.
**Review Probe Result…** (MEC-902, `probe_verdict.py`; phone: REVIEW_GATEWAY 49.2)
stores an advisory verdict per SHA-256, which counts as the probe's rating. The form fills in
the model, picture and settings of the saved probe; no verdict is chosen at first and Save stays
off until one is. **Apply
Classification…**, confirmed separately, creates a `.civitai.info` sidecar (`baseModel`
plus StableNew provenance) only when none exists, so family still comes only from
registry evidence (invariant 4). **Civitai Lookup…**
(MEC-903, `src/generation_profiles/civitai_lookups.py`) sends the listed verified
hashes after disclosure, rate-limited and cancellable, and keeps only sanitized
identification facts (base model, names, type) as unreviewed display and recipe-order
hints. For "Not Working" files or ones that never completed, `src/learning/model_triage.py`
(MEC-904) lists hypotheses from header structure, past-run errors and Civitai lineage.

Source lookup requires confirmation of the identifier sent to Civitai or an exact
Hugging Face repository/commit. Bounded responses become unreviewed candidates,
never executable recipes. Schema-validated reviewed claims can be imported into
content-addressed operator catalog revisions. Catalog refresh writes no Custom or
Learning profile, favorite or startup default. Relative-path JSON/Markdown exports
retain unknown/conflicting evidence and omit raw prompts and absolute paths.

`src/learning/evidence_proposals.py` ranks P0 identity/compatibility blockers,
P1 executable recipe gaps, P2 geometry questions, P3 adapters and P4 metadata.
Within a tier: consequence, weakness and usefulness are ordinal ordering factors
(1 ordinary, 2 high; accelerator consequence can be 3), then feasibility, estimated
work and stable variable name. These are not confidence probabilities. Cost
estimates count images/denoising steps; elapsed time is unknown. Initial ordinary
SDXL proposals compare CFG, steps, sampler or scheduler against a Learning baseline.
Unavailable resources block without substitution. VAE pairing, accelerator variants
and geometry stay blocked pending compatible exact evidence/modes. Unsupported
families remain metadata research; no execution support or publication rule is added.

`qualification_proposal/2` and `qualification_proposal_plan/1` bind exact identity,
catalog/resource/policy revisions, baseline and private fixed-execution configuration
digests. Names/timestamps and delayed prompt selection do not define proposal IDs.
Highest matching exact/variant/family field scope owns provenance; equal claims on
other checkpoints cannot become supporting references. Explicit alternatives retain
their order and integer Steps and must fit existing Learning bounds. Supported P1
rows default checked; blocked/metadata rows explain their refusal and cannot be selected.
No absent alternate is replaced by a generic recipe. Existing `/1` proposals remain
readable unchanged; missing v2 provenance is reported as unavailable.

**Save Drafts** writes ordinary drafts in
`LearningExperimentStore`, with readable name, checkpoint bytes, evidence revision,
hypothesis, baseline/control, alternatives, shared requested seed policy, a
12/15/20-image budget, rubric and screening criteria. A bounded generated ID owns
its directory; atomic create-only publication preserves edited drafts/results.
Saving admits no jobs and does not change the active experiment. Opening restores Design
only. **Preview Selected** resolves one selected PromptPack row or custom prompt
context for the group, then uses isolated existing Learning freeze/compiler instances
without execution bindings or persistence. It does not switch the live experiment.
Saved drafts may defer prompt selection until Preview; Run requires a nonempty frozen
context. Adapter-bearing resolved prompts, negative/global text or structured LoRA
intent are refused for these pilots. Fixed optimizer/output/global intent survives
explicit Save/Preview without entering public plan serialization. Build Preview and
Run remain explicit existing actions, using JobService and SQLite admission/reconciliation.

**Select All Eligible** checks runnable proposals and excludes blocked,
metadata-only and stale rows. **Queue Selected…** resolves one existing or explicitly
chosen prompt context, preserves edited Library drafts, and preflights the entire
selection through the existing Learning freeze/compiler before admitting anything.
One confirmation shows checkpoint bytes, experiments, exact new image count,
denoising work, prompt source and warnings. Confirmation revalidates every frozen
experiment, current model/policy/catalog/resources and saved Library revision.
A failed preflight admits zero jobs. Catalog discovery never starts generation.

`src/learning/qualification_batch.py` coordinates the existing Experiment Library
and Learning execution owner without switching the visible experiment. Each
experiment retains atomic `JobService.submit_njrs`/SQLite admission; there is no
transaction across experiments. A failed or uncertain admission stops subsequent
submissions and preserves earlier confirmed work. Exact experiment/variant/job
associations are saved before submission. Uncertain responses reconcile exact IDs
without retry. Repeated Queue Selected preserves existing work, and the ordinary
Learning admission boundary fences stale drafts of already-admitted batch IDs;
reruns require a new experiment. Library writes cannot replace these associations.
Startup restores all saved batch associations without submission. Completion and
failure use the same callback owner and evidence interpreter, with foreground
presentation through JobService's existing dispatcher. Background checkpoints
preserve newer review drafts and authoring fields. Completed work remains in
Experiment Library / Learning Review; ratings, recommendations and explicit
profile publication keep their existing rules.

Preview freezes a separately versioned selected context, including operator-edited
baseline/hypothesis, prompt and seed policy. Changing the tested variable requires
a new ordinary experiment/proposal. Checkpoint bytes are checked again before
compilation. V2 compilation also revalidates current catalog/resources and the frozen
proposal's design/context; removing or downgrading mutable metadata cannot bypass it.
Changed findings require replanning. **Inspect active experiment** compares frozen Research, selected
settings, compiled NJR, dispatched request and backend-reported values. An outbound
request never proves the tested value; absent/mismatched tested-value readback makes
results uncontrolled. Historical provenance is never reconstructed from today's
catalog. Existing ratings and explicit publication thresholds remain final, with
an additional matching tested-setting readback guard for proposal ratings.

**Compare & Rate**, available in Learning Review after opening a qualification
experiment from the Library or the Compare step, presents the frozen control and
selected candidate at the same verified backend-observed seed. Previous Pair,
Save & Next Pair and Next Unrated Pair keep that identity. Each image uses its own
existing 1–5 rating, expandable details, confirmed override and recoverable draft.
Navigation and drafts survive reopen/restart through the existing session metadata;
individual-image browsing includes excluded/historical outputs. A partial save does
not advance or claim that both ratings were saved. Unchanged saved ratings are not
appended again; reverting controls to their saved values clears an obsolete draft.
Existing media inspection, SFW visibility and bounded worker/dispatcher lifecycle apply.

Pairing never uses filenames or positions in a saved image list. New txt2img
Learning completions carry `learning_samples/1`: the executor records each successfully
saved artifact's backend response index, observed seed and job ID while saving that
response. The same evidence records the existing managed process owner's launch
identity before and after generation (PID, launch start, readiness epoch, endpoint
and backend). Completion binds this additive evidence to experiment, variant and
frozen snapshot identities. This is observation only, with no process adoption or
lifecycle change. An unowned runtime cannot substantiate same-launch pairing.

The read-only findings projection validates those identities, observed seed vector,
frozen expected per-variant settings, compiled/dispatched/backend-reported tested
value, launch/profile continuity and current artifact availability. Duplicate or
ambiguous associations, unknown/restarted launches, uncontrolled/failed/cancelled
variants and missing proof are visibly excluded. Historical results lacking the
association remain readable with **Cannot verify matched pairs**; no historical
evidence is rewritten or reconstructed from today's catalog.

Findings show per-value saved means, matched-pair differences, win/tie/loss counts,
descriptive subscore differences and explicit denominators/exclusions. Only an
intended 2 × 6 pilot with six valid, independently matched pairs and twelve valid
saved ratings can pass the existing screen: at least **five candidate wins AND mean
overall improvement ≥ 0.5**. Ties are not wins. The result is **Follow-up supported**,
never statistical significance, a universal optimum or permission to adopt settings.
3 × 5, 4 × 5 and 2 × 10 studies remain descriptive without that threshold.

The suggested next action prioritizes execution inspection, then unfinished ratings,
then further investigation or Proposed Experiments. **Prepare Follow-Up Experiment**
requires a current catalog-supported original control/candidate comparison, matching
checkpoint bytes, policy/resources, and an explicitly selected different prompt or
separate seed cohort. The existing planner and isolated Learning compiler revalidate
the whole design; sources, parent evidence and resources are checked again before
create-only Library persistence. A new experiment identity retains additive parent
snapshot/proposal provenance and a visible explanation of fixed versus changed
context. Repeated preparation preserves edited/admitted sessions. It opens the
existing Design/Preview path and submits no jobs. If today's catalog cannot reproduce
that exact comparison, preparation refuses with guidance to Proposed Experiments.
Existing RecommendationEngine, publication/default/favorite rules are unchanged;
geometry remains outside publication eligibility. There is no conclusion cache,
new evidence database or second rating authority.

### 3.16 Evidence-driven next test (AI-LEARN-830)

For one selected exact checkpoint, StableNew states what it knows, what it does not, how saved ratings relate to the
model, and the most valuable safe next action. It is a **read-only projection**: no new store, runner, queue, rating or
profile authority, no AI call, no job admission and no setting change. `evidence_intelligence.assess` is pure over
loaded inputs; `load_sources` (worker thread only) reads the rating log and saved experiments and never writes.

**Authorities consumed, none replaced.** Identity and `ModelPolicy` through the resolved model; reviewed catalog claims
(`EvidenceCatalog.coverage`); executable candidates **only** from `EvidenceProposalPlanner` / `evidence_gaps` (the
sole source: this layer classifies and orders them and never invents one); saved experiments from `LearningExperimentStore`;
the latest saved `learning_experiment_rating` per image; and the publication rule via `profile_publication.controlled_sample`
and `ProfilePublicationService.evaluate`, so controlled-evidence eligibility cannot drift from publication.

**Findings** (`EvidenceFinding`) keep four source classes apart: `policy_fact`, `research_claim`, `controlled_observation`,
`subjective_preference`. Each carries source identity, applicability, a freshness revision token and a named limitation.
`unknown`, `conflicting`, `insufficient` and `excluded` are statuses of their own; nothing is rounded to a value, and no
confidence probability, successful execution, unobserved setting or compatibility is fabricated. An experiment's conclusion
is the existing six-pair screening rule (`setting_evidence.screening_supported`), a follow-up signal and not proof.

**Preference summary** (`preference_evidence.py`). Only ratings that pass the publication controlled-evidence rule, are
attributed to the exact checkpoint (frozen byte identity) and carry a frozen prompt context are compared, and only within one
group of setting x prompt context x rating category. Overall rating (`user_rating_raw`) and subscore means are reported
separately. A value needs `MIN_RATINGS_PER_VALUE` (3) comparable ratings and two values, otherwise the verdict is
`insufficient`; experiments that disagree are `competing`; a mean gap under `MIN_LEADING_MARGIN` (0.5 rating points) is
`no_clear_preference`; only otherwise `observed_preference`. There is no "learned" or "best" verdict. Other-model,
uncontrolled, invalid-rating, unattributed-prompt and unpaired ratings are counted as excluded and never pooled.

**Every study type** (LEARN-OUTCOME-870). Complete-ratings and investigate-execution actions are produced for every cataloged study (`study_catalog`), not only ordinary sweeps. A Model Comparison or Prompt x Model Matrix experiment is relevant to a checkpoint when any frozen arm or model is that checkpoint (`ExperimentView.model_pairs`). "Rated" reads each study's own saved rating kind (`RatingLog.study_rows`: Model Comparison, grid and matrix kinds), which only marks an image as rated and never enters preference or publication evidence. A closed experiment (section 3.17) produces no action; the reason is listed under the suppressed reasons.

**Actions** (`next_actions.py`): complete ratings, investigate execution/readback, resolve identity, review a recommendation,
run an eligible controlled experiment, repeat an inconclusive result under another prompt context, research missing or
conflicting information, or "no safe experiment". An equivalent run (same proposal id, or same checkpoint bytes, variable,
values and fixed-execution digest) that is complete, running, failed or awaiting ratings suppresses the proposal and the
reason is listed; only an inconclusive controlled result yields a repeat. **Priority rule**, a lexicographic tuple of
ordinal integers: `(eligibility ready < operator task < blocked, class order above, -evidence severity, -operator
relevance, bounded image cost (<= 24), planner position, id)`. Finishing already generated, unrated work therefore
outranks new generation. Each action has an opaque id, target, purpose, reasons and reason codes, the uncertainty it
addresses, eligibility and blockers, workload (elapsed time stays unknown), the evidence fingerprint and the operator step
that must still happen. No improvement is promised.

**Staleness.** The fingerprint digests the planner context (identity, catalog revision, baseline, resources, policy), the
rating revision, the experiment revision, the publication evidence and read problems; every action id includes it. The window
re-derives the set on its worker before opening anything and refuses an id that is not in the fresh set.

**Corrupt or missing evidence** degrades visibly: damaged log lines, unreadable sessions and a planner failure are reported
as `problems` in the report, the dialog notice and the AI summary (`degraded`).

**AI-ready summary** (`ai_evidence_summary.py`, `stablenew.learning-evidence-summary.v1`): versioned, deterministic and
at most 12 KiB. Every string must be a short lowercase token (`validate_ai_summary`), so prompts, notes, paths and image
names cannot be represented; candidates are opaque (`cand-...`) with reason codes, not prose. It is not a trust grant: an
AI answer must pass `resolve_ai_candidate` against a freshly derived set. Its caller is `next_test_pick.py`, the one list
and one AI pick for PC and phone (`docs/Subsystems/AiAssist/AI_ASSIST.md` section 12).

**Surface.** **What Should I Test Next?** is in the Model Evidence Catalog (beside Proposed Experiments) and in the Learning
header (opening the current experiment's checkpoint). `gui_v2/next_test_view.py` builds one primary
action, up to three alternatives, a readiness line and optional evidence details; `gui/views/next_test_dialog.py` renders
it, with **Ask AI which to do first**, and owns no worker; `ModelEvidenceWindow` reuses its bounded worker, generation and close/cancel handling. Routes use
existing flows: Proposed Experiments or the Experiment Library; Learning Review through `_restore_from_store_payload`; the
Recommendations view (Apply still confirms); else guidance.

### 3.17 Study catalog, derived outcome and closure (LEARN-OUTCOME-870)

Each study keeps its own frozen mechanism (sections 3.1-3.14). `study_catalog.STUDIES` names them once (`controlled_variable`, `prompt_slot`, `lora_composition`, `embedding_experiment`, `model_comparison`, `two_axis_grid`, `prompt_model_matrix`, `compatibility_probe`) with an evidence class (controlled one-variable, controlled local, envelope, exploratory), the existing eligibility check, the study's own conclusion function, its refused settings (`baseline_exclusions.STUDY_EXCLUSIONS`), its rating record kind, whether it feeds recommendations (only `controlled_variable`) and a plain next test. `LOCAL_ONLY_STUDIES`, the rated-study set of `next_actions` and the `build_experiment_conclusion` dispatch read the catalog; the catalog adds no study, record kind, store or rule, and `tests/learning_v2/test_study_catalog_870.py` holds it equal to the engine's exclusions and to each study's literal.

**One outcome, one vocabulary.** `experiment_outcome.derive_outcome(payload, ratings)` is pure and always re-derived; nothing is stored as a conclusion. It delegates and adds no threshold: ordinary sweeps use the `RecommendationEngine` constants through `evidence_progress` (2 tested values, 3 controlled ratings); a 2 x 6 seed-paired pilot uses `intelligence_findings.conclude` (the six-pair screening rule); every other study uses its own `conclusion()`. The results are:

| Outcome | Meaning |
|---|---|
| Needs execution review | a variant failed, was cancelled, was uncontrolled or lacks valid readback, or an admission needs attention; no rating can conclude it |
| Awaiting ratings (N more needed) | the study's own rule is not met yet; N is the fewest further saved ratings that could meet it |
| Finding supported | the rule is met (ordinary: the recommendation thresholds; local study: a unique highest-rated candidate; envelope study: a preference under each frozen envelope) |
| Inconclusive | nothing more can be rated to conclude, or the ratings tie, or the study is exploratory and descriptive; a recommended next test is shown |
| Insufficient evidence, closed by operator | the operator closed the experiment while it still awaited ratings |

(Before generation finishes the outcome is "Generation not finished".) Envelope and exploratory studies never name a winner and never claim causation; they keep their own claim (`target_envelope_preference`, `exploratory_two_variable_observation`, per-model descriptive).

**Closure records an operator act, not a conclusion.** Close and Reopen are in Learning Review (the line under the plan summary) and in the Experiment Library, which also has an Open / Closed / All filter (default Open) and an Outcome column derived off the GUI thread from one read of the rating log (`library_status.library_outcomes`). Closing is allowed once every variant is terminal (completed, failed, cancelled or uncontrolled), with or without unrated images, and asks for confirmation. It writes an additive `closure` block in the existing session payload (`schema`, `closed_at`, `evidence_fingerprint`, `outcome_code`, `note`) through `LearningExperimentStore.set_closure` under the store lock and with an atomic replace of `session.json`. It writes nothing else: the index, metadata, job associations, drafts, ratings file and repository are untouched, and neither `JobService` nor `JobRepository` is called. An ordinary session save carries the stored closure forward and cannot add, change or drop it; only Reopen removes it. The fingerprint digests the variant outcomes and the saved rating of each plan image, so a later rating shows "changed since closure" while the outcome is re-derived from the new ratings.

**Owner decision OD-1 (2026-11-15).** An experiment MAY be closed while some images are unrated. It is labelled "insufficient evidence, closed by operator", and the act is recorded in the existing session payload (the `closure` block above). A closed experiment is not offered again by What Should I Test Next? and its reason is listed.

### 3.18 Objective-first navigation and study eligibility (LEARN-NAV-871)

The Design step starts from an objective. The eight study engines, their forms, validation, freezing, bounds, ratings and evidence rules are unchanged; only how the operator reaches them changed. The grouping lives in `study_catalog` (`OBJECTIVES`, and per study `objective_group`, `nav_tier` and `target_check_ref`; data and lazy `"module:attribute"` references only).

**Simple workspace (N6).** The window's Simple workspace (the default) hides some entries from the chooser:

- the four study types with no saved experiments in the owner's workspace on 2026-11-26: Prompt Slot, Embedding, Two-Axis Grid and Prompt x Model Matrix;
- the "More comparisons" heading, which then has nothing under it;
- the tab's Discovered Outputs view.

The rules for this hiding:

- A hidden study that is currently selected stays shown.
- Every study stays in the catalog, and saved experiments of every type still open, run and rate.
- **Advanced** shows the chooser and the views as before.
- The discovered-output scan never runs by itself: only Rescan or Rebuild starts it (section 3.4; owner decision 2026-11-27, "Stop scan, keep groups").

The list is `SIMPLE_HIDDEN_STUDY_SLUGS` in `src/gui/view_contracts/workspace_mode_contract.py`.

| Objective | Studies | Opens |
|---|---|---|
| Does this model work here | Compatibility Probe | the Model Evidence Catalog (its existing Compatibility Probe action; the probe has no Design frame) |
| Find a better setting | Controlled Variable | the ordinary design frame |
| Is this adapter worth using | LoRA Composition, Embedding | the existing frames |
| Which do I prefer | Model Comparison, Prompt Slot | the existing frames |
| More comparisons | Two-Axis Grid, Prompt x Model Matrix | the existing frames |

`ExperimentDesignPanel` keeps `study_type_var` and its display names as the single selection state, so the `study_type` literals written to saved sessions and frozen snapshots, Preview staleness (`design_signature` includes the study type) and `restore_state` are untouched. `choose_study(slug)` is the one way an objective sets it; a reopened Compatibility Probe session is marked as the probe entry (`current_study_slug`) and keeps the form it always had.

**Eligibility (`study_eligibility.eligible_studies(policy, baseline, resources)`).** A pure projection, no Tk and no I/O: each study is available or unavailable for the Learning baseline's model, with the refusal text the study's own target check raises, plus the model's testable variables from `project_learning_capabilities`. It adds no rule; it calls `require_target` (Prompt Slot, LoRA Composition, Embedding on the positive channel), `candidate_target_check` (Model Comparison; the Matrix adds `require_matrix_baseline`), the grid's policy check and `require_plain_txt2img`, and `require_probe_target` over the recipes the probe offers for the family (a probe runs on its own optimizer-free baseline, so the authored baseline is not passed). Controlled Variable is available when the capability projection supports the stage and offers a variable. `resources` only adds inventory notes (for example no LoRAs listed) and never changes a verdict. For Model Comparison and the Matrix the verdict judges the baseline's model as one candidate; each compared model is still checked when chosen.

**Unavailable is shown, not hidden.** Each unavailable study stays selectable and shows "Not available on this model: <reason>" under its entry. Opening it shows the same refusal as the existing readiness text (`ExperimentDesignPanel.readiness_reason`), and for an inherited baseline setting the baseline editor's Turn Off for This Study remains reachable; a disabled entry would have made that unreachable. Model Evidence Catalog details add a "What you can test on this model" block from the same projection for the selected checkpoint's own policy (details only; no other catalog behaviour changed).

**Owner decision OD-2 (2026-11-16).** Four objectives group the studies as in the table; Two-Axis Grid and Prompt x Model Matrix move under "More comparisons"; the three duplicate shortcut buttons are removed; no study type is retired or deleted.

### 3.19 SDXL target evidence (N1b, owner decision 2026-11-25)

Embedding, LoRA Composition, Prompt Slot, Two-Axis Grid, Model Comparison and the Prompt x Model Matrix are written for SDXL
checkpoints. Owner rule: "Experimental evidence should trump anecdotal or registry evidence. If it works, it works."
`src/image_backends/sdxl_target.py` gives one verdict per (checkpoint, operation, backend), and the study runs with the
policy that verdict returns (`src/learning/sdxl_study_target.py`):

- **Observed.** A completed queue job for the same checkpoint name, with the same capability-level operation (plain
  txt2img for Prompt Slot, Two-Axis and Model Comparison; txt2img with embeddings or LoRAs for those studies) on the same
  backend, is verified and shows no warning (`observed_execution` evidence, "ran N times here"). Where a job recorded
  the checkpoint SHA-256 (Model Comparison arms) and the registry knows the current file's, a different hash does not count.
- **Registry SDXL base** (header read by the asset registry): verified, as before (`registry_evidence`).
- **Unclassified** (no registry record, an unclassified or conflicting header, a name hint only, an SDXL refiner or inpaint
  variant): a `PolicyWarning` with why and the fix. The study runs as SDXL with `accepted_unverified` evidence. Preview
  lists the warning (names are hidden in the SFW content mode), the snapshot freezes it (`policy_warnings`), and every queued
  job records it in `provenance.metadata.accepted_warnings`.
- **Positively another family** (SD1.5, SD2, SD3, FLUX, an exact qualified profile): a real block with a fix. When such a
  file has completed the same operation here, the block becomes a warning (why and fix) and Queue records it (owner
  decision Q1, 2026-11-26, "Warn, then run"), because a completed job does not prove the family: Forge skips a LoRA or
  embedding that does not match the checkpoint. An exact qualified profile is never outranked.
- A damaged (truncated or malformed) safetensors header stays a Model Comparison block: the backend cannot load the file.

"Same operation" is the capability level, not the study kind, with ControlNet per modality (owner decision Q2,
2026-11-26). The three SDXL tiers carry the identical SDXL contract, so `compatible_context` treats them as one: a study
frozen with a warning may be continued or pooled with a registry-verified study of the same model, and the accepted
warning stays on its record (owner decision Q3, 2026-11-26). Observed runs decide
eligibility only. They never feed `RecommendationEngine`, proposals or publication (invariant 5).

The observed lookup (`src/history/observed_execution.py`) never reads on the calling thread: it answers from a
per-checkpoint cache and schedules one background read on the repository's read-only connection (newest jobs first, at most
20,000 rows and 200 matching jobs, refreshed after five minutes). Until that read finishes it answers 0, so the first Preview
of a model can show a warning that a later Preview no longer shows.

### 3.20 What you keep: decision rates (LEARN-JOIN)

**What You Keep** on the Learning header (Simple and Advanced) opens a window whose first pane is a read-only table of
keep and favourite rates with reason-tag counts (Suggestions and What changed panes: section 3.23): by model; per model by prompt slot value, LoRA and strength, embedding and strength, sampler, steps,
CFG and PromptPack; and by named batch. `src/learning/decision_rates.py` takes each image's current Keep or Delete
(last disposition row for its bytes, desktop or phone; Re-work and Undo do not count), joins it by `source_job_id` to the
job's NJR (`JobRepository.read_snapshots_for_jobs`, `mode=ro`, primary-key chunks) and aggregates. Videos are
excluded; unjoined decisions and undecided published images are counted.

A difference is shown only when a Newcombe 95% interval against the rest of the group, Bonferroni-corrected for the
options compared, excludes zero with at least 30 images on each side; otherwise it reads "not enough yet". The report is
observational (invariant 5): it feeds no recommendation, publication, Apply or setting, writes nothing and is not
stored. The Learning digest (section 3.22) may turn a difference into a proposal to test or a note, never a default. A new Keep or Delete row for a named batch's job also carries `review_batch` (`batch_id`, `name`). **What You Keep** and `tools.ai_suggestion_report` also
count phone jobs from AI advice beside the rest (`suggestion_outcomes.py`).

**Reasons and lanes (REVIEW-LANES F).** The same rows also give, per option: the share of deletes with a reason that
named each reason, the share of keeps with a positive that named each positive, and **Needed fixing**, the share of keeps
that went to the Rework lane (a Keep into Rework still counts as a keep). Each share is compared with the rest of the
group by the same Newcombe rule and 30-image floor, Bonferroni-corrected over every share tested in the group; otherwise
the column reads "not enough yet". Reasons come from `review_reasons`, else from an older phone's `review_tags` (the
REVIEW-LANES 4.2 mapping; `needs_fix` means Rework). Ids show their review-list label, retired ones
included; an id no longer listed shows as is. A **Clip pairs** tab shows keeps by kind of picture (section 3.28). A **Clips** view counts clip decisions and their reasons by
the engine and workflow of the clip's NJR, with no significance rule. Phone Rate-lane scores are ordinary
review ratings (`review_tab_feedback`, written through the RG-170 `review_scores` adapter), not part of this window.

**A clip decision names its job (DATA-HOLES).** Every Keep, Delete, favorite or lane row about a video, phone or
desktop, records `source_job_id` from `src/review/clip_job.py`: the completed job whose result recorded the file
(`resolve_published_clip`), else the job the run manifest beside the clip names when the repository has it. Two
jobs recording the same file, or no evidence, leaves the field out; nothing is guessed. Rows saved before are
joined once with `python tools/backfill_review_video_jobs.py` (report only) and `--apply`, run from the app's
checkout: it appends one `review_job_link` row per provable clip, rewrites nothing, skips a file whose bytes
changed, and a later run adds nothing. The keep-rates join uses a link only when no decision row names a job;
no other Learning reader counts it. Run `--apply` with the app closed (the evidence file lock is per process).

**Re-work results (DATA-HOLES).** A re-work (desktop Review or a phone fix) is a Review reprocess job naming its
source picture's bytes. When it finishes (completed, failed or cancelled), `src/review/rework_results.py`, attached
to the one `JobService` at composition, appends one `review_rework_result` row: the source digest, the decision those
bytes had when the job was queued (none is recorded as none), the job, and each result image's digest. The report
counts the re-works and the current Keep or Delete of their results. The backfill command also records
earlier re-works of decided pictures. A result row is not a rating and feeds no recommendation. A job that finishes
while the app is closing may be missed; the backfill command records it.

### 3.21 Learning tests from the phone (PHONE-CONTROL P6)

The phone starts ordinary Learning experiments; it adds no experiment store, compiler, runner, admission or rating
authority. `src/learning/phone_experiment.py` is Tk-free and uses what the Model Evidence catalog's Queue Selected uses.

- **Test a setting on a picture** is a `controlled_variable` txt2img experiment. Its baseline is the picture's own
  recorded recipe (checkpoint, VAE, sampler, scheduler, steps, CFG, size, CLIP skip, the picture's own seed, the
  recorded prompts), authored as `learning_authored` with source `phone_picture`; later stages are left out. One of
  the four qualification variables (CFG Scale, Steps, Sampler, Scheduler) varies over 2 to 8 values with 1 to 4
  images per value and the same seeds for every value. A number must be an even sweep (start, end, step), as Learning
  makes one; one outside Learning's bounds is moved to them. The id is `phone-` plus a digest of the picture and the
  design, so the same test asked for twice is one experiment.
- **A proposed test** is one runnable `EvidenceProposalPlanner` proposal for the Learning baseline's checkpoint (the
  planning context the catalog builds), prepared by `QualificationBatchService.prepare` with the saved draft's prompt
  context or the open experiment's.
- **Preview once.** Build Preview stamps its own time into the snapshot, so the first prepare freezes the draft
  (`compile_qualification_state` with `build=True`) and saves it in the Experiment Library; every later prepare and the
  confirm compile that frozen draft with `build=False`, as `QualificationBatchService.admit` re-checks a batch.
- **Admission** is `QualificationBatchService.admit_entry`, the per-experiment step of `admit` (exact ids written
  ahead, `submit_experiment_jobs`, repository confirmation, no retry), given the jobs with the phone's identities from
  `admit_phone_records`. The experiment carries a `phone_test` block and the `qualification_batch` marker, so restart
  reconciliation, completion and the Library treat it as a batch experiment.
- **Rating.** When every job of a phone test has ended, the PC registers one blind RG-170 sitting over its pictures
  (`src/app/phone_control/learning.py`). Its adapter, `learning_rating`, writes each Overall score with
  `LearningController.record_rating` on an isolated controller over the saved session (no execution binding), so the
  record is a normal `learning_experiment_rating` and counts as controlled evidence by the usual rules. A picture whose
  bytes changed, or one already rated with another score, refuses the whole submission; nothing is rewritten.
- **A sitting for every finished experiment (LEARN-LOOP LOOP-5a, owner answer OD-3 "B + D + A").** Rating moved to the
  phone, so the same registration covers any finished, open experiment of an ordinary or controlled study
  (`phone_experiment.sitting_studies()`: Controlled Variable, Prompt Slot, LoRA Composition, Embedding; the
  `learning_experiment_rating` studies whose class is controlled), not only phone tests. The rules are
  `phone_experiment.sitting_blocker` and `sitting_pictures`, and they hold for every registration:
  - one sitting per experiment (the task id is a digest of the experiment id, and an existing registration is never
    redone); a closed experiment, one still generating, an envelope or exploratory study (Model Comparison, Grid,
    Matrix, Compatibility Probe) and Fix Strength get none, because their scores are a different claim and they keep
    their own review;
  - pictures already rated, at the desk or by an earlier sitting, are left out, so a sitting never asks twice and an
    experiment with nothing left to rate gets none; only completed variants' pictures are offered (a phone test still
    offers every picture it made);
  - an experiment the phone did not start gets at most 16 pictures (`SITTING_PICTURES`, OD-3: small sittings), taken
    one value at a time in turn so every value stays represented; a phone test keeps its 60. The rest are rated at the
    desk or closed;
  - an experiment the phone did not start gets a sitting only while it was saved within 7 days (`STALE_DAYS`); an older
    open one is what the bulk close below is for, and asking for its ratings is what stopped desktop rating. A phone
    test is always offered;
  - the sitting is the same blind `scores` sitting and `learning_rating` adapter as a phone test's, with the same
    all-or-nothing and changed-picture refusals. Pairwise sittings are not built: the adapter writes the 1-5 Overall
    score Learning ratings are, and a pairwise pick would have to invent one.
- **Bulk close (LOOP-5a).** `python -m tools.learning_close_finished` closes the finished experiments nobody rated, as
  "insufficient evidence, closed by operator" (OD-1), through `phone_experiment.bulk_close_plan` and
  `apply_bulk_close`. It is **read-only by default**: the dry run lists every saved experiment with why it is or is not
  closed and prints a plan id; `--apply --plan-id <id>` closes exactly that plan and is refused if the plan changed
  since. An experiment is closed only if its jobs ended, it is open, its study is a sitting study (above), it still
  awaits ratings, and it was saved more than `--older-than-days` days ago (default 7). Each is re-derived just before
  its close, so one rated since the dry run is skipped. The only write is the session's `closure` block through
  `LearningExperimentStore.set_closure` (section 3.17: no job, picture, rating, draft, index or repository is
  touched); Reopen in the Experiment Library undoes any of them. The store's lock is process-local, so apply it with
  no one working in the Learning tab. The design (section 7) names this a one-tap action; the phone tap needs a new
  control in the gateway schema and page, which LOOP-5a did not touch, so it is a PC command until then.

Not offered from the phone: other stages (img2img denoise, ADetailer, upscale), prompt slots and the
other study types. LoRA strength is offered since LOOP-5b (section 3.26). Contract and phone screens: `docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md` section 20.

### 3.22 Learning digest and proposals (LEARN-LOOP LOOP-1)

`src/learning/learning_digest.py` composes the readers that already exist into **findings** and ranked **proposals**.
It is derived, never stored: it writes nothing, adds no rule or threshold, submits no job, changes no
setting and calls no backend or model. `build_digest` is pure; `load_digest` (worker thread only) reads the evidence
file, job snapshots through an injected read-only reader, saved experiments, and the publication rule and favourites
through an injected `ProfilePublicationService`. `LearningLoop` injects a next-action set per model too.
Proposals: desktop (section 3.23), phone LOOP-3
([`LEARN-LOOP`](../../work_packages/LEARN-LOOP_closing_the_loop_design.md) section 6).

**Evidence classes** are never pooled: `observational` (what you keep, stage picks), `controlled` (publication findings
and experiment outcomes), `envelope` (Model Comparison, Prompt x Model Matrix) and `video`. Each finding carries a
source fingerprint and a limitation. Envelope and video findings are listed and propose nothing.

| Proposal | Comes from |
|---|---|
| `finish_or_close` | One card for all experiments whose jobs have ended and that are not closed (`closure_blocker`, `derive_outcome` through `library_outcomes`); unrated ones first |
| `make_default` | Controlled evidence only: findings that `ProfilePublicationService.evaluate` says are publishable, or published before, that are not already the model's favourite |
| `test_this` | A model keep or favourite difference with no controlled recipe finding for the model; or a Sampler, Steps or CFG difference within a model whose setting has no controlled finding |
| `prompt_note` | A difference on a LoRA, embedding, prompt slot or PromptPack |

Observational evidence gives only `test_this` or `prompt_note`, never a default (owner decision OD-L1, 2026-11-30). A
reason-share difference alone is a finding without a card, and so is a stage-pick difference (no existing test covers
it).

**Matched models** (`decision_rates.matched_model_rows`): the same batch and PromptPack row, each model counted only
where a rival also appears. A model difference that is gone when enough matched pictures exist "depends on what was
queued" and makes no test card; with fewer than 30 matched pictures on a side it says it could not be checked, and the
card stays. The match does not weight pack rows, so very unequal numbers of decided pictures per row can still shift a
rate.

**Ranking:** finish or close, make default, test, note; then the most-used model, then the cheapest known test. Three
cards, the rest behind More. A suggested experiment from the next-action set is named only when it is at most 16
pictures (owner decision OD-3). A proposal's id is stable for its kind, model and factor; its fingerprint follows what
the card claims (the options that differ and which way, or the controlled evidence digest), not every new decision.

Limitation: "jobs have ended" is read from the saved sessions, so a session saved while its jobs were still queued
counts as unfinished until it is opened.

**Clip ratings (CLIP-REVIEW CR-5).** `clip_review_tallies.py` tallies the `video_clip_review` rows (`src/review/clip_review.py`) for the digest and the What You Keep Clips view. Per engine and workflow it shows the keep share and, per category (Motion, Action, Prompt, Same person), good out of rated with counts; under 20 rated clips a category reads "not enough yet", unset is not rated, and categories are never combined into one score. Best of group is tallied only inside a group, between the workflows that differed, shown from 8 groups up; seed-only groups are left out. A clip counts once, by its latest revision. Findings are class `video` with the limitation "rated while seeing the model; not a controlled comparison", propose nothing, add no `user_rating`, and a blind sitting on the same clips is a separate finding that overwrites nothing. Reading writes nothing.

### 3.23 Accept, Undo and the What changed journal (LEARN-LOOP LOOP-2)

The What You Keep window has two more panes when the app's generation-profile service is available:
**Suggestions** (three cards, More) and **What changed**. `src/gui/controllers/learning_loop_loader.py` reads and
acts on a worker; `LearningController` gains nothing.

| Card | Desktop actions |
|---|---|
| `make_default` | Accept (confirmed), Not now, Never |
| `prompt_note` | Noted, Not now, Never |
| `test_this`, `finish_or_close` | Not now, Never; the card says where to do it (preparing a test from a card is not built) |

**Accept** (`src/learning/proposal_decisions.py`, owner decision OD-L2) derives the digest again and refuses a card
whose fingerprint or previous favourite changed. A `make_default` publishes the Learning profile through
`ProfilePublicationService.publish` only when no published revision carries the findings, then
`set_favorite` for that one model, and appends one `learning_proposal_decision` row with the profile revision and the
previous favourite. A favourite follows its lineage's newest revision, so a lineage whose newest revision has other
settings is refused. **If the row cannot be appended, the previous favourite is put back and the window says nothing
was accepted.** **Undo** puts the previous favourite back (also "none") and appends an `undone` row; it applies to a
model's latest change that is not yet undone, only while the favourite is still the one that change set, and deletes
no revision. **Not now** hides a card until its fingerprint changes; **Never** hides it for that model and factor.

**The journal** (`src/learning/learning_journal.py`) is derived from those rows and the profile revisions: the date,
the model, the new recipe, the controlled finding and its rating count, and the **keep rate since**. That compares
the current Keep / Delete decisions (LEARN-JOIN rule, videos excluded) of the model's jobs created before the change
with those of later jobs that used the recipe, until the next change to the model. A job used it when a packs x
models batch **recorded** that profile revision (`provenance.metadata.batch.cell.recipe`, with nothing replaced by
the PromptPack), or, for a job that records no profile, when every recipe setting **matches** the job's own. No other
job path records the applied profile. The entry says how many jobs were counted each way, and reads "not enough
yet" below 30 decided images on either side. It is an observation, not a test, and feeds nothing.

**Where a recipe reaches** (checked in LOOP-2, shown on the card and the entry): the Pipeline tab's model list and
packs x models batches with recipes on; a PromptPack's own saved settings still win. A phone pack run does not read
a favourite; it uses the Pipeline tab's current settings.

**On the phone** (LEARN-LOOP LOOP-3): the same cards, acts and journal are the **Learned** screen
(`docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md` section 31; `src/app/phone_control/learned.py`,
`sections_learned.py`). Decision rows from it carry channel `phone` and the gateway receipt id. There a `test_this`
card does prepare a test: **Test it** is the phone's Learning test (P6) naming the card.

### 3.24 Fix Strength (ADETAILER-STUDY ADS-2)

A programmatic study, `fix_strength` (record kind `learning_fix_strength_rating`), for the question "how strong
should an ADetailer face or hand fix be?". It is registered in `study_catalog.PROGRAMMATIC_STUDIES` (so
`all_studies()` and the service table know it) and not in `STUDIES`, so the Tk chooser shows no button for it.
Authored as a design (`fix_strength.fix_strength_payload`) and run through the same freeze, compile and admission as
every other study: there is no second runner, queue or compiler.

- **Design** (`src/learning/fix_strength.py`): one region (face or hands), exactly one varied setting (Denoise
  Strength, Steps or CFG Scale; `stage_capabilities.fix_strength_variables()`), 2 to 8 values and the sources. Each
  source is a picture with its own prompt, severity (minor, major) and size class, bound to its SHA-256. The design
  refuses a second varied value or setting, a non-fixed seed (one concrete seed per source, outside 0 to
  2^32-1-1000003), a missing prompt and anything off the allow-list. An optional **second-seed** arm re-runs chosen
  sources at a named strength (`value`, or `values` by severity) with seed + 1,000,003; the sources are picked
  round-robin over (severity, size class) groups so each severity has small and large (ADS-1 lesson). Too few
  sources and the like are **warnings, not blocks** (N1).
- **Preview** (`learning_controller_services/fix_strength.py`, `phone_experiment.prepare_fix_strength_study`): freezes
  the study once, compiles every cell with `ReprocessJobBuilder` as an ADetailer-only `localized_only` re-work of its
  source, and refuses the whole Preview unless every record is localized, carries its frozen seed and differs from its
  source's first cell only in the one varied value. SDXL only (Z-Image and other families are refused with the
  reason). A source whose picture changed is refused at Preview and again at the later compile. The compiled-plan
  digest is checked at admission; `admit_fix_strength_study` admits every cell in one `admit_entry` call, and a study
  already admitted is `no_change`, so a restart never resubmits.
- **Completion** (`experiment_reconciliation._interpret_completion_evidence` delegates to
  `fix_strength.interpret_completion`): the stage result's `adetailer_localized` record (mask count and size, changed
  pixels, output pixel hash, preservation) is the evidence; a job without it is `uncontrolled`.
- **Sittings** (`fix_strength_rating.py`, RG-170 adapter `fix_strength`, registered in `video_eval_rating_task`): a
  `verdict` sitting shows each distinct fixed picture, shuffled, with the original beside it and two questions (fixed:
  fixed / partly / not fixed / worse; still the same picture: yes / slightly / no). The setting is never shown;
  identical outputs of one source are shown once and answered for every cell; sources with no mask or masks that
  differ between arms are left out. A `classify` sitting asks Fine, Minor or Major (and the kind) for candidate
  source pictures; Minor and Major write the picture's `review_inspection` row unless it has one. Both are **all or
  nothing**: changed bytes, an answer missing or a different answer to an already answered picture refuse the whole
  submission with nothing written; the same answers again change nothing. The adapter lives in its own module rather
  than `learning_rating.py` because it writes a different record kind.
- **Rows and readers**: a verdict row carries the two raw answers and the facts of the pass and no `user_rating`, so
  `get_ratings_for_experiment`, `RecommendationEngine`, `LearningAnalytics` and profile publication ignore it by
  construction (the engine and analytics also list the study explicitly). The desktop 1-5 Save Rating refuses this
  study. `fix_strength_outcome.py` derives the counts (good, too weak, destructive, unclear per strength and severity)
  and the outcome; it reports counts and names no preset (at least 6 judged sources per cell to report, 8 to propose).
- **Not built here**: the phone/PC trigger that registers a sitting for a finished study, a Tk designer, and any
  GPU-proven hands-only run (hands behaviour is unproven; the face recipe is the ADS-1 pilot's).

### 3.25 Sitting outcomes (LEARN-LOOP LOOP-4; owner decision OD-L3, 2026-11-30)

A blind sitting that has been fully rated leaves its result as durable evidence: one `blind_sitting_outcome` row in the
Learning records file, which the digest (section 3.22) lists as a finding. It feeds **no recommendation, no default and
no proposal**; the recommendation engine, `LearningAnalytics`, the rating readers and profile publication skip the
kind (`learning_record.SITTING_OUTCOME_KIND`).

```
python -m tools.review_gateway_rating record-outcome TASK_ID [TASK_ID ...] [--dry-run] [--supports REF] [--records FILE]
```

- **What it reads.** The registered sitting (the rating folder), the answers in the eval's own result file
  (`pairwise_csv` sheet, `ranking_csv` sheet, `ratings_csv`, an `answer_file` question, or a `learning_rating`
  sitting's saved Learning ratings) and its key file. `video_eval_rating_task.sitting_outcome` builds the document and
  writes nothing; `src/learning/sitting_outcomes.py` appends the row. Nothing is queued, no gateway, backend or GPU is
  contacted, and no eval file is rewritten.
- **What the row holds.** The task id, title, kind, adapter and item count; the arms as the key names them (opaque
  labels; for `ratings_csv` with their job ids); per criterion the wins and ties (pairs), mean score, mean place
  (ranking) or answer counts per arm; the arm that leads each point; and a counted verdict: `ahead` (one arm leads
  every measured point), `mixed`, `level` or, for a question, `picked`. **No significance test is applied or implied.**
  It also holds the SHA-256 of the answers and arms it was built from, the experiment id for a `learning_rating`
  sitting, and an optional `supports` ref (`--supports profile:NAME@REV` or `workflow:ID@VERSION`) naming the default
  the sitting backs.
- **Never invented.** An unrated or partly rated sitting is refused ("not rated yet: n of m required answers are
  missing"), as is a value the sitting did not ask for, an answer file or sheet that is missing or unreadable, a key
  that does not give an arm for every clip, one that names fewer than two arms, a `ratings_csv` row bound to other bytes
  than the key names, and any sitting with no key (an `answer_file` pairs or scores sitting cannot say which arm was
  which). Nothing is written then. A `review_scores` or `fix_strength` sitting writes its own record already and has no
  outcome row.
- **Idempotent.** One row per sitting. Running it again with the same result writes nothing and says so; with a result
  that has changed since (the evidence file is append-only) it is refused and nothing is appended. A later `--supports`
  does not change a written row.
- **Video stays apart (invariant 8a).** A sitting of clips keeps its result under `metadata.video_blind_sitting` and is
  a `video` finding; a sitting of pictures uses `metadata.blind_sitting` and is a `blind_sitting` finding. Neither row has
  the image rating keys (`user_rating`, `image_path`, a top-level `experiment_id`).
- **Where it writes.** `--records`, else the Learning records file the `learning_rating` sitting's ratings were read
  from, else the app's (`learning_paths.get_learning_records_path`). `--dry-run` shows what would be recorded and writes
  nothing.

**Owner: recording the open Learning sittings once they are rated** (the `learn-...` sittings LOOP-5a registers). Rate
them on the phone as usual; then run these from the checkout, ideally with the app closed (the evidence file's lock is
process-local, as for the bulk close):

```
python -m tools.review_gateway_rating list
python -m tools.review_gateway_rating record-outcome learn-AAAA learn-BBBB learn-CCCC --dry-run
python -m tools.review_gateway_rating record-outcome learn-AAAA learn-BBBB learn-CCCC
```

`list` shows the registered ids. A sitting that is not fully rated is refused with the reason and the others still
record; run the same line again after rating the rest and the ones already recorded say "already recorded". The result
appears under the digest's findings (What You Keep, Suggestions), never as a card.

Not built: the journal link "default changed by PR n" (the PR number exists only after the sitting), and a one-off
import of the sittings rated before this command (each is one `record-outcome` call, if the owner wants it).

### 3.26 LoRA strength as a phone test (LEARN-LOOP LOOP-5b; owner decision OD-3, "B + D + A")

The owner varies LoRA strength more than any other factor (section 3.20's variation counts), and the four phone variables
of section 3.21 are ones production never varies. **Test a setting on a picture** therefore also offers **LoRA Strength**
(`lora_strength`): the picture's one LoRA at two to eight strengths, everything else held. It adds no study, compiler,
runner, admission or rating authority. `src/learning/lora_variant.py` (rules) and `src/learning/phone_experiment.py`
(`lora_design`, `lora_payload`, `prepare_lora_strength_test`) turn the request into a **LoRA Composition Add / Remove
experiment** (section 3.12) whose designated original is the picture's LoRA and whose candidates are that LoRA at each
strength, so everything below is LoRA Composition's own, not a copy:

- **Which LoRA.** The picture's recorded prompt is the executable LoRA authority (`lora_variant.picture_lora`). The
  picture must declare exactly one distinct `<lora:name:weight>`. No LoRA, two or more (the phone cannot name which to
  vary), a LyCORIS tag, a malformed tag or the same LoRA twice is refused `recipe_not_variable` with the reason. The
  picture's own strength is shown and noted when it is not one of the strengths tested. The rest of the recorded recipe
  (checkpoint, settings, prompts, the picture's seed) is the baseline, as for the other phone variables. A strength 0
  candidate is *No LoRA* (the token is absent, never `<lora:x:0>`).
- **Which strengths.** Two to eight distinct numbers inside LoRA Composition's bound, 0 to 2 (`MAX_STRENGTH`, also the
  `lora_strength` variable's `min_strength` and `max_strength`); three decimals, tested lowest first. One outside the bound
  is **refused `setting_invalid`, not moved** (the other phone variables are moved and noted, because a different CFG
  is the same question; a different strength is not). One to four pictures per strength, as for the other phone
  variables (at most 32): the phone's spec carries `max_images: 4`, which raises LoRA Composition's per-candidate bound
  for that design only (`lora_composition.PHONE_MAX_IMAGES`); the desktop's bound stays three (24 pictures). The same
  seeds for every strength. The phone sends an even sweep from the section's
  `min`, `max` and `step` (0, 2, 0.1), so the picker needed no change.
- **Frozen asset identity (3.12).** Preview freezes the LoRA's registry SHA-256, family and compatibility into the
  snapshot (`lora_composition.assets`). A LoRA that is missing, ambiguous, incompatible or without a verified SHA-256
  refuses Preview with the reason, and nothing is saved. Every later compile, the confirm's included, re-resolves the
  LoRA against the registry and refuses `compile_failed` ("asset identity changed or is unavailable") if the hash moved
  or the file vanished, so nothing is admitted. The phone's resolver is the cache-only registry snapshot, as
  `learning_controller_services.lora_composition.asset_resolver` uses without a discovery; it never scans or hashes,
  and the desktop's refreshed in-memory discovery is not used. If the registry has never seen a LoRA, run it once
  (the backend refreshes the registry on a LoRA run) or refresh in LoRA Composition on the desktop.
- **N1b (3.19).** The target rule is asked before anything is saved (`require_sdxl_target`): a checkpoint that is
  positively another family is refused `model_family_refused` with the fix; an unclassified one runs with the warning
  frozen into the snapshot and recorded on every job, as for any SDXL study.
- **Readback (invariant 7).** Each job's prompt carries exactly one token at its strength and the NJR LoRA provenance
  and `txt2img.lora_strengths` equal the expected set. On completion the executed prompt is read back and checked
  against the whole frozen set (`lora_composition.readback_reason`); a different strength is
  `lora_composition_strength_mismatch`, the rating is `controlled_evidence_valid: false`, and it does not count as
  controlled evidence. It proves the requested intent in the prompt, not that the backend loaded the file's bytes.
- **Experiment-local.** The study stays `local` in the catalog: no `RecommendationEngine`, Apply, profile publication or
  digest input, and no universal LoRA claim (section 3.12's conclusion). `learning_digest` is unchanged: its
  `test_this` cards still prepare only CFG, steps and sampler (section 3.22), and a card never starts a LoRA test.
- **Sitting.** It is a phone test, so the same blind sitting registers (section 3.21): up to 32 pictures, the score is
  the 1-5 Overall a Learning rating is, and the reveal names each arm by what it tested ("add-detail at 0.6", "add-detail
  left out"), not by its candidate letter. The Experiment Library lists it as LoRA Composition.

Not built, and why: a picture with several LoRAs cannot be tested from the phone, because naming the LoRA needs a new
`learning_experiment` parameter in the wire schema and a LoRA picker on the phone page (a gateway change). The desktop's
LoRA Composition does it. LoRA strength on a Learned card ("Test it") and LoRA weight as an observational digest factor
are not built (they would change `learning_digest`).

### 3.27 Open experiments from the phone (LEARN-PHONE-OPEN)

The `finish_or_close` card's experiments can be finished from the phone (`docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md`
section 49). `src/learning/phone_open.py` is the Learning side: it uses the digest's own rule (`is_open_work`), so the
phone's list is the card's list, and it writes only the closure block through `close_experiment` (and `reopen_experiment`
for an Undo of a close made from the phone, marked by its note). Rating is not new: an experiment that awaits ratings is
sent to the phone's To rate as an ordinary blind RG-170 sitting over its unrated pictures, and the answers are saved by
`LearningController.record_rating` through the `learning_rating` adapter. Closing one that still awaits ratings records
it as insufficient evidence, unrated, and is confirmed as such. Nothing is deleted and no outcome or recommendation rule
changes; the Learning tab is unchanged.

### 3.28 Clip pairs: what you kept, by kind of picture (LEARN-PAIR P1c)

The **What You Keep** window has a **Clip pairs** tab (read on first showing, on a worker) and the Learning digest lists
the same figures as findings of class `video`. Design: `docs/work_packages/LEARN-PAIR_picture_to_clip_preference_design.md`
section 3.6. The pure tables are `src/learning/clip_pair_tables.py` over P1a's join (`clip_pairs.py`,
`clip_pair_sources.py`, `clip_pair_summary.py`, `framing_rules.py`); the pane is `src/gui/views/clip_pairs_pane.py`, its
read-only composition `src/gui/controllers/clip_pairs_loader.py`. Every finding carries the line "chosen by you while
seeing the model, for different pictures; not a controlled comparison".

- **Rows:** a picture kind (`framing / subject count / orientation`, rules v1) against one recipe element at a time:
  motion preset, engine and workflow, length band, helper set. Only verified single clips from one still picture count
  (`ClipPair.teaches`). A cell counts **pictures**: "kept k of n pictures" (Keep) and "Motion good in g of r rated"
  (CR-2) are shown apart and never combined.
- **CR-5 rules, reused by name from `clip_review_tallies`:** a cell with fewer than `MIN_RATED` (20) rated reads "not
  enough yet (n rated)" and shows no share; a clip's rating counts once by its latest revision; Best of group is tallied
  only inside one group, between recipes that differed, shown from `MIN_GROUPS` (8) groups, with seed-only groups and
  groups with no or an ambiguous Best left out. A blind sitting on the same clips is its own `sitting:` finding, listed
  beside and never merged (blind ratings are not read here).
- **Honest holes:** "N of M clips could not be joined to their picture" with the closed reasons, "N clips have no motion
  words recorded (older jobs)", "N pairs are by path, not verified", and an `unknown` framing bucket shown as it is.
- **SFW mode:** the pane shows no thumbnail at all, and hides the labels that can name a LoRA or a user-made preset
  (helper sets, presets outside the built-in list). The digest leaves helper sets out. No prompt text is ever read into
  the pane: a pair holds ids and closed values.
- It proposes nothing, adds no `user_rating`, and reading writes nothing (repository `mode=ro`, files read-only). Before
  the P1b link rows exist the pane works from P1a's join alone, so coverage is the report's (about 81% joined on the
  first measured run).

## 4. Data and persistence

| Data | Location | Writer | Atomic |
|---|---|---|---|
| Evidence records (ratings, review feedback, curation events, video experiment reviews), append-only JSONL | `data/learning/learning_records.jsonl` (`get_learning_records_path`, `WorkspacePaths.learning_records`) | `LearningRecordWriter.append_record` (temp line, fsync, append, fsync; returns `False` and logs on failure); the one rewrite is `LearningRecordWriter.remove_latest_review_feedback` (review-feedback undo; returns `False` and logs on failure) | Appended with fsync under a process-wide per-path lock (`evidence_file_lock`), each append staged through its own temp file; a torn final line is possible after a hard reset (the rating-count readers skip lines that fail to parse). The undo holds the same lock across read, select and replace and replaces the file with `atomic_write_text`, so a concurrent append is not lost and a failed replace leaves the original; unparseable lines are kept. Both are process-local; a second StableNew process writing the file is out of scope |
| Experiment sessions | `data/learning/experiments/<experiment_id>/session.json`, `meta.json`, plus `index.json`; the optional top-level `closure` block of `session.json` (section 3.17) | `LearningExperimentStore` via `atomic_write_text`; `set_closure` is the only writer of `closure` | Yes |
| Discovered/curation groups | `data/learning/discovered_experiments/<group_id>/meta.json`, `items.json`, `review_state.json`, `selection_events.json`; `scan_index.json` in the same folder | `DiscoveredReviewStore` via `atomic_write_text` | Yes |
| Tab session, last experiment, learning toggle | `state/ui_state.json` key `learning` (`get_ui_state_store`) | `LearningTabFrame._persist_learning_session_state` | Yes (errors swallowed) |
| Run metadata, per-run feedback | `runs/<run_id>/run_metadata.json`, `feedback.json` | `write_run_metadata` (async worker or sync); `record_feedback` (no callers in `src`) | Yes |
| Review stamps (explicit export only; legacy files may carry them) | Embedded in a PNG or a sidecar next to the image | `ReviewMetadataService.stamp_review_metadata` via `write_rating_into_file` | Per service |
| Acts on Learning proposals: `learning_proposal_decision` rows in the evidence file (section 3.23). The recommendation engine and analytics skip them; the journal is derived from them and never stored | the evidence file above | `proposal_decisions` through `LearningRecordWriter.append_record`; a failed append is shown and the favourite is put back | As evidence records |
| Analytics export | caller-chosen path | `LearningAnalytics.export_to_json`/`export_to_csv` | No (`json.dump` direct) |
| Frozen experiment snapshot of an admitted job (LEARN-SNAPSHOT-914), one row per experiment | `experiment_snapshots(sha256, snapshot_json, created_at)` inside the job repository (`state/jobs.sqlite3`); NJRs and new ratings carry only `frozen_experiment.snapshot_sha256` with `snapshot_storage: "job_repository"` | `JobRepository.record_job_submissions(..., experiment_snapshots=)` (insert-or-ignore, hash verified) through `JobService.submit_njrs`; read only through `src/utils/experiment_snapshot_ref.py` `resolve_experiment_snapshot` | Yes (the admitting SQLite transaction) |

`data/learning/` is git-ignored operator data. Audit B4 is largely fixed: the experiment, discovered, UI-state, run-metadata and feedback writers use `src/utils/atomic_io.py`. Read paths scan the whole JSONL: `get_ratings_for_experiment`, `get_rating_details_for_experiment`, `get_average_rating_for_variant`, `LearningAnalytics._read_all_records`. Tests must point the writer at a temp path and never at the repository `data/learning/` (audit: tests have leaked debris there [A]).

Output folders for experiment jobs are `output/.../<bounded sanitized experiment label + short id>` with variable/value/variant in file names (`experiment_naming.py`); the full identity stays in metadata.

### 4.1 Guided correction feedback

Review's **Inspect & Improve** can attach bounded region judgments to the existing Review
feedback record after resolving a completed result and verifying its source artifact digest.
The context records the source and result digests, the result job ID, result-pixel region
coordinates, operator outcomes and optional overall preference. The existing overall and
subscore ratings stay operator inputs. Undo uses the existing saved record identity.

These observational judgments report what the operator saw in a particular pair. Backend
acknowledgement, observable pixel change, region judgment, overall preference, and controlled
experiment membership retain their own evidence. The judgments do not publish a Learning
profile or change defaults.

## 5. The Learning tab and what is reachable

Reachable and working [V]: Learning mode toggle (`LearningTabFrame._on_learning_toggle`; it stores a flag and does not gate `record_rating`); New / Clone / Experiment Library / save and resume; Build Preview and Run; plan table; per-image rating with subscores, Save & Next, drafts and Discard Draft; View Analytics; send to curation; Discovered Outputs scan, rating and cleanup; Staged Curation decisions, derived-job queueing, Review handoff and the derived-job suggestion preview/apply; Model Comparison; Two-Axis Grid design (reached from the *More comparisons* objective), the Comparison Grid pane and Export Contact Sheet.

The Design step is reached by objective (Does this model work here, Find a better setting, Is this adapter worth using, Which do I prefer, More comparisons), and each entry shows whether the Learning baseline's model can use it and why not; every one of the eight studies stays reachable, the Compatibility Probe through the Model Evidence Catalog (section 3.18).

Apply to Pipeline is reachable through the Recommendations selector (section 3.6). Each experiment shows its derived outcome under the plan summary with Close Experiment and Reopen Experiment buttons, and the Experiment Library lists an Outcome column, an Open / Closed / All filter and the same two actions for the selected row (section 3.17).

Resume after restart: `restore_resume_state` reconstructs the existing schema-1 session and delegates to `LearningExecutionController.reconcile`. Each recorded job ID is read through `JobRepository.get_job_model`; immutable NJR experiment/variant IDs, Learning context, frozen snapshot digest and variant value must agree with the saved plan. It never scans unrelated history or matches names, prompts, paths or dates. Missing IDs, corrupt snapshots, unavailable repositories and conflicting identities retain the association and show **Requires Attention** with the reason. Historical sessions without exact immutable identity cannot be recovered automatically and stay visibly unresolved.

**Experiment Library status.** A saved session records each variant's status as of its last save, so a session saved while queued kept showing **Queued** after its jobs finished. The Library now lists the saved status at once and then, off the GUI thread, reads each saved queued, pending or running variant's job by its exact recorded ID (`library_status.library_status`, through the same `read_job_evidence` check as resume). The Status column shows the projected lifecycle, and a **Job History** column says what the repository reports (for example "Job history: 11 completed. Saved as Queued; open it to load results."). An identity that does not match, a missing job or a failed lookup shows **Requires Attention**; an unavailable repository keeps the saved status and says so. The Library never saves the session, binds or tracks jobs, replays completions or retries; opening the experiment still runs the full reconciliation.

Queued jobs remain queued even during GPU quarantine; running jobs show the repository's current state. Startup's existing interrupted-job recovery remains authoritative (`failed`, `INTERRUPTED_RESTART_ACTION_REQUIRED`, no automatic replay). Failed/cancelled jobs retain the recorded error/action. Completed jobs reuse the normal completion and seed/subseed, tested-variable/LoRA and runtime-profile evidence rules. Missing readback stays uncontrolled; existing uncontrolled evidence is never promoted. Recorded paths remain attached when files are missing, with an explicit warning; recovery neither fabricates a file nor writes ratings. Saved ratings, review drafts and the selected variant/image survive restoration. Model Comparison keeps its separate target-envelope evidence semantics.

The execution controller restores only genuine nonterminal callback mappings. One lock serializes reconciliation, admission and terminal updates; reentrant notifications wait for immutable identity validation. Completion evidence is interpreted on disposable variant/experiment copies, then published before presentation/checkpoint callbacks. Malformed structured readback or a rejected interpreter retains job/artifact associations as visibly uncontrolled evidence without publishing provisional seed/profile comparison boundaries. Only a safe terminal projection enters the cache; a rating without an explicit positive evidence result is uncontrolled. A resume-save warning stays distinct from a validation failure and does not reclassify valid execution readback. Repeated restore and duplicate terminal events do not duplicate artifacts, counters or callbacks, stale reads do not downgrade a newer terminal result, and switching experiments retains background mappings without repainting the new visible experiment. The same JobService listener pair is rebound when its Learning owner is recreated, and closing the tab makes queued callbacks inert. Tk callbacks still use JobService's existing application UI dispatcher. Opening Learning never dispatches, retries, replays, clears quarantine or mutates repository lifecycle. The header summarizes actual outcomes and per-variant rows show the status and required action. Resume persistence failures surface in that header instead of reporting success.

Legacy sessions with absent or empty `experiment_id` reopen as unresolved without
registering a durable tracking session, assigning an ID or dropping saved
job/variant/artifact associations and review drafts. New work still obtains its
stable identity at Preview/compilation; admission requires a durable experiment.
Presentation already on the main thread runs within the existing JobService
delivery; direct worker/reconciliation presentation uses that same dispatcher
once, with fresh foreground/closed checks before touching the view.

The unsuffixed-or-`_v2` duplicates `learning_tab_frame.py`, `learning_plan_table_v2.py` and `learning_review_panel_v2.py` were deleted (P3-1); the live files are `learning_tab_frame_v2.py`, `learning_plan_table.py` and `learning_review_panel.py`, despite their names.

## 6. Randomizer relation

The randomizer is a build-time expansion layer, owned by `docs/Subsystems/Randomizer/Randomizer_Spec_v2.6.md` (current for the contract it states). Code: `src/randomizer/randomizer_engine_v2.py` (`RandomizationPlanV2`, `RandomizationSeedMode`, `generate_run_config_variants`: deterministic config variants over model, VAE, sampler, scheduler, CFG, steps, batch size), `src/pipeline/randomizer_v2.py`, `src/pipeline/variant_planner.py`, and prompt-level matrix/wildcard/S-R expansion in `src/utils/randomizer.py` and `src/utils/prompt_pack_utils.py`. Callers: `JobBuilderV2._generate_variants`, the PromptPack builder and `PipelineController`.

Learning does not use `RandomizationPlanV2`. Its sweeps come from `LearningController._generate_variant_values` and `VariableMetadata`. The only touchpoints:

- `freeze_prompt_pack_source` freezes one PromptPack row and the first canonical Matrix combination at Build Preview using `get_matrix_slots_dict`; the experiment is deliberately not re-randomized at Run. Rows with enabled structural conditioning (OpenPose) are refused.
- `LearningRecord.randomizer_mode` and `randomizer_plan_size` are reused as labels (`learning_experiment`, `review_feedback`); the name is historical.

Because both layers stay in the compiler, the invariant "randomization never happens at run time" holds for Learning too.

## 7. Invariants that must not be broken

1. Canonical path only. Learning submits NJRs through `JobService.submit_njrs` (or `submit_reprocess_njrs`); it never calls a runner, backend or executor, and never builds a payload for one.
2. Compile all, then admit once. No partial experiment may enter the queue. Run reads the frozen snapshot, not live GUI state, and never the live Pipeline: the Learning baseline is copied from the Pipeline only by an explicit action or the one-time first-display seed (section 3.9).
3. The NJR and frozen snapshot are immutable. Learning never mutates a historical artifact, NJR, PromptPack or prior job; Apply affects only the current draft intent or a derived job.
4. `ModelPolicy` is the only source of model/profile applicability. Learning must not detect families by name or duplicate LoRA compatibility rules; fixed/restricted controls are not variables.
5. Evidence is gated: controlled data may recommend only the field the frozen experiment varied; `experiment_strong` needs two distinct values and three controlled ratings in one durable experiment, each sample counted once at its latest rating; observational evidence is manual-only (N1b observed-execution counts decide study eligibility only, section 3.19; the section 3.22 digest may propose a test or a note from Keep decisions, never a default; What next? may quote it); insufficient evidence returns no recommendation. The best-rated value wins; confidence only breaks ties.
6. Model Comparison ratings never feed ordinary recommendations or automatic Model selection; they claim preference under each frozen envelope, not causality.
6b. LoRA Composition ratings are experiment-local: record kind `learning_experiment_rating` with `study_type` `lora_composition`, excluded from `RecommendationEngine`, Apply and profile publication. Preview refuses (never deduplicates or truncates) any design whose only difference is not the one designated LoRA position, and readback proves the whole expected LoRA set or the variant is uncontrolled.
6d. One eligibility rule for every recommendation entry point: `controlled_studies.reports_setting_recommendations`. For an experiment-local study (`LOCAL_ONLY_STUDIES`), both `get_recommendations_for_current_prompt` and `update_recommendations`/`refresh_recommendations` decline to query the engine, and the review panel replaces any shown recommendations with `LOCAL_STUDY_RECOMMENDATION_NOTICE` and disables Apply. Before `fix/learn-evidence-consistency` the refresh path had no guard and could show recommendations the getter and Apply refused.
6c. Embedding experiment ratings are experiment-local (`study_type` `embedding_experiment`), excluded from `RecommendationEngine`, Apply and profile publication. A textual inversion is invoked by name and attention weight, never by the `<embedding:>` authoring notation; readback proves the requested embedding set only, and "consumption" is claimed solely from the backend's by-name `TI` report.
6a. Two-Axis Grid ratings are exploratory and descriptive: record kind `learning_grid_rating`, excluded from `RecommendationEngine`, `LearningAnalytics.get_experiment_summary`, any winner/conclusion and Apply to Pipeline. A grid is refused whole rather than admitted with a dropped, clamped or overwritten axis, and cell identity comes from the frozen `cell_id`, never job or file order.
7. Uncontrolled results (seed read-back missing or mismatched, tested LoRA not executed, backend restart boundary) are excluded from inference, not repaired.
8. A rating shown as saved must be saved: do not ignore the `append_record` result. The converse holds too: a rating that was appended is reported as saved, and a later refresh failure is a warning, not a failed save.
8a. Video review evidence never reaches image Learning: keep it under `metadata.video_quality_review`, never give it the image rating keys, and never feed it to `RecommendationEngine` or analytics (`tests/learning/test_video_quality_review_211.py` runs the real readers). A video blind sitting's outcome row (section 3.25) sits under `metadata.video_blind_sitting` on the same terms.
9. Persisted Learning state is written with `src/utils/atomic_io.py` (or the fsync append of the records file). UI-thread-only: Tk variables and widgets are touched on the Tk thread (`app_controller._run_in_gui_thread`); background work uses `get_thread_registry().spawn`.
10. No image crops, detector frames or binary artifacts in records; adaptive-refinement context is stored only as compact scalar fields, mapped from the canonical `adaptive_refinement` carrier, and `face_detected` is nullable (a confirmed negative needs a successful zero-detection assessment).
11. Learning tests must not contact a WebUI, model or GPU.
12. Protected actions need explicit owner approval (`AGENTS.md` section 5).
13. The outcome is derived; closure records an operator act, not a conclusion. `derive_outcome` adds no threshold or evidence rule and persists nothing; the `closure` block is written only by `LearningExperimentStore.set_closure`, never touches jobs, the repository, ratings, drafts or associations, and is never called a finding. Owner decision of 2026-11-15: an experiment may be closed with unrated images and is then shown as insufficient evidence, closed by operator (section 3.17).
14. Navigation adds no rule. The objective chooser and `study_eligibility` only call each study's existing target check and show its text; an unavailable study stays selectable, no study type is retired, and `study_type` literals, frozen snapshots and Preview staleness are unchanged. Owner decision OD-2 of 2026-11-16 fixes the grouping (section 3.18).
15. Only the owner's confirmed act changes a recipe from Learning, only from controlled evidence, and it is recorded and
    reversible (section 3.23). An act that cannot be recorded is not reported as done.

## 8. How to test

Configuration is `pyproject.toml` only; run focused tests first, then `python tools/ci/run_pr_gate.py`.

| Area | Tests | Hermetic seam |
|---|---|---|
| Freeze, admission, seeds, naming, stores, scan/discovered, analytics, recommendation engine and evidence tiers, rating persistence, model capabilities, Model Comparison, global-prompt correctness | `tests/learning_v2/` | Temp record/store roots; fake job service; stub resources |
| Record builder/writer, plan factory, defaults, profiles | `tests/learning/` | Temp paths |
| Controller NJR construction, automation modes, resume state, review feedback, completion, run summary, queue cap | `tests/controller/test_learning_*.py`, `tests/controller/test_pipeline_controller_learning_queue_cap.py` | `unittest.mock.Mock` pipeline/app controllers with `SimpleNamespace` stage cards and var stubs |
| Tab and panel contracts, persistence, model-policy projection | `tests/gui_v2/test_learning_*.py`, `tests/gui_v2/test_discovered_review_inbox.py`, `tests/gui_v2/test_curation_exact_profile_preflight_158.py` | Tk-free where possible |
| Two-Axis Grid | `tests/learning_v2/test_two_axis_grid_270.py` (planning, frozen compile, admission, restart, ratings isolation, save/reopen), `tests/learning_v2/test_grid_contact_sheet_270.py` (known-pixel sheets, placeholders, visibility, bounds, atomic export), `tests/gui_v2/test_learning_grid_270.py` (real Tk: design, preview staleness, run, select, lazy thumbnails, scroll, stale results, destroy, tab switching) | Fake `JobService` over a temp `JobRepository`; coloured PNG fixtures; no WebUI |
| Prompt x Model Matrix | `tests/learning_v2/test_prompt_model_matrix_710.py` (freeze, bounds, refusals including the aesthetic prohibition, tamper, admission, reconciliation, ratings, conclusion, isolation), `tests/gui_v2/test_learning_prompt_model_matrix_710.py` (real Tk design mode and results grid) | Real controller over a recording JobService; no WebUI or GPU |
| Evidence intelligence (AI-LEARN-830) | `tests/learning_v2/test_learning_intelligence_830.py` (fixtures `intelligence_fixtures_830.py`: conflicting claim, identity, unrated, supported and inconclusive results, uncontrolled evidence, duplicates, preference pooling, staleness, determinism, AI-summary privacy, corrupt input), `tests/gui_v2/test_next_test_surface_830.py` (view model, real Tk dialog, worker routing) | Temp stores and fake observations; no backend, model, GPU or network |
| Evidence consistency (`fix/learn-evidence-consistency`) | `tests/learning_v2/test_learning_evidence_consistency.py` (rating revisions, quality-first ranking in engine and publication, integer Steps, saved-vs-refresh warning, one recommendation eligibility rule), `tests/learning_v2/test_library_status.py` (Library projection over a temp `JobRepository`, real Tk background update), additions to `tests/gui_v2/test_learning_rating_flow_590.py` and `tests/gui_v2/test_learning_recovery_260.py` | Temp records and repository; fake JobService; no backend |
| Objective chooser and study eligibility (LEARN-NAV-871) | `tests/learning_v2/test_study_eligibility_871.py` (verdict and message parity with each study's own target check for registry SDXL, unverified generic, exact-profile and unknown-family policies; the owner grouping as catalog data; toolkit neutrality); `tests/gui_v2/test_learning_objective_chooser_871.py` (real Tk: selector and shortcut buttons gone, every entry opens its existing frame, reasons shown, saved sessions of each study type reopen on their entry, staleness unchanged, Model Evidence details block) |
| Study catalog, outcome and closure (LEARN-OUTCOME-870) | `tests/learning_v2/test_study_catalog_870.py` (one descriptor per study literal, parity with `LOCAL_ONLY_STUDIES` and the engine's exclusions), `test_experiment_outcome_870.py` (table-driven outcome per study, engine-threshold and 2 x 6 pilot parity, closure semantics), `test_experiment_closure_870.py` (store-level closure: only the block is written, restart, ordinary saves, no `JobService` or repository change, next actions for every study), `tests/gui_v2/test_learning_outcome_870.py` (real Tk: outcome line, Close/Reopen with injected confirmation, Library filter and Outcome column) | Temp store/records roots, a temp `JobRepository`, injected confirmation (a live messagebox hangs tests); no backend |
| Digest and proposals (LEARN-LOOP LOOP-1) | `tests/learning_v2/test_learning_digest_loop1.py` (table-driven: observational data gives only tests and notes, controlled data gives make-default, matching removes a pack-mix artefact, ranking, fingerprints, video and envelope exclusion, loading writes nothing) | Synthetic decisions; temp records, store and `JobRepository`; injected publication service; no backend |
| Sitting outcomes (LEARN-LOOP LOOP-4) | `tests/learning_v2/test_learning_loop_sitting_outcomes_loop4.py` (per adapter: pairs, ranking, scores, question and `learning_rating`; unrated, partly rated, missing or mismatched key and bound-bytes refusals; one row and idempotent re-run; a changed result refused; video under its own key; engine, analytics and rating readers unchanged; digest findings and no proposal; no queue, runner or gateway import) | Synthetic blind folders and records under `tmp_path`; never the live rating folder or records |
| Accept, Undo and journal (LEARN-LOOP LOOP-2) | `tests/learning_v2/test_learning_loop_accept_loop2.py` (accept to `plan_for_model`, Undo, failed append, stale card, keep rate under the 30 floor, what a batch records, phone runs read no favourite, engine and analytics unchanged, no queue import), `tests/gui_v2/test_learning_loop_panes_loop2.py` (real Tk panes with injected confirmation) | Temp records, profile store and `JobRepository`; no backend |
| Phone Learned section (LEARN-LOOP LOOP-3) | `tests/app/test_phone_control_learned.py`, `tests/review_gateway_service/test_learned_section.py`, `tests/phone_e2e/test_learned.py` | The P6 phone rig with temp records and profiles; the browser file needs Playwright |
| Curation | `tests/curation/` | In-memory models |
| Video experiment review evidence | `tests/learning/test_video_quality_review_211.py`, `test_video_review_service_211.py` | Temp record files and a temp `JobRepository`; no `data/learning` |
| Review metadata and sidecars | `tests/review/` | Temp image dirs |
| Review decisions as observational evidence (PR-REVIEW-LEARN-622) | `tests/review/test_review_disposition_evidence_622.py` (settings and soft score on the record, Re-work/clearing unscored, once-per-image with ratings, latest decision and `cleared`, no controlled tier, unreadable settings ignored, the real Discard / archive / Undo flow) | Temp PNGs with embedded metadata; no WebUI |
| End to end | `tests/integration/test_learning_review_recommendation_e2e.py`, `tests/learning_v2/smoke_test_learning_workflow.py` | Stub runners |
| Independent baseline (PR-LEARN-STAGE-650) | `tests/learning_v2/test_learning_independent_baseline_650.py` (S01-S46 matrix: independence, refusals, Preview/Run parity, the txt2img and reprocess golden contracts, admission), `tests/learning_v2/test_learning_legacy_snapshots_650.py` (golden pre-650 snapshots and compiled output, S36-S37), `tests/gui_v2/test_learning_baseline_editor_650.py` (real Tk editor, stale Preview, compact layout) | Fake `JobService`; a plain dict as the Pipeline; stub resources; no backend |
| Guided workflow (PR-LEARN-UX-590) | `tests/learning_v2/test_guided_workflow_590.py` (pure projections), `tests/gui_v2/test_learning_guided_workflow_590.py` (real Tk navigation, Preview/Run guards, restore), `tests/gui_v2/test_learning_rating_flow_590.py` (rating and recommendation display), `tests/gui_v2/test_learning_guided_journey_590.py` (Design to rated evidence) | Fake `JobService` over a temp `JobRepository`; no runner, backend or generation |
| Tk-free guarantee for execution code | `tests/safety/test_learning_execution_no_tk_imports.py` | Import inspection |
| Randomizer | `tests/randomizer/`, `tests/controller/test_pipeline_randomizer_integration_v2.py`, `tests/utils/test_randomizer_parity.py`, `tests/utils/test_prompt_randomizer.py` | Seeds |

A Learning change should cover persistence/resume, stage capability validation, rating persistence, evidence-guard behavior and all-or-none admission. For a new refusal assert both the error and that nothing reached `submit_njrs`. Never write `img_a.png`-style relative review sidecars into the repository root (audit: one controller test does [A]).

## 9. Known debt and traps

- God controller (audit D2) [V]: `LearningController` is 4,068 lines in `src/gui/controllers/`, a directory the controller-surface ratchet does not cover (`tools/ci/check_controller_surface.py` scans `src/controller` only; `tools/ci/controller_surface_baseline.json` has no entry for it). It mixes design, compile, Run, completion validation, ratings, recommendations, Apply, review feedback, discovered inbox, curation workflow building, reprocess item construction and scan threading. Adding to it makes this worse; put new logic in `src/learning/` or `src/curation/` and keep the controller a thin binder. The planned split is audit P4-3.
- GUI layer compiles NJRs (audit D1) [V, narrowed by PR-LEARN-STAGE-650]: NJR construction moved to `src/learning/ordinary_njr.py` (`materialize_njr`), which is toolkit-neutral and, for snapshots carrying `baseline_authoring`, uses declared values only. The legacy branch keeps the old hard-coded fallbacks (sampler "Euler a", 20 steps, CFG 7.0, clip skip 2) and the literal prompt `"a test prompt"` for pre-650 snapshots, and `_build_variant_njr` can still mutate the experiment (assigns `experiment_id`, `execution_snapshot_json` for a programmatic caller that skipped Preview). Model Comparison already compiles in `src/learning` (`materialize_njr`), which is the pattern to follow. Record assembly is no longer a Learning construction site: `ordinary_njr.materialize_njr` and `learning_njr.assemble_txt2img_njr` declare a `FROZEN` `NjrDraft` and `src/pipeline/njr_compiler.py` (`compile_njr`; `derive_njr` for the non-txt2img re-identification) builds the record, never transforming it, so a compile-policy change after the freeze cannot alter a frozen variant and Preview and Run records are equal (`tests/learning_v2/test_njr_preview_run_equality_p42d.py`).
- Two classes named `LearningExecutionController` [V]: the live one is `src/learning/execution_controller.py` (JobService callbacks); `src/controller/learning_execution_controller.py` wraps a `run_callable` over the legacy `LearningExecutionRunner` and the stub `LearningRunner`. The legacy pair is reachable from `AppController._learning_run_callable` and tests only; the stub returns fabricated pending artifacts. Do not wire new work to it.
- Legacy completion router [V]: `AppController` still calls `build_learning_completion_handler` through a widget lookup (audit D3), but `LearningController.on_job_completed_callback` is deliberately inert. Only the existing `LearningExecutionController` JobService `job_finished`/`job_failed` listeners own terminal delivery, preventing the old display-name/index route from bypassing identity or idempotency checks.
- Plan-table average rating [V by reading]: `_update_variant_ratings` queries `get_average_rating_for_variant(experiment.name, ...)`, but records store the opaque `experiment_id` first, so the average column is likely empty for new experiments. Use `experiment_id`.
- In-memory job tracking (section 5): restart loses the job-to-variant map.
- Silent failures [V, narrowed by PR-LEARN-PAYOFF-780]: `save_review_feedback` rejects unconfirmed appends and Review shows inline outcomes. `record_staged_curation_selection` still ignores the append result and swallows exceptions; these other write paths are outside this repair.
- Steps are whole numbers [fixed in `fix/learn-evidence-consistency`]: `VariableMetadata` marks Steps `integer`, so `_generate_variant_values` (range and proposal values) returns ints through `variable_metadata.whole_number_values` and refuses a fractional range at Preview. Ratings saved by older sweeps keep their `30.0` on disk; publication reads an integral float as its integer and still refuses `30.5`. Profile validation is unchanged.
- Dead pipeline-side emitters [V: no callers in `src`]: `PipelineRunner._emit_learning_record`, so records are not produced automatically from runs; `PipelineController.handle_learning_record` is its receiver. Evidence comes only from operator actions in the Learning and Review tabs.
- Two-Axis Grid limits [V]: txt2img on an SDXL target only (section 3.19; a LoRA Strength axis on an unclassified model is still refused by the controlled-variable LoRA rule); CFG Scale, Steps and one fixed LoRA's strength only; no three-axis sweeps, no automatic best-setting choice, no different-LoRA axis. A cell is one job with N images, so per-sample seeds are the backend's read-back vector (`actual_all_seeds`), shown only when its length equals the image count. Physical GPU behaviour of a grid has not been qualified by this package. Post-run read-back verifies a cell's LoRA only; that CFG and Steps were honoured by the backend is proven at compile time, as for single-variable experiments. `LearningAnalytics.get_overall_summary` still counts grid ratings in its global totals (descriptive only; nothing recommends from it).
- Aesthetic conditioning [V]: the executor's prompt fallback uses the canonical unweighted embedding invocation (see `IMAGE_PIPELINE.md` section 4.4); Aesthetic Gradients script mode stays separate. Prompt x Model Matrix (section 3.14) continues to refuse aesthetic conditioning for every model; corrected rendering does not widen study eligibility or establish embedding consumption.
- Unused declarations [V]: `LearningMode.MULTI_VARIABLE_EXPERIMENT` (the ordinary sweep is one variable; the bounded two-axis grid is section 3.7); `src/learning/learning_contract.py` is placeholder presets used by `learning_plan.py`.
- Reverse dependencies [V]: `src/learning/execution_controller.py` imports `src.gui.learning_state`; `model_policy_service.py` takes the GUI controller as a parameter and imports `src.gui_v2.recommendation_targets`; `src/learning` imports `src.controller` helpers. `LearningTabFrame` builds stores and services itself and reaches `pipeline_controller._job_service` (audit D3).
- Usage reality [A]: about 18k lines (roughly 10% of `src`), 77 experiments, 4 committed ratings, 504 rated drafts never saved at audit time (committable with Save Stored Drafts...), zero applied recommendations. The audit recommends pausing Learning expansion until usage is measured (audit P5-2, decision: Learning payoff before new surfaces, STATUS.md open decision 8).
- Banner label stacking "Workflow: Workflow: ..." (audit G8) [A], not re-checked.
- Spec drift [V]: see section 11.

- Snapshot size [V, implemented forward-only by LEARN-SNAPSHOT-914]: jobs admitted before the package embed the whole frozen experiment (`frozen_experiment.snapshot`, all arms, about 0.7 MB for a 48-arm study) under **both** `normalized_job.workload.metadata` and `normalized_job.provenance.metadata`, and every variant job repeats it; in the owner's repository 10 experiments x about 49 jobs account for about 713 MB of 753 MB of those snapshots (about 7 MB if each were stored once). Every Learning job admitted since carries `frozen_experiment` schema 2 with `snapshot_sha256` and `snapshot_storage: "job_repository"` and no body; the body is stored once per experiment in the repository table `experiment_snapshots` in the same transaction as the jobs (`LearningExecutionController.submit_experiment_jobs` supplies it through `JobService.submit_njrs(..., experiment_snapshots=)`; a job referring to an unstored hash is refused all-or-none, and a replay reuses the stored body). Ratings of such an experiment use rating `frozen_experiment` schema 3 (hash only); a rating of an experiment admitted earlier keeps the embedded schema 2. `resolve_experiment_snapshot` (`src/utils/experiment_snapshot_ref.py`) is the one reader: a legacy block returns its embedded body unchanged, a by-hash block returns the stored body and refuses one whose SHA-256 differs. Rating loaders (`read_rating_log`, `RecommendationEngine`, the publication coordinator) resolve rows through `LearningController.lookup_experiment_snapshot`; an unresolvable or altered body makes that rating not evidence and is reported. The NJR schema version and `njr_identity` are unchanged: new records hash their own (smaller) content, stored rows keep their bytes and fingerprints. Still owner-gated and not done: backfilling existing rows and any prune, decided after reading `tools/job_repository_report.py` (read-only, `src/queue/job_hygiene_report.py`; it now also reports the bodies stored once by hash and the jobs referring to them) (`STATUS.md` open decision 9). Older StableNew builds cannot resolve by-hash jobs.

## 10. Changing or extending Learning today

- New tested variable: add a `VariableMetadata` entry in `src/learning/variable_metadata.py` (config path, type, resource key), list it in the stage in `src/learning/stage_capabilities.py`, make `ModelPolicy` classify it as configurable (`src/learning/model_capabilities.py` projects it; do not add model names), and cover value generation (`LearningController._generate_variant_values`), `_apply_variant_override_with_metadata`, the `compile_variant` proof and a recommendation parameter map (`src/gui_v2/recommendation_targets.py`, `staged_recommendations._PARAMETER_KEYS`) if it should be recommendable.
- New stage: `StageCapability` plus an image-source rule; non-txt2img stages compile through `ReprocessJobBuilder`, so confirm `require_njr_operation` accepts it.
- New record kind: write it only through `LearningRecordWriter.append_record`, check the result, add `record_kind`, and decide explicitly in `RecommendationEngine` whether it is controlled evidence, observational evidence or ignored (unknown kinds must be ignored).
- New persisted file: use `atomic_write_text` and `WorkspacePaths`; add the location to section 4.
- Changing the default mode or adding a mode: edit `src/learning/automation_modes.py` (`DEFAULT_AUTOMATION_MODE`, `AUTOMATION_MODE_LABELS`) and keep `LearningController.apply_recommendations_to_pipeline` gating on the mode; the confirm gate and all-or-none patch validation stay.
- Moving compile out of the GUI (audit P4-3): create a new compile function (audit name: compile_variant_njr) in `src/learning/` following `materialize_njr`, move the defaults and fallbacks out, make it pure (no experiment mutation, no stage-card reads), then shrink the controller. Do it after the single compile core (audit P4-2) or alongside a golden NJR test.
- Update this file, `STATUS.md` (supported capabilities) and, for evidence, a record under `docs/Subsystems/Learning/`.

## 11. Other documents

`docs/Subsystems/Learning/Learning_System_Spec_v2.6.md` is the older canonical contract. It is still accurate about frozen preview, admission, Model Comparison, stage capability, evidence rules and refinement context, and this file defers to it for exact wording of those. Where it lags the code: its section 7.1 describes an Apply flow (confirmation-gated, `suggest_only` disabled) that exists but is unreachable from the UI (section 3.6); its section 9 is a PR checkpoint (execution profile, "remaining acceptance work") rather than a contract; its section 5 and 4.3 numbering is interleaved; and it says Learning does not "automatically tune parameters" while `auto_micro_experiment` exists in `LearningController`. Treat its section 9 as historical. `docs/Subsystems/Randomizer/Randomizer_Spec_v2.6.md` is current for the randomizer contract (section 6).

## 12. Evidence records

Per-PR records stay as historical evidence and may describe superseded behavior; the code and this file win.

| Record | Why it matters |
|---|---|
| `docs/Subsystems/Learning/Learning_System_Spec_v2.6.md` | Contract for frozen preview, admission, evidence tiers, refinement context, Apply semantics |
| `docs/Subsystems/Learning/PR-LEARN-130D_Model_Scoped_Learning_Capability_Correctness.md` | Model-scoped variable and recommendation applicability through `ModelPolicy` |
| `docs/Subsystems/Learning/PR-LEARN-140_Model_Comparison_Study.md` | Model Comparison contract, claim and bounded scope |
| `docs/Subsystems/Learning/PR-LEARN-141_Ordinary_Global_Prompt_Correctness.md` | Executor-base prompt freeze and legacy-preview refusal policy |
| `docs/Subsystems/Video/PR-VID-QUALITY-211_Experiment_Review.md` | Video experiment review: rubric, evidence record shape, revisions and isolation from image Learning |
| `docs/Subsystems/Learning/PR-LEARN-142_Model_Comparison_Evidence_Readiness.md` | Checkpoint evidence preparation for the study |
| `docs/Subsystems/Learning/PR-LEARN-COMPARE-145_Checkpoint_Evidence_and_Comparison_Compatibility.md` | Structural checkpoint evidence and comparison compatibility |
| `docs/Subsystems/Randomizer/Randomizer_Spec_v2.6.md` | Randomizer contract and ownership |
| `docs/Subsystems/Image/IMAGE_PIPELINE.md` | Image-side model policy and profiles that Learning must follow (record assembly is `src/pipeline/njr_compiler.py`) |
| `docs/audits/2026-10-16_repo_audit_and_roadmap.md` | Findings B4, B6, D1-D3, G2, G4 and the P4-3 / P5-2 plan referenced above |
