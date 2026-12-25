"""Read-only adapter over the app's own registries (the only module here that imports ``src``).

It reads the image model policies and exact profiles and the video workflow registry.  It never builds a backend,
never opens a job database and never reads a model folder.
"""

from __future__ import annotations

import dataclasses
import importlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MODE_FEATURES = ("txt2img", "img2img")
POLICY_FEATURES = ("negative_prompt", "lora", "hires", "adetailer", "upscale")
#: Judged by the product's SDXL-target verdict, the one Review and the ControlNet compiler ask.
EDIT_FEATURES = ("inpaint", "outpaint", "controlnet")
CONTROLNET_MODALITY = "canny"
FORGE = "forge_webui"


@dataclass(frozen=True)
class ImageProduct:
    policy_id: str
    display_name: str
    refusal: str
    note: str
    modes: tuple[str, ...]
    #: feature -> (support word, note)
    features: dict[str, tuple[str, str]]
    required_files: tuple[str, ...]
    #: feature of ``EDIT_FEATURES`` -> why the product refuses it for this model (empty: it takes it)
    edits: dict[str, str]


@dataclass(frozen=True)
class VideoWorkflow:
    workflow_id: str
    version: str
    governance_state: str
    tags: tuple[str, ...]
    model_files: tuple[str, ...]
    saves_frames: bool = False
    takes_helpers: bool = False
    #: Declares a frame count and rate, which Continue needs to add to one of its clips.
    takes_length: bool = False
    #: ``(ComfyUI folder kind, file name)`` of the pinned weights, for the workflows that pin them: the files the batch
    #: inbox looks for before it admits a job.  The others name their files (``model_files``) without a folder.
    pinned_files: tuple[tuple[str, str], ...] = ()


def _load_ref(ref: str) -> Any:
    module_name, _, attribute = ref.partition(":")
    value = getattr(importlib.import_module(module_name), attribute)
    return value[-1] if isinstance(value, tuple) else value


def _asset_files(profile: Any) -> tuple[str, ...]:
    """File names of the profile's required assets; its LoRA lists are optional extras, never required."""

    names: list[str] = []
    for item in dataclasses.fields(profile):
        if item.name in ("loras", "lora", "magic_lora"):
            continue
        value = getattr(profile, item.name)
        filename = getattr(value, "filename", None)
        if isinstance(filename, str) and filename:
            names.append(filename)
        elif item.name == "components" and isinstance(value, tuple):
            # Diffusers layouts: only the weight files identify an install (config files are shared names).
            names += sorted({c.filename for c in value if c.filename.endswith(".safetensors")})
    return tuple(names)


def _edit_refusals(policy: Any) -> dict[str, str]:
    """The product's verdict per edit feature, in its own words.  Observed runs on this PC are left out on purpose: the
    probe must say the same everywhere."""

    from src.image_backends import sdxl_target as target

    found: dict[str, str] = {}
    for feature, operation, name in (
        ("inpaint", target.OP_MASKED_INPAINT, "masked Review edits"),
        ("outpaint", target.OP_OUTPAINT, "outpaint"),
        ("controlnet", target.controlnet_operation(CONTROLNET_MODALITY), "ControlNet"),
    ):
        if FORGE not in policy.allowed_backends:
            found[feature] = (
                f"{policy.display_name} runs on {', '.join(policy.allowed_backends)}; {feature} runs on Forge only"
            )
            continue
        verdict = target.assess_sdxl_target(
            policy,
            model=policy.display_name,
            operation=operation,
            backend_id=FORGE,
            feature=name,
        )
        found[feature] = "" if verdict.allowed else str(verdict.block)
    return found


def _from_policy(policy: Any, files: tuple[str, ...]) -> ImageProduct:
    features: dict[str, tuple[str, str]] = {}
    for name in POLICY_FEATURES:
        features[name] = (policy.feature(name).support.value, policy.note)
    return ImageProduct(
        policy_id=policy.policy_id,
        display_name=policy.display_name,
        refusal=policy.refusal,
        note=policy.note,
        modes=tuple(policy.modes),
        features=features,
        required_files=files,
        edits=_edit_refusals(policy),
    )


def image_product(source: dict[str, Any]) -> ImageProduct:
    from src.image_backends import model_policy

    registry = source["registry"]
    if registry == "sdxl_registry_policy":
        policy = model_policy.sdxl_policy_with_evidence(model_policy.EVIDENCE_REGISTRY)
        return _from_policy(policy, ())
    if registry == "profile":
        profile = _load_ref(source["ref"])
        return _from_policy(model_policy.policy_for_profile(profile), _asset_files(profile))
    raise ValueError(f"not an image registry: {registry}")


