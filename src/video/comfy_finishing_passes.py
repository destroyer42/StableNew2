"""Opt-in finishing passes made of core ComfyUI nodes: RelayVSR upscale, FILM interpolation, Deflicker (VIDEO-13A).

Each is a pinned pass beside today's SeedVR2 upscale and RIFE smoothing, never a default: a job asks for it by name
(``finishing.upscale_method``, ``interpolation.method``, ``finishing.deflicker``), freezes the pass and its own
experimental opt-in, and is refused at Queue when the node or the model file is not there. None of them has run here
(VIDEO-13B does that). Nothing here downloads; the SHA-256 of each file is pinned for the run that may.

Nodes read at ComfyUI v0.48.2: ``RelayVSRConditioning`` and ``VSRDecode`` (``comfy_extras/nodes_wan.py``),
``FrameInterpolationModelLoader`` and ``FrameInterpolate`` (``nodes_frame_interpolation.py``), ``VideoDeflicker``
(``nodes_video_deflicker.py``) and its ``OpticalFlowLoader`` (``nodes_void.py``). None of them has a tiling input.
The RelayVSR graph uses the sampler settings of Comfy-Org's ``utility_relayvsr_video_x2_upscale`` template.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.pipeline.policy_warnings import (
    CODE_VIDEO_FINISHING_EXPERIMENTAL,
    CODE_VIDEO_UPSCALE_EXPERIMENTAL,
    PolicyWarning,
)
from src.video.workflow_asset_integrity import model_folders

PASS_RUNTIME = "ComfyUI 0.48.2"
#: The model folders ComfyUI has beside the video workflows' own.
_EXTRA_MODEL_KINDS = ("frame_interpolation", "optical_flow", "detection", "loras")

FILM_METHOD = "film"
RELAYVSR_SCALE = 2
DEFLICKER_STRENGTH = 1.0
DEFLICKER_DIRECTION = "bidirectional"
DEFLICKER_THRESHOLD = 0.1
RELAYVSR_DETAIL = 1.0
# Ranges read from ComfyUI 0.48.2 (comfy_extras/nodes_wan.py VSRDecode, nodes_video_deflicker.py VideoDeflicker).
DETAIL_RANGE = (0.0, 1.0)
DEFLICKER_STRENGTH_RANGE = (0.0, 100.0)
DEFLICKER_THRESHOLD_RANGE = (0.0, 1.0)
DEFLICKER_DIRECTIONS = ("bidirectional", "forward")


@dataclass(frozen=True)
class PassFile:
    """One model file a pass needs, as published on Hugging Face (file metadata read 2026-12-15)."""

    folder: str
    name: str
    size: int
    sha256: str
    repository: str


@dataclass(frozen=True)
class FinishingPass:
    pass_id: str
    version: str
    title: str
    #: (node source file under the ComfyUI folder, the node ids it must define).
    core_nodes: tuple[tuple[str, tuple[str, ...]], ...]
    nodes: tuple[str, ...]
    files: tuple[PassFile, ...]
    why: str
    #: SHA-256 of the graph and file list; a change to either needs a new pass version.
    pinned_digest: str


RELAYVSR_PASS = FinishingPass(
    pass_id="relayvsr_int8_upscale_2x",
    version="1.0.0",
    title="RelayVSR upscale",
    core_nodes=(("comfy_extras/nodes_wan.py", ("RelayVSRConditioning", "VSRDecode")),),
    nodes=(
        "LoadVideo",
        "GetVideoComponents",
        "UNETLoader",
        "RelayVSRConditioning",
        "VAELoader",
        "KSampler",
        "VSRDecode",
        "SaveImage",
    ),
    files=(
        PassFile(
            "diffusion_models",
            "relayvsr_x2_lightx2v_int8_convrot.safetensors",
            5_163_295_248,
            "240e75e0c17cf2845d559b25254a230ff7458f81449d7a8c5e7e3fb8275c7b3c",
            "Comfy-Org/RelayVSR",
        ),
        PassFile(
            "vae",
            "relayvsr_flash_vae_x2_fp32.safetensors",
            127_759_464,
            "b5bb0339acb5b52545911ea29a51b4c5b805776a779222b5a14591571f42e21c",
            "Comfy-Org/RelayVSR",
        ),
    ),
    why=(
        "It ran here on a few clips and used about 6.5 GB of GPU memory. Its published peak is 13.8 GB, above this card's "
        "12 GB, so a longer or larger clip may run out."
    ),
    pinned_digest="d5284534cf8df6d7a686f293844e22fa72f9e0c6d33eb3c17876753d633daad1",
)

FILM_PASS = FinishingPass(
    pass_id="film_net_interpolation",
    version="1.0.0",
    title="FILM interpolation",
    core_nodes=(
        (
            "comfy_extras/nodes_frame_interpolation.py",
            ("FrameInterpolationModelLoader", "FrameInterpolate"),
        ),
    ),
    nodes=(
        "LoadVideo",
        "GetVideoComponents",
        "FrameInterpolationModelLoader",
        "FrameInterpolate",
        "SaveImage",
    ),
    files=(
        PassFile(
            "frame_interpolation",
            "film_net_fp16.safetensors",
            68_882_302,
            "f226e51375dc839d4b40e5c3d63da560dd1ea1c962364ec78f5adf2d05db05c0",
            "Comfy-Org/frame_interpolation",
        ),
    ),
    why="It ran here once: about as fast as RIFE and rated equal to it on one clip.",
    pinned_digest="dbdb7ebd73b812c37741e379c9311ae65ce7d866dd1a6f7549cb9ff1123a3b8b",
)

DEFLICKER_PASS = FinishingPass(
    pass_id="video_deflicker",
    version="1.0.0",
    title="Deflicker",
    core_nodes=(
        ("comfy_extras/nodes_video_deflicker.py", ("VideoDeflicker",)),
        ("comfy_extras/nodes_void.py", ("OpticalFlowLoader",)),
    ),
    nodes=("LoadVideo", "GetVideoComponents", "OpticalFlowLoader", "VideoDeflicker", "SaveImage"),
    files=(
        PassFile(
            "optical_flow",
            "raft_large_C_T_SKHT_V2-ff5fadd5.safetensors",
            21_060_840,
            "aac3561dbbb49a30853bc7d9bb1bf39ce59cc260f670911d43c900ba27a4a8bb",
            "Comfy-Org/void-model",
        ),
    ),
    why="It ran here on a few clips: it lowers flicker, does nothing else, and may soften some fine detail.",
    pinned_digest="c2a0428f48d35afbb9c2b4cb98fb37e0d1195f4d82784236c65dc640fd947a9d",
)


def _node(class_type: str, **inputs: Any) -> dict[str, Any]:
    return {"class_type": class_type, "inputs": inputs}


def _loaded_frames(video_name: str) -> dict[str, Any]:
    return {
        "1": _node("LoadVideo", file=video_name),
        "2": _node("GetVideoComponents", video=["1", 0]),
    }


def _in_range(value: Any, bounds: tuple[float, float], label: str) -> float:
    """A finite number inside the node's own range, else ``ValueError`` (bools and text are refused)."""

    low, high = bounds
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{label} {value!r} is not a number")
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"{label} {value!r} is not a number") from exc
    if not low <= number <= high:  # NaN fails this too
        raise ValueError(f"{label} must be between {low:g} and {high:g} (got {value!r})")
    return number


