"""KLEIN-FACE-PASS: the SDXL face pass sends the request it sent before Klein shared its code.

Written before the SDXL parts moved to their own engine; every value of the graph is spelled out.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.image_backends.comfy_image_graphs import SDXL_I2I_MASKED
from tests.image_backends.test_comfy_face_pass import ONE, PINNED, Run, _settings
from tests.image_backends.test_comfy_sdxl_backend_381 import CKPT, LORA, VAE

pytestmark = pytest.mark.usefixtures("isolated_cwd")


def _node(kind: str, **inputs: Any) -> dict[str, Any]:
    return {"class_type": kind, "inputs": inputs}


@pytest.mark.parametrize("lora", [False, True], ids=["plain", "with a LoRA"])
def test_the_whole_sdxl_request_is_unchanged(tmp_path: Path, lora: bool) -> None:
    prompt = "a calm face <lora:detail:0.8>" if lora else "a calm face"
    run = Run(tmp_path, face=ONE)
    run.execute(_settings(adetailer_prompt=prompt))
    (payload,) = run.client.payloads
    graph = payload["prompt"]
    crop, mask = (graph[node]["inputs"]["image"] for node in ("40", "41"))
    assert crop != mask and {crop, mask} <= set(run.client.pictures)
    model, clip = (["20", 0], ["20", 1]) if lora else (["1", 0], ["1", 1])
    expected = {
        "1": _node("CheckpointLoaderSimple", ckpt_name=CKPT),
        "3": _node("CLIPSetLastLayer", clip=clip, stop_at_clip_layer=-2),
        "4": _node("CLIPTextEncode", text="a calm face", clip=["3", 0]),
        "5": _node("CLIPTextEncode", text="blurry", clip=["3", 0]),
        "6": _node("VAEEncode", pixels=["40", 0], vae=["30", 0]),
        "7": _node(
            "KSamplerAdvanced", model=model, noise_seed=1234, steps=20, cfg=5.5, sampler_name="euler_ancestral",
            scheduler="karras", positive=["4", 0], negative=["5", 0], latent_image=["42", 0], add_noise="enable",
            start_at_step=11, end_at_step=10000, return_with_leftover_noise="disable",
        ),
        "8": _node("VAEDecode", samples=["7", 0], vae=["30", 0]),
        "9": _node("SaveImage", images=["8", 0], filename_prefix="stablenew/job-s1/adetailer_p01"),
        "30": _node("VAELoader", vae_name=VAE),
        "40": _node("LoadImage", image=crop),
        "41": _node("LoadImageMask", image=mask, channel="red"),
        "42": _node("SetLatentNoiseMask", samples=["6", 0], mask=["41", 0]),
    }  # fmt: skip
    if lora:
        expected["20"] = _node(
            "LoraLoader", model=["1", 0], clip=["1", 1], lora_name=LORA, strength_model=0.8, strength_clip=0.8
        )  # fmt: skip
    assert graph == expected
    assert payload["extra_data"] == {"backend_id": "comfyui", **SDXL_I2I_MASKED.reference()}
    assert SDXL_I2I_MASKED.template_sha256 == PINNED


def test_the_sdxl_record_keeps_its_shape(tmp_path: Path) -> None:
    result = Run(tmp_path, face=ONE).execute()
    record = result.raw_result["comfy_facepass"]
    assert set(record) == {
        "companion_version", "graph", "detectors", "onnxruntime", "character_lora_rule", "clip_skip", "clip_layer",
        "assets", "passes", "lease", "object_info_reused", "floors", "actual_runtime",
    }  # fmt: skip
    (entry,) = record["passes"]
    assert set(entry) == {
        "label", "boxes", "steps", "cfg_scale", "denoising_strength", "comfy_sampler", "comfy_scheduler",
        "approximations", "masks", "loras",
    }  # fmt: skip
    assert set(entry["masks"][0]) == {
        "crop_box", "redraw_size", "seed", "start_step", "steps_run", "prompt_id", "submitted_graph_sha256",
    }  # fmt: skip
    assert (entry["steps"], entry["cfg_scale"], entry["comfy_sampler"]) == (
        20,
        5.5,
        "euler_ancestral",
    )
    config = result.raw_result["config"]
    assert (config["sampler_name"], config["steps"], config["cfg_scale"]) == ("Euler a", 20, 5.5)
    assert set(config) == {
        "model", "vae", "seed", "width", "height", "sampler_name", "scheduler", "steps", "cfg_scale",
        "denoising_strength",
    }  # fmt: skip
