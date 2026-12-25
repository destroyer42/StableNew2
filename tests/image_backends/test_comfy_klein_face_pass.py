"""KLEIN-FACE-PASS: FLUX.2 Klein as the model of the ComfyUI face pass (CPU only: no ComfyUI, model, detector file or GPU)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

from src.gui.app_state_v2 import PackJobEntry
from src.image_backends.comfy_face_pass import FacePassError
from src.image_backends.comfy_image_readiness import ComfyInstallationStatus
from src.image_backends.comfy_klein_face_graphs import (
    KLEIN_FACE_REDRAW,
    METHOD_MASKED,
    METHOD_REFERENCE,
    build_face_redraw_graph,
    face_template_sha256,
)
from src.image_backends.comfy_klein_face_pass import METHOD_KEY, validate_klein_face_pass_njr
from src.image_backends.comfy_klein_graphs import KLEIN_COMFY_T2I_NAG_LORA
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_FACE_PASS_PROFILE as V7,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_MODEL_NAME,
    KLEIN_FACE_PASS_LABEL,
    LATEST_KLEIN_COMFY_PROFILE,
    KleinComfyProfileError,
    klein_comfy_profile_for_model,
    runs_klein_face_pass,
    validate_klein_comfy_njr,
)
from src.image_backends.model_policy import policy_for_profile
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.klein_face_pass import KEY, klein_face_pass_on, klein_face_pass_profile
from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder
from tests.image_backends.test_comfy_face_pass import FACE, ONE, THREE, Client, Run, _njr, _settings
from tests.image_backends.test_comfy_klein_profile import object_info
from tests.pipeline.test_prompt_pack_adaptation_140 import _Config, write_pack
from tests.pipeline.test_prompt_pack_job_builder import SequentialIdGenerator

pytest.importorskip("cv2")
pytestmark = pytest.mark.usefixtures("isolated_cwd")

OPTIONS = {"image": {"backend_id": "comfyui", "model_profile": V7.reference()}}
LATEST_OPTIONS = {
    "image": {"backend_id": "comfyui", "model_profile": LATEST_KLEIN_COMFY_PROFILE.reference()}
}


def _graph(**changes: Any) -> dict[str, Any]:
    slots: dict[str, Any] = {
        "prompt": "a calm face",
        "seed": 5,
        "denoise": 0.25,
        "crop": "crop.png",
        "mask": "mask.png",
        "filename_prefix": "p/x",
    }
    return build_face_redraw_graph(V7, **{**slots, **changes})


def _of_class(graph: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [node["inputs"] for node in graph.values() if node["class_type"] == name]


# -- the graphs ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "negative", "lora"), sorted(KLEIN_FACE_REDRAW))
def test_every_redraw_graph_is_pinned(method: str, negative: bool, lora: bool) -> None:
    graph = KLEIN_FACE_REDRAW[method, negative, lora]
    assert graph.template_sha256 == face_template_sha256(
        negative=negative, lora=lora, method=method
    )


def test_the_graphs_are_all_different() -> None:
    graphs = [*KLEIN_FACE_REDRAW.values(), KLEIN_COMFY_T2I_NAG_LORA]
    assert len({graph.template_sha256 for graph in graphs}) == len(graphs) == 9


def test_the_masked_graph_redraws_the_crop_under_the_mask() -> None:
    graph = _graph()
    assert graph["40"]["class_type"] == "LoadImage" and graph["41"]["class_type"] == "LoadImageMask"
    (masked,) = _of_class(graph, "SetLatentNoiseMask")
    assert masked["samples"] == ["42", 0]
    (scheduler,) = _of_class(graph, "BasicScheduler")
    assert (scheduler["steps"], scheduler["denoise"], scheduler["scheduler"]) == (4, 0.25, "beta")
    assert not _of_class(graph, "EmptyFlux2LatentImage") and not _of_class(graph, "ReferenceLatent")


def test_the_reference_method_shows_the_model_the_crop() -> None:
    assert len(_of_class(_graph(method=METHOD_REFERENCE), "ReferenceLatent")) == 1
    with_negative = _graph(method=METHOD_REFERENCE, negative="blurry")
    references = _of_class(with_negative, "ReferenceLatent")
    assert len(references) > 1 and all(node["latent"] == ["42", 0] for node in references)


# -- the profile and the switch --------------------------------------------------------------------------------------


def test_the_face_pass_is_a_new_version_and_not_the_default() -> None:
    assert klein_comfy_profile_for_model(KLEIN_COMFY_MODEL_NAME) is LATEST_KLEIN_COMFY_PROFILE
    assert (
        V7 is not LATEST_KLEIN_COMFY_PROFILE and not LATEST_KLEIN_COMFY_PROFILE.supports_face_pass
    )
    assert policy_for_profile(V7).stages == ("txt2img", "adetailer")
    assert policy_for_profile(LATEST_KLEIN_COMFY_PROFILE).stages == ("txt2img",)
    chain = ("txt2img", "adetailer")
    assert runs_klein_face_pass(OPTIONS, chain) and not runs_klein_face_pass(LATEST_OPTIONS, chain)
    assert not runs_klein_face_pass(OPTIONS, ("txt2img",))


@pytest.mark.parametrize("value", [None, False, 0, "", "no", "false"])
def test_only_a_plain_yes_switches_it_on(value: Any) -> None:
    assert not klein_face_pass_on({KEY: value}) and not klein_face_pass_on({})
    assert klein_face_pass_on({KEY: True}) and klein_face_pass_on({KEY: "true"})


def test_the_model_the_stage_and_the_switch_must_all_ask_for_it() -> None:
    def config(model: str = KLEIN_COMFY_MODEL_NAME, stage: bool = True, on: bool = True) -> dict:
        return {
            "model": model,
            "txt2img": {"model": model},
            "pipeline": {"adetailer_enabled": stage},
            "adetailer": {KEY: on},
            "backend_options": {"image": {"backend_id": "comfyui"}},
        }

    assert klein_face_pass_profile(config()) is V7
    assert klein_face_pass_profile(config(model="juggernaut.safetensors")) is None
    assert klein_face_pass_profile(config(stage=False)) is None
    assert klein_face_pass_profile(config(on=False)) is None


def test_a_pack_with_both_switches_on_freezes_the_new_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "comfyui"
    )
    config = _Config(tmp_path, model=KLEIN_COMFY_MODEL_NAME)
    config._config["txt2img"].update(width=1024, height=1024, negative_prompt="")
    config._config["prompt_optimizer"] = {"enabled": False}
    config._config["pipeline"] = {
        **(config._config.get("pipeline") or {}),
        "adetailer_enabled": True,
    }
    config._config["adetailer"] = {**_settings(), "enabled": True, KEY: True}
    write_pack(tmp_path, {"index": 0, "text": "a paper lantern on a lake", "negative": ""})
    builder = PromptPackNormalizedJobBuilder(
        config_manager=config,
        job_builder=JobBuilderV2(time_fn=lambda: 1.0, id_fn=SequentialIdGenerator()),
        packs_dir=config.packs_dir,
    )
    entry = PackJobEntry(
        pack_id="adapt-pack", pack_name="adapt-pack", config_snapshot={}, pack_row_index=0
    )
    (record,) = builder.build_jobs([entry])
    assert record.backend_options["image"]["model_profile"] == V7.reference()
    assert [stage.stage_type for stage in record.stage_chain if stage.enabled] == [
        "txt2img",
        "adetailer",
    ]


# -- refusals before the queue ---------------------------------------------------------------------------------------


def _record(options: dict | None = None, **changes: Any) -> SimpleNamespace:
    face = changes.pop("face", None)
    return _njr(
        ("txt2img", "adetailer"),
        face=face,
        backend_options=options or OPTIONS,
        base_model=KLEIN_COMFY_MODEL_NAME,
        lora_tags=[],
        **changes,
    )


def test_a_pack_with_a_plain_face_pass_is_refused_and_told_the_switch() -> None:
    with pytest.raises(KleinComfyProfileError) as caught:
        validate_klein_comfy_njr(_record(LATEST_OPTIONS), ["txt2img", "adetailer"])
    assert "only txt2img" in str(caught.value) and KLEIN_FACE_PASS_LABEL in str(caught.value)


def test_ordinary_settings_are_admitted() -> None:
    validate_klein_face_pass_njr(V7, _record())


@pytest.mark.parametrize(
    ("face", "reason"),
    [
        ({"adetailer_denoise": 0.0}, "denoise 0 redraws nothing"),
        ({"ad_use_inpaint_width_height": True, "ad_inpaint_width": 1000}, "redraw size 1000x"),
        ({"adetailer_prompt": "x <lora:one:1> <lora:two:1>"}, "LoRA"),
        ({METHOD_KEY: "other"}, "unknown Klein redraw method"),
    ],
)
def test_what_klein_cannot_do_is_refused(face: dict, reason: str) -> None:
    with pytest.raises((FacePassError, KleinComfyProfileError), match=reason):
        validate_klein_face_pass_njr(V7, _record(face=face))


# -- runs ------------------------------------------------------------------------------------------------------------


class KleinClient(Client):
    def __init__(self) -> None:
        super().__init__()
        names = {
            name for graph in KLEIN_FACE_REDRAW.values() for name in graph.required_node_classes
        }
        self.info = {name: {"input": {"required": {}}} for name in names}
        self.info.update(object_info())


def _run(tmp_path: Path, settings: dict[str, Any], **kw: Any) -> tuple[Run, Any]:
    run = Run(
        tmp_path,
        client=KleinClient(),
        installation=lambda profile: ComfyInstallationStatus(
            True, (), {"x": "y"}, sha256_verified=True
        ),
        **kw,
    )
    result = run.execute(
        settings,
        backend_options=OPTIONS,
        selected_model=KLEIN_COMFY_MODEL_NAME,
        selected_vae="",
        stage_chain=("txt2img", "adetailer"),
    )
    return run, result


def test_klein_redraws_every_mask_and_nothing_else_changes(tmp_path: Path) -> None:
    run, result = _run(tmp_path, _settings(adetailer_denoise=0.25), face=THREE)
    prompts = [payload["prompt"] for payload in run.client.payloads]
    assert len(prompts) == len(THREE)
    for prompt in prompts:
        crop = run.client.pictures[prompt["40"]["inputs"]["image"]]
        mask = run.client.pictures[prompt["41"]["inputs"]["image"]]
        assert crop.width % 16 == crop.height % 16 == 0
        assert mask.size == (crop.width // 16, crop.height // 16)
        (scheduler,) = _of_class(prompt, "BasicScheduler")
        assert (scheduler["steps"], scheduler["denoise"]) == (4, 0.25)

    record = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    face_pass = record["comfy_facepass"]
    assert face_pass["redraw_method"] == METHOD_MASKED
    (entry,) = face_pass["passes"]
    assert set(entry["settings_not_used"]) == {"sampler", "scheduler", "steps", "cfg_scale"}
    assert entry["settings_not_used"]["steps"] == 20
    assert record["adetailer_localized"]["preservation"]["verified"] is True

    with Image.open(result.output_paths[0]) as image, Image.open(run.picture) as original:
        changed = (np.asarray(image) != np.asarray(original)).any(axis=2)
    allowed = np.zeros_like(changed)
    for mask in entry["masks"]:
        left, top, right, bottom = mask["crop_box"]
        allowed[top:bottom, left:right] = True
    assert changed.any() and not (changed & ~allowed).any()


def test_the_trial_can_send_the_second_method(tmp_path: Path) -> None:
    settings = _settings(adetailer_denoise=1.0, **{METHOD_KEY: METHOD_REFERENCE})
    run, result = _run(tmp_path, settings, face=ONE)
    (payload,) = run.client.payloads
    assert _of_class(payload["prompt"], "ReferenceLatent")
    assert result.raw_result["comfy_facepass"]["redraw_method"] == METHOD_REFERENCE


def test_no_face_sends_nothing(tmp_path: Path) -> None:
    run, result = _run(tmp_path, _settings())
    assert result.raw_result["skipped"] is True and run.client.payloads == []
    assert [model for model, _ in run.detectors.seen] == [FACE]
