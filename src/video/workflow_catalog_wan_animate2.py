"""Wan-Animate-2 experimental workflow specs (PR-VID-190 part 2).

For real-world testing on the StableNew-managed ComfyUI v0.37.0 runtime.  Built node-for-node from
the PR-VID-184R/S qualified flat graph (sha256 ``9ef8dae4...``): the same four pinned files,
``WanAnimate2ToVideo``, lcm/simple, 10 steps, shift 5, cfg 1 and the stock Wan negative prompt, with
``WanAnimate2Cache`` and context windows off, exactly as qualified.  StableNew binds the reference
image, prompt, seed, frozen geometry and frozen frame count; output is encoded with stock
``CreateVideo``/``SaveVideo`` (mp4), like the TI2V workflow.

Two declarative specs rather than one spec with a conditional branch, so the generic compiler never
needs workflow-specific logic:

* **prompt motion** - reference image + prompt; the node's optional ``pose_video`` is left
  unconnected.  This mode was not part of the PR-VID-184 qualification; it is exposed precisely so
  the owner can evaluate it.
* **driving video** - adds a raw human driving video whose body motion is transferred (the
  qualified mode).  ``WanAnimate2ToVideo`` VAE-encodes the frames directly; no pose preprocessing.

The qualified launch policy (``--disable-pinned-memory``) is a declared runtime requirement, and the
StableNew-owned runtime is released after every job.

Versions (PR-VID-192): ``1.0.0`` is the exact PR-VID-191 graph, kept registered unchanged so its
jobs replay against the identical pinned graph.  ``1.1.0`` binds the controls the pinned ComfyUI
v0.37.0 ``WanAnimate2ToVideo`` node actually honors (see ``docs/Subsystems/Video/
PR-VID-192_Animate2_Control_Truth.md``): a distinct Motion Prompt wired to ``positive_pose``, pose
strength, the pose window and reference-image strength, plus an honest description of prompt mode.
Every control default equals the node's own default, and generic ``motion_profile`` is not declared
by either version because no node input honors it.

``1.2.0`` (PR-COMFY-RUNTIME-100) is the identical ``1.1.0`` graph, controls and model hashes,
requalified on the repo-owned managed ComfyUI v0.38.0 runtime (Python 3.13, Torch 2.14.0+cu130); only
its qualification provenance differs.  ``1.0.0`` and ``1.1.0`` stay registered, byte-identical, and
keep their v0.37.0 provenance, so earlier jobs replay against the exact graph they froze.

``1.3.0`` (PR-VID-ANIMATE-CK-WARM, driving-video workflow only) is again the identical ``1.2.0`` graph, controls and
model hashes.  It declares two operator-level launch settings measured in the 2026-11-25 benchmark: the StableNew-owned
ComfyUI is launched with Comfy Kitchen attention (``--use-ck-attention``, verified at startup exactly like the A14B CK
profile) and is kept warm for an idle grace between jobs.  It is the newest revision, so the picker offers it by default;
``1.2.0`` stays registered, byte-identical, as the no-CK baseline and for replay.

``1.4.0`` (LIM-LONG, driving-video workflow only; LIMITS-AUDIT V3) is the identical ``1.3.0`` graph, controls, model hashes
and CK/keep-warm launch, with the length maximum raised from 81 to 121 frames (5 s at 24 fps), a long-clip advisory above
81 frames and the history timeout scaled to match.  It is opt-in only (``picker_default: false``): the picker keeps
offering ``1.3.0`` and a driver keeps its 81-frame longest clip until the owner decides otherwise; ``1.4.0`` is reached
by an explicit version with the job's own experimental opt-in.  ``1.3.0`` keeps its 81-frame cap for replay.  Prompt mode is retired from the picker and gets no
new revision.

ANIM-LONG (``docs/work_packages/ANIM-LONG_follow_whole_driver.md``) adds three experimental, opt-in, never-picker versions
and leaves every earlier one byte-identical: ``wan_animate2_drive_i2v_v1`` 1.5.0 is the 1.4.0 graph with
``WanAnimate2Cache`` on the model path, and the new id ``wan_animate2_drive_continue_i2v_v1`` 1.0.0 / 1.1.0 (without / with
the cache) is the continuation segment of a "follow the whole driving video" clip: the original picture is the identity
reference and the carried frame is the node's ``continue_motion``.  The continuation workflow is sequence-only.
"""

from __future__ import annotations

from typing import Any

from src.video.workflow_catalog_animate2_frames import FRAMES_VARIANTS, video_variant
from src.video.workflow_catalog_comfy_048 import comfy_048_base, pairs_on_comfy_048
from src.video.workflow_contracts import (
    WORKFLOW_CAP_LOCAL_PROCESS_REQUIRED,
    WORKFLOW_CAP_POSE_VIDEO,
    WorkflowDependencySpec,
    WorkflowInputBinding,
    WorkflowOutputBinding,
    WorkflowSpec,
)
from src.video.workflow_controls import OPERATOR_CONTROLS_KEY, ORDERED_PAIRS_KEY

