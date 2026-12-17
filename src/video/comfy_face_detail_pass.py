"""VIDEO-09A: the experimental face-detail finishing pass, on a finished clip.

A core face detector (``MediaPipeFaceLandmarker``, ``comfy_extras/nodes_mediapipe.py``) finds the face, StableNew's own
``StableNewFaceTrackCrop`` cuts it out as a square clip, the low-noise expert of Wan2.2 I2V-A14B repairs that clip at a
low denoise with the first square as its start picture, and ``StableNewFacePaste`` blends it back. A character LoRA on
the low-noise expert is optional.

Registered like the passes of ``comfy_finishing_passes`` (pinned graph, files and digest). No job, form or default asks
for it yet: VIDEO-09B runs the graph. It has not run here. Nothing here downloads.
"""

from __future__ import annotations

from typing import Any

from src.video.comfy_finishing_passes import FinishingPass, PassFile, _loaded_frames, _node
from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_LORA_REPO,
    WAN_A14B_LOW_LORA,
    WAN_A14B_LOW_UNET,
    WAN_A14B_REPACKAGED_REPO,
    WAN_A14B_TEXT_ENCODER,
    WAN_A14B_VAE,
)

FACE_CROP_SIZE = 512
FACE_DENOISE = 0.3
FACE_STEPS = 4
FACE_PROMPT = "a sharp, detailed, natural face, consistent identity"

FACE_DETAIL_PASS = FinishingPass(
    pass_id="face_detail_wan_a14b_low",
    version="1.0.0",
    title="Face detail",
    core_nodes=(
        (
            "comfy_extras/nodes_mediapipe.py",
            ("LoadMediaPipeFaceLandmarker", "MediaPipeFaceLandmarker"),
        ),
        ("comfy_extras/nodes_wan.py", ("WanImageToVideo",)),
    ),
    nodes=(
        "LoadVideo",
        "GetVideoComponents",
        "LoadMediaPipeFaceLandmarker",
        "MediaPipeFaceLandmarker",
        "StableNewFaceTrackCrop",
        "UNETLoader",
        "LoraLoaderModelOnly",
        "ModelSamplingSD3",
        "CLIPLoader",
        "CLIPTextEncode",
        "VAELoader",
        "WanImageToVideo",
        "VAEEncode",
        "KSampler",
        "VAEDecode",
        "StableNewFacePaste",
        "SaveImage",
    ),
    files=(
        PassFile(
            "detection",
            "mediapipe_face_fp32.safetensors",
            5_423_900,
            "a98c4806081d40eba35102a0f6dc0000c2e1388b72cf24e691703d0605bd888a",
            "Comfy-Org/mediapipe",
        ),
        PassFile(
            "diffusion_models",
            WAN_A14B_LOW_UNET,
            14_294_742_832,
            "5471a457b6ac404202a5fbe6c11595a3d5641fc766b00f38763f72303fffc21e",
            WAN_A14B_REPACKAGED_REPO,
        ),
        PassFile(
            "loras",
            WAN_A14B_LOW_LORA,
            739_472_104,
            "8833bd4fd7c8eabebf0bc8ee5cfaf47f4f310ce116928a02c1adf8941dd4b0f1",
            WAN_A14B_LORA_REPO,
        ),
        PassFile(
            "text_encoders",
            WAN_A14B_TEXT_ENCODER,
            6_735_906_897,
            "c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68",
            WAN_A14B_REPACKAGED_REPO,
        ),
        PassFile(
            "vae",
            WAN_A14B_VAE,
            253_815_318,
            "2fc39d31359a4b0a64f55876d8ff7fa8d780956ae2cb13463b0223e15148976b",
            WAN_A14B_REPACKAGED_REPO,
        ),
    ),
    why="It has not run here, so seams, flicker and whether the face is better are not known.",
    pinned_digest="feb8dbd7a026040baa3c5b4c705706e4777ec997e01a0043001a7b5a5ab826b2",
)


def build_face_detail_prompt(
    video_name: str,
    *,
    frame_count: int,
    seed: int,
    filename_prefix: str,
    prompt: str = FACE_PROMPT,
    negative_prompt: str = "",
    character_lora: str | None = None,
    character_strength: float = 1.0,
    denoise: float = FACE_DENOISE,
) -> dict[str, Any]:
    """``frame_count`` is the finished clip's; the frames out keep it and the clip's size."""

    detector, unet, lora, encoder, vae = (item.name for item in FACE_DETAIL_PASS.files)
    graph = {
        **_loaded_frames(video_name),
        "3": _node("LoadMediaPipeFaceLandmarker", model_name=detector),
        "4": _node(
            "MediaPipeFaceLandmarker",
            face_detection_model=["3", 0],
            image=["2", 0],
            detector_variant="full",
            num_faces=0,
            min_confidence=0.5,
            missing_frame_fallback="empty",
        ),
        "5": _node(
            "StableNewFaceTrackCrop",
            images=["2", 0],
            bboxes=["4", 1],
            size=FACE_CROP_SIZE,
            padding=2.0,
            smoothing=9,
            max_gap=8,
            fade=4,
        ),
        "6": _node("UNETLoader", unet_name=unet, weight_dtype="default"),
        "7": _node("LoraLoaderModelOnly", model=["6", 0], lora_name=lora, strength_model=1.0),
        "9": _node("ModelSamplingSD3", model=["7", 0], shift=5.0),
        "10": _node("CLIPLoader", clip_name=encoder, type="wan", device="default"),
        "11": _node("CLIPTextEncode", clip=["10", 0], text=prompt),
        "12": _node("CLIPTextEncode", clip=["10", 0], text=negative_prompt),
        "13": _node("VAELoader", vae_name=vae),
        "14": _node(
            "WanImageToVideo",
            positive=["11", 0],
            negative=["12", 0],
            vae=["13", 0],
            width=FACE_CROP_SIZE,
            height=FACE_CROP_SIZE,
            # The length the track-and-crop node pads the square clip to (the Wan VAE takes 4n + 1).
            length=(max(int(frame_count), 1) + 2) // 4 * 4 + 1,
            batch_size=1,
            start_image=["5", 2],
        ),
        "15": _node("VAEEncode", pixels=["5", 0], vae=["13", 0]),
        "16": _node(
            "KSampler",
            model=["9", 0],
            positive=["14", 0],
            negative=["14", 1],
            latent_image=["15", 0],
            seed=int(seed),
            steps=FACE_STEPS,
            cfg=1.0,
            sampler_name="euler",
            scheduler="simple",
            denoise=float(denoise),
        ),
        "17": _node("VAEDecode", samples=["16", 0], vae=["13", 0]),
        "18": _node(
            "StableNewFacePaste",
            images=["2", 0],
            crops=["17", 0],
            track=["5", 1],
            feather=0.15,
        ),
        "19": _node("SaveImage", images=["18", 0], filename_prefix=filename_prefix),
    }
    if character_lora:
        graph["8"] = _node(
            "LoraLoaderModelOnly",
            model=["7", 0],
            lora_name=character_lora,
            strength_model=float(character_strength),
        )
        graph["9"]["inputs"]["model"] = ["8", 0]
    return graph


__all__ = [
    "FACE_CROP_SIZE",
    "FACE_DENOISE",
    "FACE_DETAIL_PASS",
    "FACE_PROMPT",
    "FACE_STEPS",
    "build_face_detail_prompt",
]
