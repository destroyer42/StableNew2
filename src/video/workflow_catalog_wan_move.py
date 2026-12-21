"""Wan-Move: a picture moved along drawn paths (MOVE-A), experimental and hidden.

One workflow on stock ComfyUI 0.38.0 nodes.  The job carries the compiled point
tracks (``src.video.movement_paths``) as ``workflow_inputs["track_coords"]``;
without them the compiler refuses it.  It declares ``WORKFLOW_CAP_MOTION_PATHS``,
which keeps it out of every task and engine list until a drawing screen exists.

Settings are the official ComfyUI template's.  Nothing here has run: no fit,
speed or quality is claimed, so no resource floor is declared either.
"""

from __future__ import annotations

from typing import Any

from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_DEFAULT_NEGATIVE,
    WAN_A14B_MODEL_FILES,
    WAN_A14B_REPACKAGED_REPO,
    WAN_A14B_REPACKAGED_REVISION,
    WAN_A14B_REQUIRED_LAUNCH_FLAGS,
)
from src.video.workflow_catalog_wan_animate2 import WAN_ANIMATE2_MODEL_FILES
from src.video.workflow_contracts import (
    WORKFLOW_CAP_LOCAL_PROCESS_REQUIRED,
    WORKFLOW_CAP_MOTION_PATHS,
    WorkflowDependencySpec,
    WorkflowInputBinding,
    WorkflowOutputBinding,
    WorkflowSpec,
)

WAN_MOVE_ID = "wan21_wanmove_i2v_v1"
WAN_MOVE_VERSION = "1.0.0"
#: The input the job path fills with ``CompiledTracks.track_coords``.
WAN_MOVE_TRACKS_INPUT = "track_coords"

WAN_MOVE_UNET = "Wan21-WanMove_fp8_scaled_e4m3fn_KJ.safetensors"
WAN_MOVE_LORA = "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors"
# Hugging Face commit ids; each holds the file at the SHA-256 below (metadata read, not downloaded).
WAN_MOVE_UNET_REPO = "Kijai/WanVideo_comfy_fp8_scaled"
WAN_MOVE_UNET_REVISION = "033a4e487f60220b3d6e469599a6aebc46e13cee"
WAN_MOVE_LORA_REPO = "Kijai/WanVideo_comfy"
WAN_MOVE_LORA_REVISION = "8260d429d19fd7a72304cad059160b95d843913f"

_A14B_PINS = {entry[0]: entry for entry in WAN_A14B_MODEL_FILES}
_TEXT_ENCODER = _A14B_PINS["wan_a14b_text_encoder"]
_VAE = _A14B_PINS["wan_a14b_vae"]
_CLIP_VISION = next(
    entry for entry in WAN_ANIMATE2_MODEL_FILES if entry[0] == "wan_animate2_clip_vision"
)

#: (dependency id, filename, loader input, SHA-256)
WAN_MOVE_MODEL_FILES: tuple[tuple[str, str, str, str], ...] = (
    (
        "wan_move_unet",
        WAN_MOVE_UNET,
        "UNETLoader.unet_name",
        "88aa449ce87dae29f3e6c1ec1c6107ba1a2d5057e6547ac1720d75c71eac32e9",
    ),
    (
        "wan_move_lora",
        WAN_MOVE_LORA,
        "LoraLoaderModelOnly.lora_name",
        "85c4a61c30e0497aa44b91d93a893b624708461a56fe5485183b28fa07e2dfb3",
    ),
    ("wan_move_text_encoder", _TEXT_ENCODER[1], _TEXT_ENCODER[2], _TEXT_ENCODER[3]),
    ("wan_move_vae", _VAE[1], _VAE[2], _VAE[3]),
    ("wan_move_clip_vision", _CLIP_VISION[1], _CLIP_VISION[2], _CLIP_VISION[3]),
)

WAN_MOVE_FRAME_COUNT_POLICY: dict[str, int] = {
    "default": 81,
    "minimum": 17,
    # MOVE-81: trained for 5 s at 16 fps (81 frames); up to 121 is allowed with the long-clip advisory above 81
    # (``advisory_above``, read by src/video/workflow_frame_count.py).  Longer clips have not been run.
    "maximum": 121,
    "advisory_above": 81,
    "step": 4,
    "offset": 1,
    "fps": 16,
}


