"""COMFY-ZIMAGE-LEG: the face pass and image to image of Z-Image Turbo on ComfyUI (CPU only: no ComfyUI or model)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

from src.image_backends import comfy_zimage_graphs
from src.image_backends.comfy_face_pass import FacePassError
from src.image_backends.comfy_image_readiness import ComfyInstallationStatus
from src.image_backends.comfy_sdxl_img2img import SdxlImg2ImgError, img2img_start_step
from src.image_backends.comfy_zimage_face_pass import ZImageFacePass, validate_zimage_face_pass_njr
from src.image_backends.comfy_zimage_graphs import build_zimage_graph
from src.image_backends.comfy_zimage_profile import (
    ZIMAGE_COMFY_FP8_V1,
    ZIMAGE_COMFY_FP8_V2,
    ZIMAGE_COMFY_PROFILES,
    ZImageComfyProfileError,
    runs_zimage_comfy_rework,
    validate_zimage_comfy_njr,
)
from src.image_backends.comfy_zimage_rework_graphs import (
    build_zimage_rework_graph,
    rework_template_sha256,
    zimage_rework_graph,
)
from src.pipeline.image_admission import _require_zimage_comfy_rework, require_image_admission
from tests.helpers.comfy_image_fakes import Pipeline
from tests.image_backends.test_comfy_face_pass import ONE, THREE, Client, Run, _njr, _settings
from tests.image_backends.test_comfy_klein_profile import make_backend, request
from tests.image_backends.test_comfy_zimage_profile import info, options, with_lora_file
from tests.pipeline.test_zimage_adetailer_v2 import _dispatched
from tests.pipeline.test_zimage_img2img_rework import rework

pytest.importorskip("cv2")
pytestmark = pytest.mark.usefixtures("isolated_cwd")

P = ZIMAGE_COMFY_FP8_V2
PIN = P.loras[0]
LORA_FILE = f"{PIN.logical_name}.safetensors"
#: The locked recipe as the sampling lock writes it into a face pass stage, and no negative.
RECIPE = {
    "adetailer_steps": 9,
    "adetailer_cfg": 1.0,
    "adetailer_sampler": "Euler",
    "adetailer_scheduler": "Beta",
    "adetailer_negative_prompt": "",
}


def face_settings(**changes: Any) -> dict[str, Any]:
    return _settings(**{**RECIPE, **changes})


class ZImageClient(Client):
    def __init__(self) -> None:
        super().__init__()
        nodes = zimage_rework_graph(P, masked=True, loras=1).required_node_classes
        self.info = {name: {"input": {"required": {}}} for name in nodes}
        self.info.update(info(loras=(LORA_FILE,)))


# -- graphs -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("profile", ZIMAGE_COMFY_PROFILES[-2:], ids=lambda p: p.profile_id)
@pytest.mark.parametrize("masked", [False, True])
@pytest.mark.parametrize("loras", [0, 1, 2])
def test_the_pinned_hash_matches_the_built_graph(profile: Any, masked: bool, loras: int) -> None:
    graph = zimage_rework_graph(profile, masked=masked, loras=loras)
    assert graph.template_sha256 == rework_template_sha256(profile, masked=masked, loras=loras)


def test_version_1_has_no_picture_graph() -> None:
    with pytest.raises(ZImageComfyProfileError, match="No frozen picture graph"):
        zimage_rework_graph(ZIMAGE_COMFY_FP8_V1, masked=False)


def test_only_the_start_and_the_latent_differ_from_text_to_image() -> None:
    same = {"prompt": "x", "seed": 3, "filename_prefix": "p"}
    text = build_zimage_graph(P, width=1024, height=1024, **same)
    picture = build_zimage_rework_graph(P, start_step=5, picture="a.png", mask="m.png", **same)
    assert picture["44"]["inputs"] == {"sigmas": ["10", 0], "step": 5}
    assert picture["12"]["inputs"]["sigmas"] == ["44", 1]
    assert picture["12"]["inputs"]["latent_image"] == ["43", 0]
    assert picture["43"]["inputs"] == {"samples": ["42", 0], "mask": ["41", 0]}
    shared = set(text) - {"11", "12"}
    assert {key: picture[key] for key in shared} == {key: text[key] for key in shared}
    assert "11" not in picture


# -- the face pass ----------------------------------------------------------------------------------------------------


def face_run(tmp_path: Path, settings: dict[str, Any], *, prompt: str = "a castle", **kw: Any):
    run = Run(
        tmp_path,
        client=ZImageClient(),
        installation=lambda profile: ComfyInstallationStatus(
            True, (), {"x": "y"}, sha256_verified=True
        ),
        **kw,
    )
    with_lora_file(run.backend, PIN.sha256)
    return run, lambda: run.execute(
        settings,
        prompt=prompt,
        backend_options=options(P),
        selected_model=P.model_name,
        selected_vae="",
        stage_chain=("txt2img", "adetailer"),
    )


def test_every_mask_is_redrawn_at_shift_9_and_forges_start_step(tmp_path: Path) -> None:
    run, execute = face_run(tmp_path, face_settings(adetailer_denoise=0.4), face=THREE)
    result = execute()
    prompts = [payload["prompt"] for payload in run.client.payloads]
    assert [p["8"]["inputs"]["noise_seed"] for p in prompts] == [1234, 1235, 1236]
    for prompt in prompts:
        crop = run.client.pictures[prompt["40"]["inputs"]["image"]]
        mask = run.client.pictures[prompt["41"]["inputs"]["image"]]
        assert crop.width % 16 == crop.height % 16 == 0
        assert mask.size == (crop.width // 8, crop.height // 8)
        assert prompt["4"]["inputs"]["shift"] == 9.0
        assert prompt["10"]["inputs"]["steps"] == 9
        assert prompt["44"]["inputs"]["step"] == img2img_start_step(9, 0.4) == 5
        assert prompt["5"]["inputs"]["text"] == "a calm face"

    record = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert record["model_profile"] == P.reference()
    assert record["comfy_facepass"]["shift"] == 9.0
    (entry,) = record["comfy_facepass"]["passes"]
    with Image.open(result.output_paths[0]) as image, Image.open(run.picture) as original:
        changed = (np.asarray(image) != np.asarray(original)).any(axis=2)
    allowed = np.zeros_like(changed)
    for mask in entry["masks"]:
        left, top, right, bottom = mask["crop_box"]
        allowed[top:bottom, left:right] = True
    assert changed.any() and not (changed & ~allowed).any()


def test_a_pass_without_its_own_words_uses_the_jobs_with_its_pinned_lora(tmp_path: Path) -> None:
    run, execute = face_run(
        tmp_path,
        face_settings(adetailer_prompt=""),
        prompt=f"a castle <lora:{PIN.logical_name}:0.6>",
        face=ONE,
    )
    execute()
    (payload,) = run.client.payloads
    assert payload["prompt"]["5"]["inputs"]["text"] == "a castle"
    lora = payload["prompt"]["20"]["inputs"]
    assert (lora["lora_name"], lora["strength_model"]) == (LORA_FILE, 0.6)


def test_a_failed_pass_publishes_nothing_and_stops_comfyui(tmp_path: Path) -> None:
    run, execute = face_run(tmp_path, face_settings(), face=THREE)
    run.client.fail_at = 1
    with pytest.raises(RuntimeError, match="boom"):
        execute()
    run.assert_nothing_published()
    assert run.manager.stops == 1


def record(stages: tuple[str, ...] = ("txt2img", "adetailer"), **changes: Any) -> SimpleNamespace:
    face = {**RECIPE, **(changes.pop("face", None) or {})}
    result = _njr(
        stages,
        face=face,
        **{"backend_options": options(P), "base_model": P.model_name, "lora_tags": [], **changes},
    )
    locked = {"steps": 9, "cfg_scale": 1.0, "sampler_name": "Euler", "scheduler": "Beta"}
    result.stage_chain = [replace(stage, **locked) for stage in result.stage_chain]
    return result


@pytest.mark.parametrize(
    ("face", "reason"),
    [
        ({"adetailer_steps": 20}, "adetailer_steps 20 conflicts"),
        ({"adetailer_cfg": 5.5}, "adetailer_cfg 5.5 conflicts"),
        ({"adetailer_checkpoint_model": "juggernaut.safetensors"}, "job's checkpoint"),
        ({"adetailer_prompt": "x <lora:one:1>"}, "adapter"),
        ({"adetailer_denoise": 1.5}, "denoise 1.5 must be a number"),
        ({"ad_use_inpaint_width_height": True, "ad_inpaint_width": 1000}, "redraw size 1000x"),
    ],
)
def test_what_the_pass_cannot_do_is_refused_before_the_queue(face: dict, reason: str) -> None:
    validate_zimage_face_pass_njr(P, record())
    with pytest.raises((FacePassError, ZImageComfyProfileError), match=reason):
        validate_zimage_face_pass_njr(P, record(face=face))


def test_the_comfy_model_name_is_the_jobs_own_checkpoint() -> None:
    validate_zimage_face_pass_njr(P, record(face={"adetailer_checkpoint_model": P.model_name}))


def test_version_1_has_no_face_pass(tmp_path: Path) -> None:
    backend, _ = make_backend(tmp_path, ZImageClient())
    asked = request(
        tmp_path,
        stage_name="adetailer",
        stage_config=face_settings(),
        selected_model=P.model_name,
        backend_options=options(ZIMAGE_COMFY_FP8_V1),
    )
    with pytest.raises(ZImageComfyProfileError, match="only txt2img"):
        ZImageFacePass(backend, asked)


# -- picture to picture -----------------------------------------------------------------------------------------------


def picture(tmp_path: Path, size: tuple[int, int] = (768, 1024)) -> Path:
    path = tmp_path / "input.png"
    Image.new("RGB", size, (90, 120, 60)).save(path)
    return path


def img2img_request(tmp_path: Path, path: Path | None, **stage: Any) -> Any:
    return request(
        tmp_path,
        stage_name="img2img",
        stage_chain=("img2img",),
        stage_config={"model": P.model_name, "steps": 9, "denoising_strength": 0.5, **stage},
        input_image_path=path,
        selected_model=P.model_name,
        steps=9,
        width=None,
        height=None,
        backend_options=options(P),
    )


def test_a_picture_is_redrawn_from_forges_start_step_at_its_own_size(tmp_path: Path) -> None:
    client = ZImageClient()
    backend, manager = make_backend(tmp_path, client)
    result = backend.execute(Pipeline(), img2img_request(tmp_path, picture(tmp_path)))
    (payload,) = client.payloads
    graph = payload["prompt"]
    assert client.pictures[graph["40"]["inputs"]["image"]].size == (768, 1024)
    assert graph["44"]["inputs"]["step"] == img2img_start_step(9, 0.5) == 4
    assert graph["8"]["inputs"]["noise_seed"] == 77 and "43" not in graph
    meta = result.backend_metadata
    assert meta["graph"]["id"] == "z_image_turbo_i2i"
    saved = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert saved["config"]["denoising_strength"] == 0.5
    assert manager.stops == 1


@pytest.mark.parametrize(
    ("stage", "reason"),
    [
        ({"denoising_strength": None}, "strength"),
        ({"denoising_strength": 0}, "(?i)denois|strength"),
        ({"mask_image_path": "m.png"}, "(?i)mask"),
        ({"width": 1024, "height": 1024}, "768"),
        ({"steps": 20}, "exactly 9 steps"),
    ],
)
def test_what_img2img_cannot_do_is_refused_before_comfyui(
    tmp_path: Path, stage: dict, reason: str
) -> None:
    client = ZImageClient()
    backend, _ = make_backend(tmp_path, client)
    with pytest.raises((ZImageComfyProfileError, SdxlImg2ImgError), match=reason):
        backend.execute(Pipeline(), img2img_request(tmp_path, picture(tmp_path), **stage))
    assert client.payloads == []


def test_a_missing_picture_and_an_odd_size_are_refused(tmp_path: Path) -> None:
    backend, _ = make_backend(tmp_path, ZImageClient())
    with pytest.raises(ZImageComfyProfileError, match="needs one for img2img"):
        backend.execute(Pipeline(), img2img_request(tmp_path, None))
    with pytest.raises(ZImageComfyProfileError, match="770x1024"):
        backend.execute(Pipeline(), img2img_request(tmp_path, picture(tmp_path, (770, 1024))))


# -- admission --------------------------------------------------------------------------------------------------------


def test_which_chains_version_2_takes() -> None:
    chains = [("adetailer",), ("img2img",), ("img2img", "adetailer")]
    for stages in chains:
        assert runs_zimage_comfy_rework(options(P), stages)
        assert not runs_zimage_comfy_rework(options(ZIMAGE_COMFY_FP8_V1), stages)
        validate_zimage_comfy_njr(record(stages, input_image_paths=("a.png",)), list(stages))
        with pytest.raises(ZImageComfyProfileError, match="exactly one existing picture"):
            validate_zimage_comfy_njr(record(stages), list(stages))
    validate_zimage_comfy_njr(record(), ["txt2img", "adetailer"])
    for refused in (["txt2img", "upscale"], ["txt2img", "img2img"]):
        assert not runs_zimage_comfy_rework(options(P), refused)
        with pytest.raises(ZImageComfyProfileError):
            validate_zimage_comfy_njr(record(), refused)


def test_admission_reads_the_picture_before_the_job_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(comfy_zimage_graphs, "require_zimage_comfy_files", lambda profile: None)
    stage = {"denoising_strength": 0.5, "steps": 9}

    def admit(path: Path) -> None:
        job = record(("img2img",), input_image_paths=(str(path),), width=768, height=1024)
        _require_zimage_comfy_rework(job, ("img2img",), lambda njr, name: stage)

    admit(picture(tmp_path))
    with pytest.raises(SdxlImg2ImgError, match="cannot be read"):
        admit(tmp_path / "gone.png")
    with pytest.raises(SdxlImg2ImgError, match="1024x768"):
        admit(picture(tmp_path, (1024, 768)))


@pytest.mark.parametrize(
    "stages",
    [("img2img",), ("adetailer",), ("img2img", "adetailer")],
    ids=["img2img", "face pass", "both"],
)
def test_a_compiled_rework_is_admitted_and_sent_under_the_locked_recipe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stages: tuple[str, ...]
) -> None:
    monkeypatch.setattr(comfy_zimage_graphs, "require_zimage_comfy_files", lambda profile: None)
    monkeypatch.setattr(
        "src.image_backends.comfy_face_pass.require_detector_files", lambda settings: None
    )
    job = rework(tmp_path, model=P.model_name, stages=stages, size=(768, 1024))
    assert job.backend_options["image"]["backend_id"] == "comfyui"
    assert job.backend_options["image"]["model_profile"] == P.reference()
    require_image_admission(job)
    if stages[0] != "img2img":
        return
    client = ZImageClient()
    backend, _ = make_backend(tmp_path, client)
    sent = _dispatched(job, "img2img")
    backend.execute(
        Pipeline(),
        replace(sent, input_image_path=tmp_path / "source0.png", output_dir=tmp_path / "out"),
    )
    (payload,) = client.payloads
    assert payload["prompt"]["10"]["inputs"]["steps"] == 9
    assert payload["prompt"]["44"]["inputs"]["step"] == img2img_start_step(9, 0.55)
    assert payload["prompt"]["5"]["inputs"]["text"] == "a ceramic teapot on a table"
