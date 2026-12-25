"""COMFY-FACEPASS row 3: SDXL img2img on the ComfyUI still-image backend (CPU only: no ComfyUI, socket, model or GPU)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.runtime_state import CancellationError
from src.image_backends import build_default_image_backend_registry
from src.image_backends.comfy_image_graphs import (
    SDXL_I2I,
    SDXL_I2I_VARIATION,
    SDXL_T2I,
    SDXL_T2I_VARIATION,
    ComfyImageGraphError,
    SdxlGraphSlots,
)
from src.image_backends.comfy_sdxl_img2img import (
    SdxlImg2ImgError,
    img2img_negative,
    img2img_start_step,
    inspect_input_picture,
    runs_sdxl_img2img,
)
from src.image_backends.comfy_sdxl_profile import (
    SdxlComfyError,
    resolve_sdxl_comfy_plan,
    validate_sdxl_comfy_njr,
)
from src.image_backends.comfy_sdxl_prompts import (
    PROMPT_STEPS_KEY,
    PROMPT_STEPS_VERSION,
    resolve_sdxl_prompts,
)
from src.pipeline import image_admission
from src.pipeline.njr_core_v26 import StageConfig
from tests.helpers.comfy_image_fakes import FakeComfyClient, Pipeline, Token, sdxl_object_info
from tests.image_backends.test_comfy_sdxl_backend_381 import (
    CKPT,
    SDXL_LOOKUP,
    make_backend,
    request,
)

pytestmark = pytest.mark.usefixtures("isolated_cwd")

SIZE = (1024, 768)
COMFY = {"image": {"backend_id": "comfyui"}}


def _picture(tmp_path: Path, size=SIZE, mode="RGB", colour: Any = (9, 8, 7), **save: Any) -> Path:
    path = tmp_path / "input.png"
    Image.new(mode, size, colour).save(path, **save)
    return path


class Client(FakeComfyClient):
    """The fake client plus ``/upload/image``."""

    def __init__(self, *, stored: dict | None = None, **kw: Any) -> None:
        info = sdxl_object_info()
        info["KSamplerAdvanced"] = info["KSampler"]
        info.update({name: {"input": {"required": {}}} for name in ("LoadImage", "VAEEncode")})
        super().__init__(info=info, image_size=SIZE, **kw)
        self.stored = stored
        self.uploads: list[tuple[str, str]] = []

    def upload_image(self, path: Any, *, expected_sha256: str | None = None) -> dict:
        assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == expected_sha256
        self.uploads.append((Path(path).name, str(expected_sha256)))
        return {"name": Path(path).name, "subfolder": ""} if self.stored is None else self.stored


def _request(tmp_path: Path, picture: Path | None = None, *, stage: dict | None = None, **kw: Any):
    kw.setdefault("stage_chain", ("img2img",))
    return request(
        tmp_path,
        stage_name="img2img",
        stage_config={"extra": {"clip_skip": 1}, "denoising_strength": 0.4, **(stage or {})},
        input_image_path=picture or _picture(tmp_path),
        image_name="img2img_p01",
        **kw,
    )


# -- the start step and the graph ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("steps", "denoise", "start"),
    [  # worked out by hand from Forge's rule: t = int(min(denoise, 0.999) * steps), first step = steps - t - 1
        (20, 0.0, 19), (20, 0.04, 19), (20, 0.05, 18), (20, 0.3, 13), (20, 0.5, 9), (20, 0.95, 0), (20, 1.0, 0),
        (28, 0.4, 16), (30, 0.35, 19), (25, 0.75, 6), (1, 0.0, 0), (1, 1.0, 0), (2, 0.5, 0), (150, 0.999, 0),
    ],
)  # fmt: skip
def test_the_start_step_is_the_one_forge_uses(steps: int, denoise: float, start: int) -> None:
    assert img2img_start_step(steps, denoise) == start


def test_the_graphs_are_pinned() -> None:
    assert {
        graph.graph_id: graph.template_sha256
        for graph in (SDXL_T2I, SDXL_T2I_VARIATION, SDXL_I2I, SDXL_I2I_VARIATION)
    } == {
        "sdxl_t2i": "a6cf317bc4f121fb426fb0e8ace06b041e353b1ba3937e84b01e16074f922e91",
        "sdxl_t2i_variation": "83eb0da9c8b45e48d0a476752c4682d611cc7754c66c08218da98f790e947d17",
        "sdxl_i2i": "7bd0034f0c98e4e189e3f521013f6de91df9e99a46749dd1208d65a5158e9e6c",
        "sdxl_i2i_variation": "7c455e7c9af90f707293ead013a47b4b6495782515bb72d70463cbf8eecab7bc",
    }


def _slots(**changes: Any) -> SdxlGraphSlots:
    values: dict[str, Any] = {
        "checkpoint": "c", "positive": "p", "negative": "n", "seed": 5, "steps": 20, "cfg": 6.0, "sampler": "euler",
        "scheduler": "karras", "width": 1024, "height": 768, "clip_skip": 2, "loras": (), "vae": "",
        "filename_prefix": "x/y", "input_image": "in.png", "start_step": 13,
    }  # fmt: skip
    return SdxlGraphSlots(**{**values, **changes})


def test_the_whole_schedule_is_planned_and_only_its_end_runs() -> None:
    nodes = SDXL_I2I.build(_slots())
    assert nodes["6"] == {
        "class_type": "VAEEncode", "inputs": {"pixels": ["40", 0], "vae": ["1", 2]},
    }  # fmt: skip
    assert nodes["40"]["inputs"] == {"image": "in.png"}
    assert nodes["7"] == {
        "class_type": "KSamplerAdvanced",
        "inputs": {
            "model": ["1", 0], "noise_seed": 5, "steps": 20, "cfg": 6.0, "sampler_name": "euler", "scheduler": "karras",
            "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0], "add_noise": "enable",
            "start_at_step": 13, "end_at_step": 10000, "return_with_leftover_noise": "disable",
        },
    }  # fmt: skip
    with_vae = SDXL_I2I.build(_slots(vae="v.safetensors"))
    assert with_vae["6"]["inputs"]["vae"] == with_vae["8"]["inputs"]["vae"] == ["30", 0]


def test_the_variation_node_is_given_the_same_end_of_the_same_schedule_for_every_step_count() -> (
    None
):
    for steps in range(1, 151):
        for start in range(steps):
            nodes = SDXL_I2I_VARIATION.build(
                _slots(steps=steps, start_step=start, variation=(9, 0.2, 0, 0))
            )
            inputs = nodes["7"]["inputs"]
            # KSampler: above 0.9999 it plans ``steps``; else ``int(steps / denoise)`` and keeps the last ``steps``.
            whole = inputs["denoise"] > 0.9999
            planned = inputs["steps"] if whole else int(inputs["steps"] / inputs["denoise"])
            assert (planned, planned - inputs["steps"]) == (steps, start)


@pytest.mark.parametrize(
    ("graph", "changes"),
    [
        (SDXL_I2I, {"input_image": ""}),
        (SDXL_I2I, {"start_step": 20}),
        (SDXL_I2I, {"start_step": -1}),
        (SDXL_T2I, {"start_step": 0}),
        (SDXL_T2I, {"input_image": "", "start_step": 3}),
    ],
)
def test_a_graph_and_slots_that_do_not_fit_are_refused(graph: Any, changes: dict) -> None:
    with pytest.raises(ComfyImageGraphError):
        graph.build(_slots(**changes))


# -- a run with the fake client ------------------------------------------------------------------------------------


def test_img2img_runs_and_the_record_keeps_what_was_sampled(tmp_path: Path) -> None:
    client = Client()
    backend, _, manager, transition = make_backend(tmp_path, client=client)
    picture = _picture(tmp_path)

    result = backend.execute(Pipeline(), _request(tmp_path, picture))

    assert result is not None and Path(result.output_paths[0]).is_file()
    assert transition.targets == ["comfy"] and manager.stops == 1
    graph = client.payloads[0]["prompt"]
    sha = hashlib.sha256(picture.read_bytes()).hexdigest()
    assert client.uploads == [(f"stablenew_sdxl_{sha[:32]}.png", sha)]
    assert graph["40"]["inputs"]["image"] == client.uploads[0][0]
    # The job asks for CLIP skip 1; for SDXL that is the last layer but one, as in Forge.
    assert graph["3"]["inputs"]["stop_at_clip_layer"] == -2
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    record = manifest["comfy_sdxl"]
    assert manifest["stage"] == "img2img" and manifest["seed"] == 1234
    assert manifest["source_image_path"] == str(picture)
    assert manifest["config"]["denoising_strength"] == 0.4 and manifest["config"]["steps"] == 24
    assert (record["start_step"], record["steps_run"]) == (14, 10)
    assert graph["7"]["inputs"]["start_at_step"] == 14
    assert (record["comfy_sampler"], record["comfy_scheduler"]) == ("euler_ancestral", "karras")
    assert record["prompt_id"] == client.payloads[0]["prompt_id"]
    text = json.dumps(graph, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert record["submitted_graph_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert record["graph"] == SDXL_I2I.reference()
    assert record["input_picture"] == {"sha256": sha, "width": 1024, "height": 768}
    assert not list((tmp_path / "jobs").iterdir())


def test_a_failed_dispatch_releases_comfyui_and_publishes_nothing(tmp_path: Path) -> None:
    client = Client(queue_error=RuntimeError("boom"))
    backend, _, manager, _ = make_backend(tmp_path, client=client)
    with pytest.raises(RuntimeError, match="boom"):
        backend.execute(Pipeline(), _request(tmp_path))
    assert manager.stops == 1 and not (tmp_path / "run").exists()


def test_an_upload_comfyui_does_not_take_queues_nothing(tmp_path: Path) -> None:
    client = Client(stored={})
    backend, _, manager, _ = make_backend(tmp_path, client=client)
    with pytest.raises(SdxlImg2ImgError, match="did not accept"):
        backend.execute(Pipeline(), _request(tmp_path))
    assert client.payloads == [] and manager.stops == 1


@pytest.mark.parametrize("when", ["before", "upload", "running"])
def test_a_cancel_publishes_nothing_and_releases_comfyui(tmp_path: Path, when: str) -> None:
    token = Token()

    def cancel(*_: Any) -> dict:
        token.cancelled = True
        return {}

    client = Client(history=[cancel])
    if when == "upload":
        upload = client.upload_image
        client.upload_image = lambda *a, **k: (cancel(), upload(*a, **k))[1]  # type: ignore[method-assign]
    if when == "before":
        cancel()
    backend, _, manager, transition = make_backend(tmp_path, client=client)
    with pytest.raises(CancellationError):
        backend.execute(Pipeline(), _request(tmp_path, cancel_token=token))
    assert len(client.payloads) == (1 if when == "running" else 0)
    assert manager.stops == (0 if when == "before" else 1)
    assert not (tmp_path / "run").exists()


@pytest.mark.parametrize(
    ("picture", "reason"),
    [
        ({"size": (512, 512)}, "is 512x512, but the img2img stage asks for 1024x768"),
        ({"mode": "RGBA", "colour": (1, 2, 3, 100)}, "transparent"),
        ({"mode": "I;16", "colour": 5}, "8-bit"),
        ({"exif": {0x0112: 6}}, "rotation"),
    ],
)
def test_a_picture_the_engines_read_differently_is_refused_before_the_lease(
    tmp_path: Path, picture: dict, reason: str
) -> None:
    if "exif" in picture:
        exif = Image.Exif()
        exif.update(picture["exif"])
        picture = {"exif": exif}
    client = Client()
    backend, _, _, transition = make_backend(tmp_path, client=client)
    with pytest.raises(SdxlImg2ImgError, match=reason):
        backend.execute(Pipeline(), _request(tmp_path, _picture(tmp_path, **picture)))
    assert transition.targets == [] and client.payloads == [] and client.uploads == []


def test_an_opaque_alpha_channel_is_fine(tmp_path: Path) -> None:
    backend, *_ = make_backend(tmp_path, client=Client())
    picture = _picture(tmp_path, mode="RGBA", colour=(1, 2, 3, 255))
    assert backend.execute(Pipeline(), _request(tmp_path, picture)) is not None


# -- settings ------------------------------------------------------------------------------------------------------


def _plan(stage: dict, execution: dict | None = None) -> Any:
    return resolve_sdxl_comfy_plan(
        model_name=CKPT, stage_config=stage, execution_config=execution or {}, prompt="a castle", negative_prompt="",
        sampler="Euler a", scheduler="Karras", steps=20, cfg_scale=6.0, width=1024, height=768, seed=1,
        family_lookup=SDXL_LOOKUP, stage="img2img", stage_chain=("txt2img", "img2img"),
    )  # fmt: skip


def test_the_txt2img_stages_variation_and_clip_skip_do_not_leak_into_img2img() -> None:
    values = {"subseed": 7, "subseed_strength": 0.4, "clip_skip": 5}
    plan = _plan({"denoising_strength": 0.3}, {**values, "txt2img": values})
    assert plan.variation is None and plan.clip_skip == 2
    own = _plan({"denoising_strength": 0.3, "extra": values})
    assert own.variation == (7, 0.4, 0, 0) and own.clip_skip == 5


@pytest.mark.parametrize("value", [None, -0.1, 1.1, True, "0.3"])
def test_a_missing_or_wrong_denoise_is_refused(value: Any) -> None:
    with pytest.raises(SdxlComfyError, match="denoising_strength"):
        _plan({"denoising_strength": value})


def test_the_stage_negative_wins_and_the_adjustment_is_added() -> None:
    assert img2img_negative({}, "job") == "job"
    assert img2img_negative({"negative_prompt": ""}, "job") == ""
    assert img2img_negative({"negative_prompt": "own", "negative_adjust": " more "}, "job") == (
        "own more"
    )


def test_a_job_with_the_prompt_steps_sends_no_job_negative_from_img2img_as_forge() -> None:
    marked = {PROMPT_STEPS_KEY: PROMPT_STEPS_VERSION}
    assert img2img_negative({}, "job", marked) == ""
    assert img2img_negative({"negative_adjust": "more"}, "job", marked) == "more"
    assert img2img_negative({"negative_prompt": "own"}, "job", marked) == "own"


@pytest.mark.parametrize("switch", [True, False])
def test_img2img_adds_the_global_negative_terms_only_whatever_the_switch(switch: bool) -> None:
    texts = resolve_sdxl_prompts(
        "a castle",
        "blurry",
        config={"pipeline": {"apply_global_negative_img2img": switch}},
        metadata={PROMPT_STEPS_KEY: PROMPT_STEPS_VERSION},
        global_terms=lambda config, key: (f"{key}_term", "test"),
        stage="img2img",
    )
    assert "global_positive_prompt_term" not in texts.positive
    assert "global_negative_prompt_term" in texts.negative  # Forge's request never sees the switch


# -- admission -----------------------------------------------------------------------------------------------------


def _njr(stages=("img2img",), extra: dict | None = None, **changes: Any) -> SimpleNamespace:
    chain = [
        StageConfig(
            stage_type=name, enabled=True, steps=20, cfg_scale=6.0, sampler_name="Euler a", scheduler="Karras",
            denoising_strength=0.4 if name == "img2img" else None, extra=(extra or {}) if name == "img2img" else {},
        )
        for name in stages
    ]  # fmt: skip
    values: dict[str, Any] = {
        "backend_options": COMFY, "base_model": CKPT, "stage_chain": chain, "config": {}, "width": 1024, "height": 768,
        "positive_prompt": "a castle", "negative_prompt": "", "sampler_name": "Euler a", "scheduler": "Karras",
        "input_image_paths": (), "images_per_prompt": 1, "extra_metadata": {}, "intent_config": {},
    }  # fmt: skip
    return SimpleNamespace(**{**values, **changes})


@pytest.mark.parametrize("stages", [("img2img",), ("txt2img", "img2img")])
def test_the_img2img_chains_are_admitted(stages: tuple[str, ...]) -> None:
    config = {"img2img": {"enabled": True}, "pipeline": {"img2img_enabled": True}}
    validate_sdxl_comfy_njr(_njr(stages, config=config), family_lookup=SDXL_LOOKUP)
    assert runs_sdxl_img2img(COMFY, CKPT, stages)
    assert not runs_sdxl_img2img({"image": {"backend_id": "forge_webui"}}, CKPT, stages)
    image_admission.require_image_plan(
        _njr(stages),
        stages,
        build_default_image_backend_registry(),
        stage_config=lambda njr, name: {},
        select_model=lambda *a, **k: CKPT,
    )


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"extra": {"mask_image_path": "m.png"}}, "masked edits"),
        ({"extra": {"subseed_strength": 2}}, "subseed_strength"),
        ({"extra": {"hypernetwork": "h"}}, "hypernetwork"),
        ({"extra": {"sampler_name": "Restart"}}, "Restart"),
        ({"extra": {"denoising_strength": 3}}, "denoising_strength"),
        ({"extra": {"negative_prompt": "<lora:x:1>"}}, "LoRA tag"),
        ({"stages": ("img2img", "upscale")}, "supports only txt2img, img2img and adetailer"),
        ({"stages": ("txt2img", "img2img"), "input_image_paths": ("a.png",)}, "no input images"),
        ({"config": {"enable_hr": True}}, "enable_hr"),
    ],
)
def test_a_setting_comfyui_cannot_match_is_refused(changes: dict, reason: str) -> None:
    with pytest.raises(SdxlComfyError, match=reason):
        validate_sdxl_comfy_njr(_njr(**changes), family_lookup=SDXL_LOOKUP)


def test_a_wrong_size_input_picture_is_refused_at_queue_time(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "src.image_backends.comfy_sdxl_profile.require_sdxl_checkpoint", lambda *a, **k: None
    )
    record = _njr(input_image_paths=(str(_picture(tmp_path)),))

    def check(**extra: Any) -> None:
        image_admission._require_sdxl_img2img(record, ["img2img"], lambda njr, name: extra)

    check()
    with pytest.raises(SdxlImg2ImgError, match="asks for 512x768"):
        check(width=512)
    record.input_image_paths = (str(tmp_path / "gone.png"),)
    with pytest.raises(SdxlImg2ImgError, match="cannot be read"):
        check()


def test_a_damaged_picture_is_refused(tmp_path: Path) -> None:
    whole = _picture(tmp_path, mode="RGBA", colour=(1, 2, 3, 255)).read_bytes()
    for index, data in enumerate((b"", b"not a picture", whole[: len(whole) // 2])):
        path = tmp_path / f"bad{index}.png"
        path.write_bytes(data)
        with pytest.raises(SdxlImg2ImgError, match="cannot be read"):
            inspect_input_picture(path, SIZE)
