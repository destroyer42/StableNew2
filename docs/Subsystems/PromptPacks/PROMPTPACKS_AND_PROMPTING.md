# PromptPacks and prompting

Status: living document, edit in place
Owner area: PromptPack storage and compile (`src/promptpacks/`, `src/pipeline/prompt_pack_parser.py`, `src/pipeline/prompt_pack_job_builder.py`, `src/pipeline/resolution_layer.py`, `src/pipeline/compile_evidence.py`), randomization (`src/randomizer/`, `src/pipeline/config_variant_plan_v2.py`), prompt compatibility and adaptation (`src/prompting/`), global prompt user state, and the Prompt tab

How to keep this true:
- Change this file in the same PR that changes PromptPack format, compile behavior, Matrix or randomization semantics, prompt adaptation, global prompt storage or the Prompt tab projection. Edit the existing row or sentence.
- Do not append per-PR sections, dates or test counts. History lives in `git log` and the per-PR records listed at the end.
- Labels: **[V]** read in the code when this was written; **[A]** taken from `docs/audits/2026-10-16_repo_audit_and_roadmap.md`, not re-checked.
- Image stages, model profiles, backends and the adaptation engine's rules are owned by `docs/Subsystems/Image/IMAGE_PIPELINE.md`. This file links there instead of repeating them.

## 1. Scope and the canonical path

A PromptPack is the primary authored intent surface for still-image work: one JSON file holding prompt rows ("slots"), an optional Matrix, and a saved pipeline configuration. This document covers how that file is stored, how it is compiled into immutable NJRs, how Matrix and randomization multiply jobs, how prompts are adapted to a target model, and how the Prompt tab edits and projects it. Other intent surfaces (Pipeline-tab state, Review/reprocess, CLI, Learning) also end in NJRs and are out of scope except where they share code.

The path is the repository-wide one (authority: `AGENTS.md`, `docs/ARCHITECTURE_v2.6.md` section 7). For PromptPack work:

| Step | PromptPack reality | Where |
|---|---|---|
| Intent | `PackJobEntry` (pack id, row index, stage flags, config snapshot, Matrix values) in the Job Draft, produced by the Prompt/Pipeline tabs | `src/contracts/models.py` (`PackJobEntry`, `JobDraft`), `src/gui/app_state_v2.py` |
| Compiler | `PromptPackNormalizedJobBuilder.build_jobs`, built by `get_prompt_pack_builder` with the Klein LoRA selection policy and review bridge enabled | `src/pipeline/prompt_pack_job_builder.py`, `src/controller/prompt_pack_preflight.py`, `src/controller/pipeline_controller.py` (`_build_njrs_from_pack_bundle`) |
| NJR | `NormalizedJobRecord` with `SourceKind.PROMPT_PACK`, effective prompt strings, frozen global-prompt policy, frozen adaptation and conditioning evidence | `src/pipeline/njr_core_v26.py`, re-exported by `src/pipeline/job_models_v2.py` |
| JobService, Queue/Repository, Runner, Handler | Unchanged and not PromptPack-specific | `IMAGE_PIPELINE.md` section 1 |

Preview and submission use the same records: the Preview panel's NJRs (`PipelineController.get_preview_jobs_for_request`) are what `submit_preview_jobs_to_queue` submits [V]. There is no second compile at queue time and none at run time. Replay copies the persisted NJR and never reopens the pack or re-adapts [A: `PR-PROMPT-140`].

## 2. The PromptPack document

### 2.1 Format and versioning

JSON is the only runtime format. `src/promptpacks/storage.py` owns it; `CURRENT_PROMPTPACK_SCHEMA_VERSION` is `1`.

```text
{ "schema_version": 1,
  "pack_data":   { "name", "show_preview",
                   "slots":  [ { "index", "text", "negative", "template_id", "template_variables",
                                 "positive_embeddings", "negative_embeddings",
                                 "loras": [[name, weight], ...],
                                 "controlnet_openpose": {openpose.v1 declaration} } ],
                   "matrix": { "enabled", "mode", "limit", "sample_seed"?, "slots": [ {"name", "values": [...]} ] } },
  "preset_data": { saved pipeline configuration: pipeline / txt2img / img2img / adetailer / upscale / ... } }
```

- `validate_prompt_pack_document` requires an object `pack_data` with a list-of-objects `slots`, an object `preset_data`, and `schema_version == 1`. A different version is refused (`PromptPackFormatError`); there is no migration chain, so a version 2 needs a real upgrade path in `load_prompt_pack_document` first [V].
- Unversioned JSON is an upgrade input only (`allow_unversioned=True`). It is accepted by `PromptPackModel.load_from_file`, `prompt_pack_rows` and `migrate_legacy_pairs`, and rejected by `discover_native_prompt_packs` and by the compiler's loaders [V].
- `save_prompt_pack_document` stamps the current version, validates, then writes through a same-directory temp file, `fsync` and `os.replace`. Output is `sort_keys` JSON, so saves are deterministic.
- `update_prompt_pack_preset_data` (and `ConfigManager.update_pack_config`, whose boolean wrapper is `save_pack_config`) is the only way saved settings are written to a pack: the file must already be a valid versioned native document, only `preset_data` is replaced (every other key survives, and `style_lora` / `version` survive when the applied configuration does not define them), and the publish is the atomic `save_prompt_pack_document` write. A missing, unreadable, unversioned, legacy or unsupported pack raises `PromptPackFormatError` and is left byte-identical; nothing is fabricated or migrated. `PromptPackModel.save_to_file` merges `preset_data` per top-level key against the file, so a Prompt-tab save does not revert settings applied from the sidebar after the pack was opened.
- `embeddings` serialize as a bare name when the weight is 1.0 and `[name, weight]` otherwise (`serialize_embedding_entries`).
- `<embedding:Name>` (`render_embedding_reference`) is StableNew's authoring/storage notation for TXT/JSON round-trip, not what the backend consumes: the pinned Forge Neo strips unregistered `<name:args>` tags before tokenization. Every compile path therefore renders `render_embedding_invocation` (bare filename token, weighted as `(Name:w)`); structured `embeddings` fields stay the identity. Names containing prompt syntax characters cannot be invoked by token.
- A slot may carry unknown keys; `PromptPackModel.save_to_file` preserves them by persisted slot index and always set-or-removes `controlnet_openpose` explicitly so clone/reorder cannot move a declaration to another slot [V].
- Prompt text may come from a template (`template_id` + `template_variables`, `src/utils/prompt_templates.py`, catalog `data/prompt_templates.json`, with a built-in fallback payload); `compose_prompt_text` renders `text` through it. Storage and compile both use that one function (`_slot_prompt_text`). A catalog entry may add optional `examples` (editable starting values per placeholder; presentation only, never stored in a pack, no schema change); a catalog without them loads unchanged.

### 2.2 Storage location

`resolve_prompt_pack_dir` (`src/promptpacks/paths.py`) is a pure function: explicit argument, then `STABLENEW_PROMPTPACK_DIR`, then `%LOCALAPPDATA%\StableNew\PromptPacks` (Windows) or `$XDG_DATA_HOME/StableNew/PromptPacks` / `~/.local/share/StableNew/PromptPacks`. It never consults a repository-relative `packs/` directory. `ConfigManager.packs_dir`, the Prompt tab, the sidebar adapter, the Learning experiment panel and the operator readiness service all call it. A pack id is a file stem under that directory; an absolute path id is also honored (`PromptPackNormalizedJobBuilder._resolve_pack_json_path`) [V].

