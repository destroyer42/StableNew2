"""Canonical NJR-backed derivation helpers for staged-curation workflows."""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Literal

from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.reprocess_builder import (
    ReprocessEffectiveSettingsPreview,
    ReprocessJobBuilder,
    ReprocessJobPlan,
    ReprocessSourceItem,
)
from src.pipeline.reprocess_config import REWORK_NOTICES_KEY, inherit_recorded_img2img
from src.state.output_routing import OUTPUT_ROUTE_LEARNING

from .curation_manifest import (
    build_review_chunk_lineage_block,
    build_serialized_curation_source_metadata,
)
from .models import (
    CurationCandidate,
    CurationWorkflow,
    FaceTriageProfile,
    SelectionEvent,
)

DerivedStage = Literal["refine", "face_triage", "upscale"]


@dataclass(slots=True)
class CurationSourceSelection:
    candidate: CurationCandidate
    source_item: Any
    selection_event: SelectionEvent
    reprocess_item: ReprocessSourceItem
    face_triage_tier: str = "medium"
    # The picture's own recorded recipe (``extract_reprocess_baseline`` shape, with ``generation``), its pixel size
    # and whether it carries an EXIF rotation. Empty/None for a picture that recorded nothing.
    baseline: dict[str, Any] = field(default_factory=dict)
    source_size: tuple[int, int] | None = None
    source_upright: bool = False


@dataclass(slots=True)
class CurationAdvancementPlan:
    workflow: CurationWorkflow
    target_stage: DerivedStage
    reprocess_plan: ReprocessJobPlan
    selections: list[CurationSourceSelection]
    source_candidate_ids: list[str]
    source_items: list[Any]
    selection_events: list[SelectionEvent]

    @property
    def jobs(self) -> list[NormalizedJobRecord]:
        return list(self.reprocess_plan.jobs)