def checked_detail(value: Any) -> float | None:
    """The RelayVSR decode detail, or ``None`` when none was chosen (the pass default)."""

    if value in (None, ""):
        return None
    return _in_range(value, DETAIL_RANGE, "The RelayVSR detail")


def checked_deflicker(block: Mapping[str, Any]) -> dict[str, Any]:
    """The deflicker knobs a form or frozen block names (``strength``, ``direction``, ``threshold``), validated.

    Only the ones given are returned, so a block that names none builds the default graph."""

    knobs: dict[str, Any] = {}
    if block.get("strength") not in (None, ""):
        knobs["strength"] = _in_range(
            block["strength"], DEFLICKER_STRENGTH_RANGE, "The deflicker strength"
        )
    if block.get("threshold") not in (None, ""):
        knobs["threshold"] = _in_range(
            block["threshold"], DEFLICKER_THRESHOLD_RANGE, "The deflicker threshold"
        )
    direction = block.get("direction")
    if direction not in (None, ""):
        text = str(direction).strip().lower()
        if text not in DEFLICKER_DIRECTIONS:
            raise ValueError(
                f"Unknown deflicker direction {direction!r} (expected {' or '.join(DEFLICKER_DIRECTIONS)})"
            )
        knobs["direction"] = text
    return knobs


def build_relayvsr_prompt(
    video_name: str, *, seed: int, filename_prefix: str, detail: float = RELAYVSR_DETAIL
) -> dict[str, Any]:
    """One step at cfg 1 on the frames at their own size; the model itself decides the 2x."""

    model, decoder = RELAYVSR_PASS.files
    return {
        **_loaded_frames(video_name),
        "3": _node("UNETLoader", unet_name=model.name, weight_dtype="default"),
        "4": _node("RelayVSRConditioning", model=["3", 0], images=["2", 0]),
        "5": _node("VAELoader", vae_name=decoder.name),
        "6": _node(
            "KSampler",
            model=["3", 0],
            positive=["4", 0],
            negative=["4", 0],
            latent_image=["4", 1],
            seed=int(seed),
            steps=1,
            cfg=1.0,
            sampler_name="euler",
            scheduler="simple",
            denoise=1.0,
        ),
        "7": _node("VSRDecode", vae=["5", 0], samples=["6", 0], images=["2", 0], detail=detail),
        "8": _node("SaveImage", images=["7", 0], filename_prefix=filename_prefix),
    }