WAN_ANIMATE2_PROMPT_ID = "wan_animate2_prompt_i2v_v1"
WAN_ANIMATE2_DRIVE_ID = "wan_animate2_drive_i2v_v1"
#: ANIM-LONG: the continuation segment of a "follow the whole driving video" clip (its own id: it re-anchors on the
#: original picture and takes the carried frame as ``continue_motion``; see ``VUX-9d_continue_motion_spike.md``).
WAN_ANIMATE2_CONTINUE_ID = "wan_animate2_drive_continue_i2v_v1"
#: ANIM-LONG: the version of the drive workflow with ``WanAnimate2Cache`` on its model path (1.4.0's graph otherwise),
#: and the continuation workflow's two versions (without and with the cache).  All opt-in, never the picker's version.
WAN_ANIMATE2_CACHE_VERSION = "1.5.0"
WAN_ANIMATE2_CONTINUE_VERSION = "1.0.0"
WAN_ANIMATE2_CONTINUE_CACHE_VERSION = "1.1.0"
#: The graph's node ids for the cache and the carried-frame loader (stable, so a test can pin the shape).
WAN_ANIMATE2_CACHE_NODE_ID = "25"
WAN_ANIMATE2_CARRIED_NODE_ID = "24"
WAN_ANIMATE2_CACHE_NODE = "WanAnimate2Cache"
#: Where the cache keeps what it stores and at what precision (the node's own defaults).  ``cpu`` is RAM: this PC has
#: 48 GB, and the node's description puts the cache at about 12.5 GB at 480x832 / 81 frames.
WAN_ANIMATE2_CACHE_DEVICE = "cpu"
WAN_ANIMATE2_CACHE_DTYPE = "default"
#: With the cache the host needs more free RAM than the plain 16 GB floor (a warning, never a block).
WAN_ANIMATE2_CACHE_MIN_RAM_GB = 32.0
WAN_ANIMATE2_QUALIFIED_GRAPH_SHA256 = (
    "9ef8dae44d330e5af05c70fccd02d86d0855b4fb983d1913f8f7f8a012c3928c"
)
WAN_ANIMATE2_MODEL_FILES = (
    (
        "wan_animate2_unet",
        "wan_animate_2_distill_int8_convrot.safetensors",
        "UNETLoader.unet_name",
        "d2e566ecac3f164cb1a6b63dc7d868d6678c9affa49fbceb3abe4f9458f89c8a",
    ),
    (
        "wan_animate2_text_encoder",
        "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
        "CLIPLoader.clip_name",
        "c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68",
    ),
    (
        "wan_animate2_vae",
        "Wan2_1_VAE_bf16.safetensors",
        "VAELoader.vae_name",
        "1ab9a32cc2c740f6e39d80d367ce5dcc28db8c71b79b28670546b8973e9d75f9",
    ),
    (
        "wan_animate2_clip_vision",
        "clip_vision_h.safetensors",
        "CLIPVisionLoader.clip_name",
        "64a7ef761bfccbadbaa3da77366aac4185a6c58fa5de5f589b42a65bcc21f161",
    ),
)
WAN_ANIMATE2_BASE_NODES = (
    "UNETLoader",
    "CLIPLoader",
    "VAELoader",
    "CLIPVisionLoader",
    "CLIPVisionEncode",
    "CLIPTextEncode",
    "LoadImage",
    "ModelSamplingSD3",
    "WanAnimate2ToVideo",
    "BasicScheduler",
    "KSamplerSelect",
    "SamplerCustom",
    "TrimVideoLatent",
    "VAEDecode",
    "CreateVideo",
    "SaveVideo",
)
WAN_ANIMATE2_DRIVE_NODES = (
    "LoadVideo",
    "GetVideoComponents",
    "ResizeImageMaskNode",
    "ImageFromBatch",
)
# The stock Wan negative prompt, verbatim from the qualified graph.
WAN_ANIMATE2_DEFAULT_NEGATIVE = (
    "色调艳丽，过曝，静态，细节"
    "模糊不清，字幕，风格，作品"
    "，画作，画面，静止，整体发"
    "灰，最差质量，低质量，JPEG压"
    "缩残留，丑陋的，残缺的，多"
    "余的手指，画得不好的手部，"
    "画得不好的脸部，畸形的，毁"
    "容的，形态畸形的肢体，手指"
    "融合，静止不动的画面，杂乱"
    "的背景，三条腿，背景人很多"
    "，倒着走"
)
# 41 frames is the qualified length; the maximum is the longest length accepted on the target
# workstation in PR-VID-190 real acceptance.
WAN_ANIMATE2_FRAME_COUNT_POLICY = {
    "default": 41,
    "minimum": 17,
    "maximum": 81,
    "step": 4,
    "offset": 1,
    "fps": 24,
}
# LIM-LONG: 1.4.0 raises the maximum to 121 frames; lengths above 81 show the long-clip advisory (``advisory_above``).
WAN_ANIMATE2_LONG_VERSION = "1.4.0"
WAN_ANIMATE2_LONG_FRAME_COUNT_POLICY = {
    **WAN_ANIMATE2_FRAME_COUNT_POLICY,
    "maximum": 121,
    "advisory_above": 81,
}
# 1,200 s covers an 81-frame clip (326-406 s warm, longer cold; PR-VID-184R: 164 s for 41 frames with a cold load).  The
# wait scales with the clip: 1,200 * 121 / 81 = 1,793 s, rounded up to 1,800 s.  Generation cost grows faster than
# linearly with length (attention), so the GPU plan (docs/work_packages/LIM-LONG_121_frame_clips.md) re-checks it.
WAN_ANIMATE2_LONG_HISTORY_TIMEOUT_SECONDS = 1800
WAN_ANIMATE2_REQUIRED_LAUNCH_FLAGS = ("--disable-pinned-memory",)
WAN_ANIMATE2_BASELINE_VERSION = "1.0.0"
WAN_ANIMATE2_CONTROLS_VERSION = "1.1.0"
# PR-COMFY-RUNTIME-100: the identical 1.1.0 graph, controls and model hashes, requalified on the
# repo-owned managed ComfyUI v0.38.0 runtime (Python 3.13, Torch 2.14.0+cu130).  Only the
# qualification provenance differs from 1.1.0; config/managed_comfy_runtime.json owns the runtime.
WAN_ANIMATE2_RUNTIME_VERSION = "1.2.0"
WAN_ANIMATE2_RUNTIME_PROVENANCE: dict[str, Any] = {
    "qualification": (
        "PR-VID-184R/PR-VID-184S graph; PR-VID-192 control bindings; PR-COMFY-RUNTIME-100 managed "
        "ComfyUI v0.38.0 runtime (Python 3.13, Torch 2.14.0+cu130)"
    ),
    "comfyui_version": "0.38.0",
    "comfyui_revision": "6b747c0428c343e1417219641db93a4fb7cb69ae",
}
# PR-VID-ANIMATE-CK-WARM: the identical 1.2.0 graph, launched with Comfy Kitchen attention and kept warm between jobs.
WAN_ANIMATE2_SPEED_VERSION = "1.3.0"
WAN_ANIMATE2_KEEP_WARM_SECONDS = 120
WAN_ANIMATE2_CK_ATTENTION_PROFILE = "ck"
WAN_ANIMATE2_SPEED_PROVENANCE: dict[str, Any] = {
    "qualification": (
        "PR-VID-184R/PR-VID-184S graph; PR-VID-192 control bindings; PR-COMFY-RUNTIME-100 managed ComfyUI v0.38.0 "
        "runtime (Python 3.13, Torch 2.14.0+cu130); PR-VID-ANIMATE-CK-WARM launch profile (experimental, not QUALIFIED "
        "by the ledger)"
    ),
    "comfyui_version": "0.38.0",
    "comfyui_revision": "6b747c0428c343e1417219641db93a4fb7cb69ae",
    "speed_evidence": (
        "2026-11-25 operator benchmark, 81 frames, three aligned cases on a warm runtime: CK median 326.3 s against "
        "405.8 s without CK (-19.6%); both profiles deterministic; CK output close but not identical (PSNR 32.7-41.5 dB, "
        "SSIM 0.976-0.991); the owner reviewed three blind side-by-side clips and saw no artifacts or differences"
    ),
}
_V037_PROVENANCE: dict[str, Any] = {
    "comfyui_version": "0.37.0",
    "comfyui_revision": "73c9bad4d21e7addbe1d13bc92eee0f1431b017d",
}

