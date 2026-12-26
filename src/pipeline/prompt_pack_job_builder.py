"""Builder pipeline that converts PromptPack entries into NormalizedJobRecords."""

from __future__ import annotations

import copy
import logging
from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from src.conditioning.controlnet import SLOT_FIELD as CONTROLNET_SLOT_FIELD
from src.conditioning.controlnet import FrozenControlNet
from src.conditioning.openpose import SLOT_FIELD as OPENPOSE_SLOT_FIELD
from src.contracts import PackJobEntry
from src.image_backends.comfy_zimage_profile import zimage_comfy_global_positive
from src.image_backends.forge_klein_lora import LoraResolver
from src.image_backends.forge_klein_profile import klein_selected
from src.image_backends.forge_zimage_profile import zimage_selected
from src.image_backends.image_backend_types import normalize_image_backend_options
from src.image_backends.model_policy import (
    FamilyLookup,
    compile_model_policy,
    normalize_profile_owned_values,
)
from src.pipeline import adetailer_character_lora, config_contract_v26
from src.pipeline.adetailer_profiles import compile_adetailer
from src.pipeline.batch_extras_fit import ExtrasFit
from src.pipeline.compile_evidence import CompileEvidence
from src.pipeline.config_contract_v26 import (
    canonicalize_intent_config,
    extract_adaptive_refinement_intent,
    extract_secondary_motion_intent,
)
from src.pipeline.engine_words import build_for_engine, restore_negative, words_policy
from src.pipeline.exact_profile_effective_config import prepare_effective_config
from src.pipeline.global_negative_record import record_global_negative, with_global_negative
from src.pipeline.global_prompt_policy import has_frozen_global_prompt_policy
from src.pipeline.hires_steps_limit import swap_unsupported_values
from src.pipeline.job_builder_v2 import JobBuilderV2, config_mapping, stage_prompt_info
from src.pipeline.job_models_v2 import (
    BatchSettings,
    ImageWorkloadSpec,
    LoRATag,
    NJRProvenance,
    NormalizedJobRecord,
    OutputPlan,
    PackUsageInfo,
    SourceDescriptor,
    SourceKind,
    WorkloadKind,
)
from src.pipeline.klein_face_pass import pack_backend_options
from src.pipeline.matrix_expansion_plan import (
    SEVERITY_WARNING,
    MatrixExpansionPlan,
    matrix_randomizer_limit_hint,
    plan_matrix_expansion,
)
from src.pipeline.njr_compiler import (
    CompileCheck,
    NjrDraft,
    PolicyState,
    compile_njr,
)
from src.pipeline.openpose_compile import OpenPoseCompiler
from src.pipeline.pack_actor_groups import extract_actor_groups
from src.pipeline.policy_warnings import PENDING_WARNINGS_KEY
from src.pipeline.prompt_pack_builder_parts import (
    _align_adetailer_enablement,
    _mapping_dict,
    _PreparedPrompt,
    note_recipe_values,
)
from src.pipeline.prompt_pack_conditioning import PromptPackConditioning
from src.pipeline.prompt_pack_parser import PackRow
from src.pipeline.prompt_pack_record_payload import PromptPackRecordPayload
from src.pipeline.prompt_pack_source_cache import PromptPackSourceCache
from src.pipeline.prompt_pack_stage_chain import PromptPackStageChain
from src.pipeline.recipe_extras import RecipeExtrasLookup, add_to_entry, after_adaptation
from src.pipeline.resolution_layer import (
    PackPromptIntent,
    UnifiedConfigResolver,
    UnifiedPromptResolver,
    adapt_pack_intent,
    compose_global_positive,
)
from src.pipeline.setting_sources import SourceCollector
from src.prompting.pack_lora_selection import (
    SELECTION_METADATA_KEY,
    KleinLoraAssessment,
    KleinSelectionError,
    SelectionChoice,
    applies,
    assess_target_loras,
)
from src.prompting.prompt_adaptation import (
    EFFECT_REWRITTEN,
    OP_PROFILE_VALUE_NORMALIZED,
    SCOPE_CONFIG,
    AdaptationOperation,
)
from src.promptpacks.model_sections import (
    apply_row_section,
    document_has_sections,
    merge_settings,
    model_settings_for,
)
from src.randomizer import RandomizationPlanV2, RandomizationSeedMode
from src.training.lora_manager import LoRAManager
from src.training.style_lora_manager import StyleLoRAManager
from src.utils.config import ConfigManager
from src.utils.embedding_prompt_utils import render_embedding_invocation

_logger = logging.getLogger(__name__)

#: Version of the adaptation manifest frozen into ``NJRProvenance.metadata['prompt_adaptation']``.
PROMPT_ADAPTATION_CONTRACT = "prompt_adaptation/1"


