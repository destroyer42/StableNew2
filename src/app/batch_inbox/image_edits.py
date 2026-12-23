"""Plan the ``mask``, ``outpaint`` and ``controlnet`` blocks of an ``image_recipe`` intent (MATRIX-M6).

Each goes through the builder its own surface uses, so the job is the one Review or the Prompt tab would queue:

* ``mask``: ``prepare_mask_edit`` (Review's mask editor), which freezes the source and the mask;
* ``outpaint``: ``prepare_outpaint_edit`` (Review's outpaint editor), which derives the canvas and its mask;
* ``controlnet``: ``compile_units`` (the PromptPack compiler), over a map named by path instead of a library picture.

A bad mask, a canvas the editor refuses, or a ControlNet model of another family raises ``ValueError`` (the batch is
``planning_failed``); a ControlNet model that is not installed is ``model_missing``. Nothing is downloaded.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.app.batch_inbox.reasons import BatchRejected, RejectReason
from src.app.batch_inbox.schema import ControlNetUnit, ImageRecipeIntent
from src.pipeline.job_models_v2 import NormalizedJobRecord

#: ``-> <webui>/models/ControlNet`` or ``None`` when no WebUI folder is set.
ControlNetFolder = Callable[[], Path | None]


def default_controlnet_folder() -> Path | None:
    from src.assets import AssetRegistry

    root = AssetRegistry().webui_root
    return Path(root) / "models" / "ControlNet" if root else None


def plan_edit(
    intent: ImageRecipeIntent, model: str, settings: Mapping[str, Any], seed: int, output_dir: str
) -> NormalizedJobRecord:
    """The masked inpaint or outpaint job of ``intent`` (its source and mask are frozen here)."""

    from src.pipeline.image_edit_inputs import read_source

    sampling = {k: v for k, v in settings.items() if k not in ("width", "height")}
    common: dict[str, Any] = {
        "source_path": intent.source,
        "source_sha256": read_source(intent.source).sha256,
        "fallback_config": {
            "model": model,
            "seed": seed,
            "img2img": {**sampling, "model": model, "seed": seed},
        },
        "baseline": {
            "model": model,
            "negative_prompt": intent.negative_prompt,
            "vae": settings.get("vae"),
        },
        "output_dir": output_dir,
    }
    if intent.mask is not None:
        from src.controller.masked_edit_service import MaskEditSettings, prepare_mask_edit

        mask = intent.mask
        return prepare_mask_edit(
            mask_data=read_source(mask.path).data,
            settings=MaskEditSettings(
                intent.prompt, denoise=mask.denoise, mask_blur=mask.blur, padding=mask.padding
            ),
            **common,
        ).job
    from src.controller.outpaint_edit_service import OutpaintSettings, prepare_outpaint_edit
    from src.pipeline.outpaint_canvas import Extents

    canvas = intent.outpaint
    if canvas is None:
        raise ValueError("the intent names no mask and no outpaint")
    return prepare_outpaint_edit(
        settings=OutpaintSettings(
            intent.prompt,
            Extents(left=canvas.left, right=canvas.right, top=canvas.top, bottom=canvas.bottom),
            denoise=canvas.denoise,
            mask_blur=canvas.blur,
        ),
        **common,
    ).job


def require_controlnet_model(unit: ControlNetUnit, folder: Path | None) -> None:
    """The unit's model is installed, its header proves an SDXL ControlNet (a file that proves nothing is refused too)
    and it is a documented model for the unit's modality: what Forge admission asks later, asked before the queue."""

    from src.assets.controlnet_identity import model_problem
    from src.assets.controlnet_structure import (
        STATUS_SDXL,
        inspect_controlnet_file,
        locate_controlnet_file,
    )

    name = unit.model
    path = locate_controlnet_file(folder, name)
    if path is None:
        raise BatchRejected(
            RejectReason.MODEL_MISSING,
            f"ControlNet model {name} is not installed (or its name fits several files); nothing is downloaded",
        )
    evidence = inspect_controlnet_file(path)
    if evidence.status != STATUS_SDXL:
        raise ValueError(f"ControlNet model {name} is not an SDXL ControlNet: {evidence.detail}")
    problem = model_problem(unit.modality, name, evidence.status)
    if problem:
        raise ValueError(f"{name}: {problem}")


def freeze_unit(
    unit: ControlNetUnit, model: str, snapshot_root: Path | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(controlnet_units config, provenance evidence)`` of one unit, compiled for the checkpoint ``model``.

    The map is frozen in the app's own state folder unless ``snapshot_root`` names another."""

    from src.conditioning.controlnet import UNIT_CONTRACT
    from src.conditioning.openpose import new_declaration
    from src.pipeline.image_edit_inputs import read_source

    picture = read_source(unit.map)
    asset = f"batch_inbox/{picture.sha256[:16]}.{picture.image_format.lower()}"
    declared = {
        **new_declaration(asset, model=unit.model),
        "contract": UNIT_CONTRACT,
        "modality": unit.modality,
        "weight": unit.weight,
        "guidance_start": unit.guidance_start,
        "guidance_end": unit.guidance_end,
    }
    return freeze_declared(
        [declared], {asset: picture}, model, label="image_recipe", snapshot_root=snapshot_root
    )


def freeze_declared(
    units: Sequence[Mapping[str, Any]],
    pictures: Mapping[str, Any],
    model: str,
    *,
    label: str,
    snapshot_root: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """``freeze_unit`` for declared units over ``pictures`` (asset name to ``ValidatedImage``) from no library."""

    from src.conditioning.controlnet import CONTRACT
    from src.pipeline.compile_evidence import CompileEvidence
    from src.pipeline.controlnet_compile import compile_units
    from src.pipeline.openpose_compile import OpenPoseCompiler

    build = OpenPoseCompiler(snapshot_root=snapshot_root).begin()
    for asset, picture in pictures.items():
        build.supply_image(asset, picture)
    compiled = compile_units(
        build,
        {"contract": CONTRACT, "units": [dict(unit) for unit in units]},
        stage_names=("txt2img",),
        label=label,
        model_name=model,
        backend_id=backend_of(model),
        policy_for=CompileEvidence().policy_for,
    )
    if compiled is None:
        raise ValueError("the ControlNet unit compiled to nothing")
    return compiled.frozen.to_config(), {
        **compiled.frozen.evidence(),
        "target": dict(compiled.target),
    }


def backend_of(model: str) -> str:
    """The image backend ``model`` runs on by default."""

    from src.image_backends.image_backend_types import normalize_image_backend_options

    return str(normalize_image_backend_options(None, model_name=model)["image"]["backend_id"])


def with_conditioning(
    record: NormalizedJobRecord, evidence: Mapping[str, Any]
) -> NormalizedJobRecord:
    """``record`` with the ControlNet evidence and warnings where the PromptPack builder puts them."""

    from src.conditioning.controlnet import SLOT_FIELD
    from src.pipeline.policy_warnings import PENDING_WARNINGS_KEY, with_provenance_metadata

    metadata = {
        **dict(record.provenance.metadata or {}),
        "conditioning": {SLOT_FIELD: dict(evidence)},
    }
    warnings = evidence["target"].get("policy_warnings")
    if warnings:
        metadata[PENDING_WARNINGS_KEY] = [
            *(metadata.get(PENDING_WARNINGS_KEY) or ()),
            *warnings,
        ]
    stamped: NormalizedJobRecord = with_provenance_metadata(record, metadata)
    return stamped