# Operator controls bound to real ``WanAnimate2ToVideo`` inputs on the pinned ComfyUI v0.37.0.  Ranges
# and defaults are the node's own (comfy_extras/nodes_wan.py, revision 73c9bad4); help paraphrases its
# tooltips.  ``pose_prompt`` maps to ``positive_pose`` ("describes the motion rather than the
# character; defaults to positive"), so an empty Motion Prompt is frozen as the appearance prompt --
# exactly the node's own default, but now explicit in the immutable job.
_REFERENCE_STRENGTH_CONTROL: dict[str, Any] = {
    "name": "reference_image_strength",
    "kind": "number",
    "label": "Reference Image Strength",
    "default": 1.0,
    "minimum": 0.0,
    "maximum": 10.0,
    "step": 0.01,
    "help": (
        "How strongly generated frames attend to the reference image. 1.0 is the trained behavior; "
        "below 1.0 loosens identity/appearance adherence, above tightens it against drift."
    ),
}
_DRIVE_CONTROLS: tuple[dict[str, Any], ...] = (
    {
        "name": "pose_prompt",
        "kind": "text",
        "label": "Motion Prompt",
        "fallback_field": "prompt",
        "help": (
            "Describes ONLY the motion to transfer (feeds the model's positive_pose branch). Leave "
            "empty to reuse the appearance/background prompt, which is the runtime default."
        ),
    },
    {
        "name": "pose_strength",
        "kind": "number",
        "label": "Pose Strength",
        "default": 1.0,
        "minimum": 0.0,
        "maximum": 10.0,
        "step": 0.01,
        "help": (
            "Scales the driving video's influence on motion. 1.0 is the trained behavior; below "
            "weakens adherence, above amplifies. 0.0 mutes it but does not fully remove it."
        ),
    },
    {
        "name": "pose_start_percent",
        "kind": "number",
        "label": "Pose Start %",
        "default": 0.0,
        "minimum": 0.0,
        "maximum": 1.0,
        "step": 0.01,
        "help": "Fraction of sampling at which the driving-video influence starts (0-1).",
    },
    {
        "name": "pose_end_percent",
        "kind": "number",
        "label": "Pose End %",
        "default": 1.0,
        "minimum": 0.0,
        "maximum": 1.0,
        "step": 0.01,
        "help": (
            "Fraction of sampling at which the driving-video influence ends (0-1). Motion is mostly "
            "established early, so e.g. 0.7 can loosen fine detail while keeping the choreography."
        ),
    },
    _REFERENCE_STRENGTH_CONTROL,
)
_PROMPT_CONTROLS: tuple[dict[str, Any], ...] = (_REFERENCE_STRENGTH_CONTROL,)


