"""VIDEO-ADAPT-100 offline contract. Golden values are written out from the plan's fixture table
and the pinned catalog, never taken from the code under test. No file, client or target is used."""

import builtins
import os
import subprocess
import sys
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from src.video.video_adapter_contract import (
    CONSTRAINTS,
    OPERATOR_CHOICES,
    ModelAsset,
    project_single_image_5b,
    validate_projection,
)
from src.video.video_backend_types import VideoExecutionRequest
from src.video.video_graph_compatibility import compile_video_graph
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_registry import build_default_workflow_registry

WF = "wan22_ti2v_5b_i2v_v1"
KEY = (WF, "1.7.0")
PREPARED_SHA = "ab" * 32
PROMPT = "A paper boat drifts slowly across a pond."
NEGATIVE = "camera shake"
RULE = "landscape when source width is greater than height; otherwise portrait"

UNET = (
    "wan2.2_ti2v_5B_fp16.safetensors",
    "456f901338bd9eadbded3828b819109a9b68e8a525ca5cf8d0049a69fcfeca1e",
)
CLIP = (
    "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
    "c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68",
)
VAE = ("wan2.2_vae.safetensors", "e40321bd36b9709991dae2530eb4ac303dd168276980d3e9bc4b6e2b75fed156")

GOLDEN_GRAPH = {
    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": UNET[0], "weight_dtype": "default"}},
    "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": CLIP[0], "type": "wan"}},
    "3": {"class_type": "VAELoader", "inputs": {"vae_name": VAE[0]}},
    "4": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8.0}},
    "5": {"class_type": "CLIPTextEncode", "inputs": {"text": PROMPT, "clip": ["2", 0]}},
    "6": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE, "clip": ["2", 0]}},
    "7": {"class_type": "LoadImage", "inputs": {"image": "prepared.png"}},
    "8": {
        "class_type": "Wan22ImageToVideoLatent",
        "inputs": {
            "vae": ["3", 0],
            "width": 480,
            "height": 832,
            "length": 17,
            "batch_size": 1,
            "start_image": ["7", 0],
        },
    },
    "9": {
        "class_type": "KSampler",
        "inputs": {
            "model": ["4", 0],
            "seed": 1219,
            "steps": 20,
            "cfg": 5.0,
            "sampler_name": "uni_pc",
            "scheduler": "simple",
            "positive": ["5", 0],
            "negative": ["6", 0],
            "latent_image": ["8", 0],
            "denoise": 1.0,
        },
    },
    "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}},
    "11": {
        "class_type": "SaveImage",
        "inputs": {"images": ["10", 0], "filename_prefix": "stablenew/wan22_matched-5b"},
    },
}


def _request(**stage_overrides) -> VideoExecutionRequest:
    stage = {
        "enabled": True,
        "workflow_id": WF,
        "workflow_version": "1.7.0",
        "backend_id": "comfy",
        "video_execution": {
            "task": "image_to_video",
            "controls": ["negative_prompt", "prompt_text", "source_image"],
            "workflow_id": WF,
            "workflow_version": "1.7.0",
            "backend_id": "comfy",
            "experimental_opt_in": False,
        },
        "prompt": PROMPT,
        "negative_prompt": NEGATIVE,
        "seed": 1219,
        "frame_count": 17,
        "fps": 24,
        "source_preparation": {
            "original_source_path": "original.png",
            "prepared_image_path": "prepared.png",
            "source_dimensions": {"width": 768, "height": 768},
            "target_dimensions": {"width": 480, "height": 832},
            "prepared_dimensions": {"width": 480, "height": 832},
            "orientation": "portrait",
            "orientation_rule": RULE,
            "policy": "cover_resize_center_crop",
        },
    }
    stage.update(stage_overrides)
    return VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config=stage,
        output_dir=Path("output"),
        input_image_path=Path("prepared.png"),
        prompt=PROMPT,
        negative_prompt=NEGATIVE,
        job_id="matched-5b",
        workflow_id=WF,
        workflow_version="1.7.0",
        task="image_to_video",
        requested_controls=("negative_prompt", "prompt_text", "source_image"),
    )


@pytest.fixture
def projection():
    return project_single_image_5b(_request(), prepared_sha256=PREPARED_SHA)