def build_film_prompt(video_name: str, *, multiplier: int, filename_prefix: str) -> dict[str, Any]:
    """``(n - 1) * multiplier + 1`` frames: the node adds frames only between the ones it is given."""

    return {
        **_loaded_frames(video_name),
        "3": _node("FrameInterpolationModelLoader", model_name=FILM_PASS.files[0].name),
        "4": _node(
            "FrameInterpolate", interp_model=["3", 0], images=["2", 0], multiplier=int(multiplier)
        ),
        "5": _node("SaveImage", images=["4", 0], filename_prefix=filename_prefix),
    }


def build_deflicker_prompt(
    video_name: str,
    *,
    filename_prefix: str,
    guide_name: str | None = None,
    strength: float = DEFLICKER_STRENGTH,
    direction: str = DEFLICKER_DIRECTION,
    threshold: float = DEFLICKER_THRESHOLD,
) -> dict[str, Any]:
    """``guide_name`` is the clip before an upscale: stable frames whose motion the flickering ones follow."""

    graph = {
        **_loaded_frames(video_name),
        "3": _node("OpticalFlowLoader", model_name=DEFLICKER_PASS.files[0].name),
        "4": _node(
            "VideoDeflicker",
            optical_flow=["3", 0],
            images=["2", 0],
            strength=strength,
            direction=direction,
            threshold=threshold,
        ),
        "5": _node("SaveImage", images=["4", 0], filename_prefix=filename_prefix),
    }
    if guide_name:
        graph["6"] = _node("LoadVideo", file=guide_name)
        graph["7"] = _node("GetVideoComponents", video=["6", 0])
        graph["4"]["inputs"]["guide"] = ["7", 0]
    return graph


def pass_install_issues(finishing_pass: FinishingPass, config: Any) -> tuple[str, ...]:
    """What the configured ComfyUI lacks on disk (nodes, model files), without starting or downloading anything."""

    working_dir = getattr(config, "working_dir", None)
    try:
        folders = model_folders(
            tuple(getattr(config, "command", None) or ()),
            working_dir,
            extra_kinds=_EXTRA_MODEL_KINDS,
        )
    except (OSError, ValueError) as exc:
        return (f"the ComfyUI install cannot be verified: {exc}",)
    issues: list[str] = []
    for relative, node_ids in finishing_pass.core_nodes:
        try:
            source = (Path(str(working_dir)).expanduser() / relative).read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            source = ""
        missing = [name for name in node_ids if f'node_id="{name}"' not in source]
        if missing:
            issues.append(
                f"this ComfyUI has no {', '.join(missing)} node ({relative}; {PASS_RUNTIME} includes it)"
            )
    for item in finishing_pass.files:
        found = [
            root / item.name
            for root in folders.get(item.folder, ())
            if (root / item.name).is_file()
        ]
        if not found:
            issues.append(
                f"model file missing: {item.name} ({item.size / 1e9:.2f} GB, from {item.repository}) "
                f"in ComfyUI models/{item.folder}"
            )
            continue
        try:
            wrong = next((path for path in found if path.stat().st_size != item.size), None)
        except OSError as exc:
            issues.append(f"model file {item.name} cannot be read: {exc}")
            continue
        if wrong is not None:
            issues.append(f"model file has the wrong size (truncated or another file): {wrong}")
    return tuple(issues)


def configured_pass_issues(finishing_pass: FinishingPass) -> tuple[str, ...]:
    """``pass_install_issues`` for the ComfyUI the app is configured to run."""

    from src.video.comfy_process_manager import (
        build_default_comfy_process_config,
        get_registered_comfy_launch_config,
    )

    return pass_install_issues(
        finishing_pass,
        get_registered_comfy_launch_config() or build_default_comfy_process_config(),
    )


def pass_refusal(finishing_pass: FinishingPass, issues: Sequence[str]) -> str:
    return (
        f"The {finishing_pass.title} cannot run: {'; '.join(issues)}. Downloading anything needs the owner's OK. "
        f"Nothing was downloaded. Turn off the {finishing_pass.title} to make this clip without it."
    )


def frozen_pass(finishing_pass: FinishingPass, **extra: Any) -> dict[str, Any]:
    """The block an NJR records; the graph and files are fixed by the pass version."""

    return {
        "pass_id": finishing_pass.pass_id,
        "pass_version": finishing_pass.version,
        **extra,
        "experimental_opt_in": True,
    }