def _prompt_template(
    *,
    driving_video: bool,
    controlled: bool = False,
    continuation: bool = False,
    cache: bool = False,
) -> dict[str, Any]:
    animate_inputs: dict[str, Any] = {
        "positive": ["5", 0],
        "negative": ["6", 0],
        "vae": ["3", 0],
        "reference_image": ["7", 0],
        "clip_vision_output": ["8", 0],
        "width": "{{input.target_width}}",
        "height": "{{input.target_height}}",
        "length": "{{input.frame_count}}",
        "batch_size": 1,
        "video_frame_offset": 0,
        "pose_strength": 1.0,
        "pose_start_percent": 0.0,
        "pose_end_percent": 1.0,
        "reference_image_strength": 1.0,
    }
    template: dict[str, Any] = {
        "1": {
            "class_type": "UNETLoader",
            "inputs": {
                "unet_name": "wan_animate_2_distill_int8_convrot.safetensors",
                "weight_dtype": "default",
            },
        },
        "2": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                "type": "wan",
                "device": "default",
            },
        },
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "Wan2_1_VAE_bf16.safetensors"}},
        "4": {
            "class_type": "CLIPVisionLoader",
            "inputs": {"clip_name": "clip_vision_h.safetensors"},
        },
        "5": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": "{{input.prompt}}", "clip": ["2", 0]},
        },
        "6": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": "{{input.negative_prompt}}", "clip": ["2", 0]},
        },
        "7": {"class_type": "LoadImage", "inputs": {"image": "{{input.source_image}}"}},
        "8": {
            "class_type": "CLIPVisionEncode",
            "inputs": {"clip_vision": ["4", 0], "image": ["7", 0], "crop": "none"},
        },
        "9": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 5.0}},
        "10": {"class_type": "WanAnimate2ToVideo", "inputs": animate_inputs},
        # As qualified: sigmas come from the unshifted model; sampling uses the shifted one.
        "11": {
            "class_type": "BasicScheduler",
            "inputs": {"model": ["1", 0], "scheduler": "simple", "steps": 10, "denoise": 1.0},
        },
        "12": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "lcm"}},
        "13": {
            "class_type": "SamplerCustom",
            "inputs": {
                "model": ["9", 0],
                "positive": ["10", 0],
                "negative": ["10", 1],
                "sampler": ["12", 0],
                "sigmas": ["11", 0],
                "latent_image": ["10", 2],
                "add_noise": True,
                "noise_seed": "{{input.seed}}",
                "cfg": 1.0,
            },
        },
        "14": {
            "class_type": "TrimVideoLatent",
            "inputs": {"samples": ["13", 0], "trim_amount": ["10", 3]},
        },
        "15": {"class_type": "VAEDecode", "inputs": {"samples": ["14", 0], "vae": ["3", 0]}},
        "16": {"class_type": "CreateVideo", "inputs": {"images": ["15", 0], "fps": 24.0}},
        "17": {
            "class_type": "SaveVideo",
            "inputs": {
                "video": ["16", 0],
                "filename_prefix": "stablenew/wan_animate2_{{request.job_id}}",
                "format": "auto",
                "codec": "auto",
            },
        },
    }
    if driving_video:
        template["18"] = {"class_type": "LoadVideo", "inputs": {"file": "{{input.pose_video}}"}}
        template["19"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["18", 0]}}
        template["20"] = {
            "class_type": "ResizeImageMaskNode",
            "inputs": {
                "input": ["19", 0],
                "resize_type": "scale dimensions",
                "resize_type.width": "{{input.target_width}}",
                "resize_type.height": "{{input.target_height}}",
                "resize_type.crop": "center",
                "scale_method": "area",
            },
        }
        template["21"] = {
            "class_type": "ImageFromBatch",
            "inputs": {"image": ["20", 0], "batch_index": 0, "length": 1},
        }
        template["22"] = {
            "class_type": "CLIPVisionEncode",
            "inputs": {"clip_vision": ["4", 0], "image": ["21", 0], "crop": "none"},
        }
        animate_inputs["pose_video"] = ["20", 0]
        animate_inputs["clip_vision_output_pose"] = ["22", 0]
    if controlled:
        animate_inputs["reference_image_strength"] = "{{input.reference_image_strength}}"
        if driving_video:
            # A distinct motion-only prompt for the pose branch (the node otherwise reuses `positive`).
            template["23"] = {
                "class_type": "CLIPTextEncode",
                "inputs": {"text": "{{input.pose_prompt}}", "clip": ["2", 0]},
            }
            animate_inputs["positive_pose"] = ["23", 0]
            animate_inputs["pose_strength"] = "{{input.pose_strength}}"
            animate_inputs["pose_start_percent"] = "{{input.pose_start_percent}}"
            animate_inputs["pose_end_percent"] = "{{input.pose_end_percent}}"
    if continuation:
        # ANIM-LONG (VUX-9d section 3.2): the original picture is the identity reference (and its CLIP vision), the
        # carried frame is pinned as the first generated frame.  ``video_frame_offset`` stays the literal 0: the
        # segment's own driver window does the seeking.
        template["7"]["inputs"]["image"] = "{{input.identity_image}}"
        template[WAN_ANIMATE2_CARRIED_NODE_ID] = {
            "class_type": "LoadImage",
            "inputs": {"image": "{{input.source_image}}"},
        }
        animate_inputs["continue_motion"] = [WAN_ANIMATE2_CARRIED_NODE_ID, 0]
    if cache:
        # ANIM-LONG: the pose-branch cache sits on the model path between the shifted model and the sampler.
        template[WAN_ANIMATE2_CACHE_NODE_ID] = {
            "class_type": WAN_ANIMATE2_CACHE_NODE,
            "inputs": {
                "model": ["9", 0],
                "device": WAN_ANIMATE2_CACHE_DEVICE,
                "dtype": WAN_ANIMATE2_CACHE_DTYPE,
            },
        }
        template["13"]["inputs"]["model"] = [WAN_ANIMATE2_CACHE_NODE_ID, 0]
    return template