def _fields(problems):
    return {p.field for p in problems}


def test_golden_graph_bindings_models_and_frames_policy():
    request = _request()
    compiled = compile_video_graph(request, KEY)
    assert compiled.backend_payload["prompt"] == GOLDEN_GRAPH
    assert list(compiled.backend_payload["prompt"]) == [str(i) for i in range(1, 12)]
    assert compiled.compiled_inputs == {
        "source_image": "prepared.png",
        "target_width": 480,
        "target_height": 832,
        "frame_count": 17,
        "prompt": PROMPT,
        "negative_prompt": NEGATIVE,
        "seed": 1219,
    }
    assert compiled.compiled_outputs == {"output_dir": "output"}
    payload = compiled.backend_payload
    assert payload["output_policy"] == {"mode": "frames", "fps": 24}
    assert payload["frame_count_policy"] == {
        "default": 49,
        "minimum": 17,
        "maximum": 241,
        "step": 4,
        "offset": 1,
        "fps": 24,
        "preset_maximum": 81,
        "run_up_to": 121,
        "advisory_above": 81,
    }
    assert payload["provenance"]["files"] == {UNET[0]: UNET[1], CLIP[0]: CLIP[1], VAE[0]: VAE[1]}
    # The pre-existing compiler agrees with the new path.
    old = WorkflowCompiler().compile_registered(
        build_default_workflow_registry(), workflow_id=WF, workflow_version="1.7.0", request=request
    )
    assert old.backend_payload["prompt"] == GOLDEN_GRAPH


def test_projection_holds_every_required_value(projection):
    p = projection
    assert (p.prepared.path, p.prepared.sha256, p.prepared.original_path) == (
        "prepared.png",
        PREPARED_SHA,
        "original.png",
    )
    assert (p.prepared.source_size, p.prepared.size) == ((768, 768), (480, 832))
    assert p.prepared.crop_policy == "cover_resize_center_crop"
    assert (p.prompt, p.negative_prompt, p.seed) == (PROMPT, NEGATIVE, 1219)
    assert [(m.role, m.file, m.sha256) for m in p.models] == [
        ("diffusion_model", *UNET),
        ("text_encoder", *CLIP),
        ("vae", *VAE),
    ]
    s = p.sampling
    assert (s.sampler, s.scheduler, s.steps, s.cfg, s.denoise, s.shift) == (
        "uni_pc",
        "simple",
        20,
        5.0,
        1.0,
        8.0,
    )
    assert p.frame_count == 17
    assert p.fps == Fraction(24, 1) and isinstance(p.fps, Fraction)
    assert (p.output_mode, p.output_format) == ("frames", "png")
    assert (p.finishing.container, p.finishing.crf, p.finishing.color_matrix) == (
        "mp4",
        16,
        "bt709",
    )
    assert p.task == "image_to_video"
    assert p.controls == ("negative_prompt", "prompt_text", "source_image")


def test_choices_are_distinct_from_constraints(projection):
    assert not OPERATOR_CHOICES & CONSTRAINTS
    assert (
        set(projection.operator_choices())
        == OPERATOR_CHOICES
        == {"prepared", "prompt", "negative_prompt", "seed", "frame_count"}
    )
    assert set(projection.constraints()) == CONSTRAINTS
    assert projection.operator_choices()["seed"] == 1219


def test_valid_projection_has_no_incompatibilities(projection):
    compiled = compile_video_graph(_request(), KEY)
    assert (
        validate_projection(
            projection, KEY, compiled=compiled, observed_prepared_sha256=PREPARED_SHA
        )
        == ()
    )
    assert validate_projection(projection, (WF, "1.6.0")) == ()


def test_changed_prepared_digest(projection):
    assert _fields(validate_projection(projection, KEY, observed_prepared_sha256="cd" * 32)) == {
        "prepared.sha256"
    }


def test_swapped_prompt_polarity(projection):
    compiled = compile_video_graph(_request(), KEY)
    swapped = replace(projection, prompt=NEGATIVE, negative_prompt=PROMPT)
    assert _fields(validate_projection(swapped, KEY, compiled=compiled)) == {
        "compiled.prompt",
        "compiled.negative_prompt",
    }
    graph = deepcopy(compiled)
    graph.backend_payload["prompt"]["5"]["inputs"]["text"] = NEGATIVE
    graph.backend_payload["prompt"]["6"]["inputs"]["text"] = PROMPT
    assert _fields(validate_projection(projection, KEY, compiled=graph)) == {
        "compiled.prompt",
        "compiled.negative_prompt",
    }