def _video_registry() -> Any:
    from src.video.workflow_registry import build_default_workflow_registry

    return build_default_workflow_registry()


def registered_workflow_ids() -> tuple[str, ...]:
    return tuple(sorted(_video_registry().list_workflow_ids()))


def _pinned_files(spec: Any) -> tuple[tuple[str, str], ...]:
    policy = (spec.backend_defaults or {}).get("asset_integrity") or {}
    return tuple(
        (str(asset.get("folder") or ""), str(name))
        for source in (policy, *(policy.get("additional_sources") or ()))
        for name, asset in dict(source.get("files") or {}).items()
    )


def video_folder_kinds() -> tuple[str, ...]:
    """Every ComfyUI model folder kind a registered workflow or a helper LoRA loads from."""

    from src.video.workflow_asset_integrity import UNPINNED_FOLDER_KINDS

    workflows = video_workflows(list(registered_workflow_ids()))
    return tuple(
        sorted({k for w in workflows for k, _ in w.pinned_files if k} | set(UNPINNED_FOLDER_KINDS))
    )


def video_workflows(workflow_ids: list[str]) -> list[VideoWorkflow]:
    from src.video.frames_out import frames_output_fps
    from src.video.wan_helper_loras import accepts_helper_loras
    from src.video.workflow_frame_count import frame_count_policy

    registry = _video_registry()
    found: list[VideoWorkflow] = []
    for workflow_id in workflow_ids:
        version = registry.list_versions(workflow_id)[-1]
        spec = registry.get(workflow_id, version, allow_experimental=True)
        files = tuple(
            d.locator
            for d in spec.dependency_specs
            if d.dependency_kind == "model_file" and d.required
        )
        found.append(
            VideoWorkflow(
                workflow_id=workflow_id,
                version=str(version),
                governance_state=spec.governance_state,
                tags=tuple(spec.capability_tags),
                model_files=files,
                saves_frames=frames_output_fps(spec) is not None,
                takes_helpers=accepts_helper_loras(spec),
                takes_length=frame_count_policy(spec) is not None,
                pinned_files=_pinned_files(spec),
            )
        )
    return found


# -- image intent: read-only defaults of an exact profile, and the product's own job builders ---------------------------

SDXL_DEFAULTS: dict[str, Any] = {
    "model": "",
    "sampler": "DPM++ 2M",
    "scheduler": "Karras",
    "steps": 24,
    "cfg_scale": 6.0,
    "width": 1024,
    "height": 1024,
    "max_loras": 3,
}


def image_defaults(source: dict[str, Any]) -> dict[str, Any]:
    """The exact profile's own sampler, steps, guidance, first geometry and model file, with its ``profile`` reference
    (SDXL: fixed constants, no reference)."""

    if source["registry"] == "sdxl_registry_policy":
        return dict(SDXL_DEFAULTS)
    from src.image_backends.model_policy import policy_for_profile
    from src.image_backends.model_policy_types import Support

    profile = _load_ref(source["ref"])
    negative = policy_for_profile(profile).feature("negative_prompt").support
    model = getattr(profile, "model_name", "") or ""
    if not model:
        for attr in ("transformer", "recommended_transformer", "diffusion_model"):
            model = getattr(getattr(profile, attr, None), "filename", "") or model
            if model:
                break
    geometries = getattr(profile, "geometries", ()) or ((1024, 1024),)
    width, height = geometries[0]
    return {
        "model": model,
        "sampler": str(getattr(profile, "sampler", "") or "Euler"),
        "scheduler": str(getattr(profile, "scheduler", "") or "Simple"),
        "steps": int(getattr(profile, "steps", 0) or getattr(profile, "default_steps", 0) or 20),
        "cfg_scale": float(getattr(profile, "cfg_scale", 0.0) or 1.0),
        "width": int(width),
        "height": int(height),
        "max_loras": int(getattr(profile, "max_loras", 0) or 0),
        "profile": dict(profile.reference()),
        "takes_negative": negative is not Support.UNSUPPORTED,
    }


def build_txt2img_job(*, prompt: str, config: dict[str, Any], run_name: str) -> Any:
    """The CLI/batch builder: model policy, ADetailer compile, then the one NJR compiler."""

    from src.pipeline.cli_njr_builder import build_cli_njr

    return build_cli_njr(prompt=prompt, config=config, batch_size=1, run_name=run_name)