def _bindings(
    *, driving_video: bool, controlled: bool = False, continuation: bool = False
) -> tuple[WorkflowInputBinding, ...]:
    bindings = [
        WorkflowInputBinding(
            binding_name="source_image",
            source_field="input_image_path",
            backend_key="source_image",
            description=(
                "The carried frame: the last frame of the segment before, pinned as this segment's first frame "
                "(required)."
                if continuation
                else "Reference image: the character whose appearance is animated (required)."
            ),
        ),
        WorkflowInputBinding(
            binding_name="prompt",
            source_field="prompt",
            backend_key="prompt",
            description=(
                (
                    "Appearance / background prompt: the character, background and viewpoint, not "
                    "the action (required)."
                    if driving_video
                    else "Prompt describing the character and scene (required); with no driving "
                    "video it can only weakly influence motion."
                )
                if controlled
                else "Prompt describing the character and the motion (required)."
            ),
        ),
        WorkflowInputBinding(
            binding_name="negative_prompt",
            source_field="negative_prompt",
            backend_key="negative_prompt",
            required=False,
            description="Negative prompt (the qualified stock Wan negative applies when empty).",
        ),
        WorkflowInputBinding(
            binding_name="seed",
            source_field="stage_config.seed",
            backend_key="seed",
            description="Sampler seed recorded in the immutable job for exact replay.",
        ),
        WorkflowInputBinding(
            binding_name="target_width",
            source_field="stage_config.source_preparation.target_dimensions.width",
            backend_key="target_width",
            description="Frozen source-aware target width selected before queue admission.",
        ),
        WorkflowInputBinding(
            binding_name="target_height",
            source_field="stage_config.source_preparation.target_dimensions.height",
            backend_key="target_height",
            description="Frozen source-aware target height selected before queue admission.",
        ),
        WorkflowInputBinding(
            binding_name="frame_count",
            source_field="stage_config.frame_count",
            backend_key="frame_count",
            description="Generated frame count, frozen at admission (a legal 4n+1 length).",
        ),
    ]
    if continuation:
        bindings.append(
            WorkflowInputBinding(
                binding_name="identity_image",
                source_field="stage_config.source_preparation.prepared_image_path",
                backend_key="identity_image",
                description=(
                    "Identity reference: the sequence's original prepared picture (segment 0's source), frozen once "
                    "per job, so every segment re-anchors on the picture the clip started from."
                ),
            )
        )
    if driving_video:
        bindings.append(
            WorkflowInputBinding(
                binding_name="pose_video",
                source_field="stage_config.pose_video_path",
                backend_key="pose_video",
                description=(
                    "Driving video (required): a raw clip of a person whose body motion is "
                    "transferred to the reference character. No pose preprocessing is needed."
                ),
            )
        )
    if controlled:
        for control in _DRIVE_CONTROLS if driving_video else _PROMPT_CONTROLS:
            bindings.append(
                WorkflowInputBinding(
                    binding_name=control["name"],
                    source_field=f"stage_config.{OPERATOR_CONTROLS_KEY}.{control['name']}",
                    backend_key=control["name"],
                    description=str(control["help"]),
                )
            )
    return tuple(bindings)