def test_missing_model(projection):
    models = tuple(m for m in projection.models if m.role != "vae")
    assert _fields(validate_projection(replace(projection, models=models), KEY)) == {"models.vae"}


def test_fp16_text_encoder(projection):
    fp16 = ModelAsset(
        "text_encoder",
        "umt5_xxl_fp16.safetensors",
        "7b8850f1961e1cf8a77cca4c964a358d303f490833c6c087d0cff4b2f99db2af",
    )
    models = tuple(fp16 if m.role == "text_encoder" else m for m in projection.models)
    assert _fields(validate_projection(replace(projection, models=models), KEY)) == {
        "models.text_encoder"
    }


def test_square_size(projection):
    square = replace(projection, prepared=replace(projection.prepared, size=(768, 768)))
    assert _fields(validate_projection(square, KEY)) == {"prepared.size"}


def test_sixteen_fps(projection):
    assert _fields(validate_projection(replace(projection, fps=Fraction(16, 1)), KEY)) == {"fps"}


def test_direct_mp4_output(projection):
    direct = replace(projection, output_mode="video", output_format="mp4")
    assert _fields(validate_projection(direct, KEY)) == {"output_mode", "output_format"}
    compiled = compile_video_graph(_request(), KEY)
    compiled.backend_payload["prompt"]["11"]["class_type"] = "SaveVideo"
    assert "compiled.output" in _fields(validate_projection(projection, KEY, compiled=compiled))


def test_dropped_controls(projection):
    dropped = replace(projection, controls=("source_image",))
    assert _fields(validate_projection(dropped, KEY)) == {"controls"}


@pytest.mark.parametrize("seed", [2**31, 898471028164125, -1])
def test_oversized_seed(projection, seed):
    assert _fields(validate_projection(replace(projection, seed=seed), KEY)) == {"seed"}


def test_boundary_seed_accepted(projection):
    assert validate_projection(replace(projection, seed=2**31 - 1), KEY) == ()


def test_bad_request_or_digest_fails_before_projection():
    with pytest.raises(ValueError):
        project_single_image_5b(_request(), prepared_sha256="not-a-digest")
    with pytest.raises(ValueError):
        project_single_image_5b(_request(seed="1219"), prepared_sha256=PREPARED_SHA)
    with pytest.raises(ValueError, match="No reviewed"):
        validate_projection(
            project_single_image_5b(_request(), prepared_sha256=PREPARED_SHA), ("mac", "x")
        )


def test_validation_is_deterministic_read_only_and_share_independent(tmp_path):
    # The filesystem guard is process-wide. Even a short patch can intercept a
    # different test's worker or prevent pytest from formatting its traceback.
    subprocess.run(
        [
            sys.executable,
            "-E",
            "-c",
            "from tests.video.test_video_adapter_contract import _check_projection; "
            "_check_projection()",
            str(tmp_path),
        ],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
        timeout=60,
    )


def _check_projection():
    projection = project_single_image_5b(_request(), prepared_sha256=PREPARED_SHA)
    request = _request()
    before = deepcopy(request)
    bad = replace(projection, fps=Fraction(16, 1), seed=2**31)
    first = validate_projection(bad, KEY)

    def forbidden(*args, **kwargs):
        raise AssertionError("filesystem or network touched")

    with pytest.MonkeyPatch.context() as patched:
        patched.chdir(sys.argv[1])  # Neither prepared.png nor original.png exists.
        patched.setattr(builtins, "open", forbidden)
        patched.setattr(os, "stat", forbidden)
        patched.setattr(Path, "exists", forbidden)
        patched.setattr(Path, "resolve", forbidden)
        again = project_single_image_5b(request, prepared_sha256=PREPARED_SHA)
        assert again == projection
        assert validate_projection(bad, KEY) == first
        assert validate_projection(projection, KEY) == ()
    assert request == before
    with pytest.raises(AttributeError):
        projection.seed = 1  # frozen
