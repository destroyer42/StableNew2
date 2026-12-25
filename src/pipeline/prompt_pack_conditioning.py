"""OpenPose and ControlNet conditioning of the PromptPack job builder."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from src.contracts import PackJobEntry
from src.image_backends.image_backend_types import normalize_image_backend_options
from src.pipeline.compile_evidence import CompileEvidence
from src.pipeline.config_contract_v26 import derive_backend_options
from src.pipeline.controlnet_compile import compile_units, conditioning_advisories
from src.pipeline.openpose_compile import OpenPoseCompiler
from src.pipeline.policy_warnings import PENDING_WARNINGS_KEY
from src.pipeline.prompt_pack_builder_parts import (
    _mapping_dict,
    _PreparedPrompt,
    _row_declares_conditioning,
)
from src.pipeline.prompt_pack_parser import PackRow


class PromptPackConditioning:
    """Freezes each slot's conditioning before any record exists; a mixin of ``PromptPackNormalizedJobBuilder``."""

    _openpose_compiler: OpenPoseCompiler | None

    if TYPE_CHECKING:

        def _selected_pack_row(self, entry: PackJobEntry) -> PackRow | None: ...
        def _load_pack_rows(self, pack_id: str) -> list[PackRow]: ...
        @staticmethod
        def _selected_model_name(source_config: dict[str, Any]) -> str | None: ...

    def _freeze_conditioning(
        self, prepared: list[_PreparedPrompt], evidence: CompileEvidence
    ) -> None:
        """Verify and freeze every slot's OpenPose conditioning before any NJR exists (one defect aborts the build)."""

        build = None
        for prompt in prepared:
            row = self._selected_pack_row(prompt.entry)
            raw = getattr(row, "conditioning", None) if row is not None else None
            multi = getattr(row, "controlnet_units", None) if row is not None else None
            if raw is not None and multi is not None:
                raise ValueError(
                    "Use either legacy OpenPose or ordered ControlNet units for a slot, not both."
                )
            if raw is None and multi is None:
                continue
            if build is None:
                if self._openpose_compiler is None:
                    self._openpose_compiler = OpenPoseCompiler()
                # A session per build: library images read here are never reused by a later build.
                build = self._openpose_compiler.begin()
            model_name = self._selected_model_name(prompt.source_config)
            backend_id = normalize_image_backend_options(
                derive_backend_options(prompt.config), model_name=model_name
            )["image"]["backend_id"]
            label = (
                f"PromptPack '{prompt.entry.pack_name or prompt.entry.pack_id}' row "
                f"{(prompt.entry.pack_row_index or 0) + 1}"
                + (f" / variant {prompt.matrix_index + 1}" if prompt.matrix_count > 1 else "")
            )
            if multi is not None:
                prompt.conditioning = compile_units(
                    build,
                    multi,
                    stage_names=tuple(stage.stage_type for stage in prompt.stages if stage.enabled),
                    label=label,
                    model_name=model_name,
                    backend_id=str(backend_id),
                    policy_for=evidence.policy_for,
                )
            else:
                prompt.conditioning = build.compile_slot(
                    raw,
                    label=label,
                    model_name=model_name,
                    backend_id=str(backend_id),
                    policy_for=evidence.policy_for,
                )
            if prompt.conditioning is not None:
                self._attach_conditioning_advisories(prompt)

    def _attach_conditioning_advisories(self, prompt: _PreparedPrompt) -> None:
        """CN-UX: add the map-geometry and partial-slot warnings to the slot's pending Preview warnings (never a block)."""

        conditioning = prompt.conditioning
        txt2img = _mapping_dict(prompt.config.get("txt2img"))
        size: tuple[int, int] | None = None
        try:
            size = (int(txt2img.get("width")), int(txt2img.get("height")))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            size = None
        pose_slots: tuple[tuple[int, ...], int] | None = None
        if not isinstance(prompt.entry.row_override, PackRow):
            rows = self._load_pack_rows(prompt.entry.pack_id)
            pose_slots = (
                tuple(
                    index + 1 for index, row in enumerate(rows) if _row_declares_conditioning(row)
                ),
                len(rows),
            )
        warnings = conditioning_advisories(conditioning, target_size=size, pose_slots=pose_slots)
        if warnings and conditioning is not None:
            existing = list(conditioning.target.get(PENDING_WARNINGS_KEY) or ())
            conditioning.target[PENDING_WARNINGS_KEY] = existing + [
                item.as_dict() for item in warnings
            ]
