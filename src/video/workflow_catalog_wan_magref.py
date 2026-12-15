"""VIDEO-07A: MAGREF reference-to-video, experimental and per-job opt-in (NOT QUALIFIED, never run).

MAGREF ("Masked Guidance for Any-Reference Video Generation", arXiv 2505.23742) is a fine-tune of Wan 2.1 I2V-14B.  This
version runs it on the standard I2V path with stock ComfyUI nodes: ``UNETLoader`` -> ``ModelSamplingSD3`` ->
``WanImageToVideo`` -> ``KSampler``.  The start image is the reference canvas that
``src.video.magref_reference_canvas`` lays out (one to four references on a neutral canvas); with a single ordinary
picture it behaves as plain Wan 2.1 I2V.  The mask the composer writes is not read by stock nodes.

Licence (owner accepted 2026-12-15): the code repository MAGREF-Video/MAGREF is Apache-2.0 and the base model
Wan2.1-I2V-14B is Apache-2.0; the MAGREF weights repository states no licence of its own.  Private, non-commercial use.

Only the fp8 file is new.  The text encoder, VAE and CLIP vision files are the ones the A14B and Wan-Move versions
already pin.  Nothing here downloads a file (that is VIDEO-07B).  Sampler values (30 steps, CFG 5, shift 5, uni_pc) are
the Wan 2.1 I2V template's ballpark, not tuned and not measured on MAGREF.
"""

from __future__ import annotations

from typing import Any

from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_DEFAULT_NEGATIVE,
    WAN_A14B_REQUIRED_LAUNCH_FLAGS,
)
from src.video.workflow_catalog_wan_move import WAN_MOVE_MODEL_FILES
from src.video.workflow_contracts import (
    WORKFLOW_CAP_LOCAL_PROCESS_REQUIRED,
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    WorkflowDependencySpec,
    WorkflowInputBinding,
    WorkflowOutputBinding,
    WorkflowSpec,
)

WAN_MAGREF_ID = "wan21_magref_i2v_v1"
WAN_MAGREF_VERSION = "1.0.0"

WAN_MAGREF_UNET = "Wan2_1-Wan-I2V-MAGREF-14B_fp8_e4m3fn.safetensors"
WAN_MAGREF_UNET_SHA256 = "b397bd455b6d1cc2c638a6d7fffb4ef51aaa0df67aada564e8a5559f6b5ae79f"
# Hugging Face file page read 2026-12-15 (metadata only, not downloaded): 17.1 GB, last commit below.
WAN_MAGREF_UNET_REPO = "Kijai/WanVideo_comfy"
WAN_MAGREF_UNET_REVISION = "ab28a9e52c60783b1af7acbfdbcec12626669b4b"
WAN_MAGREF_SOURCE_REPO = "MAGREF-Video/MAGREF"

_SHARED = {entry[0]: entry for entry in WAN_MOVE_MODEL_FILES}
_TEXT_ENCODER = _SHARED["wan_move_text_encoder"]
_VAE = _SHARED["wan_move_vae"]
_CLIP_VISION = _SHARED["wan_move_clip_vision"]

#: (dependency id, filename, loader input, SHA-256)
WAN_MAGREF_MODEL_FILES: tuple[tuple[str, str, str, str], ...] = (
    (
        "wan_magref_unet",
        WAN_MAGREF_UNET,
        "UNETLoader.unet_name",
        WAN_MAGREF_UNET_SHA256,
    ),
    ("wan_magref_text_encoder", _TEXT_ENCODER[1], _TEXT_ENCODER[2], _TEXT_ENCODER[3]),
    ("wan_magref_vae", _VAE[1], _VAE[2], _VAE[3]),
    ("wan_magref_clip_vision", _CLIP_VISION[1], _CLIP_VISION[2], _CLIP_VISION[3]),
)

WAN_MAGREF_FRAME_COUNT_POLICY: dict[str, int] = {
    "default": 81,
    "minimum": 17,
    "maximum": 81,  # Wan 2.1 is trained for 81 frames at 16 fps
    "step": 4,
    "offset": 1,
    "fps": 16,
}


def _graph() -> dict[str, Any]:
    def node(kind: str, **inputs: Any) -> dict[str, Any]:
        return {"class_type": kind, "inputs": inputs}

    files = {entry[0]: entry[1] for entry in WAN_MAGREF_MODEL_FILES}
    return {
        "1": node("UNETLoader", unet_name=files["wan_magref_unet"], weight_dtype="fp8_e4m3fn"),
        "2": node("ModelSamplingSD3", model=["1", 0], shift=5.0),
        "3": node(
            "CLIPLoader",
            clip_name=files["wan_magref_text_encoder"],
            type="wan",
            device="default",
        ),
        "4": node("VAELoader", vae_name=files["wan_magref_vae"]),
        "5": node("CLIPVisionLoader", clip_name=files["wan_magref_clip_vision"]),
        "6": node("LoadImage", image="{{input.source_image}}"),
        "7": node("CLIPVisionEncode", clip_vision=["5", 0], image=["6", 0], crop="none"),
        "8": node("CLIPTextEncode", clip=["3", 0], text="{{input.prompt}}"),
        "9": node("CLIPTextEncode", clip=["3", 0], text="{{input.negative_prompt}}"),
        "10": node(
            "WanImageToVideo",
            positive=["8", 0],
            negative=["9", 0],
            vae=["4", 0],
            width="{{input.target_width}}",
            height="{{input.target_height}}",
            length="{{input.frame_count}}",
            batch_size=1,
            start_image=["6", 0],
            clip_vision_output=["7", 0],
        ),
        "11": node(
            "KSampler",
            model=["2", 0],
            seed="{{input.seed}}",
            steps=30,
            cfg=5.0,
            sampler_name="uni_pc",
            scheduler="simple",
            positive=["10", 0],
            negative=["10", 1],
            latent_image=["10", 2],
            denoise=1.0,
        ),
        "12": node("VAEDecode", samples=["11", 0], vae=["4", 0]),
        "13": node(
            "SaveImage",
            images=["12", 0],
            filename_prefix="stablenew/wan_magref_{{request.job_id}}",
        ),
    }


