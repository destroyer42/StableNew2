"""LTX-2.5 start and end image: an EXPERIMENTAL workflow (LTX-CONTROL-1, owner decision 2026-11-28).

``ltx25_distilled_flf_v1`` 1.0.0 is built from the managed ComfyUI 0.38.0's own official template
(``video_ltx2_5_flf2v.json``, "First & Last Frame to Video (LTX-2.5)") on the files the I2V workflows already use: the
core ``LTXVAddGuide`` node puts the start image at frame 0 and the end image at frame -1, each at strength 0.7, in ONE
stage at the full frozen target size (no spatial upscaler), then ``LTXVCropGuides`` drops the guide frames before the
tiled decode.  Like the silent I2V workflow it runs a video-only latent and ends in ``SaveImage``, so StableNew encodes
the lossless frames.  The template's optional prompt enhancer (a second Gemma model) and its audio branch are left out.

Both images are prepared to the same target size at admission (``end_frame_preparation = "match_source"``, as for the A14B
start-and-end-image workflow), so the graph does no resizing.

Governance, licence and readiness are the LTX-2.5 I2V family's: experimental, a per-job opt-in, the per-job licence
confirmation (``licence_attestation.py``), never recommended or preselected.  NOT QUALIFIED: the memory and time of a
single-stage pass at 768x1344, and how closely the clip arrives at the end image, are unmeasured; the readiness floors
are the I2V ones and unverified for this graph.  A later version may run the guides in the first stage only; that is a new
version, not a change to 1.0.0.

Nothing here downloads a file or changes ``workflow_catalog_ltx25.py``: its ids and versions are untouched.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from src.video.workflow_catalog_ltx25 import (
    LTX25_ASPECT_TARGETS,
    LTX25_CLIP_TYPE,
    LTX25_DEFAULT_NEGATIVE,
    LTX25_FPS,
    LTX25_FRAME_COUNT_POLICY,
    LTX25_HISTORY_TIMEOUT_SECONDS,
    LTX25_IDS,
    LTX25_KEEP_WARM_SECONDS,
    LTX25_LANDSCAPE_TARGET,
    LTX25_LICENCE_WARNING,
    LTX25_LICENSE,
    LTX25_MODEL_FILES,
    LTX25_PORTRAIT_TARGET,
    LTX25_REPO,
    LTX25_REQUIRED_LAUNCH_FLAGS,
    LTX25_RESOURCE_READINESS,
    LTX25_REVISION,
    LTX25_TEXT_ENCODER,
    LTX25_TRANSFORMER,
    LTX25_VIDEO_VAE,
)
from src.video.workflow_contracts import (
    WORKFLOW_CAP_END_FRAME_VIDEO,
    WORKFLOW_CAP_LOCAL_PROCESS_REQUIRED,
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    WorkflowDependencySpec,
    WorkflowInputBinding,
    WorkflowOutputBinding,
    WorkflowSpec,
)

LTX25_FLF_ID = "ltx25_distilled_flf_v1"
LTX25_FLF_VERSION = "1.0.0"
#: Every LTX-2.5 workflow id that needs the per-job licence confirmation.
LTX25_ATTESTED_IDS = (*LTX25_IDS, LTX25_FLF_ID)
#: The template's guide strength at both ends (the start image at frame 0, the end image at the last frame).
LTX25_FLF_GUIDE_STRENGTH = 0.7
LTX25_FLF_START_FRAME_IDX = 0
LTX25_FLF_END_FRAME_IDX = -1
LTX25_FLF_END_FRAME_PREPARATION = "match_source"
# The template's single-stage distilled schedule (8 steps), verbatim.
LTX25_FLF_SIGMAS = "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"

# Video-only: the audio VAE is not loaded.
_FILES = tuple(row for row in LTX25_MODEL_FILES if row[1] != "ltx-2.5-audio-vae-bf16.safetensors")
# The latent upscaler is a second-stage file; this graph is one stage and does not load it.
_FILES = tuple(row for row in _FILES if row[2] != "LatentUpscaleModelLoader.model_name")

LTX25_FLF_STOCK_NODES = (
    "UNETLoader",
    "CLIPLoader",
    "VAELoader",
    "LoadImage",
    "LTXVPreprocess",
    "CLIPTextEncode",
    "LTXVConditioning",
    "EmptyLTXVLatentVideo",
    "LTXVAddGuide",
    "RandomNoise",
    "KSamplerSelect",
    "ManualSigmas",
    "LTXVDualCFGGuider",
    "SamplerCustomAdvanced",
    "LTXVCropGuides",
    "VAEDecodeTiled",
    "SaveImage",
)


def _prompt_template() -> dict[str, Any]:
    def node(kind: str, **inputs: Any) -> dict[str, Any]:
        return {"class_type": kind, "inputs": inputs}

    return {
        "1": node("UNETLoader", unet_name=LTX25_TRANSFORMER, weight_dtype="default"),
        "2": node(
            "CLIPLoader", clip_name=LTX25_TEXT_ENCODER, type=LTX25_CLIP_TYPE, device="default"
        ),
        "3": node("VAELoader", vae_name=LTX25_VIDEO_VAE),
        "5": node("LoadImage", image="{{input.source_image}}"),
        "6": node("LTXVPreprocess", image=["5", 0], img_compression=18),
        "7": node("LoadImage", image="{{input.end_anchor}}"),
        "8": node("LTXVPreprocess", image=["7", 0], img_compression=18),
        "9": node("CLIPTextEncode", clip=["2", 0], text="{{input.prompt}}"),
        "10": node("CLIPTextEncode", clip=["2", 0], text="{{input.negative_prompt}}"),
        "11": node("LTXVConditioning", positive=["9", 0], negative=["10", 0], frame_rate=LTX25_FPS),
        # One stage at the full frozen target size.
        "12": node(
            "EmptyLTXVLatentVideo",
            width="{{input.target_width}}",
            height="{{input.target_height}}",
            length="{{input.frame_count}}",
            batch_size=1,
        ),
        # Start image at frame 0, then end image at the last frame; each returns positive, negative, latent.
        "13": node(
            "LTXVAddGuide",
            positive=["11", 0],
            negative=["11", 1],
            vae=["3", 0],
            latent=["12", 0],
            image=["6", 0],
            frame_idx=LTX25_FLF_START_FRAME_IDX,
            strength=LTX25_FLF_GUIDE_STRENGTH,
        ),
        "14": node(
            "LTXVAddGuide",
            positive=["13", 0],
            negative=["13", 1],
            vae=["3", 0],
            latent=["13", 2],
            image=["8", 0],
            frame_idx=LTX25_FLF_END_FRAME_IDX,
            strength=LTX25_FLF_GUIDE_STRENGTH,
        ),
        "15": node("KSamplerSelect", sampler_name="euler_ancestral"),
        "16": node("ManualSigmas", sigmas=LTX25_FLF_SIGMAS),
        "17": node("RandomNoise", noise_seed="{{input.seed}}"),
        "18": node(
            "LTXVDualCFGGuider",
            model=["1", 0],
            positive=["14", 0],
            negative=["14", 1],
            video_cfg=1.0,
            audio_cfg=1.0,
        ),
        "19": node(
            "SamplerCustomAdvanced",
            noise=["17", 0],
            guider=["18", 0],
            sampler=["15", 0],
            sigmas=["16", 0],
            latent_image=["14", 2],
        ),
        # The guide frames are appended to the latent; drop them before decoding.
        "20": node("LTXVCropGuides", positive=["14", 0], negative=["14", 1], latent=["19", 0]),
        "21": node(
            "VAEDecodeTiled",
            samples=["20", 2],
            vae=["3", 0],
            tile_size=512,
            overlap=64,
            temporal_size=64,
            temporal_overlap=16,
        ),
        "22": node(
            "SaveImage", images=["21", 0], filename_prefix="stablenew/ltx25_flf_{{request.job_id}}"
        ),
    }


def _dependency_specs() -> tuple[WorkflowDependencySpec, ...]:
    return (
        *(
            WorkflowDependencySpec(
                dependency_id=dependency_id,
                dependency_kind="model_file",
                locator=filename,
                version_hint=loader_input,
                description=(
                    f"{filename} in Comfy models/{folder} (sha256 {digest[:16]}..., "
                    f"{LTX25_REPO}@{LTX25_REVISION[:12]})"
                ),
            )
            for dependency_id, filename, loader_input, folder, _size, digest in _FILES
        ),
        *(
            WorkflowDependencySpec(
                dependency_id=f"node_{node.lower()}",
                dependency_kind="stock_node",
                locator=node,
                description=f"Stock ComfyUI node {node}",
            )
            for node in LTX25_FLF_STOCK_NODES
        ),
        WorkflowDependencySpec(
            dependency_id="option_cliploader_ltxv",
            dependency_kind="node_option",
            locator=LTX25_CLIP_TYPE,
            version_hint="CLIPLoader.type",
            description="CLIPLoader must offer the ltxv text-encoder recipe",
        ),
    )


_NOT_QUALIFIED = (
    "NOT QUALIFIED: offline catalog, graph and readiness tests only; nothing has run on the target host. The graph "
    "follows the runtime's official first-and-last-frame template; the single-stage memory and time at the app's "
    "sizes, how closely the clip arrives at the end image, the VRAM floor and the keep-warm grace are all unmeasured; "
    "a change is a new version."
)


def build_ltx25_flf_spec(version: str = LTX25_FLF_VERSION) -> WorkflowSpec:
    if version != LTX25_FLF_VERSION:
        raise KeyError(version)
    backend_defaults: dict[str, Any] = {
        "workflow_family": "ltx25_distilled_i2v",
        "transport": "local_comfy",
        "output_transport": "comfy_view",
        "default_negative_prompt": LTX25_DEFAULT_NEGATIVE,
        "history_timeout_seconds": LTX25_HISTORY_TIMEOUT_SECONDS,
        "make_video_default": False,
        "frame_count_policy": dict(LTX25_FRAME_COUNT_POLICY),
        "output_policy": {"mode": "frames", "fps": LTX25_FPS},
        "end_frame_preparation": LTX25_FLF_END_FRAME_PREPARATION,
        "runtime_policy": {
            "release_owned_runtime_after_job": True,
            "keep_warm_between_jobs_seconds": LTX25_KEEP_WARM_SECONDS,
            "required_launch_flags": list(LTX25_REQUIRED_LAUNCH_FLAGS),
        },
        "provenance": {
            "qualification": (
                "NOT QUALIFIED: LTX-CONTROL-1 start and end image; offline tests only, pending the "
                "owner-authorized GPU check"
            ),
            "comfyui_version": "0.38.0",
            "comfyui_revision": "6b747c0428c343e1417219641db93a4fb7cb69ae",
            "upstream_repo": LTX25_REPO,
            "upstream_revision": LTX25_REVISION,
            "base_model": "Lightricks/LTX-2.5 (22B distilled)",
            "license": LTX25_LICENSE,
            "template": "video_ltx2_5_flf2v.json (comfyui_workflow_templates 0.1.96)",
            "files": {row[1]: row[5] for row in _FILES},
            "file_bytes": {row[1]: row[4] for row in _FILES},
        },
        # The I2V family's UNMEASURED floors; a single-stage pass may need more, and the GPU check measures it.
        "resource_readiness": deepcopy(LTX25_RESOURCE_READINESS),
        "licence_warning": dict(LTX25_LICENCE_WARNING),
        "source_preparation": {
            "resize_policy": "cover_resize_center_crop",
            "portrait_target": dict(LTX25_PORTRAIT_TARGET),
            "landscape_target": dict(LTX25_LANDSCAPE_TARGET),
            "square_orientation": "portrait",
            "aspect_targets": [
                {"width": width, "height": height} for width, height in LTX25_ASPECT_TARGETS
            ],
        },
        "operator_projection": {
            # Declared, not inferred: task-first engine choice never prefers this engine to another (workflow_tasks).
            "not_task_default": True,
            "fixed_settings": {
                "fps": LTX25_FPS,
                "steps": "8, one stage at full size (distilled)",
                "cfg": 1,
                "sampler": "euler_ancestral",
                "scheduler": "the template's fixed sigma list",
                "geometry": "from the start image's shape: "
                + ", ".join(f"{width}x{height}" for width, height in LTX25_ASPECT_TARGETS),
                "end_frame": (
                    "stock LTXVAddGuide at frame 0 and the last frame, strength 0.7; the end image is "
                    "prepared to the start image's size"
                ),
                "workflow_identity": (
                    "ComfyUI 0.38.0 official LTX-2.5 first-and-last-frame template, catalog-pinned"
                ),
                "output": "Silent video; StableNew encodes the lossless frames",
                "audio": "none",
                "licence": "no sexually explicit content (Lightricks Acceptable Use Policy)",
                "hardware": (
                    "NOT QUALIFIED; readiness floors are the I2V workflow's and unmeasured for this "
                    "single-stage graph (RTX 4070 Ti 12 GB, 48 GB RAM host)"
                ),
            },
        },
        "prompt_template": _prompt_template(),
    }
    return WorkflowSpec(
        workflow_id=LTX25_FLF_ID,
        workflow_version=version,
        backend_id="comfy",
        display_name="LTX-2.5 distilled start and end image (Experimental)",
        description=(
            "Experimental: a start image, an end image and a prompt give the clip between them, with the LTX-2.5 22B "
            "distilled model (int8) on stock ComfyUI nodes, in one 8-step stage. Silent; 24 fps, 121 frames (about "
            "5 s). The licence forbids sexually explicit content."
        ),
        capability_tags=(WORKFLOW_CAP_LOCAL_PROCESS_REQUIRED, WORKFLOW_CAP_END_FRAME_VIDEO),
        input_bindings=(
            WorkflowInputBinding(
                binding_name="source_image",
                source_field="input_image_path",
                backend_key="source_image",
                description="Start image the clip opens on (required).",
            ),
            WorkflowInputBinding(
                binding_name="prompt",
                source_field="prompt",
                backend_key="prompt",
                description="Prompt describing the motion between the images; required.",
            ),
            WorkflowInputBinding(
                binding_name="negative_prompt",
                source_field="negative_prompt",
                backend_key="negative_prompt",
                required=False,
                description="Negative prompt (a default is applied when empty; no effect at CFG 1).",
            ),
            WorkflowInputBinding(
                binding_name="seed",
                source_field="stage_config.seed",
                backend_key="seed",
                description="Noise seed recorded in the immutable job.",
            ),
            WorkflowInputBinding(
                binding_name="target_width",
                source_field="stage_config.source_preparation.target_dimensions.width",
                backend_key="target_width",
                description="Frozen source-aware output width selected before queue admission.",
            ),
            WorkflowInputBinding(
                binding_name="target_height",
                source_field="stage_config.source_preparation.target_dimensions.height",
                backend_key="target_height",
                description="Frozen source-aware output height selected before queue admission.",
            ),
            WorkflowInputBinding(
                binding_name="frame_count",
                source_field="stage_config.frame_count",
                backend_key="frame_count",
                description="Generated frame count, frozen at admission (a legal 8n+1 length).",
            ),
            WorkflowInputBinding(
                binding_name="end_anchor",
                source_field="end_anchor_path",
                backend_key="end_anchor",
                description="End image the clip arrives at (required); prepared to the start image's size.",
            ),
        ),
        output_bindings=(
            WorkflowOutputBinding(
                binding_name="output_dir",
                source_field="output_dir",
                backend_key="output_dir",
                required=True,
                artifact_type="directory",
                description="Run directory owned by StableNew; Comfy output is fetched into it.",
            ),
        ),
        dependency_specs=_dependency_specs(),
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{LTX25_FLF_ID}@{version}",
        governance_notes=(
            "EXPERIMENTAL, per-job opt-in only (LTX-CONTROL-1). Never the Make Video default and never preselected. "
            + _NOT_QUALIFIED
            + " Runs only on a StableNew-managed ComfyUI launched with --disable-pinned-memory; the owned runtime is "
            "released after the keep-warm grace. The licence incorporates an acceptable use policy that forbids "
            "sexually explicit content, so queueing needs the per-job confirmation. No middle keyframe, no LoRA "
            "control, no prompt enhancer, no audio."
        ),
        backend_defaults=backend_defaults,
    )


def build_ltx25_flf_specs() -> tuple[WorkflowSpec, ...]:
    return (build_ltx25_flf_spec(),)


__all__ = [
    "LTX25_ATTESTED_IDS",
    "LTX25_FLF_END_FRAME_PREPARATION",
    "LTX25_FLF_GUIDE_STRENGTH",
    "LTX25_FLF_ID",
    "LTX25_FLF_STOCK_NODES",
    "LTX25_FLF_VERSION",
    "build_ltx25_flf_spec",
    "build_ltx25_flf_specs",
]