def require_frozen_pass(finishing_pass: FinishingPass, value: Any) -> dict[str, Any]:
    """A job's block for this pass, checked before anything dispatches."""

    block = dict(value) if isinstance(value, Mapping) else {}
    if (block.get("pass_id"), block.get("pass_version")) != (
        finishing_pass.pass_id,
        finishing_pass.version,
    ):
        raise ValueError(
            f"This job names a {finishing_pass.title} pass or version StableNew does not have "
            f"({block.get('pass_id')} {block.get('pass_version')}). Queue the clip again."
        )
    if block.get("experimental_opt_in") is not True:
        raise ValueError(
            f"The {finishing_pass.title} is experimental and this job has no recorded opt-in for it."
        )
    return block


def requested_passes(
    stage_config: Mapping[str, Any],
) -> list[tuple[FinishingPass, Mapping[str, Any]]]:
    """The passes of this module a frozen stage asks for, each with its block.

    SeedVR2 and RIFE are not here: their own modules check them."""

    finishing = stage_config.get("finishing")
    finishing = finishing if isinstance(finishing, Mapping) else {}
    interpolation = stage_config.get("interpolation")
    requested: list[tuple[FinishingPass, Mapping[str, Any]]] = []
    upscale = finishing.get("upscale")
    if isinstance(upscale, Mapping) and upscale.get("pass_id") == RELAYVSR_PASS.pass_id:
        requested.append((RELAYVSR_PASS, upscale))
    deflicker = finishing.get("deflicker")
    if deflicker:
        requested.append((DEFLICKER_PASS, deflicker if isinstance(deflicker, Mapping) else {}))
    if (
        isinstance(interpolation, Mapping)
        and interpolation.get("enabled")
        and interpolation.get("method") == FILM_METHOD
    ):
        requested.append((FILM_PASS, interpolation))
    return requested


def requested_node_refusal(
    stage_config: Mapping[str, Any], object_info: Mapping[str, Any] | None
) -> str | None:
    """Why the serving ComfyUI's own node list cannot run a requested pass, or ``None``."""

    for finishing_pass, _block in requested_passes(stage_config):
        missing = [name for name in finishing_pass.nodes if name not in (object_info or {})]
        if missing:
            return pass_refusal(
                finishing_pass,
                [f"the serving ComfyUI does not offer the node(s) {', '.join(missing)}"],
            )
    return None


def pass_warning(finishing_pass: FinishingPass) -> PolicyWarning:
    """N1: shown beside Queue and recorded as accepted on the job that turns the pass on."""

    upscale = finishing_pass is RELAYVSR_PASS
    return PolicyWarning(
        code=CODE_VIDEO_UPSCALE_EXPERIMENTAL if upscale else CODE_VIDEO_FINISHING_EXPERIMENTAL,
        subject=f"{finishing_pass.pass_id}@{finishing_pass.version}",
        title=f"The {finishing_pass.title} is experimental.",
        why=finishing_pass.why,
        fix=f"Queue runs it anyway and records your opt-in on the job. Turn the {finishing_pass.title} off "
        "for the normal clip.",
        source_gate="video_finishing.upscale" if upscale else "video_finishing.pass",
    )


def form_pass_warnings(form: Mapping[str, Any]) -> list[PolicyWarning]:
    """The warnings of the passes a Queue form asks for by name."""

    finishing = form.get("finishing")
    finishing = finishing if isinstance(finishing, Mapping) else {}
    interpolation = form.get("interpolation")
    warnings: list[PolicyWarning] = []
    if finishing.get("upscale") and finishing.get("upscale_method") == "relayvsr":
        warnings.append(pass_warning(RELAYVSR_PASS))
    if finishing.get("deflicker"):
        warnings.append(pass_warning(DEFLICKER_PASS))
    if (
        isinstance(interpolation, Mapping)
        and interpolation.get("enabled")
        and interpolation.get("method") == FILM_METHOD
    ):
        warnings.append(pass_warning(FILM_PASS))
    return warnings


__all__ = [
    "DEFLICKER_DIRECTIONS",
    "DEFLICKER_PASS",
    "DEFLICKER_STRENGTH_RANGE",
    "DEFLICKER_THRESHOLD_RANGE",
    "DETAIL_RANGE",
    "FILM_METHOD",
    "FILM_PASS",
    "FinishingPass",
    "PassFile",
    "RELAYVSR_PASS",
    "checked_deflicker",
    "checked_detail",
    "RELAYVSR_SCALE",
    "build_deflicker_prompt",
    "build_film_prompt",
    "build_relayvsr_prompt",
    "configured_pass_issues",
    "form_pass_warnings",
    "frozen_pass",
    "pass_install_issues",
    "pass_refusal",
    "pass_warning",
    "require_frozen_pass",
    "requested_node_refusal",
    "requested_passes",
]