def _build(
    *,
    workflow_id: str,
    driving_video: bool,
    controlled: bool = False,
    runtime_qualified: bool = False,
    speed_profile: bool = False,
    long_clips: bool = False,
    cache: bool = False,
    continuation: bool = False,
) -> WorkflowSpec:
    long_clips = long_clips or cache or continuation  # ANIM-LONG: built on the 1.4.0 envelope
    speed_profile = (
        speed_profile or long_clips
    )  # 1.4.0 is the 1.3.0 launch profile with a longer length envelope
    runtime_qualified = (
        runtime_qualified or speed_profile
    )  # 1.3.0 is the 1.2.0 graph with a launch profile
    controlled = controlled or runtime_qualified  # 1.2.0 is the 1.1.0 graph, requalified
    stock_nodes = WAN_ANIMATE2_BASE_NODES + (WAN_ANIMATE2_DRIVE_NODES if driving_video else ())
    capability_tags = (WORKFLOW_CAP_LOCAL_PROCESS_REQUIRED,) + (
        (WORKFLOW_CAP_POSE_VIDEO,) if driving_video else ()
    )
    if continuation:
        version = WAN_ANIMATE2_CONTINUE_CACHE_VERSION if cache else WAN_ANIMATE2_CONTINUE_VERSION
    elif cache:
        version = WAN_ANIMATE2_CACHE_VERSION
    elif long_clips:
        version = WAN_ANIMATE2_LONG_VERSION
    elif speed_profile:
        version = WAN_ANIMATE2_SPEED_VERSION
    elif runtime_qualified:
        version = WAN_ANIMATE2_RUNTIME_VERSION
    else:
        version = WAN_ANIMATE2_CONTROLS_VERSION if controlled else WAN_ANIMATE2_BASELINE_VERSION
    if controlled:
        mode = "Driving Video Motion" if driving_video else "Reference Image + Prompt"
        display_name = (
            _anim_long_display_name(cache=cache, continuation=continuation)
            if cache or continuation
            else f"Wan-Animate-2 {mode}, Long Clips (Experimental)"
            if long_clips
            else f"Wan-Animate-2 {mode} (Experimental)"
            if driving_video
            else f"Wan-Animate-2 {mode} (Experimental, subtle motion)"
        )
        how = (
            "A driving video supplies the body motion (the PR-VID-184R/S qualified mode). The "
            "appearance/background prompt describes the character and scene; a separate Motion "
            "Prompt describes only the motion. Pose strength, the pose window and reference-image "
            "strength are real model inputs."
            if driving_video
            else "There is no driving video, so the model's pose branch is skipped: motion comes "
            "only from the text prompt and is typically subtle. Wan-Animate-2 is built around a "
            "driving video; this mode is exploratory, not directed animation. Use Driving Video "
            "Motion for directed movement."
        )
    else:
        mode = "Driving Video Motion" if driving_video else "Prompt Motion"
        display_name = f"Wan-Animate-2 {mode} (Experimental)"
        how = (
            "A driving video supplies the body motion (the PR-VID-184R/S qualified mode) and the "
            "prompt describes the scene."
            if driving_video
            else "The prompt describes the motion; no driving video. This mode was not part of the "
            "PR-VID-184 qualification and is exposed for real-world testing."
        )
    return WorkflowSpec(
        workflow_id=workflow_id,
        workflow_version=version,
        backend_id="comfy",
        display_name=display_name,
        description=(
            "Experimental Wan-Animate-2 on the StableNew-managed ComfyUI (v0.37+). The reference "
            f"image sets the character's appearance. {how}"
        ),
        capability_tags=capability_tags,
        input_bindings=_bindings(
            driving_video=driving_video, controlled=controlled, continuation=continuation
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
                    description=f"{filename} (sha256 {digest[:16]}..., PR-VID-184R/S qualified)",
                )
                for dependency_id, filename, loader_input, digest in WAN_ANIMATE2_MODEL_FILES
            ),
            *(
                WorkflowDependencySpec(
                    dependency_id=f"node_{node.lower()}",
                    dependency_kind="stock_node",
                    locator=node,
                    description=f"Stock ComfyUI node {node}",
                )
                for node in stock_nodes
            ),
            *(
                (
                    WorkflowDependencySpec(
                        dependency_id=f"node_{WAN_ANIMATE2_CACHE_NODE.lower()}",
                        dependency_kind="stock_node",
                        locator=WAN_ANIMATE2_CACHE_NODE,
                        description=(
                            f"Stock ComfyUI node {WAN_ANIMATE2_CACHE_NODE} (experimental upstream; caches the pose "
                            "branch's per-block inputs)"
                        ),
                    ),
                )
                if cache
                else ()
            ),
            *(
                (
                    WorkflowDependencySpec(
                        dependency_id="input_wananimate2tovideo_continue_motion",
                        dependency_kind="node_input",
                        locator="continue_motion",
                        version_hint="WanAnimate2ToVideo",
                        description=(
                            "WanAnimate2ToVideo must accept the optional 'continue_motion' input (ComfyUI 0.38.0 "
                            "has it; an older build would reject the prompt)"
                        ),
                    ),
                )
                if continuation
                else ()
            ),
        ),
        governance_state="experimental",
        pinned_revision=f"catalog:{workflow_id}@{version}",
        governance_notes=(
            "EXPERIMENTAL: runs only with an explicit per-job opt-in, only on a StableNew-managed "
            "ComfyUI launched with --disable-pinned-memory; the owned runtime is released after "
            "every job (PR-VID-190)."
            + (
                " This revision also launches that ComfyUI with Comfy Kitchen attention (--use-ck-attention, verified at "
                f"startup with dynamic VRAM) and keeps it warm for {WAN_ANIMATE2_KEEP_WARM_SECONDS} s of idle between jobs; "
                "version 1.2.0 is the same graph without CK attention."
                if speed_profile
                else ""
            )
            + (
                " LIM-LONG: the length maximum is 121 frames (5 s at 24 fps) with a long-clip advisory above 81, the "
                "history timeout is 1,800 s, and nothing above 81 frames has a physical record until the "
                "owner-authorized run and rating sitting; version 1.3.0 keeps its 81-frame cap."
                if long_clips
                else ""
            )
            + (
                " ANIM-LONG: the model path carries WanAnimate2Cache (device cpu, dtype default), which stores the pose "
                "branch's per-block inputs once per pose window instead of recomputing them at every sampling step; "
                "about 12.5 GB of system RAM at 480x832 and 81 frames, more at 121. Opt-in, never the picker's version, "
                "no physical record."
                if cache
                else ""
            )
            + (
                " ANIM-LONG: a continuation segment of a whole-driver clip. The original picture is the identity "
                "reference and the carried frame is pinned as the first generated frame (continue_motion); the "
                "segment's own driver window does the seeking. It runs only as a later segment of that clip and is "
                "never offered or listed on its own. No physical record."
                if continuation
                else ""
            )
        ),
        backend_defaults={
            "workflow_family": "wan_animate2",
            "transport": "local_comfy",
            "output_transport": "comfy_view",
            "default_negative_prompt": WAN_ANIMATE2_DEFAULT_NEGATIVE,
            # PR-VID-184R: 164 s for 41 frames including a cold load; longer lengths scale up.
            "history_timeout_seconds": (
                WAN_ANIMATE2_LONG_HISTORY_TIMEOUT_SECONDS if long_clips else 1200
            ),
            **(
                {"picker_default": False} if long_clips else {}
            ),  # LIM-LONG: opt-in, never the picker's version
            # ANIM-LONG: a continuation segment runs only inside a whole-driver sequence; no list or task offers it.
            **({"sequence_only": True} if continuation else {}),
            "frame_count_policy": dict(
                WAN_ANIMATE2_LONG_FRAME_COUNT_POLICY
                if long_clips
                else WAN_ANIMATE2_FRAME_COUNT_POLICY
            ),
            "runtime_policy": {
                "release_owned_runtime_after_job": True,
                **(
                    {"keep_warm_between_jobs_seconds": WAN_ANIMATE2_KEEP_WARM_SECONDS}
                    if speed_profile
                    else {}
                ),
                "required_launch_flags": list(WAN_ANIMATE2_REQUIRED_LAUNCH_FLAGS),
            },
            "provenance": {
                "qualification": (
                    "PR-VID-184R/PR-VID-184S graph; PR-VID-192 control bindings (defaults equal the "
                    "pinned node defaults)"
                    if controlled
                    else "PR-VID-184R/PR-VID-184S (driving-video mode)"
                ),
                "qualified_graph_sha256": WAN_ANIMATE2_QUALIFIED_GRAPH_SHA256,
                **_V037_PROVENANCE,
                "files": {name: digest for _id, name, _hint, digest in WAN_ANIMATE2_MODEL_FILES},
                **(WAN_ANIMATE2_RUNTIME_PROVENANCE if runtime_qualified else {}),
                **(WAN_ANIMATE2_SPEED_PROVENANCE if speed_profile else {}),
                **(
                    {
                        "qualification": (
                            "1.3.0 graph, controls, model hashes and CK launch profile, 17..121 frames; NOT QUALIFIED "
                            "above 81 frames (LIM-LONG, LIMITS-AUDIT V3)"
                        )
                    }
                    if long_clips
                    else {}
                ),
                **(
                    {
                        "qualification": (
                            "1.4.0 graph with WanAnimate2Cache on the model path (ANIM-LONG); NOT QUALIFIED, no "
                            "physical record"
                        )
                    }
                    if cache and not continuation
                    else {}
                ),
                **(
                    {
                        "qualification": (
                            "1.4.0 graph with the original picture as identity reference and the carried frame as "
                            "continue_motion (ANIM-LONG, VUX-9d design); NOT QUALIFIED, no physical record"
                            + (" ; with WanAnimate2Cache on the model path" if cache else "")
                        )
                    }
                    if continuation
                    else {}
                ),
            },
            # PR-VID-184S pinned-OFF evidence: ~11.8 GB peak whole-GPU VRAM from a ~1.1 GB
            # baseline and a ~12-14 GB host-memory rise; the same floors as the TI2V workflow.
            "resource_readiness": {
                "policy": "wan_animate2",
                "min_available_to_comfy_vram_mib": 10000,
                "min_available_ram_gb": WAN_ANIMATE2_CACHE_MIN_RAM_GB if cache else 16.0,
            },
            "source_preparation": {
                "resize_policy": "cover_resize_center_crop",
                "portrait_target": {"width": 480, "height": 832},
                "landscape_target": {"width": 832, "height": 480},
                "square_orientation": "portrait",
            },
            "operator_projection": {
                "fixed_settings": {
                    "fps": 24,
                    "steps": 10,
                    "cfg": 1,
                    "sampler": "lcm",
                    "scheduler": "simple",
                    "shift": 5,
                    "geometry": "source-aware: portrait 480x832; landscape 832x480",
                    "workflow_identity": "Wan-Animate-2 distilled int8, PR-VID-184R/S graph",
                    **(
                        {
                            "attention": (
                                "Comfy Kitchen attention via the managed ComfyUI launch; output is close to, but not "
                                "identical to, version 1.2.0"
                            ),
                            "runtime": f"kept warm {WAN_ANIMATE2_KEEP_WARM_SECONDS} s between jobs",
                        }
                        if speed_profile
                        else {}
                    ),
                    **(
                        {"negative_prompt_effect": "none at cfg 1.0 (kept as qualified)"}
                        if controlled
                        else {}
                    ),
                    **(
                        {
                            "pose_cache": (
                                f"WanAnimate2Cache ({WAN_ANIMATE2_CACHE_DEVICE}, {WAN_ANIMATE2_CACHE_DTYPE}): "
                                "faster, about 12.5 GB more system RAM at 81 frames"
                            )
                        }
                        if cache
                        else {}
                    ),
                    **(
                        {
                            "identity": "the original picture, re-applied to every segment",
                            "first_frame": "pinned to the frame carried from the segment before",
                        }
                        if continuation
                        else {}
                    ),
                },
                **(
                    {
                        "prompt_label": (
                            "Appearance / Background Prompt" if driving_video else "Prompt"
                        )
                    }
                    if controlled
                    else {}
                ),
            },
            "prompt_template": _prompt_template(
                driving_video=driving_video,
                controlled=controlled,
                continuation=continuation,
                cache=cache,
            ),
            **(
                {
                    OPERATOR_CONTROLS_KEY: [
                        dict(control)
                        for control in (_DRIVE_CONTROLS if driving_video else _PROMPT_CONTROLS)
                    ],
                    **(
                        {ORDERED_PAIRS_KEY: [["pose_start_percent", "pose_end_percent"]]}
                        if driving_video
                        else {}
                    ),
                }
                if controlled
                else {}
            ),
        },
    )