`discover_native_prompt_packs` creates the directory (`mkdir`) and silently skips any file that fails validation [V].

### 2.3 Interchange and migration

TXT and TSV are lossy, flattened interchange, used only by explicit actions:

- `import_prompt_pack` (TXT/TSV -> native JSON, one slot per row, Matrix disabled) and `export_prompt_pack` (native JSON -> TXT/TSV). Exporting a pack with OpenPose declarations logs that the conditioning is dropped (`slots_with_conditioning`).
- `parse_prompt_pack_text` (`src/pipeline/prompt_pack_parser.py`) is the TXT parser and owns the `PackRow` dataclass that the compiler also consumes. Blank lines separate rows, `neg:` lines are negatives, a line of only embeddings or only `<lora:name:w>` tags is structural, and the first remaining line is the "quality line".
- `migrate_legacy_pairs` plus `tools/migrate_prompt_packs.py`: dry-run by default; `--apply` requires `--backup-dir` and only upgrades the version or merges text rows into an empty JSON. A JSON/TXT disagreement is reported as `CONFLICT` and never overwritten.

## 3. Compiling a pack into NJRs

### 3.1 Order of work in `build_jobs`

1. Deep-copy the entries; start the selection review if the review bridge has one.
2. Create one `CompileEvidence` for the whole build (`src/pipeline/compile_evidence.py`): a lazy `AssetRegistry` read of the persisted snapshot only (no refresh, scan or hash), one `ModelPolicy` per distinct model name, one LoRA lookup per distinct name.
3. For each entry, `_expand_entry_by_matrix` (section 5), then `_prepare_entry` per expansion. An entry with no `pack_id` is skipped with a warning; an entry whose pack config cannot be loaded is skipped with an error log, except pack ids starting `learning_`, which compile from `config_snapshot` [V]. Skipped entries do not fail the build.
4. `_freeze_conditioning`: every slot's OpenPose declaration is verified and frozen before any NJR exists, so one defective slot aborts the build (section 7).
5. When `lora_selection_policy` is on (the production factory), assess LoRAs for the exact Klein target, ask the operator once for the whole batch if any prompt has more than one verified-compatible LoRA, and abort the build on cancel or stale source (`KleinSelectionError`) (section 6.3).
6. `_build_jobs_for_entry` for each prepared prompt: adapt, render and assemble the flat config payload; `JobBuilderV2.plan_expansion` returns the randomizer/seed-mode/batch fan-out as one `ExpansionItem` per record; for each item the payload copy gets its own compile-policy application through `njr_compiler.prepare_image_config` (effective-config preparation, then `apply_model_compile_policy`), and the builder hands the core one `EFFECTIVE` `NjrDraft` per record; `njr_compiler.compile_njr` constructs it and runs the exact-profile check (`validate_profile_njr`) once (P4-2E). No intermediate record is built and discarded.