def _binding(
    name: str, source_field: str, description: str, *, required: bool = True
) -> WorkflowInputBinding:
    return WorkflowInputBinding(
        binding_name=name,
        source_field=source_field,
        backend_key=name,
        required=required,
        description=description,
    )


def build_wan_magref_spec() -> WorkflowSpec:
    graph = _graph()
    stock_nodes = sorted({node["class_type"] for node in graph.values()})
    return WorkflowSpec(
        workflow_id=WAN_MAGREF_ID,
        workflow_version=WAN_MAGREF_VERSION,
        backend_id="comfy",
        display_name="Wan2.1 MAGREF reference-to-video (Experimental)",
        description=(
            "Experimental MAGREF (Wan 2.1 I2V-14B fine-tune) on stock ComfyUI nodes. The start image is a "
            "reference canvas of one to four pictures laid out by StableNew. 480p class, at most 81 frames at "
            "16 fps. Not run or qualified; Wan 2.1 motion is weaker than Wan 2.2."
        ),
        capability_tags=(WORKFLOW_CAP_LOCAL_PROCESS_REQUIRED,),
        input_bindings=(
            _binding(
                "source_image",
                "input_image_path",
                "Reference canvas (or one start picture) to upload.",
            ),
            _binding("prompt", "prompt", "Prompt describing the video (required)."),
            _binding(
                "negative_prompt",
                "negative_prompt",
                "Negative prompt (a default is applied when empty).",
                required=False,
            ),
            _binding("seed", "stage_config.seed", "Sampler seed recorded in the job."),
            _binding(
                "target_width",
                "stage_config.source_preparation.target_dimensions.width",
                "Source-aware target width frozen before queue admission.",
            ),
            _binding(
                "target_height",
                "stage_config.source_preparation.target_dimensions.height",
                "Source-aware target height frozen before queue admission.",
            ),
            _binding("frame_count", "stage_config.frame_count", "Frame count (4n+1), frozen."),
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
        dependency_specs=(
            *(
                WorkflowDependencySpec(
                    dependency_id=dependency_id,
                    dependency_kind="model_file",
                    locator=filename,
                    version_hint=loader_input,
                    description=f"{filename} (sha256 {digest[:16]}..., not run)",
                )
                for dependency_id, filename, loader_input, digest in WAN_MAGREF_MODEL_FILES
            ),
            *(
                WorkflowDependencySpec(
                    dependency_id=f"node_{kind.lower()}",
                    dependency_kind="stock_node",
                    locator=kind,
                    description=f"Stock ComfyUI node {kind}",
                )
                for kind in stock_nodes
            ),
        ),
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{WAN_MAGREF_ID}@{WAN_MAGREF_VERSION}",
        governance_notes=(
            "EXPERIMENTAL, per-job opt-in only (VIDEO-07A). Never run; no fit, speed or quality is claimed. The "
            "weights are not downloaded (VIDEO-07B needs the owner's yes). Never a task default."
        ),
        backend_defaults={
            "workflow_family": "wan_magref",
            "transport": "local_comfy",
            "output_transport": "comfy_view",
            "default_negative_prompt": WAN_A14B_DEFAULT_NEGATIVE,
            "history_timeout_seconds": 3600,
            "picker_default": False,
            "make_video_default": False,
            "frame_count_policy": dict(WAN_MAGREF_FRAME_COUNT_POLICY),
            "output_policy": {"mode": "frames", "fps": WAN_MAGREF_FRAME_COUNT_POLICY["fps"]},
            "runtime_policy": {
                "release_owned_runtime_after_job": True,
                "required_launch_flags": list(WAN_A14B_REQUIRED_LAUNCH_FLAGS),
            },
            "provenance": {
                "qualification": "NOT QUALIFIED: VIDEO-07A offline tests only, no physical run",
                "upstream_repo": WAN_MAGREF_SOURCE_REPO,
                "weights_repo": WAN_MAGREF_UNET_REPO,
                "weights_revision": WAN_MAGREF_UNET_REVISION,
                "license": (
                    "Apache-2.0 for the MAGREF code and the Wan2.1 base model; the MAGREF weights repository "
                    "states none (owner accepted for private non-commercial use, 2026-12-15)"
                ),
                "files": {name: digest for _id, name, _hint, digest in WAN_MAGREF_MODEL_FILES},
            },
            "source_preparation": {
                "resize_policy": "cover_resize_center_crop",
                "portrait_target": {"width": 480, "height": 832},
                "landscape_target": {"width": 832, "height": 480},
                "square_orientation": "portrait",
            },
            "operator_projection": {
                "not_task_default": True,
                "fixed_settings": {
                    "fps": 16,
                    "steps": 30,
                    "cfg": 5,
                    "sampler": "uni_pc",
                    "scheduler": "simple",
                    "shift": 5,
                    "weights": "fp8_e4m3fn, 17.1 GB (not downloaded)",
                    "geometry": "source-aware: portrait 480x832; landscape 832x480",
                },
            },
            "prompt_template": graph,
        },
    )


__all__ = [
    "WAN_MAGREF_FRAME_COUNT_POLICY",
    "WAN_MAGREF_ID",
    "WAN_MAGREF_MODEL_FILES",
    "WAN_MAGREF_UNET_SHA256",
    "WAN_MAGREF_VERSION",
    "build_wan_magref_spec",
]