def build_wan_animate2_specs() -> tuple[WorkflowSpec, ...]:
    return (
        _build(workflow_id=WAN_ANIMATE2_PROMPT_ID, driving_video=False),
        _build(workflow_id=WAN_ANIMATE2_DRIVE_ID, driving_video=True),
        _build(workflow_id=WAN_ANIMATE2_PROMPT_ID, driving_video=False, controlled=True),
        _build(workflow_id=WAN_ANIMATE2_DRIVE_ID, driving_video=True, controlled=True),
        _build(workflow_id=WAN_ANIMATE2_PROMPT_ID, driving_video=False, runtime_qualified=True),
        _build(workflow_id=WAN_ANIMATE2_DRIVE_ID, driving_video=True, runtime_qualified=True),
        _build(workflow_id=WAN_ANIMATE2_DRIVE_ID, driving_video=True, speed_profile=True),
        _build(workflow_id=WAN_ANIMATE2_DRIVE_ID, driving_video=True, long_clips=True),
        # ANIM-LONG: the pose-cache version and the two continuation versions (all opt-in, none the picker's).
        _build(workflow_id=WAN_ANIMATE2_DRIVE_ID, driving_video=True, cache=True),
        _build(workflow_id=WAN_ANIMATE2_CONTINUE_ID, driving_video=True, continuation=True),
        _build(
            workflow_id=WAN_ANIMATE2_CONTINUE_ID, driving_video=True, continuation=True, cache=True
        ),
    )


#: Every drive-family workflow launched with Comfy Kitchen attention (ANIM-LONG: the cache and continuation versions
#: share the 1.3.0/1.4.0 runtime, so a sequence of them never switches launch profile).
_CK_IDENTITIES = frozenset(
    {
        (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_SPEED_VERSION),
        (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION),
        (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_CACHE_VERSION),
        (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION),
        (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_CACHE_VERSION),
    }
)