The model compile policy runs once per prepared prompt, on the nested resolved configuration in `_prepare_entry` (P4-2G; the one evaluation, `model_policy.compile_model_policy`). The stage chain, ADetailer, randomizer and batch inputs are built from its nested projection, and an exact-profile refusal surfaces before the Klein review; Klein's stage values (scheduler `Beta`, 4 steps, CFG 1.0) reach the record through it. Each record's flat payload is then a *projection* of that one result (`ModelPolicyResult.project_flat`), not a second application: `_build_config_payload` drops the profile's `backend_options`, the `txt2img` section, `distilled_cfg_scale` and `sampler_name`, copies `vae: null`, and carries the planner's `global_prompt_policy_source: legacy_runtime_fallback` flag, and the projection restores those (Z-Image: the profile's own `txt2img` section, `backend_options.model_profile`, `distilled_cfg_scale` 9.0, `sampler_name`, `vae: ""`, `frozen_njr`; Klein: `backend_options` and its `txt2img` section), which `workload.config` freezes. The prompt's batch runs and randomizer variants share the evaluation, so the policy never runs more than once per record. Pinned by `tests/pipeline/test_njr_compile_invocations_p42e.py` and, against the legacy application, `tests/pipeline/test_model_policy_projection_p42g.py`.

### 3.2 Configuration precedence

`ConfigManager.resolve_config(pack_overrides=<pack preset_data>, runtime_params=<entry.config_snapshot>)` merges: code defaults, then the pack's `preset_data`, then the entry's config snapshot (the Pipeline tab and the frozen global-prompt policy) [V]. No named preset is applied on this path (the legacy named Generation Presets were retired; a PromptPack's `preset_data` is its saved-settings store and stays). The saved application default output folder (`settings.json` `output_dir`, set in Engine Settings) is part of the base layer (`ConfigManager._apply_application_defaults`): a pack's saved `pipeline.output_dir` and the job snapshot still override it, an install that never stored one compiles as before, and the resolved-config cache key includes it (`application_defaults_key`). Queued and finished jobs are frozen and never follow a changed default. The result is cached per (pack file fingerprint, runtime params). The builder keeps two copies: `source_config` (what the operator configured) and the effective config after `apply_model_compile_policy` (and, for exact Z-Image, `normalize_profile_owned_values`). Adaptation evidence and the structured intent read the source copy; the executable payload reads the effective copy (`IMAGE_PIPELINE.md` section 4.2).

**Seed capture.** Add to Job captures the current stage settings on the GUI thread before loading packs. With the override on, txt2img uses the working Seed (blank or `-1` requests randomness, and `0` is fixed), Subseed (blank becomes `-1`), and Subseed Strength (blank becomes `0.0`). An invalid value or failed override merge refuses the addition and reports the error. With the override off, the pack's saved seed values apply. Preview shows the captured draft. To use edited seed settings, enable the override, clear the draft, and add the packs again. Queue submission and replay use the frozen requested seed. The actual seed comes from backend readback.

The Pipeline-tab "Override pack configs" choice (`AppController.override_pack_config_enabled`, `ConfigMergerV2`) and the stage flags decide which stages run; an editor cannot reproduce that, which is why the editor never claims execution readiness (section 9).

### 3.3 Structure, adapt, render

The prompt is never string-edited. `resolution_layer.py` keeps three steps separate:

| Step | Symbol | Contract |
|---|---|---|
| Structure | `resolve_pack_intent` -> `PackPromptIntent` | Matrix tokens substituted; LoRAs ordered actor, then pack row, then Style Consistency, de-duplicated by lower-cased name (first wins); trigger phrases carry the LoRA names that own them; frozen, serializable (`pack_prompt_intent_to_dict`, contract `pack_prompt_intent/1`) |
| Adapt | `adapt_pack_intent` -> `AdaptedPackIntent` | Maps components into `adapt_structured_prompt` and back by role. No rule lives here. |
| Render | `render_pack_intent` -> `PromptResolution` | Historical string order. Positive: embeddings, triggers, quality, subject, `<lora:>` tokens. Negative: global, pack, embeddings, phrases, safety. Embeddings render as the backend's invocation, `Name` at weight 1 and `(Name:w)` otherwise (`render_embedding_invocation`), not as `<embedding:Name>`. An empty positive renders the literal `professional photo, high quality` so a negative can never become the positive. |

`UnifiedPromptResolver.resolve_from_pack` is the structure-then-render wrapper kept for the Learning freeze path (`src/learning/experiment_freeze.py`); it does no target adaptation [V]. Global positive terms for an exact Z-Image target are composed by the compiler (`compose_global_positive`, using `merge_global_positive`) because that executor cannot apply them.

### 3.4 What is frozen into the NJR

- Effective positive/negative strings, embeddings and `LoRATag`s (first-class NJR fields).
- `NJRProvenance.metadata["prompt_adaptation"]`: `{"contract": "prompt_adaptation/1", ...plan.to_diagnostics()}`, content-free (operation codes and counts, no prompt text or asset names).
- With a Klein selection: `klein_lora_selection` (contract `klein_lora_selection/1`) and `source_prompt_intent`, copied into both provenance and executable config metadata; the backend requires them to agree.
- With OpenPose: the frozen `controlnet_openpose` config and `provenance.metadata["conditioning"]` (no image bytes).
- Matrix values, mode and name, `provenance.metadata["matrix_expansion"]` (contract `matrix_expansion/1`: mode, ordered-prefix or random-sample, theoretical count, effective limit and its source, selected count, ordinal and Cartesian position, sample seed; no values and no combination list), randomizer summary, config-variant label, `PackUsageInfo` (pack name, path, row index), `source.revision` (the pack's `preset_data.version`, if any) [V].
- Global prompt policy (section 8).

## 4. Prompt compatibility and adaptation (`src/prompting/`)

The engine, its rules, the module table and the compile-safe semantics (a component is deleted only on a definitive policy fact or definitive `incompatible` LoRA evidence; unverified or conflicting evidence preserves it; the backend stays final) are documented in `IMAGE_PIPELINE.md` section 4.4. Not repeated here. What is PromptPack-specific:

- The compiler consumes the engine through `adapt_pack_intent`; the Prompt tab and `assess_pack_readiness` consume the same `adapt_prompt_for_target`, so preview and execution share rules. The tab's LoRA read is stricter than compile: it omits unverified LoRAs from the projection, while compile keeps them (`PR-PROMPT-140`) [A].
- Trigger ownership: actor and Style LoRAs own their trigger phrases and drop them together. PromptPack-row LoRAs have no trigger metadata, so no prose is ever guessed or substring-deleted (operation `pack_lora_trigger_not_tracked`). Hand-typed inline `<lora:...>` tokens are left as written and remain subject to backend validation.
- Non-prompt features (ADetailer, hires, refiner, upscale, ControlNet, stage chain, geometry) are never adapted; they stay with `ModelPolicy`, the exact profile and the backend.
- `ADAPTATION_RULESET_VERSION` (`src/prompting/prompt_adaptation.py`) is recorded in the manifest; changing the engine never alters a queued NJR.
- The prompt optimizer modules in `src/prompting/` (`prompt_optimizer_*`, `sdxl_prompt_optimizer.py`, `stage_policy_engine.py`) are executor-side and are refused under exact profiles; see `IMAGE_PIPELINE.md`. `src/prompting/contracts.py` holds shared analysis dataclasses.
- The compiler carries the resolved `prompt_optimizer` mapping into the immutable NJR, including explicit `enabled: false`, placement, dedupe and stage opt-outs. Resolution remains defaults → saved pack settings → job snapshot; an explicit false value is never replaced by a truthy stage setting. Preview and queue submission read the same compiled records; Send Job dispatches the already-queued record without consulting the current editor.
- Prompt Tab comparisons are **editor illustrations** of the positive/negative text using editor settings. They do not compose row/actor/style LoRAs, selected embeddings, Matrix expansion, model adaptation or globals. Pipeline Preview's **Show effective settings / prompt evidence** reads the accepted NJRs and shows their compiled inputs and optimizer configuration. Neither view claims an observed outbound Forge payload; execution-time projection is explicitly unavailable because later stage transformations remain. Inspection never rewrites authored prompts. Bucket diagnostics are opt-in; comparison text and diagnostics are hidden in SFW mode. Changing an optimizer control invalidates transient Preview evidence.
- **Keep LoRA positions** preserves the default `preserve_lora_relative_order=True`: inline references remain near their parsed authored positions. Turning it off permits later grouping while unknown chunks can remain anchored; with both position options off, standalone LoRA tags go to the end. Position and presence are separate: disabling the option does not remove LoRAs. Grouped attention containing references stays atomic to preserve its scope. Unknown-position preservation anchors surviving parsed positions, not character offsets. Anchor Boost and its threshold remain readable internally for saved-setting compatibility but have no interactive controls or output effect.

## 5. Matrix, randomization and job multiplicity

Final job count for one pack row, as built today:

`matrix expansions` x `randomization variants` x `batch_runs` (`pipeline.loop_count`), each job producing `images_per_prompt` images [V: `_expand_entry_by_matrix`, `_build_randomizer_plan`, `_build_batch_settings`, `JobBuilderV2.plan_expansion`].

### 5.1 Matrix (prompt-level)

- Authored in `pack_data.matrix` (`MatrixConfig`: `enabled`, `mode`, `limit`, optional `sample_seed`, slots of `{name, values}`). A prompt uses `[[slot_name]]`; slot names resolve exactly, then by normalized alias (`normalize_matrix_slot_name` lower-cases and strips non-alphanumerics, so `hair-color`, `hair_color` and `Hair Color` match) (`src/utils/prompt_pack_utils.py`).
- One owner [V]: `src/pipeline/matrix_expansion_plan.py` (`plan_matrix_expansion` -> `MatrixExpansionPlan`) decides the active dimensions, theoretical count (an exact integer product, never enumerated), the limit in effect and its source, the selected Cartesian positions and the authoring issues. `PromptPackNormalizedJobBuilder._expand_entry_with_plan` expands from it; the Matrix tab projects it through `src/gui_v2/matrix_editor_view.py`. The editor keeps no combination algorithm. The plan is pure (no Tk, filesystem, queue or backend).
- Expansion happens in the builder before NJR construction, one `PackJobEntry` per combination (`matrix_slot_values`). A disabled Matrix, or one with no slot that has both a name and values, expands to the entry unchanged.
- Modes: `"random"` is special; everything else (`fanout`, `sequential`, an unrecognized value, or a missing key, which the compiler reads as `sequential`) is the first N of the Cartesian product (last slot varies fastest). `fanout` and `sequential` behave identically at compile time and `sequential` does not control queue order [V]. The stored value is never relabeled; the Matrix tab words them as "All combinations (fanout)", "Sequential (legacy)" and "Random sample".
- Limit: `matrix.limit` if positive; otherwise the randomizer `max_variants` hint; otherwise 8. A stored limit of `0`, negative or malformed is not "unlimited"; it falls through to the next source and the plan reports it. The Matrix tab states the limit in effect, its source, the theoretical count, the selected count and the excluded count.
- `random` mode picks unique Cartesian positions without replacement and keeps them in position order. With a valid `matrix.sample_seed` (a whole number 0 to 4294967295) it uses a local `random.Random(seed)`, so fixed dimensions, values, order, limit and seed give the same selection; the process-global generator is never read or written. Without a seed it draws from a fresh local OS-seeded generator, so every new compile may differ (the historical behavior), and an invalid stored seed is reported and treated as unseeded. The sample seed is separate from the image seed and the randomizer seed; it does not change how an image is drawn.
- Admission [V]: the accepted Preview (`AppStateV2.preview_jobs`) is what Add to Queue, Run and Run Now submit (`accepted_preview_records`); nothing is re-sampled after Preview. A Preview exists only until a compile input changes (`invalidate_preview`). With no Preview (for example a refresh is still building), the submission claims the Preview revision under the lifecycle lock (`claim_preview_for_admission`), so the build in flight can no longer publish, compiles the draft once, and presents those records as the Preview (`accept_preview_result`, dropped if the draft changed meanwhile); what is displayed is what was queued, seeded or not. That publish is the admission linearization point: if the draft or a relevant setting changed while the admission compile ran, the revision check fails and the submission is refused with `PreviewSupersededError` ("nothing was queued ... submit again"), so the obsolete records never reach `JobService`, are never presented, are never retried or re-sampled, and never clear the newer draft; records that passed the point are an admitted submission and later edits only affect the next draft. After a successful Add to Queue the draft is cleared only while the Preview still is exactly the admitted records (`AppStateV2.clear_admitted_draft`). Explicit NJR submissions (replay, reprocess, video, learning) do not use this path. Replay uses the stored NJR and never reopens the pack.
- Saves that invalidate [V]: an in-app write to a pack the draft uses calls `AppStateV2.pack_file_saved` after the write succeeded. The writers are the Prompt tab save (`PromptWorkspaceState.pack_saved_listener`, wired by `PromptTabFrame`) and the saved-settings writes behind "apply settings to packs" (`ConfigManager.update_pack_config` -> `pack_saved_listener`, wired by `bind_preview_invalidation` in `AppController`). The draft's pack ids are matched to the saved file with the compiler's own `pack_json_path`, so a same-named file in another directory is a different pack. A failed write, an unrelated pack, or an external edit made outside the application does not invalidate (no file watching).
- Unresolved `[[token]]` text (no matching slot) is left in the prompt. The compile path does not reject it, although `docs/Subsystems/Randomizer/Randomizer_Spec_v2.6.md` section 5.3 says it must; enforcing it would change which historical packs compile, so it needs an owner decision [V]. The Matrix tab lists such tokens as warnings and never rewrites text. The pack-editor validator warns about Matrix structure only (`validate_pack_structure`).
- Saved packs [V]: `MatrixConfig.from_mapping`/`to_mapping` keep unknown Matrix and dimension keys, an absent `mode`/`limit` stays absent, and a malformed stored value (non-numeric limit, text `values`, bad seed, non-object dimension) loads without raising and is written back unchanged until the operator edits that field. Loading, inspecting and previewing never save a pack.

Learning's explicit **Prompt Slot Experiment** uses the same Matrix token normalization and
substitution plus structured intent/adaptation/rendering. At Preview it opens one native row,
freezes operator-selected values for every other referenced slot and varies one selected slot
over 2–8 ordered text alternatives. This produces one Learning variant per candidate, never
the Matrix Cartesian product. The row's quality, embeddings, fixed LoRAs and negative ownership
remain intact, and the PromptPack is never rewritten. Run consumes frozen prompts even after
the source file changes or disappears. Ordinary Learning still freezes its first canonical
Matrix vector; ordinary PromptPack expansion remains unchanged. See Learning section 3.11.

### 5.2 Config-level randomization

- `RandomizationPlanV2` and `generate_run_config_variants` (`src/randomizer/randomizer_engine_v2.py`) enumerate override combinations (model, vae, sampler, scheduler, cfg, steps, batch size), shuffle with `random.Random(rng_seed)`, cap at `max_variants`, and apply `RandomizationSeedMode` (`none`, `fixed`, `per_variant`). `JobBuilderV2` passes `rng_seed=None` from every production caller [V], so when a plan has more combinations than `max_variants` the surviving subset is not reproducible. The engine's determinism guarantee holds only when a caller supplies a seed.
- The PromptPack builder builds a plan with every choice list empty (`_build_randomizer_plan`), reading top-level `randomization_enabled`, `max_variants` and `seed` of the merged config. That yields one combination, so for packs "randomization" only affects the seed mode; real fan-out for packs comes from Matrix and `loop_count` [V].
- Config sweeps (`ConfigVariantPlanV2`, `ConfigVariant`, dot-path overrides such as `txt2img.cfg_scale`) are accepted by `JobBuilderV2.build_jobs` and recorded in provenance (`config_variant_label`, `config_variant_index`, `config_variant_overrides`). The only producer is `PipelineController._build_normalized_jobs_from_state` from `app_state.config_sweep_enabled`/`config_sweep_variants`; `PromptPackNormalizedJobBuilder` never passes a plan, so sweeps do not apply to PromptPack jobs [V]. That path also drops any exception (`JobBuilderV2 failed to build jobs`) into an empty preview.
- `src/utils/randomizer.py` (`PromptRandomizer`, wildcard and S/R rules) and `src/pipeline/randomizer_v2.py` are reached from the GUI randomizer adapter, not from `PromptPackNormalizedJobBuilder` [V]. The spec's wildcard and S/R claims describe that older layer, not the PromptPack compile path.

### 5.3 Packs × models batch (N5)

The **Packs × Models…** button on the Pipeline tab's PromptPack card opens `src/gui/batch_builder_dialog.py`. There the
owner picks several packs and several checkpoints, sets ADetailer and upscale, and names the batch. Plan, counting
and Queue live in `src/controller/app_controller_services/pack_model_batch_service.py` (work package
`docs/work_packages/N5_batch_builder.md`).

- **Compiling.** One cell is one pack compiled for one checkpoint by a batch-owned `PromptPackNormalizedJobBuilder`,
  built off the Tk thread. Each cell starts from the Pipeline tab's working settings, captured like Add to Job. Then
  the checkpoint (`with_model`) and the batch's stage choices are applied, and each model's compile policy still
  applies.
- **Settings per model (one rule, `pack_model_batch_settings.decide_settings`).** A model that is not ordinary SDXL
  (another family, or a Lightning, Turbo, Hyper, DMD or LCM file) gets its saved recipe, else the settings StableNew
  holds for it (its exact profile, or the sourced recipe of its family): sampler, scheduler, steps, CFG, size and VAE.
  Neither the Pipeline tab's settings, the pack's saved settings, the override checkbox nor a variation seed reaches
  it. A model with neither is left out and named. Ordinary SDXL gets the Pipeline tab's settings when override is
  ticked; else its saved recipe (also over the pack's settings) when **Use saved recipes for SDXL models** is ticked
  and one exists; else what Add to Job would use. The same rule applies to a batch of one model. A *saved recipe* is
  the generation profile the picker would apply (`GenerationProfileService.plan_for_model`)
  [V: `tests/controller/test_pack_model_batch_recipes_n5.py`].
- **Counting.** Jobs and images are counted from the compiled records. Images per NJR is `images_per_prompt`, since
  `loop_count` is already one NJR per run [V]. A cell that cannot compile is listed with its reason, and the rest
  still queue. A Klein checkpoint that needs a LoRA selection review is one example: the batch has no selection
  review.
- **Warnings and time.** N1 warnings are collected once across the batch. The ETA is the Queue's
  `DurationStatsService` estimate. A job with no similar past run adds nothing; the summary says so.
- **Queueing.** Queue stamps `provenance.metadata.batch` (`stablenew.batch.v1`: `batch_id`, `name`, the cell's pack
  and model with the N12 `model_key` the recipe it used, its settings' source and values, `settings`, `cells`, `jobs`) and makes one `_submit_normalized_jobs` call, which sorts by
  model, freezes the warnings and calls `JobService.submit_njrs` (all or none). `batch_identity` reads the stamp
  back from a record or a stored snapshot [V: `tests/controller/test_pack_model_batch_n5.py`].

## 6. Reference evidence: saved settings, missing assets, LoRA selection

### 6.1 Saved-settings quality

`tools/promptpack_quality_census.py` is an offline, read-only census of PromptPacks and saved presets, run against raw JSON before any default-merge hides a problem. It reports alias contradictions (`model`/`model_name`/`sd_model`, `pipeline.<stage>_enabled` vs `<stage>.enabled`, hires flags, and so on, reusing `src/pipeline/config_normalizer.py`), asset-reference resolution against `AssetRegistry` (`resolved_unique`, `ambiguous_same_name`, `missing_file_backed_asset`, `offline_unverified`) and family compatibility against the selected checkpoint. It writes only to the paths given with `--out`, `--summary-out` and an audit-owned `--asset-cache`. Tests: `tests/tools/test_promptpack_quality_census.py`.

The one repair that came from it is persistence-level: `synchronize_adetailer_enablement` (`src/utils/config.py`) makes `pipeline.adetailer_enabled` (precedence), `adetailer.enabled` and `adetailer.adetailer_enabled` agree whenever a pack config is saved (`ConfigManager.save_pack_config`). Runtime stage admission already ORs the representations.

### 6.2 Missing-asset reference triage

`tools/missing_asset_reference_triage.py` (`scan`, with `validate_decision` / `validate_batch`) maps each aggregated `missing_file_backed_asset` finding to the exact raw JSON occurrences, attaches same-kind candidates from `AssetRegistry`, and emits a decisions template whose every item defaults to `leave_unresolved` (other actions: `replace_reference`, `remove_reference`, `clear_optional_reference`). It never writes to a pack or preset. Tests: `tests/tools/test_missing_asset_reference_triage.py`.

Reconciliation was executed once, under explicit owner approval, with a temporary utility that was deliberately not kept. No code path in the repository writes reconciled values into pack sources. Any future bulk repair of real packs is a new, separately authorized, backed-up and reversible operation, not a reuse of this tool. The one-time outcome (checkpoint names recorded as LoRAs removed, literal `"None"` refiner placeholders cleared, an unidentified LoRA left untouched) is in `PR-PACK-130`.

### 6.3 Klein LoRA selection (exact Klein target only)

`src/prompting/pack_lora_selection.py` (contract `klein_lora_selection/1`) applies only when the target policy has an explicit one-LoRA Klein-4B compatibility rule (`applies`). Zero verified-compatible LoRAs: none selected. One: selected at its authored weight. Two or more: one batch operator review before any NJR exists (`SelectionReviewBridge` in `src/controller/prompt_pack_preflight.py`, dialog `src/gui/klein_lora_selection_dialog.py`). Evidence preparation (`prepare_selection_evidence` in `src/prompting/pack_lora_evidence.py`, via `CompileEvidence.prepare_lora_selection`) refreshes only the LoRA roots, off the Tk thread, and refuses the build when roots are unavailable or metadata is unreadable. Uncertainty is `unverified`, never `incompatible`. The backend's refreshing admission and served-file SHA check stay final. Learning keeps its own gate and does not enter this policy.

## 7. OpenPose slot declaration

A slot may carry `controlnet_openpose`, the `openpose.v1` declaration defined only in `src/conditioning/openpose.py` (`SLOT_FIELD`, `parse_declaration`, `declaration_problems`, `declaration_enabled`). It is structural conditioning input, never prompt text, and names a library image by relative identity, never bytes. In this subsystem:

- `prompt_pack_rows` copies the raw declaration into `PackRow.conditioning` with its slot, so Matrix variants and row selection keep it; TXT/TSV have no field for it.
- `PromptPackModel` / `PromptSlot.openpose` keep the value verbatim (a malformed value is preserved and reported, never dropped).
- The builder calls `OpenPoseCompiler` once per build session (`_freeze_conditioning`), which owns target gating, image verification and the job-owned snapshot. Target rules, dispatch and wire behavior are in `IMAGE_PIPELINE.md` section 3.1.
- The editor reports declaration problems and target blocks in Validate (`validate_pack_structure`, `assess_pack_readiness`).

The alternative optional `controlnet_units` slot field (`controlnet.v1`) contains `units`, an ordered list of at most two
`controlnet-unit.v1` declarations. Each carries `modality` (`openpose`, `canny`, `depth`) and the same independently authored
asset/model/strength/guidance/control/resize settings as the legacy unit; `preprocessor` must be `None`. It cannot coexist
with `controlnet_openpose`. Existing OpenPose declarations are never rewritten or migrated. `PromptSlot.controlnet_units`,
`PackRow.controlnet_units` and workspace clone/save/load preserve the raw value and expose malformed input for correction.
The ordered-unit panel is a guided editor (purpose buttons, reference-map browser, model guidance, Advanced settings; see `IMAGE_PIPELINE.md` section 3.1). It refreshes local resources off Tk when first shown, never substitutes a missing model/reference, writes a unit only on an actual operator change (focus changes, selection and Refresh never dirty the pack), and refuses a non-numeric or out-of-range entry instead of storing it. A map can also be created on request from a reference image (`IMAGE_PIPELINE.md` section 3.1): Save & Use writes it to the library and sets only the unit's library-relative `asset`, so a PromptPack never stores image bytes or provenance. It does not migrate a legacy `controlnet_openpose` value; replacing one is an explicit confirmed action, and the legacy picker will not start a second declaration beside units. Native JSON
retains units; flattened TXT/TSV export is lossy and warns. Learning and Model Comparison refuse enabled units.
The compiler adapter freezes every enabled unit before any NJR is constructed, preserving order, settings and input SHA-256
in one frozen envelope. Target and dispatch rules live in `IMAGE_PIPELINE.md` section 3.1. Preview and queue still use the
existing NJRs; replay carries the envelope unchanged and verifies each snapshot. No second compiler or queue is introduced.

## 8. Global prompt user state

Saved Global Positive and Global Negative text is per-user state, not repository content. Text lives in `<GlobalPrompts>/global_positive.txt` and `global_negative.txt`; the enabled flags stay in the per-user `settings.json` through `ConfigManager`. `resolve_global_prompt_dir` (`src/prompting/global_prompt_paths.py`, pure) resolves: explicit argument, `STABLENEW_GLOBAL_PROMPT_DIR`, then `%LOCALAPPDATA%\StableNew\GlobalPrompts` or the XDG equivalent. `ConfigManager` (`get_/save_global_positive_prompt`, `..._negative_prompt`, `save_global_*_state`) is the only persistence API; the directory is created on first write. Code defaults: `DEFAULT_GLOBAL_POSITIVE_PROMPT` (empty) and `DEFAULT_GLOBAL_NEGATIVE_PROMPT` in `src/utils/config.py`.

Freezing: the controller reads the editable policy at compile time (`overlay_current_policy` in `src/controller/global_prompt_policy_service.py`, reading the sidebar, falling back to saved values) and writes it into each entry's config through `apply_global_prompt_policy` (`src/pipeline/global_prompt_policy.py`): `global_positive_prompt`, `global_negative_prompt`, the stage `apply_global_*` flags and `global_prompt_policy_source = "frozen_njr"`. Execution consumes the frozen values (`has_frozen_global_prompt_policy`); the executor falls back to the stored files only for NJRs without a complete frozen policy, labeled `legacy_runtime_fallback` (`Pipeline._global_prompt_terms`) [V]. The pack builder also marks a config `legacy_runtime_fallback` when it lacks the frozen policy. The global negative is a structured intent component (`PackPromptIntent.global_negative`) so adaptation can omit it with the rest of an unsupported negative channel.

## 9. The PromptPack editor and Prompt tab

- Tab: `PromptTabFrame` in `src/gui/views/prompt_tab_frame_v2.py`, built by `src/gui/panels_v2/layout_manager_v2.py` and `src/gui/main_window_v2.py`. State: `PromptWorkspaceState` (`src/gui/prompt_workspace_state.py`: current pack, dirty flag, current slot). Model: `PromptPackModel`, `PromptSlot`, `MatrixConfig`, `MatrixSlot` (`src/gui/models/prompt_pack_model.py`), which persist only through `save_prompt_pack_document` and drop empty padding slots on save (default 10 slots on a new pack). **Unsaved edits are guarded** [V]: New and Load (button or double-click, one handler, `_on_load_selected_pack`) ask "Discard unsaved changes…?" when the working pack is dirty, also on a reload. Declining changes nothing; accepting loads once; a missing selection or unreadable pack never replaces the working pack. List selection alone never loads. There is no autosave, and closing the application is not guarded (`tests/gui_v2/test_prompt_load_guard_ux850.py`).
- **Words for a Model** (`src/gui/views/model_section_editor_dialog.py`) edits one family's `model_sections` per row on a copy; only Save writes (`save_current_pack`).
- Editing pages: Prompts keeps positive/negative text separate from Template, LoRAs, Embeddings, Conditioning and Matrix. Long authoring pages and right-hand options scroll through the shared `ScrollableFrame`; switching pages preserves the current slot. Optimizer option tooltips explain compile-time effects and logging; Anchor Boost is labelled inactive because its current implementation has no effect. Reachability and exact-job artifact display: `docs/Subsystems/GUI/PR-GUI-REACHABILITY-250_Reachable_Editing.md`.
- Pack list and add-to-draft: `PromptPackAdapterV2` and `PromptPackListManager` feed the sidebar; selected packs enter the Job Draft as `PackJobEntry` (`PipelineController`/`AppController`). The saved-pack-list dropdown reads `state/custom_pack_lists.json`; nothing in the application writes that file, so the dropdown is empty (and disabled, with a caption saying so) unless the file is authored by hand [V]. **Configuration ownership** (`view_contracts/config_source_contract.py` words it, `settings_actions_presenter.py` decides): *Load Pack Settings* and *Load into Working Settings* / *Load Stage Settings Only* of a Generation Preset (a saved recipe in `presets/`) replace the working stage settings and write nothing (a load over edits made since the last load asks first; no `.default_preset` is set); *Apply to PromptPack* and *Apply to Selected PromptPack(s)* are the only actions that write pack settings, always confirm, name the targets, run each pack as its own atomic write through `apply_settings_to_packs`, and report every success and failure (there is no cross-file transaction, so a partial result is stated as partial); *Overwrite Preset* confirms and saving never accepts the application's own files (`settings`, `last_settings`, `pack_overrides`) or path-like names as a preset. Temporary job overrides are the unsaved working state (and the "Override pack configs" choice) and reach no file. The Preview panel's *Show effective settings* is read-only, built by `gui_v2/effective_settings.py` from the compiled preview NJRs only (never the draft), redacts LoRA names in hidden-content mode, lists compiler-reported adjustments, and says per-field origin is not recorded.
- Projection, not authority. The Base Generation model-policy projection reaches the tab through `on_model_projection`; `project_prompt_target` (`src/prompting/prompt_compatibility.py`) produces advisories and `PromptTargetPresenter` (`src/gui/prompt_target_presenter.py`) applies them as labels and control availability only. Disabling the optimizer or embedding controls for a model leaves stored values untouched. The explicit "Adapt" preview (`PromptAdaptationDialog`, `src/gui_v2/prompt_adaptation_preview.py`) is read-only and never dirties or saves the pack.
- Validate reports structure and target readiness as two separate answers from the in-memory pack (`PromptWorkspaceState.pack_for_validation`, `assess_pack_readiness`, `validate_pack_structure` in `src/prompting/pack_target_readiness.py`). It is pure and states its own limit: execution readiness is only confirmed by Preview, because the compiler also applies Pipeline-tab stages, Override-pack-configs and saved settings. Do not rebuild that configuration inside the editor; that would be a second compile authority.
- Hidden-content mode redacts prompt text and asset names in the tab and in the Klein review dialog (`ContentVisibilityResolver`).
- The existing LoRA picker opens a local visual browser with name search, four-item pages, lazy local previews,
  keyword sources, family evidence, compatibility advisories and selected strengths. Browsing and Refresh use tracked
  workers and Tk dispatch; discovery failure is visible and retains choices/weights as unverified. Missing saved LoRAs
  remain in the authored controls. Browser selection updates those same controls and the current workspace slot; only
  an explicit save persists the PromptPack. Visibility changes immediately redact names/tooltips/annotations, close
  keyword dialogs and invalidate pending preview results. No download, replacement preview or asset/cache write occurs.
  The browser never edits an NJR or submits work; Preview and Add to Queue retain their existing compiler and JobService
  boundaries, and a family match is never physical qualification of a checkpoint–LoRA pairing.
- Guided authoring (GUI-540). The Template page shows catalog labels (`Label — Category`) and the catalog description, while the pack stores only the stable `template_id`; a saved id the catalog lacks stays listed as "not in catalog" and its variables are kept. Choosing a template is a deliberate working-state edit: fields the operator already filled are kept and only empty fields receive the catalog's example, marked "example" until edited. Loading a pack, switching slots or refreshing the editor never applies examples. The preview shows the authored prompt (what the operator wrote, before any model adaptation) built by `compose_prompt_text`, plus what the template and the freeform text each contribute; it is redacted under hidden-content mode. Presentation lives in `src/gui_v2/prompt_template_view.py`; no second renderer exists.
- Selected LoRA evidence. Each selected LoRA shows its availability (verified local asset reference, missing, unverified or ambiguous), the existing `project_adapter` compatibility vocabulary, and trigger words with their source (Civitai info, text or README sidecar) from the existing detector. Missing, unreadable and absent metadata are reported as such ("No trigger-word metadata available..."), nothing is guessed from names or previews, and the metadata is never described as required. "Insert Trigger Words" appends the words to the current slot's positive text (existing text untouched; words already present or owned by the applied Style Consistency trigger are skipped), marks the pack modified and neither saves nor queues. Projection: `src/gui_v2/lora_authoring_view.py`; the picker refreshes it when discovery finishes and when the model target changes, and never edits saved LoRAs or strengths.
- Style Consistency selector. The catalog (`data/style_loras.json`) lists styles; it does not prove a weight is installed. The primary selector offers styles whose LoRA the picker's tracked discovery found (or whose explicit `file_path` exists); catalog examples and unavailable styles appear only under "Show examples and unavailable styles", labelled as such, and a saved style is always listed with its state. A saved style that is unavailable, unverified or missing from the catalog is kept untouched and explained; nothing is substituted or cleared by loading, refreshing, a target change or an unrelated edit. The status names the style, availability, strength, the catalog trigger phrase (added automatically during prompt resolution; do not paste it) and warnings, and a family match is not checkpoint-pair qualification. Classification is `classify_style_availability` (`src/training/style_lora_manager.py`) over already-gathered inventory and never scans; the existing resolution path (`StyleLoRAManager.resolve_selection`) remains the authority for applying a style. Projection: `src/gui_v2/style_consistency_view.py`.
- The Prompt tab never calls a backend, the queue or a runner.

## 10. Out-of-box state (audit G5)

A fresh install has zero PromptPacks, because the resolver never reads the repository `packs/` directory [V]. Status of the audit's evidence [V unless marked]:

- `packs/` tracks 68 files, all legacy `.txt` or `.json.bak` except `packs/README.md`, which still describes stage-aligned presets and is stale. None is reachable by the application.
- `presets/` tracks legacy preset JSON (no longer read by any code path, and never deleted by it) plus `presets/.default_preset`; `ConfigManager.presets_dir` defaults to the working-directory-relative `presets`. The mutable app files (`settings.json`, `last_settings.json`, `pack_overrides.json`) are per-user, outside the checkout (`resolve_settings_dir`, `src/utils/settings_storage.py`; `STABLENEW_SETTINGS_DIR` overrides; `docs/work_packages/SETTINGS-OUT_per_user_settings.md`). The tracked-state rule is `docs/runbooks/TRACKED_RUNTIME_STATE_HYGIENE_v2.6.md`.
- `src/config/app_config.py` defines `STABLENEW_WEBUI_ROOT = "C:\\Users\\rob\\stable-diffusion-webui"`, a machine-specific default; other readers use the `STABLENEW_WEBUI_ROOT` environment variable.
- `README.md` still reads "Project state: MVP recovery"; there is no user guide.
- Planned fix: roadmap package P5-6 (starter packs seeded when the directory is empty, presets moved to user data, one asset-root resolver) [A]. Until it lands, seed packs by writing versioned JSON through `save_prompt_pack_document` or by `import_prompt_pack` from a TXT file; do not point code at the repository `packs/` directory.

## 11. Invariants that must not be broken

1. Canonical path only. The Prompt tab and controllers capture intent and render projections; they never build backend payloads, call a runner, or compile a second way. Preview records are the submitted records.
2. A PromptPack is authored once and is never mutated or copied by compile. Adaptation changes the NJR, never the pack. The NJR is immutable; replay never re-adapts, re-expands Matrix or reopens the pack.
3. JSON is the only runtime format. Every write goes through `save_prompt_pack_document` (atomic, versioned). TXT/TSV only through explicit import/export/migration.
4. Prompt content is structured until the last step: structure, adapt, render. No string surgery on prose, no guessing trigger ownership, no deletion on unverified evidence.
5. All evidence and operator decisions finish before the first NJR exists; cancel or a stale source admits nothing.
6. Compile-time evidence reads the persisted registry snapshot only (no scan or network), except the explicit background Klein selection preparation. The editor and presenters never scan, hash or write.
7. Frozen manifests are content-free: no prompt text, asset names or image bytes.
8. The editor's view of a model is advisory; the compiler and the backend are final.
9. Matrix and randomization happen at compile time only, never at run time.
10. Tests must not contact a WebUI, model or GPU. Tools in `tools/` that touch real packs are read-only unless a separately authorized, backed-up operation says otherwise.

## 12. How to test

Run focused tests first; the required gate is `python tools/ci/run_pr_gate.py`.

| Area | Tests | Hermetic seam |
|---|---|---|
| Storage, migration, user paths, OpenPose slot | `tests/promptpacks/` | `tmp_path` pack dirs; `resolve_prompt_pack_dir(environ=..., system_name=..., home_dir=...)` |
| Parser and TXT rows | `tests/pipeline/test_prompt_pack_parser.py` | Strings |
| Builder, intent, adaptation, NJR invariants, Klein selection, OpenPose compile, global policy | `tests/pipeline/test_prompt_pack_job_builder.py`, `test_pack_prompt_intent_140.py`, `test_prompt_pack_adaptation_140.py`, `test_klein_pack_selection_143.py`, `test_openpose_compile_210.py`, `test_global_prompt_policy.py`, `test_njr_prompt_pack_invariants.py` | Inject `model_family_lookup` and `lora_resolver` into `PromptPackNormalizedJobBuilder` (no registry); `tests/helpers/njr_factory.py` |
| Adaptation engine and compatibility | `tests/image_backends/test_prompt_adaptation_130c.py`, `test_prompt_adaptation_140.py`, `test_prompt_compatibility_130b.py`, `test_operation_compatibility_158.py` | Pure policies |
| Randomizer engine and prompt randomizer | `tests/randomizer/`, `tests/utils/test_prompt_randomizer.py`, `test_randomizer_matrix_prompt_modes.py` | Seeded RNG |
| Global prompt state and config | `tests/utils/test_global_prompt_paths.py`, `test_config_manager_global_prompts.py`, `tests/controller/test_global_prompt_flags.py` | Temp dirs |
| Preview and submission wiring | `tests/controller/test_pack_draft_to_normalized_preview_v2.py`, `test_pack_selection_preflight_143.py`, `test_prompt_pack_preview_v2.py` | Stub controllers |
| Matrix plan, compile parity, persistence, editor, Preview-to-queue equality | `tests/pipeline/test_matrix_expansion_plan_560.py`, `tests/pipeline/test_prompt_pack_matrix_560.py`, `tests/gui_v2/test_matrix_persistence_560.py`, `tests/gui_v2/test_matrix_editor_560.py`, `tests/gui_v2/test_matrix_preview_display_560.py`, `tests/controller/test_matrix_preview_admission_560.py`, `test_preview_admission_lifecycle_560.py`, `test_admission_fence_560.py`, `test_pack_save_invalidation_560.py` | Explicit `sample_seed`; `Harness` (real compiler + `AppStateV2` + `JobService` over a temp SQLite repository) |
| Prompt tab and editor | `tests/gui_v2/test_pack_editor_readiness_158.py`, `test_prompt_target_130b.py`, `test_pack_lora_dialog_143.py`, `test_prompt_tab_openpose_210.py`, `test_prompt_pack_model_matrix.py`, `test_prompt_load_guard_ux850.py` | Isolated `tk_root` fixture; hidden-identity cases |
| Census and triage tools | `tests/tools/test_promptpack_quality_census.py`, `test_missing_asset_reference_triage.py` | Synthetic pack/preset trees |

For a new refusal, assert the error and that no NJR was produced. For adaptation, assert the manifest codes, not prompt text.

## 13. Known debt and traps

- Single compile core [V]: `NormalizedJobRecord` is assembled only by `njr_compiler.py` (audit C2, plan P4-2; `tests/system/test_njr_construction_guard.py` fails on a new constructor), but the planners still run different subsets of the shared steps. Anything added to PromptPack compile must be checked against `JobBuilderV2`, `ReprocessJobBuilder`, `cli_njr_builder.py` and `src/learning/model_comparison.py`. The audit also notes the pack builder builds jobs twice: since P4-2E each record is constructed once, by `njr_compiler.compile_njr` from an `EFFECTIVE` draft, and the generic route assembles `RAW` drafts through the same core. The compile policy runs once per prepared prompt and its result is projected onto each record's flat payload (section 3.1 step 6, P4-2G) [V].
- Builder size [V]: `src/pipeline/prompt_pack_job_builder.py` is 1.3k lines; family names (Klein, Z-Image) are branched inside it (audit C1, 25 mentions [A]). Add model-specific rules in `src/image_backends/`.
- Silent skips [V]: a missing pack file, an unloadable `preset_data`, or an entry without `pack_id` is logged and skipped; `get_preview_jobs_for_request` converts any builder exception into an empty list (and may fall back to the generic state builder, which stamps `SourceKind.CLI`, audit C2 [A]). An empty Preview can mean a failed compile; read the log.
- Row index [V]: `_selected_pack_row` indexes the list returned by `prompt_pack_rows` (empty slots dropped) and clamps an out-of-range index to the last row without warning. GUI saves drop empty slots, so persisted `index` equals list position there; a hand-edited pack with an empty slot does not. `prompt_pack_row_by_index` uses the persisted index and is not the compiler's lookup.
- Matrix: unseeded `random` stays non-reproducible by design (set `matrix.sample_seed`); `fanout` equals `sequential`; unresolved `[[token]]` is not rejected (section 5.1). `matrix_mode` on the NJR is the pack's mode when a Matrix expanded, otherwise the legacy `randomization.matrix.mode`. Three separate `MATRIX_TOKEN_RE` patterns exist (`prompt_pack_parser.py` is narrow and unused for substitution; `resolution_layer.py` and `src/utils/randomizer.py` allow hyphen and space) [V].
- Randomization: unseeded variant shuffle, empty choice lists for packs, no config sweep for packs (section 5.2). The Randomizer spec (`Randomizer_Spec_v2.6.md`) states determinism and token rejection guarantees the PromptPack path does not meet; trust the code.
- Config writes [V]: `ConfigManager.save_pack_config`, `save_pack_overrides` and `save_settings` publish atomically (`src/utils/atomic_io.py`); a pack save no longer fabricates a pack or truncates on failure. Applying settings is only reachable from the Pipeline tab and `AppController` (`pack_settings_apply_service.py`).
- Layering [A/V]: `src/promptpacks/storage.py` imports `src.pipeline.prompt_pack_parser` and `src.utils.prompt_templates`; `src/utils/prompt_pack_utils.py` imports `src.promptpacks`; `src/controller/prompt_pack_preflight.py` imports a GUI dialog inside a function (audit C1/C6).
- The older Prompt tab `src/gui/views/prompt_tab_frame.py` and `src/gui/prompt_pack_panel_v2.py` were deleted as unreferenced (P3-1). The live tab is `prompt_tab_frame_v2.py`. `src/pipeline/randomizer_v2.py` and `src/pipeline/variant_planner.py` serve the GUI randomizer adapter, not the pack compile.
- Stale text [V]: `packs/README.md` (describes presets), the README "MVP recovery" line, and `src/pipeline/prompt_pack_parser.py` has no module docstring.
- Learning compiles through `resolve_pack_intent` / `resolve_from_pack` and its own gate; changing `PackPromptIntent` or render order changes Learning's frozen prompts (a 1,088-case equivalence grid exists for the wrapper [A]).

## 14. Adding or changing PromptPack behavior today

- New slot or pack field: add it to `PromptSlot`/`PromptPackModel.load_from_file` and `save_to_file` (preserve unknown keys), `prompt_pack_rows` and `PackRow` if the compiler needs it, `_rows_to_slots`/`_render_*` for interchange (state in a docstring that it is lossy), and the Prompt tab. Do not bump `CURRENT_PROMPTPACK_SCHEMA_VERSION` for an additive optional field; if a bump is unavoidable, add the upgrade path in `load_prompt_pack_document` and `migrate_legacy_pairs` first.
- New compile-time behavior: add it as a step inside `PromptPackNormalizedJobBuilder` that finishes before NJR construction and freezes content-free evidence into `NJRProvenance.metadata`. Preserve source-versus-effective config separation. Keep `PackPromptIntent` order and render order unless Learning is updated with it.
- New adaptation rule: change `src/prompting/prompt_adaptation.py` (policy-driven, no model-name conditionals), bump `ADAPTATION_RULESET_VERSION`, update `IMAGE_PIPELINE.md` section 4.4, and extend the 130C/140 tests.
- New Matrix or randomization semantics: change `src/pipeline/matrix_expansion_plan.py` only (the compiler and the Matrix tab consume it), keep the stored `MatrixConfig.mode` values, add any new key to `MatrixConfig.from_mapping`/`to_mapping` so it round-trips, and record content-free evidence in `matrix_expansion` provenance.
- New Prompt-tab availability or advisory: derive it from `ModelPolicy` through `project_prompt_target`; the presenter applies, it does not decide.
- Fixing the out-of-box state: seed through `save_prompt_pack_document` into `resolve_prompt_pack_dir()`; keep tests on temp dirs.
- Always update this file, `STATUS.md` if a supported capability changes, and add tests from section 12.

## 15. Evidence records

Per-PR records stay in their folders as historical evidence. They may describe superseded behavior; the code and this file win.

| Record | Why it matters |
|---|---|
| `docs/Subsystems/PromptPacks/PR-PROMPT-140_Model_Adaptive_PromptPack_Compilation.md` | Structure, adapt, render; compile-safe semantics; the frozen adaptation manifest |
| `docs/Subsystems/PromptPacks/PR-PROMPT-143_Klein_Compatible_LoRA_Selection.md` | Klein LoRA selection contract, batch review, frozen selection evidence |
| `docs/Subsystems/PromptPacks/WP-PACK-AUDIT-100_PromptPack_Saved_Settings_Quality_Census.md` | Census method, alias groups, finding classes |
| `docs/Subsystems/PromptPacks/PR-PACK-110_ADetailer_Stage_Enablement_Persistence_Repair.md` | ADetailer enablement synchronization at the persistence boundary |
| `docs/Subsystems/PromptPacks/PR-PACK-120_Missing_Asset_Reference_Triage.md` | Read-only triage tool and decision vocabulary |
| `docs/Subsystems/PromptPacks/PR-PACK-130_Approved_Missing_Reference_Reconciliation.md` | The one-time owner-approved reconciliation and why no write tool remains |
| `docs/Subsystems/Prompting/PR-DEVEX-PROMPTS-170_Global_Prompt_User_State.md` | Global prompt storage precedence and semantics |
| `docs/Subsystems/Randomizer/Randomizer_Spec_v2.6.md` | Intended randomizer contract (partly aspirational for packs, see section 5) |
| `docs/Subsystems/Image/PR-IMG-130C_Explicit_Model_Aware_Prompt_Adaptation.md` | The adaptation engine's original rules |
| `docs/Subsystems/Image/PR-IMG-130B_Model_Aware_Prompt_Compatibility_UX.md` | Prompt-tab target projection and presenter |
| `docs/Subsystems/Image/PR-IMG-MODELS-158_Cross_Workflow_Model_Compatibility.md` | Editor readiness versus operation compatibility |
| `docs/Subsystems/Image/PR-IMG-CNET-210_SDXL_OpenPose_ControlNet.md` | OpenPose declaration, compile and dispatch end to end |
| `docs/audits/2026-10-16_repo_audit_and_roadmap.md` | Audit C1, C2, C6, G5 and the P4-2 and P5-6 plans referenced above |