def build_img2img_job(
    *,
    source: str,
    prompt: str,
    negative_prompt: str,
    model: str,
    config: dict[str, Any],
    output_dir: str,
) -> Any:
    from src.pipeline.reprocess_builder import ReprocessJobBuilder

    return ReprocessJobBuilder().build_reprocess_job(
        [source],
        ["img2img"],
        config=config,
        output_dir=output_dir,
        prompt=prompt,
        negative_prompt=negative_prompt,
        model=model,
        pack_name="Matrix",
        source="matrix",
    )


@contextmanager
def _edit_snapshots_in(folder: Path) -> Iterator[None]:
    """Freeze edit inputs under ``folder``: a plan must leave nothing in the app's own state folder."""

    from src.pipeline import image_edit_inputs

    before = image_edit_inputs.default_snapshot_root
    image_edit_inputs.default_snapshot_root = lambda: folder
    try:
        yield
    finally:
        image_edit_inputs.default_snapshot_root = before


def build_edit_job(
    *,
    prompt: str,
    negative_prompt: str,
    model: str,
    settings: Mapping[str, Any],
    seed: int,
    source: str,
    mask: Mapping[str, Any] | None,
    outpaint: Mapping[str, Any] | None,
    output_dir: str,
    scratch: Path,
) -> Any:
    """The job an inbox ``image_recipe`` intent with a ``mask`` or ``outpaint`` block builds.  Nothing is submitted."""

    from src.app.batch_inbox.image_edits import plan_edit
    from src.app.batch_inbox.schema import ImageRecipeIntent, MaskEdit, OutpaintEdit

    intent = ImageRecipeIntent(
        recipe="matrix",
        revision=1,
        prompt=prompt,
        negative_prompt=negative_prompt,
        source=source,
        mask=MaskEdit(**mask) if mask else None,
        outpaint=OutpaintEdit(**outpaint) if outpaint else None,
    )
    with _edit_snapshots_in(scratch / "image_edit_inputs"):
        return plan_edit(intent, model, settings, seed, output_dir)


def build_controlnet_job(
    *,
    prompt: str,
    config: dict[str, Any],
    run_name: str,
    unit: Mapping[str, Any],
    scratch: Path,
) -> Any:
    """The job an inbox ``image_recipe`` intent with a ``controlnet`` block builds.  Nothing is submitted."""

    from src.app.batch_inbox.image_edits import freeze_unit, with_conditioning
    from src.app.batch_inbox.schema import ControlNetUnit
    from src.conditioning.controlnet import SLOT_FIELD

    txt2img = dict(config["txt2img"])
    txt2img[SLOT_FIELD], evidence = freeze_unit(
        ControlNetUnit(**unit), str(txt2img["model"]), scratch / "controlnet"
    )
    record = build_txt2img_job(
        prompt=prompt, config={**config, "txt2img": txt2img}, run_name=run_name
    )
    return with_conditioning(record, evidence)


# -- video intent: the batch inbox's own form mapping and the Video Workflow builder ------------------------------------


def helper_lora_id() -> str:
    """The first pinned helper LoRA: the only kind of video LoRA an inbox intent can name."""

    from src.assets.wan_helper_lora_pins import WAN_HELPER_LORAS

    return WAN_HELPER_LORAS[0].helper_id


def job_warnings(record: Any) -> list[str]:
    """The warnings the inbox will hold this job's whole batch for (an experimental workflow raises one)."""

    from src.pipeline.policy_warnings import accepted_warning_records, pending_warnings

    codes = {str(w.get("code") or "") for w in accepted_warning_records(record.extra_metadata)}
    return sorted((codes | {w.code for w in pending_warnings(record)}) - {""})


def helper_lora_files() -> tuple[str, ...]:
    """The files of that helper: its high-noise and low-noise halves."""

    from src.assets.wan_helper_lora_pins import WAN_HELPER_LORAS

    first = WAN_HELPER_LORAS[0]
    return tuple(half.name for half in (first.high, first.low) if half is not None)


def known_lora_families() -> frozenset[str]:
    """The families the asset registry can give a LoRA; for any other family it can never report one."""

    from src.assets.compatibility import ModelFamily

    return frozenset(f.value for f in ModelFamily)


def build_video_job(
    *, workflow_id: str, version: str, fields: dict[str, Any], source: str, output_dir: str
) -> Any:
    """The NJR an inbox ``video_workflow`` intent builds.  Nothing is submitted anywhere."""

    from src.app.batch_inbox.planning import video_form
    from src.app.batch_inbox.schema import VideoWorkflowIntent
    from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
    from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder

    form = video_form(VideoWorkflowIntent(workflow=workflow_id, version=version, fields=fields))
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(), output_dir_provider=lambda: output_dir
    )
    return builder.build_job(form, builder.freeze_inputs(source, form)).njr