class CurationWorkflowBuilder:
    """Compile staged-curation selections into canonical reprocess NJRs."""

    DEFAULT_FACE_TRIAGE_PROFILES: dict[str, FaceTriageProfile] = {
        "skip": FaceTriageProfile(
            tier="skip",
            confidence=0.69,
            denoise=0.25,
            steps=8,
            mask_padding=32,
        ),
        "light": FaceTriageProfile(
            tier="light",
            confidence=0.74,
            denoise=0.18,
            steps=6,
            mask_padding=24,
        ),
        "medium": FaceTriageProfile(
            tier="medium",
            confidence=0.69,
            denoise=0.25,
            steps=8,
            mask_padding=32,
        ),
        "heavy": FaceTriageProfile(
            tier="heavy",
            confidence=0.62,
            denoise=0.34,
            steps=12,
            mask_padding=48,
        ),
    }

    _TARGET_TO_STAGE: dict[DerivedStage, list[str]] = {
        "refine": ["img2img"],
        "face_triage": ["adetailer"],
        "upscale": ["upscale"],
    }

    _TARGET_TO_LABEL: dict[DerivedStage, str] = {
        "refine": "Refine",
        "face_triage": "Face Triage",
        "upscale": "Upscale",
    }

    def __init__(self, builder: ReprocessJobBuilder | None = None) -> None:
        self._builder = builder or ReprocessJobBuilder()

    @classmethod
    def get_face_triage_tier_options(cls) -> list[str]:
        return list(cls.DEFAULT_FACE_TRIAGE_PROFILES.keys())

    @classmethod
    def resolve_face_triage_profile(cls, tier: str | None) -> FaceTriageProfile:
        normalized = str(tier or "medium").strip().lower()
        return cls.DEFAULT_FACE_TRIAGE_PROFILES.get(
            normalized, cls.DEFAULT_FACE_TRIAGE_PROFILES["medium"]
        )

    @classmethod
    def apply_learning_output_route(cls, config: dict[str, Any]) -> dict[str, Any]:
        updated = deepcopy(config or {})
        pipeline_cfg = updated.setdefault("pipeline", {})
        if not isinstance(pipeline_cfg, dict):
            pipeline_cfg = {}
            updated["pipeline"] = pipeline_cfg
        pipeline_cfg["output_route"] = OUTPUT_ROUTE_LEARNING
        return updated

    def build_derived_stage_plan(
        self,
        *,
        workflow: CurationWorkflow,
        target_stage: DerivedStage,
        selections: list[CurationSourceSelection],
        fallback_config: dict[str, Any] | None = None,
        output_dir: str = "output",
        stage_patch: dict[str, Any] | None = None,
        samplers: Sequence[str] = (),
    ) -> ReprocessJobPlan:
        """Build the derived NJRs. ``stage_patch`` is the operator's confirmed Apply-to-Derived-Job choices."""
        if not selections:
            return ReprocessJobPlan()

        stages = list(self._TARGET_TO_STAGE[target_stage])
        routed_config = self._routed_fallback(target_stage, fallback_config, stage_patch)
        working_items: list[ReprocessSourceItem] = []
        for selection in selections:
            item = self._build_reprocess_item_for_target(
                target_stage=target_stage,
                selection=selection,
                stage_patch=stage_patch,
                samplers=samplers,
            )
            if item is not None:
                working_items.append(item)

        if not working_items:
            return ReprocessJobPlan()

        return self._builder.build_grouped_reprocess_jobs(
            items=working_items,
            stages=stages,
            fallback_config=routed_config,
            batch_size=1,
            pack_name=f"Curation{self._TARGET_TO_LABEL[target_stage]}",
            source=f"staged_curation_{target_stage}",
            output_dir=output_dir,
            extra_metadata_builder=lambda chunk, _job_output_dir: self._build_chunk_metadata(
                workflow=workflow,
                target_stage=target_stage,
                chunk=chunk,
            ),
        )

    def build_effective_settings_preview(
        self,
        *,
        target_stage: DerivedStage,
        selection: CurationSourceSelection,
        fallback_config: dict[str, Any] | None = None,
        stage_patch: dict[str, Any] | None = None,
        samplers: Sequence[str] = (),
        source_stage: str = "unknown",
    ) -> ReprocessEffectiveSettingsPreview | None:
        """What ``build_derived_stage_plan`` runs for one selection: same item, same fallback, same merge."""
        item = self._build_reprocess_item_for_target(
            target_stage=target_stage,
            selection=selection,
            stage_patch=stage_patch,
            samplers=samplers,
        )
        if item is None:
            return None
        return self._builder.build_effective_settings_preview(
            source_stage=source_stage,
            source_model=item.model,
            source_vae=item.vae,
            stages=list(self._TARGET_TO_STAGE[target_stage]),
            fallback_config=self._routed_fallback(target_stage, fallback_config, stage_patch),
            metadata_config=item.config,
            prompt=str(item.prompt or ""),
            negative_prompt=str(item.negative_prompt or ""),
            prompt_mode="append",
            negative_prompt_mode="append",
            prompt_delta="",
            negative_prompt_delta="",
            source_baseline_label="staged curation source baseline",
            fallback_source_label="target-stage preset",
        )

    def _routed_fallback(
        self,
        target_stage: DerivedStage,
        fallback_config: dict[str, Any] | None,
        stage_patch: dict[str, Any] | None,
    ) -> dict[str, Any]:
        routed = self.apply_learning_output_route(fallback_config or {})
        if (
            stage_patch and target_stage != "refine"
        ):  # Refine lays the patch over the picture's own settings
            stage = self._TARGET_TO_STAGE[target_stage][0]
            block = routed.get(stage)
            routed[stage] = {**(block if isinstance(block, dict) else {}), **stage_patch}
        return routed

    _FLAT_IMG2IMG_KEYS = ("steps", "cfg_scale", "sampler_name", "denoising_strength")

    def _refine_config(
        self,
        config: dict[str, Any],
        metadata: dict[str, Any],
        selection: CurationSourceSelection,
        stage_patch: dict[str, Any] | None,
        samplers: Sequence[str],
    ) -> dict[str, Any]:
        """Refine starts from the picture's recorded img2img settings, then the operator's confirmed choices.

        The helper Review's re-work uses (``inherit_recorded_img2img``) puts the recorded sampler, scheduler, steps,
        CFG and the picture's pixel size above the desktop Pipeline card. A picture that recorded no generation
        settings is left exactly as it was: the card's values apply.
        """
        if selection.baseline.get("generation"):
            config, notices = inherit_recorded_img2img(
                config,
                selection.baseline,
                size=selection.source_size,
                upright=selection.source_upright,
                samplers=samplers,
            )
            if notices:
                metadata[REWORK_NOTICES_KEY] = notices
        if stage_patch:
            block = config.get("img2img")
            config["img2img"] = {**(block if isinstance(block, dict) else {}), **stage_patch}
            for name in self._FLAT_IMG2IMG_KEYS:  # the flat ``img2img_*`` keys outrank the block
                if name in stage_patch:
                    config[f"img2img_{name}"] = stage_patch[name]
        return config

    def _build_reprocess_item_for_target(
        self,
        *,
        target_stage: DerivedStage,
        selection: CurationSourceSelection,
        stage_patch: dict[str, Any] | None = None,
        samplers: Sequence[str] = (),
    ) -> ReprocessSourceItem | None:
        source = selection.reprocess_item
        metadata = deepcopy(source.metadata or {})
        metadata.update(
            build_serialized_curation_source_metadata(
                selection.candidate,
                selection.selection_event,
                source_stage=selection.candidate.stage,
                face_triage_tier=selection.face_triage_tier,
            )
        )
        metadata["curation_source_selection"]["target_stage"] = target_stage
        config = deepcopy(source.config or {})

        if target_stage == "refine":
            config = self._refine_config(config, metadata, selection, stage_patch, samplers)

        if target_stage == "face_triage":
            tier = str(selection.face_triage_tier or "medium").strip().lower()
            if tier == "skip":
                return None
            profile = self.resolve_face_triage_profile(tier)
            ad_cfg = config.setdefault("adetailer", {})
            if not isinstance(ad_cfg, dict):
                ad_cfg = {}
                config["adetailer"] = ad_cfg
            ad_cfg.update(
                {
                    "adetailer_confidence": profile.confidence,
                    "ad_confidence": profile.confidence,
                    "adetailer_denoise": profile.denoise,
                    "ad_denoising_strength": profile.denoise,
                    "adetailer_steps": profile.steps,
                    "ad_steps": profile.steps,
                    "ad_inpaint_only_masked_padding": profile.mask_padding,
                    "adetailer_padding": profile.mask_padding,
                }
            )
            metadata["face_triage_profile"] = profile.to_dict()

        return ReprocessSourceItem(
            input_image_path=source.input_image_path,
            prompt=source.prompt,
            negative_prompt=source.negative_prompt,
            model=source.model,
            vae=source.vae,
            config=config,
            metadata=metadata,
            output_dir=source.output_dir,
            image_edit=source.image_edit,
        )

    def _build_chunk_metadata(
        self,
        *,
        workflow: CurationWorkflow,
        target_stage: DerivedStage,
        chunk: list[ReprocessSourceItem],
    ) -> dict[str, Any]:
        if not chunk:
            return {}
        item = chunk[0]
        payload = build_review_chunk_lineage_block(
            item.metadata,
            target_stage=target_stage,
        )
        derived = payload.setdefault("curation_derived_stage", {})
        derived.setdefault("workflow_id", workflow.workflow_id)
        if item.metadata.get(REWORK_NOTICES_KEY):
            payload[REWORK_NOTICES_KEY] = list(item.metadata[REWORK_NOTICES_KEY])
        return payload