#: The cache version of a plain driven workflow (what the "pose cache" choice swaps to), and the continuation
#: workflow of each segment-0 version of a whole-driver clip.  Only 1.4.0, the picker's version, and its ComfyUI
#: v0.48.2 copy 1.6.0 have either; a pair never crosses runtimes (VIDEO-01-HELPERS).
CACHE_VARIANTS: dict[tuple[str, str], tuple[str, str]] = {
    (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION): (
        WAN_ANIMATE2_DRIVE_ID,
        WAN_ANIMATE2_CACHE_VERSION,
    ),
}
CONTINUATION_OF: dict[tuple[str, str], tuple[str, str]] = {
    (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION): (
        WAN_ANIMATE2_CONTINUE_ID,
        WAN_ANIMATE2_CONTINUE_VERSION,
    ),
    (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_CACHE_VERSION): (
        WAN_ANIMATE2_CONTINUE_ID,
        WAN_ANIMATE2_CONTINUE_CACHE_VERSION,
    ),
}


CACHE_VARIANTS.update(pairs_on_comfy_048(CACHE_VARIANTS))
CONTINUATION_OF.update(pairs_on_comfy_048(CONTINUATION_OF))
# ANIMATE2-FRAMES-OUT: the frames copies pair with each other.  They have no continuation: finishing is single-clip only.
CACHE_VARIANTS.update(
    {
        FRAMES_VARIANTS[plain]: FRAMES_VARIANTS[cached]
        for plain, cached in CACHE_VARIANTS.items()
        if plain in FRAMES_VARIANTS and cached in FRAMES_VARIANTS
    }
)


def cache_variant(workflow_id: str, workflow_version: str) -> tuple[str, str] | None:
    """The same driven workflow with the pose cache, or ``None`` when this version has none."""

    return CACHE_VARIANTS.get((str(workflow_id), str(workflow_version)))


def is_cache_version(workflow_id: str, workflow_version: str) -> bool:
    """The pose-cache version of a drive or continuation workflow (an opt-in variant, never an engine of its own)."""

    return (str(workflow_id), str(workflow_version)) in {
        *CACHE_VARIANTS.values(),
        *(CONTINUATION_OF[c] for c in CACHE_VARIANTS.values() if c in CONTINUATION_OF),
    }


def uncached_workflow(workflow_id: str, workflow_version: str) -> tuple[str, str]:
    """The workflow a pose-cache drive version was made from, or the one given when it is not one."""

    key = (str(workflow_id), str(workflow_version))
    return next((plain for plain, cached in CACHE_VARIANTS.items() if cached == key), key)


def continuation_workflow(workflow_id: str, workflow_version: str) -> tuple[str, str] | None:
    """The workflow that runs the later segments of a whole-driver clip whose first segment runs this one."""

    return CONTINUATION_OF.get((str(workflow_id), str(workflow_version)))


def _anim_long_display_name(*, cache: bool, continuation: bool) -> str:
    if continuation:
        tail = "Continuation Segment" + (", Pose Cache" if cache else "")
        return f"Wan-Animate-2 Driving Video Motion, {tail} (Experimental)"
    return "Wan-Animate-2 Driving Video Motion, Long Clips, Pose Cache (Experimental)"


def animate2_launch_attention(spec: WorkflowSpec) -> str | None:
    """``"ck"`` for the 1.3.0 and 1.4.0 driving-video workflows, resolved from their immutable identity; ``None``
    otherwise, so every earlier version (including jobs frozen at 1.2.0) keeps its launch exactly as it was.
    A ComfyUI v0.48.2 or frames-saving copy launches as the version it copies."""

    identity = comfy_048_base(
        video_variant((getattr(spec, "workflow_id", None), getattr(spec, "workflow_version", None)))
    )
    if identity in _CK_IDENTITIES:
        return WAN_ANIMATE2_CK_ATTENTION_PROFILE
    return None


__all__ = [
    "CACHE_VARIANTS",
    "CONTINUATION_OF",
    "WAN_ANIMATE2_BASELINE_VERSION",
    "WAN_ANIMATE2_CACHE_DEVICE",
    "WAN_ANIMATE2_CACHE_DTYPE",
    "WAN_ANIMATE2_CACHE_MIN_RAM_GB",
    "WAN_ANIMATE2_CACHE_NODE",
    "WAN_ANIMATE2_CACHE_NODE_ID",
    "WAN_ANIMATE2_CACHE_VERSION",
    "WAN_ANIMATE2_CARRIED_NODE_ID",
    "WAN_ANIMATE2_CONTINUE_CACHE_VERSION",
    "WAN_ANIMATE2_CONTINUE_ID",
    "WAN_ANIMATE2_CONTINUE_VERSION",
    "WAN_ANIMATE2_CK_ATTENTION_PROFILE",
    "WAN_ANIMATE2_CONTROLS_VERSION",
    "WAN_ANIMATE2_DEFAULT_NEGATIVE",
    "WAN_ANIMATE2_DRIVE_ID",
    "WAN_ANIMATE2_FRAME_COUNT_POLICY",
    "WAN_ANIMATE2_KEEP_WARM_SECONDS",
    "WAN_ANIMATE2_LONG_FRAME_COUNT_POLICY",
    "WAN_ANIMATE2_LONG_HISTORY_TIMEOUT_SECONDS",
    "WAN_ANIMATE2_LONG_VERSION",
    "WAN_ANIMATE2_MODEL_FILES",
    "WAN_ANIMATE2_PROMPT_ID",
    "WAN_ANIMATE2_QUALIFIED_GRAPH_SHA256",
    "WAN_ANIMATE2_RUNTIME_PROVENANCE",
    "WAN_ANIMATE2_RUNTIME_VERSION",
    "WAN_ANIMATE2_SPEED_PROVENANCE",
    "WAN_ANIMATE2_SPEED_VERSION",
    "animate2_launch_attention",
    "build_wan_animate2_specs",
    "cache_variant",
    "continuation_workflow",
    "uncached_workflow",
]