def _graph() -> dict[str, Any]:
    def node(kind: str, **inputs: Any) -> dict[str, Any]:
        return {"class_type": kind, "inputs": inputs}

    files = {entry[0]: entry[1] for entry in WAN_MOVE_MODEL_FILES}
    return {
        "1": node("UNETLoader", unet_name=files["wan_move_unet"], weight_dtype="default"),
        "2": node(
            "LoraLoaderModelOnly",
            model=["1", 0],
            lora_name=files["wan_move_lora"],
            strength_model=1.0,
        ),
        "3": node("ModelSamplingSD3", model=["2", 0], shift=8.0),
        "4": node(
            "CLIPLoader",
            clip_name=files["wan_move_text_encoder"],
            type="wan",
            device="default",
        ),
        "5": node("VAELoader", vae_name=files["wan_move_vae"]),
        "6": node("CLIPVisionLoader", clip_name=files["wan_move_clip_vision"]),
        "7": node("LoadImage", image="{{input.source_image}}"),
        "8": node("CLIPVisionEncode", clip_vision=["6", 0], image=["7", 0], crop="none"),
        "9": node("CLIPTextEncode", clip=["4", 0], text="{{input.prompt}}"),
        "10": node("CLIPTextEncode", clip=["4", 0], text="{{input.negative_prompt}}"),
        "11": node("WanMoveTracksFromCoords", track_coords="{{input.track_coords}}"),
        "12": node(
            "WanMoveTrackToVideo",
            positive=["9", 0],
            negative=["10", 0],
            vae=["5", 0],
            tracks=["11", 0],
            strength=1.0,
            width="{{input.target_width}}",
            height="{{input.target_height}}",
            length="{{input.frame_count}}",
            batch_size=1,
            start_image=["7", 0],
            clip_vision_output=["8", 0],
        ),
        "13": node(
            "KSampler",
            model=["3", 0],
            seed="{{input.seed}}",
            steps=6,
            cfg=1.0,
            sampler_name="er_sde",
            scheduler="simple",
            positive=["12", 0],
            negative=["12", 1],
            latent_image=["12", 2],
            denoise=1.0,
        ),
        "14": node("VAEDecode", samples=["13", 0], vae=["5", 0]),
        "15": node(
            "SaveImage",
            images=["14", 0],
            filename_prefix="stablenew/wan_move_{{request.job_id}}",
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


def build_wan_move_spec() -> WorkflowSpec:
    graph = _graph()
    stock_nodes = sorted({node["class_type"] for node in graph.values()})
    return WorkflowSpec(
        workflow_id=WAN_MOVE_ID,
        workflow_version=WAN_MOVE_VERSION,
        backend_id="comfy",
        display_name="Wan-Move drawn paths (experimental)",
        description=(
            "Experimental Wan-Move image-to-video on stock ComfyUI nodes: one source image, a "
            "prompt and point tracks compiled from drawn movement paths. 480p class, 81 frames at 16 fps "
            "as trained, up to 121 with an advisory above 81. Not run or qualified."
        ),
        capability_tags=(WORKFLOW_CAP_LOCAL_PROCESS_REQUIRED, WORKFLOW_CAP_MOTION_PATHS),
        input_bindings=(
            _binding("source_image", "input_image_path", "Source image to move (required)."),
            _binding("prompt", "prompt", "Prompt describing the movement (required)."),
            _binding(
                "negative_prompt",
                "negative_prompt",
                "Negative prompt (a default is applied when empty; no effect at CFG 1).",
                required=False,
            ),
            _binding(
                WAN_MOVE_TRACKS_INPUT,
                f"workflow_inputs.{WAN_MOVE_TRACKS_INPUT}",
                "Point tracks compiled from the drawn paths for this size and length (required).",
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
                for dependency_id, filename, loader_input, digest in WAN_MOVE_MODEL_FILES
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
        governance_state="experimental",
        pinned_revision=f"catalog:{WAN_MOVE_ID}@{WAN_MOVE_VERSION}",
        governance_notes=(
            "EXPERIMENTAL and hidden: no task or engine list offers it, and it runs only with an "
            "explicit per-job opt-in. Never run; no fit, speed or quality is claimed (MOVE-A)."
        ),
        backend_defaults={
            "workflow_family": "wan_move",
            "transport": "local_comfy",
            "output_transport": "comfy_view",
            "default_negative_prompt": WAN_A14B_DEFAULT_NEGATIVE,
            "history_timeout_seconds": 1800,
            "picker_default": False,
            "make_video_default": False,
            "frame_count_policy": dict(WAN_MOVE_FRAME_COUNT_POLICY),
            "output_policy": {"mode": "frames", "fps": WAN_MOVE_FRAME_COUNT_POLICY["fps"]},
            "runtime_policy": {
                "release_owned_runtime_after_job": True,
                "required_launch_flags": list(WAN_A14B_REQUIRED_LAUNCH_FLAGS),
            },
            "provenance": {
                "qualification": "none: not run (MOVE-A, code only)",
                "comfyui_version": "0.38.0",
                "comfyui_revision": "6b747c0428c343e1417219641db93a4fb7cb69ae",
                "upstream_repo": WAN_MOVE_UNET_REPO,
                "upstream_revision": WAN_MOVE_UNET_REVISION,
                "lora_repo": WAN_MOVE_LORA_REPO,
                "lora_revision": WAN_MOVE_LORA_REVISION,
                "repackaged_repo": WAN_A14B_REPACKAGED_REPO,
                "repackaged_revision": WAN_A14B_REPACKAGED_REVISION,
                "license": "Apache-2.0 (Wan-Move); none stated for the converted distillation LoRA",
                "files": {name: digest for _id, name, _hint, digest in WAN_MOVE_MODEL_FILES},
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
                    "steps": 6,
                    "cfg": 1,
                    "sampler": "er_sde",
                    "scheduler": "simple",
                    "shift": 8,
                    "lora": "lightx2v step distillation, strength 1.0 (fixed)",
                    "path_strength": 1.0,
                    "geometry": "source-aware: portrait 480x832; landscape 832x480",
                },
            },
            "prompt_template": graph,
        },
    )


__all__ = [
    "WAN_MOVE_FRAME_COUNT_POLICY",
    "WAN_MOVE_ID",
    "WAN_MOVE_MODEL_FILES",
    "WAN_MOVE_TRACKS_INPUT",
    "WAN_MOVE_VERSION",
    "build_wan_move_spec",
]