class PromptPackNormalizedJobBuilder(
    PromptPackSourceCache,
    PromptPackStageChain,
    PromptPackRecordPayload,
    PromptPackConditioning,
):
    """Orchestrates prompt pack → job construction pipeline."""

    def __init__(
        self,
        *,
        config_manager: ConfigManager,
        job_builder: JobBuilderV2,
        prompt_resolver: UnifiedPromptResolver | None = None,
        config_resolver: UnifiedConfigResolver | None = None,
        packs_dir: Path | str | None = None,
        lora_manager: LoRAManager | None = None,
        style_lora_manager: StyleLoRAManager | None = None,
        model_family_lookup: FamilyLookup | None = None,
        lora_resolver: LoraResolver | None = None,
        lora_selection_policy: bool = False,
        selection_review: Any = None,
        openpose_compiler: OpenPoseCompiler | None = None,
    ) -> None:
        self._openpose_compiler = openpose_compiler
        self._config_manager = config_manager
        self._job_builder = job_builder
        self._prompt_resolver = prompt_resolver or UnifiedPromptResolver()
        self._config_resolver = config_resolver or UnifiedConfigResolver()
        self._packs_dir = Path(packs_dir) if packs_dir is not None else config_manager.packs_dir
        self._lora_manager = lora_manager
        self._style_lora_manager = style_lora_manager
        self._model_family_lookup = model_family_lookup
        self._lora_resolver = lora_resolver
        self._lora_selection_policy = lora_selection_policy
        self._recipe_extras: RecipeExtrasLookup | None = None
        self._selection_review = selection_review
        self._extras_fit: ExtrasFit | None = None
        self._setting_sources: SourceCollector | None = None
        self._pack_rows_cache: dict[tuple[Any, ...], list[PackRow]] = {}
        self._pack_metadata_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
        self._pack_config_cache: dict[tuple[Any, ...], dict[str, Any] | None] = {}
        self._resolved_config_cache: dict[tuple[Any, ...], dict[str, Any]] = {}

    def build_jobs(
        self,
        entries: Iterable[PackJobEntry],
        *,
        recipe_extras: RecipeExtrasLookup | None = None,
        extras_fit: ExtrasFit | None = None,
        setting_sources: SourceCollector | None = None,
    ) -> list[NormalizedJobRecord]:
        """Compile the entries; ``extras_fit`` leaves out what a model cannot use, ``recipe_extras`` adds its recipe's."""

        self._recipe_extras, self._extras_fit = recipe_extras, extras_fit
        self._setting_sources = setting_sources
        # Convert to list to avoid consuming iterator and to enable length check
        entries_list = copy.deepcopy(list(entries))
        review = self._selection_review
        if hasattr(review, "begin"):
            review = review.begin(entries_list)
        _logger.info(
            f"[PromptPackNormalizedJobBuilder] build_jobs() called with {len(entries_list)} entries"
        )
        records: list[NormalizedJobRecord] = []
        prepared: list[_PreparedPrompt] = []
        entry_count = 0
        # One bounded, read-only evidence context for the whole build: every Matrix variant and LoRA reuses it.
        evidence = CompileEvidence(
            family_lookup=self._model_family_lookup, lora_resolver=self._lora_resolver
        )
        for entry in entries_list:
            entry_count += 1
            if not entry.pack_id:
                _logger.warning("Pack entry missing pack_id, skipping")
                continue

            # Expand entry by matrix combinations from pack JSON
            expanded_entries, matrix_plan, matrix_indexes = self._expand_entry_with_plan(entry)
            _logger.info(
                f"[PromptPackNormalizedJobBuilder] Entry {entry_count} ({entry.pack_id}) expanded to {len(expanded_entries)} variant(s)"
            )

            for matrix_variant_index, expanded_entry in enumerate(expanded_entries):
                prompt = self._prepare_entry(
                    expanded_entry,
                    matrix_variant_index=matrix_variant_index,
                    matrix_variant_count=len(expanded_entries),
                    evidence=evidence,
                )
                if prompt is not None:
                    if matrix_plan is not None and matrix_plan.expands:
                        prompt.matrix_expansion = matrix_plan.provenance(
                            matrix_variant_index, matrix_indexes[matrix_variant_index]
                        )
                        if expanded_entry.matrix_override is not None:
                            # Run-only values are in no saved pack, so the record has to carry them.
                            prompt.matrix_expansion["run_only"] = True
                            prompt.matrix_expansion["slots"] = [
                                {"name": item.name, "values": [str(value) for value in item.values]}
                                for item in matrix_plan.dimensions
                            ]
                    prepared.append(prompt)

        self._freeze_conditioning(prepared, evidence)

        assessments: list[KleinLoraAssessment] = []
        targets: list[_PreparedPrompt] = []
        if self._lora_selection_policy:
            for prompt in prepared:
                # The same rules its words are written with: the engine's and the face pass's profile count here too.
                policy, _twin = words_policy(
                    evidence,
                    self._selected_model_name(prompt.source_config),
                    prompt.source_config,
                    prompt.intent.loras,
                )
                if applies(policy):
                    if hasattr(review, "validate"):
                        review.validate()
                    if prompt.intent.loras:
                        if not assessments and hasattr(review, "notify"):
                            review.notify(
                                "Preparing exact PromptPack LoRA evidence in the background..."
                            )
                        evidence.prepare_lora_selection(
                            cancelled=getattr(review, "cancelled", None)
                        )
                    assessments.append(
                        assess_target_loras(
                            policy,
                            prompt.intent.loras,
                            evidence.lora_evidence,
                            label=f"{prompt.entry.pack_name or prompt.entry.pack_id} / row {prompt.entry.pack_row_index or 0} / variant {prompt.matrix_index + 1}",
                        )
                    )
                    targets.append(prompt)
        choices = [SelectionChoice("auto") for _ in assessments]
        if any(item.requires_choice for item in assessments):
            if review is None:
                raise KleinSelectionError(
                    "Multiple verified Klein LoRAs require batch operator selection before admission"
                )
            choices = review(assessments)
            if choices is None:
                raise KleinSelectionError("Klein LoRA selection cancelled; no jobs admitted")
        if len(choices) != len(assessments):
            raise KleinSelectionError("Incomplete batch Klein LoRA decisions; no jobs admitted")
        for prompt, assessment, choice in zip(targets, assessments, choices, strict=True):
            prompt.selection = assessment.choose(choice)
        if assessments and hasattr(review, "validate"):
            review.validate()
        # All evidence and operator decisions are complete before the first NJR exists.
        for prompt in prepared:
            model = self._selected_model_name(prompt.source_config)
            records.extend(build_for_engine(self._build_jobs_for_entry, prompt, evidence, model))

        if assessments and hasattr(review, "validate"):
            review.validate()

        _logger.info(f"[PromptPackNormalizedJobBuilder] Total NJRs generated: {len(records)}")
        return records

    def _expand_entry_by_matrix(self, entry: PackJobEntry) -> list[PackJobEntry]:
        """Expand one entry into one entry per selected Matrix combination (see ``matrix_expansion_plan``).

        A disabled Matrix, or one with no dimension that has both a name and values, returns ``[entry]``.
        """
        return self._expand_entry_with_plan(entry)[0]

    def _expand_entry_with_plan(
        self, entry: PackJobEntry
    ) -> tuple[list[PackJobEntry], MatrixExpansionPlan | None, tuple[int, ...]]:
        """Expanded entries plus the plan and the Cartesian position behind each one."""
        matrix = entry.matrix_override
        if matrix is None:
            pack_path = self._resolve_pack_json_path(entry.pack_id)
            if not pack_path:
                _logger.debug(
                    f"[Matrix Expansion] No pack path found for {entry.pack_id}, skipping expansion"
                )
                return [entry], None, ()
            metadata = self._load_pack_metadata_cached(pack_path)
            if not metadata:
                _logger.debug(
                    f"[Matrix Expansion] No JSON metadata for {entry.pack_id}, skipping expansion"
                )
                return [entry], None, ()
            pack_data = metadata.get("pack_data", {})
            matrix = pack_data.get("matrix", {}) if isinstance(pack_data, Mapping) else {}
        plan = plan_matrix_expansion(
            matrix,
            randomizer_limit=matrix_randomizer_limit_hint(
                entry.randomizer_metadata, entry.config_snapshot
            ),
        )
        for issue in plan.issues:
            if issue.severity == SEVERITY_WARNING:
                _logger.warning("[Matrix Expansion] %s: %s", entry.pack_id, issue.message)
        if not plan.expands:
            _logger.debug(
                f"[Matrix Expansion] No matrix slots in {entry.pack_id}, skipping expansion"
            )
            return [entry], plan, ()

        indexes = plan.selected_indexes()
        if plan.truncated:
            _logger.info(
                "[Matrix Expansion] %s: %s of %s combinations selected (limit %s from %s)",
                entry.pack_id,
                plan.selected_count,
                plan.theoretical_count,
                plan.effective_limit,
                plan.limit_source,
            )
        names = plan.dimension_names()
        bare = replace(entry, pack_version=None, learning_metadata=None)
        expanded_entries = [
            replace(
                bare, matrix_slot_values=dict(zip(names, plan.combination_at(index), strict=True))
            )
            for index in indexes
        ]
        return expanded_entries, plan, indexes

    def _prepare_entry(
        self,
        entry: PackJobEntry,
        *,
        matrix_variant_index: int = 0,
        matrix_variant_count: int = 1,
        evidence: CompileEvidence | None = None,
    ) -> _PreparedPrompt | None:
        evidence = evidence or CompileEvidence(
            family_lookup=self._model_family_lookup, lora_resolver=self._lora_resolver
        )
        pack_config = self._load_pack_config(entry.pack_id)

        # BUGFIX: Allow learning experiments without pack config if config_snapshot is provided
        if pack_config is None:
            # Check if this is a learning experiment with full config_snapshot
            if entry.config_snapshot and entry.pack_id.startswith("learning_"):
                # Use config_snapshot as pack_config for learning experiments
                pack_config = {}  # Empty pack_config, will use runtime_params from config_snapshot
            else:
                _logger.error("Missing config for pack '%s', skipping entry", entry.pack_id)
                return None

        runtime_params = dict(entry.config_snapshot or {})
        resolved_cache_key = (
            entry.pack_id,
            self._pack_source_fingerprint(entry.pack_id),
            self._runtime_params_cache_key(runtime_params),
            self._application_defaults_key(),
        )
        cached_resolved = self._resolved_config_cache.get(resolved_cache_key)
        if cached_resolved is None:
            cached_resolved = copy.deepcopy(
                self._config_manager.resolve_config(
                    pack_overrides=pack_config, runtime_params=runtime_params
                )
            )
            self._resolved_config_cache[resolved_cache_key] = copy.deepcopy(cached_resolved)
        # PMF-3: a pack with model sections compiles the chosen family's part. A pack without any records nothing new.
        section_family = self._section_family(entry, cached_resolved, evidence)
        family_settings = self._family_settings(entry, section_family)
        if family_settings:
            family_key = (*resolved_cache_key, ("model_settings", section_family))
            family_resolved = self._resolved_config_cache.get(family_key)
            if family_resolved is None:
                family_resolved = copy.deepcopy(
                    self._config_manager.resolve_config(
                        pack_overrides=merge_settings(pack_config, family_settings),
                        runtime_params=runtime_params,
                    )
                )
                self._resolved_config_cache[family_key] = copy.deepcopy(family_resolved)
            cached_resolved = family_resolved
        # Source intent (what the operator configured) stays separate from the effective executable config: the model
        # compile policy normalizes values (negative, global terms, optimizer) that the adaptation manifest must still see.
        source_config = copy.deepcopy(cached_resolved)
        executable_config = copy.deepcopy(cached_resolved)
        global_positive, global_positive_enabled = zimage_comfy_global_positive(
            source_config, self._source_global_positive
        )
        normalizations: list[dict[str, Any]] = []
        if zimage_selected(source_config):
            # Values the profile owns change in the *executable* configuration only; the source keeps the operator's.
            global_positive, global_positive_enabled = self._source_global_positive(source_config)
            normalize_profile_owned_values(executable_config, normalizations)
            for section in (executable_config, executable_config.get("txt2img", {})):
                # Positive execution text is rendered from structured intent later.
                section.pop("prompt", None)
            executable_config.setdefault("pipeline", {})
        else:
            # What a ComfyUI graph cannot draw of a variation seed goes off with a notice.
            swap_unsupported_values(executable_config, normalizations)
        # The one model compile-policy evaluation of this prompt (nested shape). Its flat projection, per record, is
        # applied in ``_build_jobs_for_entry``; the policy does not run again.
        asked = copy.deepcopy(executable_config)
        policy = compile_model_policy(executable_config)
        merged_config = policy.project_nested()
        note_recipe_values(asked, merged_config, normalizations, composed=bool(global_positive))
        stage_flags = self._normalize_stage_flags(
            merged_config.get("pipeline", {}),
            entry.stage_flags or {},
            adetailer_section=merged_config.get("adetailer"),
        )
        _align_adetailer_enablement(merged_config, stage_flags["adetailer"])
        model = self._selected_model_name(source_config)
        if self._extras_fit and (fit := self._extras_fit.for_model(model)):
            global_positive = fit.fit_outside_intent(
                global_positive,
                (source_config, merged_config),
                positive_on=global_positive_enabled,
                face_pass=stage_flags["adetailer"],
                policy=evidence.policy_for_job(model, source_config),
                evidence=evidence.lora_evidence,
            )

        stage_chain = self._build_stage_chain(merged_config, stage_flags)
        resolved_actors = self._resolve_entry_actors(entry, merged_config)
        resolved_style_lora = self._resolve_style_lora(merged_config)
        record_metadata = self._build_record_metadata(
            merged_config, resolved_actors, resolved_style_lora, bool(entry.matrix_slot_values)
        )
        pack_row, row_parts = self._section_row(entry, section_family)
        intent = self._resolve_source_intent(
            entry,
            source_config,
            merged_config,
            resolved_actors,
            resolved_style_lora,
            pack_row=pack_row,
        )
        if self._extras_fit and (fit := self._extras_fit.for_model(model)):  # before recipe adds
            target = evidence.policy_for_job(model, source_config)
            intent = fit.apply(intent, target, evidence.lora_evidence)
        intent = add_to_entry(
            self._recipe_extras,
            entry.pack_id,
            self._selected_model_name(source_config),
            intent,
            record_metadata,
            lambda: self._source_global_positive(source_config),
        )
        if section_family and (row_parts or family_settings):
            # Which section was used, never its words; the effective words are already the record's prompt.
            record_metadata["pack_model_section"] = {
                "family": section_family,
                "row_parts": list(row_parts),
                "settings": bool(family_settings),
            }
        return _PreparedPrompt(
            entry,
            matrix_variant_index,
            matrix_variant_count,
            source_config,
            merged_config,
            stage_chain,
            record_metadata,
            resolved_style_lora,
            intent,
            policy,
            pack_config.get("version"),
            global_positive=global_positive,
            global_positive_enabled=global_positive_enabled,
            normalizations=tuple(normalizations),
        )

    def _source_global_positive(self, source_config: dict[str, Any]) -> tuple[str, bool]:
        """The stored global positive terms and enablement exactly as the executor would have read them."""

        pipeline = _mapping_dict(source_config.get("pipeline"))
        frozen = has_frozen_global_prompt_policy(source_config)
        text = (
            str(source_config.get("global_positive_prompt") or "")
            if frozen
            else str(self._config_manager.get_global_positive_prompt() or "")
        )
        return text.strip(), bool(pipeline.get("apply_global_positive_txt2img", not frozen))

    def _build_jobs_for_entry(
        self,
        entry: PackJobEntry,
        *,
        matrix_variant_index: int = 0,
        matrix_variant_count: int = 1,
        evidence: CompileEvidence | None = None,
        prepared: _PreparedPrompt | None = None,
    ) -> list[NormalizedJobRecord]:
        evidence = evidence or CompileEvidence(
            family_lookup=self._model_family_lookup, lora_resolver=self._lora_resolver
        )
        prepared = prepared or self._prepare_entry(
            entry,
            matrix_variant_index=matrix_variant_index,
            matrix_variant_count=matrix_variant_count,
            evidence=evidence,
        )
        if prepared is None:
            return []
        merged_config, record_metadata, resolved_style_lora = (
            prepared.config,
            prepared.metadata,
            prepared.style,
        )
        stage_chain = prepared.stages
        matrix_variant_index, matrix_variant_count = prepared.matrix_index, prepared.matrix_count
        randomizer_metadata = entry.randomizer_metadata or {}
        pack_config = {"version": prepared.revision}
        model = self._selected_model_name(prepared.source_config)
        policy, twin = words_policy(evidence, model, prepared.source_config, prepared.intent.loras)
        adapted = adapt_pack_intent(
            prepared.intent,
            policy,
            lora_resolver=evidence.lora_evidence,
            optimizer_enabled=self._optimizer_enabled(prepared.source_config),
            # Without a LoRA the empty choice was judged for `model`, not for its ComfyUI twin.
            lora_selection=None if twin and not prepared.intent.loras else prepared.selection,
            global_positive=prepared.global_positive,
            apply_global_positive=prepared.global_positive_enabled,
        )
        if self._extras_fit and (fit := self._extras_fit.for_model(model)):
            fit.note_adapted(prepared.intent, adapted.intent, adapted.plan.operations)
        record_metadata = after_adaptation(record_metadata, adapted.intent)
        prompt_resolution, adaptation_plan = (
            self._prompt_resolver.render_intent(adapted.intent),
            adapted.plan,
        )
        if adapted.global_positive:
            prompt_resolution = compose_global_positive(prompt_resolution, adapted.global_positive)
        if prepared.normalizations:
            adaptation_plan = replace(
                adaptation_plan,
                changed=True,
                operations=(
                    *adaptation_plan.operations,
                    *(
                        AdaptationOperation(
                            OP_PROFILE_VALUE_NORMALIZED, SCOPE_CONFIG, EFFECT_REWRITTEN, change
                        )
                        for change in prepared.normalizations
                    ),
                ),
            )
        if prepared.selection is not None:
            # Source actor/style metadata is evidence, never effective LoRA participation.
            record_metadata = copy.deepcopy(record_metadata)
            record_metadata[SELECTION_METADATA_KEY] = prepared.selection.to_dict()
            from src.pipeline.resolution_layer import pack_prompt_intent_to_dict

            record_metadata["source_prompt_intent"] = pack_prompt_intent_to_dict(prepared.intent)
            if "actors" in record_metadata:
                record_metadata["source_actors"] = record_metadata.pop("actors")
            if resolved_style_lora and not any(
                lora.kind == "style" for lora in adapted.intent.loras
            ):
                resolved_style_lora = {**resolved_style_lora, "applied": False}
                record_metadata["style_lora"] = resolved_style_lora
        # Frozen, content-free adaptation evidence; the effective prompt/embeddings/LoRAs it describes are already in the NJR.
        provenance_metadata = copy.deepcopy(record_metadata)
        provenance_metadata["prompt_adaptation"] = {
            "contract": PROMPT_ADAPTATION_CONTRACT,
            **adaptation_plan.to_diagnostics(),
        }
        merged_config, adetailer_decision = compile_adetailer(
            merged_config, prompt_resolution.positive
        )
        if adetailer_decision:
            stage_chain = self._build_stage_chain(
                merged_config, {stage.stage_type: stage.enabled for stage in stage_chain}
            )
            provenance_metadata["adetailer_mode"] = adetailer_decision
        face_section = merged_config.get("adetailer")
        if (
            isinstance(face_section, dict)
            and adetailer_character_lora.keep_character_lora(face_section)
            and any(stage.stage_type == "adetailer" and stage.enabled for stage in stage_chain)
        ):
            # LORA-ID-08: the face pass keeps the character LoRA; recorded so a result can be read back.
            provenance_metadata[adetailer_character_lora.PROVENANCE_KEY] = True
        global_words = record_global_negative(
            provenance_metadata, policy, adapted.intent, prompt_resolution, entry
        )
        if prepared.matrix_expansion is not None:
            provenance_metadata["matrix_expansion"] = copy.deepcopy(prepared.matrix_expansion)
        config_for_builder = self._build_config_payload(
            entry,
            merged_config,
            prompt_resolution,
            stage_chain,
            record_metadata,
            resolved_style_lora,
        )
        if prepared.conditioning is not None:
            # Structured conditioning is frozen next to the other execution settings (never prompt text, never bytes).
            field = (
                CONTROLNET_SLOT_FIELD
                if isinstance(prepared.conditioning.frozen, FrozenControlNet)
                else OPENPOSE_SLOT_FIELD
            )
            config_for_builder[field] = prepared.conditioning.frozen.to_config()
            provenance_metadata["conditioning"] = {
                field: {
                    **prepared.conditioning.frozen.evidence(),
                    "target": dict(prepared.conditioning.target),
                }
            }
            if prepared.conditioning.target.get(
                "policy_warnings"
            ):  # N1b: shown at Preview, accepted on Queue
                provenance_metadata[PENDING_WARNINGS_KEY] = list(
                    prepared.conditioning.target["policy_warnings"]
                )

        randomizer_plan = self._build_randomizer_plan(entry, merged_config)
        batch_settings = self._build_batch_settings(merged_config)

        # Output: just the directory, filenames are handled by runner
        pipeline_section = merged_config.get("pipeline", {})
        base_output_dir = pipeline_section.get("output_dir", "output")

        # The shared expansion (randomizer variants, seed mode, batch runs); each item becomes one record.
        expansion = self._job_builder.plan_expansion(
            base_config=config_for_builder,
            randomization_plan=randomizer_plan,
            batch_settings=batch_settings,
        )

        aesthetic_section = merged_config.get("aesthetic", {})
        matrix_section = merged_config.get("randomization", {}).get("matrix", {})
        pack_path = self._resolve_pack_json_path(entry.pack_id)

        drafts: list[NjrDraft] = []
        for item in expansion:
            # The flat payload this record carries: its effective configuration, then the prompt's one policy result
            # projected onto it. ``_build_config_payload`` omits the profile's backend options, the txt2img section
            # and some profile keys; the projection restores them in ``workload.config``. No second policy application.
            effective = prepare_effective_config(config_mapping(item.config)).config
            kept = effective if twin else {}  # the words the engine that runs takes
            record_config = restore_negative(prepared.policy.project_flat(effective), kept)
            prompt_info = with_global_negative(stage_prompt_info(record_config), global_words)
            # The expansion numbers variants within one Matrix variant; combine them with the Matrix position.
            inner_variant_total = max(1, int(item.variant_total))
            final_variant_total = max(1, matrix_variant_count) * inner_variant_total
            final_variant_index = (
                max(0, matrix_variant_index) * inner_variant_total + item.variant_index
            )
            positive_embeddings = tuple(
                render_embedding_invocation(name, weight)
                for name, weight in prompt_resolution.positive_embeddings
            )
            negative_embeddings = tuple(
                render_embedding_invocation(name, weight)
                for name, weight in prompt_resolution.negative_embeddings
            )
            lora_tags = tuple(
                LoRATag(name=name, weight=weight) for name, weight in prompt_resolution.lora_tags
            )
            intent_payload = {
                "run_mode": "queue",
                "source": str(entry.learning_metadata.get("submission_source"))
                if isinstance(entry.learning_metadata, dict)
                and entry.learning_metadata.get("submission_source")
                else "add_to_queue",
                "prompt_source": "pack",
                "prompt_pack_id": entry.pack_id,
                "adaptive_refinement": extract_adaptive_refinement_intent(
                    entry.config_snapshot or merged_config
                ),
                "secondary_motion": extract_secondary_motion_intent(
                    entry.config_snapshot or merged_config
                ),
            }
            plan_origin = _mapping_dict(record_metadata.get("plan_origin"))
            story_plan = _mapping_dict(record_metadata.get("story_plan"))
            if plan_origin:
                intent_payload["plan_origin"] = copy.deepcopy(plan_origin)
            if story_plan:
                intent_payload["story_plan"] = copy.deepcopy(story_plan)
            drafts.append(
                NjrDraft(
                    job_id=self._job_builder.mint_job_id(),
                    workload_kind=WorkloadKind.IMAGE,
                    source=SourceDescriptor(
                        kind=SourceKind.PROMPT_PACK,
                        id=entry.pack_id,
                        revision=pack_config.get("version"),
                        display_name=entry.pack_name or entry.pack_id,
                        row_index=entry.pack_row_index or 0,
                    ),
                    workload=ImageWorkloadSpec(
                        positive_prompt=prompt_resolution.positive,
                        negative_prompt=prompt_resolution.negative,
                        config=record_config,
                        images_per_prompt=int(pipeline_section.get("images_per_prompt", 1)),
                        loop_type=pipeline_section.get("loop_type", "pipeline"),
                        loop_count=int(pipeline_section.get("loop_count", 1) or 1),
                        variant_mode=(
                            pipeline_section.get("variant_mode", "standard") or "standard"
                        ),
                        intent_config=canonicalize_intent_config(intent_payload),
                        backend_options=normalize_image_backend_options(
                            pack_backend_options(record_config),
                            model_name=str(_mapping_dict(record_config).get("model") or "") or None,
                            compiled_options=record_config.get("backend_options"),
                        ),
                        metadata=copy.deepcopy(record_metadata),
                    ),
                    stages=tuple(copy.deepcopy(stage_chain)),
                    output_plan=OutputPlan(
                        base_output_dir=base_output_dir,
                        filename_template="{seed}",
                    ),
                    provenance=NJRProvenance(
                        seed=item.seed,
                        variant_index=final_variant_index,
                        variant_total=final_variant_total,
                        batch_index=item.batch_index,
                        batch_total=item.batch_total,
                        randomizer_summary={
                            "enabled": bool(
                                randomizer_metadata.get("enabled")
                                or merged_config.get("randomization", {}).get("enabled")
                            ),
                            "max_variants": randomizer_plan.max_variants,
                            "seed_mode": (
                                randomizer_plan.seed_mode.value
                                if randomizer_plan.seed_mode
                                else None
                            ),
                            "base_seed": randomizer_plan.base_seed,
                        },
                        matrix_slot_values=dict(entry.matrix_slot_values or {}),
                        matrix_mode=(prepared.matrix_expansion or {}).get("mode")
                        or matrix_section.get("mode"),
                        matrix_prompt_mode=matrix_section.get("prompt_mode"),
                        matrix_name=matrix_section.get("name"),
                        config_variant_label=item.config_variant.label,
                        config_variant_index=item.config_variant.index,
                        config_variant_overrides=item.config_variant.overrides.copy(),
                        positive_embeddings=positive_embeddings,
                        negative_embeddings=negative_embeddings,
                        lora_tags=lora_tags,
                        pack_usage=(
                            PackUsageInfo(
                                pack_name=entry.pack_name or entry.pack_id,
                                pack_path=str(pack_path) if pack_path else None,
                                prompt_index=entry.pack_row_index or 0,
                            ),
                        ),
                        txt2img_prompt_info=prompt_info,
                        aesthetic_enabled=bool(aesthetic_section.get("enabled")),
                        aesthetic_weight=aesthetic_section.get("weight"),
                        aesthetic_text=aesthetic_section.get("text"),
                        aesthetic_embedding=aesthetic_section.get("embedding"),
                        metadata=copy.deepcopy(provenance_metadata),
                    ),
                    # Everything above was prepared by this planner in its own order; the core assembles the record
                    # and runs the exact-profile check once.
                    policy_state=PolicyState.EFFECTIVE,
                    checks=(CompileCheck.PROFILE_NJR,),
                    engine_unnamed=True,  # a pack names no picture engine (``derive_backend_options``)
                    # What the pack and settings stated, so a sampling lock reports what it replaced or dropped.
                    requested_config={
                        **prepared.source_config,
                        "negative_prompt": prepared.intent.pack_negative
                        or " ".join(name for name, _weight in prepared.intent.negative_embeddings)
                        or entry.negative_prompt_text
                        or prepared.source_config.get("negative_prompt"),
                    },
                )
            )
        records = [compile_njr(draft) for draft in drafts]
        if self._setting_sources is not None:
            has_file = self._resolve_pack_json_path(entry.pack_id) is not None
            saved = self._load_pack_config(entry.pack_id) if has_file else None
            folder = self._config_manager.get_setting("output_dir")
            self._setting_sources.add(entry.setting_sources, drafts, records, saved, folder, policy)
        return records

    def _resolve_source_intent(
        self,
        entry: PackJobEntry,
        source_config: dict[str, Any],
        config: dict[str, Any],
        resolved_actors: list[dict[str, Any]] | None,
        resolved_style_lora: dict[str, Any] | None,
        *,
        pack_row: PackRow | None = None,
    ) -> PackPromptIntent:
        """Freeze structured authored intent before target adaptation and operator review.

        ``config`` is the effective (model-compile-policy) config; it receives the legacy global-prompt flag exactly as before.
        """

        if pack_row is None:
            pack_row = self._selected_pack_row(entry)
        if pack_row is None:
            pack_row = PackRow(
                embeddings=(),
                quality_line=entry.prompt_text or "",
                subject_template=entry.prompt_text or "",
                lora_tags=(),
                negative_embeddings=(),
                negative_phrases=(entry.negative_prompt_text or "",),
            )
        matrix_values = entry.matrix_slot_values or {}
        pipeline_section = source_config.get("pipeline", {})
        negative_prompt = source_config.get("txt2img", {}).get("negative_prompt", "")
        apply_global = pipeline_section.get("apply_global_negative_txt2img", True)
        global_negative = (
            str(source_config.get("global_negative_prompt") or "")
            if has_frozen_global_prompt_policy(source_config)
            else self._config_manager.get_global_negative_prompt()
        )
        if not has_frozen_global_prompt_policy(config):
            config["global_prompt_policy_source"] = "legacy_runtime_fallback"
        intent = self._prompt_resolver.resolve_intent(
            pack_row=pack_row,
            matrix_slot_values=matrix_values,
            actor_resolutions=resolved_actors,
            style_lora=resolved_style_lora,
            pack_negative=negative_prompt,
            global_negative=global_negative,
            apply_global_negative=bool(apply_global),
        )
        return intent

    def _section_family(
        self, entry: PackJobEntry, resolved: dict[str, Any], evidence: CompileEvidence
    ) -> str | None:
        """The chosen model's family when the pack has model sections; ``None`` for a pack without any (no lookup)."""

        path = self._resolve_pack_json_path(entry.pack_id)
        if path is None or not document_has_sections(self._load_pack_metadata_cached(path)):
            return None
        return evidence.policy_for(self._selected_model_name(resolved)).family or None

    def _family_settings(self, entry: PackJobEntry, family: str | None) -> dict[str, Any] | None:
        if not family:
            return None
        path = self._resolve_pack_json_path(entry.pack_id)
        return model_settings_for(self._load_pack_metadata_cached(path), family) if path else None

    def _section_row(
        self, entry: PackJobEntry, family: str | None
    ) -> tuple[PackRow | None, tuple[str, ...]]:
        """The persisted row with ``family``'s section applied. Words typed for one run (``row_override``) win."""

        row = self._selected_pack_row(entry)
        if row is None or not family or isinstance(entry.row_override, PackRow):
            return row, ()
        return apply_row_section(row, family)

    def _selected_pack_row(self, entry: PackJobEntry) -> PackRow | None:
        """The structured row this entry compiles (the persisted row index, clamped to the last row), if any.

        A run-only row (``row_override``, PHONE-CONTROL P3) is compiled instead of the persisted one.
        """

        if isinstance(entry.row_override, PackRow):
            return entry.row_override
        pack_rows = self._load_pack_rows(entry.pack_id)
        if not pack_rows:
            return None
        row_index = entry.pack_row_index or 0
        if row_index >= len(pack_rows):
            row_index = len(pack_rows) - 1
        return pack_rows[row_index]

    @staticmethod
    def _selected_model_name(source_config: dict[str, Any]) -> str | None:
        """The checkpoint the work targets: the qualified Klein selection if any, else the txt2img model."""

        txt2img = _mapping_dict(source_config.get("txt2img"))
        if zimage_selected(source_config):
            for container in (txt2img, source_config):
                for key in ("model", "model_name", "sd_model_checkpoint", "base_model"):
                    value = str(container.get(key) or "").strip()
                    if value and zimage_selected({"txt2img": {"model": value}}):
                        return value
        if klein_selected(source_config):
            for container in (txt2img, source_config):
                for key in ("model", "model_name", "sd_model_checkpoint", "base_model"):
                    value = str(container.get(key) or "").strip()
                    if value and klein_selected({"txt2img": {"model": value}}):
                        return value
        return str(txt2img.get("model") or source_config.get("model") or "").strip() or None

    @staticmethod
    def _optimizer_enabled(source_config: dict[str, Any]) -> bool:
        txt2img = _mapping_dict(source_config.get("txt2img"))
        optimizer = _mapping_dict(source_config.get("prompt_optimizer"))
        stage_optimizer = _mapping_dict(txt2img.get("prompt_optimizer"))
        return bool(optimizer.get("enabled", stage_optimizer.get("enabled", False)))

    def _resolve_style_lora(self, merged_config: dict[str, Any]) -> dict[str, Any] | None:
        raw_style_lora = merged_config.get("style_lora")
        if not isinstance(raw_style_lora, Mapping):
            return None
        try:
            normalized = config_contract_v26.validate_style_lora_execution_config(
                {"style_lora": raw_style_lora}
            )
            style_payload = _mapping_dict(normalized.get("style_lora"))
        except ValueError as exc:
            return {
                "style_id": str(
                    raw_style_lora.get("style_id") or raw_style_lora.get("name") or ""
                ).strip(),
                "applied": False,
                "available": False,
                "warning": str(exc),
            }
        if not style_payload or not bool(style_payload.get("enabled", True)):
            return None
        if self._style_lora_manager is None:
            self._style_lora_manager = StyleLoRAManager()
        base_model = (
            str(
                _mapping_dict(merged_config.get("txt2img")).get("model")
                or merged_config.get("model")
                or ""
            ).strip()
            or None
        )
        resolved = self._style_lora_manager.resolve_selection(style_payload, base_model=base_model)
        if resolved is None:
            return None
        resolved_payload = resolved.to_dict()
        if not resolved_payload.get("applied") and resolved_payload.get("warning"):
            _logger.warning("[PromptPackNormalizedJobBuilder] %s", resolved_payload["warning"])
        return resolved_payload

    def _resolve_entry_actors(
        self,
        entry: PackJobEntry,
        merged_config: dict[str, Any],
    ) -> list[dict[str, Any]]:
        actor_items: list[Any] = []
        for payload in (entry.config_snapshot, merged_config):
            for group in extract_actor_groups(payload):
                actor_items.extend(list(group or []))
        if not actor_items:
            return []
        if self._lora_manager is None:
            self._lora_manager = LoRAManager()
        return cast(list[dict[str, Any]], list(self._lora_manager.resolve_actors(actor_items)))

    def _build_batch_settings(self, merged_config: dict[str, Any]) -> BatchSettings:
        pipeline_section = merged_config.get("pipeline", {})
        batch_size = int(pipeline_section.get("images_per_prompt", 1) or 1)
        batch_runs = int(pipeline_section.get("loop_count", 1) or 1)
        return BatchSettings(batch_size=batch_size, batch_runs=batch_runs)

    def _build_randomizer_plan(
        self, entry: PackJobEntry, merged_config: dict[str, Any]
    ) -> RandomizationPlanV2:
        """Build a randomization plan from entry metadata and config."""
        # Check if randomization is enabled in the config
        randomization_enabled = merged_config.get("randomization_enabled", False)
        if not randomization_enabled:
            return RandomizationPlanV2(enabled=False, max_variants=1)

        # Extract randomization parameters from config
        max_variants = merged_config.get("max_variants", 1)
        base_seed = merged_config.get("seed")

        # Determine seed mode
        seed_mode = RandomizationSeedMode.NONE
        if base_seed is not None:
            seed_mode = RandomizationSeedMode.PER_VARIANT

        return RandomizationPlanV2(
            enabled=True,
            max_variants=max_variants,
            seed_mode=seed_mode,
            base_seed=base_seed,
            model_choices=[],
            sampler_choices=[],
            scheduler_choices=[],
        )
