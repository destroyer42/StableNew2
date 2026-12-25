"""A re-work starts from the source picture's recorded settings (owner, 2026-11-30).

Size is the picture's actual pixel size. The phone's changes go over the recorded settings, and the desktop's
current values fill only what the picture never recorded. Hermetic: temporary images carrying the real embedded
metadata contract, the real baseline reader, the real desktop config builder and the real compilers; nothing is queued
and no backend is called.
"""

from __future__ import annotations

import base64
import hashlib
import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

from src.app.review_gateway_actions import ActionInput, AppActionCompiler, model_choice_id
from src.app.site_phone_preview_host import PhonePreviewHost
from src.controller.app_controller import AppController
from src.controller.review_batch_service import prepare_review_batch
from src.pipeline import reprocess_config
from src.pipeline.executor import _MAX_IMAGE_DIMENSION, Pipeline
from src.pipeline.stage_artifact_writer import extract_stage_history
from src.utils.file_io import load_image_to_base64
from src.utils.image_metadata import (
    build_contract_kv,
    build_payload_from_manifest,
    write_png_metadata,
)

_SIZE = (96, 144)
_OLD = "old_sdxl.safetensors"
_NEW = "new_sdxl.safetensors"
_TURBO = "otherZImageTurbo_v2.safetensors"
_DESKTOP: dict[str, Any] = {
    "img2img": {
        "width": 512,
        "height": 512,
        "steps": 22,
        "cfg_scale": 7.0,
        "sampler_name": "Euler a",
        "scheduler": "Exponential",
        "denoising_strength": 0.42,
    }
}
_RECORDED: dict[str, Any] = {
    "prompt": "a lighthouse",
    "negative_prompt": "blurry",
    "width": 64,  # the base size: the file is larger, as after hires fix or an upscale
    "height": 96,
    "sampler_name": "DPM++ SDE",
    "scheduler": "Karras",
    "steps": 34,
    "cfg_scale": 4.5,
    "clip_skip": 1,
    "seed": 99,
    "denoising_strength": 0.7,
    "sd_vae": "old.vae",
}
_FROM_PICTURE = {
    "width": 96,
    "height": 144,
    "sampler_name": "DPM++ SDE",
    "scheduler": "Karras",
    "steps": 34,
    "cfg_scale": 4.5,
    "clip_skip": 1,
    "denoising_strength": 0.42,  # denoise keeps its source: the desktop card
}
_SAMPLERS = ["Euler", "Euler a", "DPM++ 2M", "DPM++ SDE"]


@pytest.fixture(autouse=True)
def _hermetic_edits(tmp_path, monkeypatch):
    from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
    from src.image_backends import masked_inpaint
    from src.pipeline import image_edit_inputs

    monkeypatch.setattr(
        image_edit_inputs, "default_snapshot_root", lambda: tmp_path / "state" / "edit_inputs"
    )
    monkeypatch.setattr(
        masked_inpaint,
        "RegistryFamilyLookup",
        lambda: lambda _name: CompatibilityProfile(
            CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ()
        ),
    )


def _picture(
    tmp_path: Path,
    recorded: dict[str, Any] | None = _RECORDED,
    *,
    size: tuple[int, int] = _SIZE,
    history: tuple[dict[str, Any], ...] = (),
    stage: str = "txt2img",
) -> Path:
    """A PNG carrying StableNew's embedded metadata, as the executor writes it."""

    path = tmp_path / "source.png"
    Image.new("RGB", size, "#223344").save(path)
    if recorded is None:
        return path
    manifest = {
        "stage": stage,
        "config": dict(recorded),
        "model": _OLD,
        "vae": "old.vae",
        "original_prompt": "a lighthouse",
        "job_id": "parent",
        "stage_history": [dict(entry) for entry in history],
    }
    payload = build_payload_from_manifest(
        image_path=path, run_dir=tmp_path, stage=stage, manifest=manifest, image_size=size
    )
    write_png_metadata(path, build_contract_kv(payload, job_id="parent", run_id="r", stage=stage))
    return path


def _desktop(stages: list[str]) -> dict[str, Any]:
    return reprocess_config.build_reprocess_config(
        stages,
        current_stage_configs=lambda: _DESKTOP,
        selected_pack=lambda: None,
        log=lambda _text: None,
    )


def _baseline(path: Path) -> dict[str, Any]:
    return reprocess_config.extract_reprocess_baseline(path, parent_model=lambda _job: None)


def _app(samplers: list[str] = _SAMPLERS) -> Any:
    return SimpleNamespace(
        _is_shutting_down=False,
        _ui_dispatch=lambda callback: callback(),
        build_reprocess_config=_desktop,
        extract_reprocess_baseline=_baseline,
        app_state=SimpleNamespace(
            resources={"models": [_OLD, _NEW, _TURBO], "samplers": list(samplers)},
            adetailer_detectors=[],
        ),
    )


def _preview(path: Path, **options: Any) -> Any:
    preview = prepare_review_batch(
        _app(),
        image_paths=[str(path)],
        stages=["img2img"],
        fallback_config=_desktop(["img2img"]),
        **options,
    )
    assert not preview.blocked, preview.blocked
    return preview.jobs[0]


def _sent(job: Any) -> dict[str, Any]:
    """The img2img stage as the executor receives it (``extra`` over the stage's own fields)."""

    [stage] = job.stage_chain
    fields = stage.to_dict()
    merged = {**fields, **fields.pop("extra", {})}
    for name in ("steps", "cfg_scale", "sampler_name"):
        merged[name] = fields[name]
    return {name: merged.get(name) for name in _FROM_PICTURE}


def _compiler(app: Any | None = None, tmp_path: Path | None = None) -> AppActionCompiler:
    host = PhonePreviewHost(app or _app(), Mock(), Path(tmp_path or ".") / "records.jsonl")
    return AppActionCompiler(host, repository=None, output_root=Path(tmp_path or "."))


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _another_model(tmp_path: Path, path: Path, model: str = _NEW, **settings: Any) -> Any:
    options = ActionInput(model_choice_id(model), "", tuple(sorted(settings.items())))
    return _compiler(tmp_path=tmp_path).compile("another_model", path, _digest(path), (), options)


# -- the phone's actions and the desktop Review re-work --------------------------------------------------------------


def test_another_model_keeps_the_pictures_settings_and_actual_size(tmp_path):
    compiled = _another_model(tmp_path, _picture(tmp_path))

    [job] = compiled.records
    assert _sent(job) == _FROM_PICTURE
    assert job.base_model == _NEW
    assert (job.width, job.height, job.clip_skip) == (96, 144, 1)
    assert job.vae is None  # the old checkpoint's VAE does not follow


def test_a_prompt_tweak_keeps_the_pictures_settings(tmp_path):
    path = _picture(tmp_path)

    compiled = _compiler(tmp_path=tmp_path).compile(
        "prompt_tweak", path, _digest(path), (), ActionInput("", "at dusk", ())
    )

    [job] = compiled.records
    assert _sent(job) == _FROM_PICTURE
    assert job.base_model == _OLD


def test_the_desktop_review_rework_keeps_the_pictures_settings(tmp_path):
    assert _sent(_preview(_picture(tmp_path))) == _FROM_PICTURE


def test_the_phones_changes_go_over_the_pictures_settings(tmp_path):
    compiled = _another_model(tmp_path, _picture(tmp_path), steps=12, denoise=0.6)

    [job] = compiled.records
    assert _sent(job) == {**_FROM_PICTURE, "steps": 12, "denoising_strength": 0.6}


def test_the_desktop_fills_only_what_the_picture_never_recorded(tmp_path):
    job = _preview(_picture(tmp_path, {"steps": 34, "sampler_name": "DPM++ SDE"}))

    assert _sent(job) == {
        **_FROM_PICTURE,
        "scheduler": "Exponential",
        "cfg_scale": 7.0,
        "clip_skip": None,
    }


def test_a_picture_without_metadata_still_keeps_its_own_size(tmp_path):
    sent = _sent(_preview(_picture(tmp_path, None)))

    assert (sent["width"], sent["height"]) == _SIZE
    assert (sent["sampler_name"], sent["steps"]) == ("Euler a", 22)


def test_the_settings_come_from_the_stage_that_generated_the_picture(tmp_path):
    """A later ADetailer pass records its own sampler and steps; they are not the picture's."""

    path = _picture(
        tmp_path,
        {"sampler_name": "Euler", "steps": 14, "cfg_scale": 5.5, "width": 96, "height": 144},
        stage="adetailer",
        history=({"stage": "txt2img", "config": _RECORDED},),
    )

    assert _sent(_preview(path)) == _FROM_PICTURE


def test_the_aspect_ratio_outpaint_keeps_the_pictures_sampling(tmp_path):
    path = _picture(tmp_path, size=(128, 128))

    compiled = _compiler(tmp_path=tmp_path).compile(
        "aspect_ratio", path, _digest(path), (), ActionInput("2x3", "", ())
    )
    [job] = compiled.records
    sent = _sent(job)
    assert (sent["sampler_name"], sent["scheduler"], sent["steps"], sent["cfg_scale"]) == (
        "DPM++ SDE",
        "Karras",
        34,
        4.5,
    )
    assert (sent["width"], sent["height"]) == (128, 192)  # the new canvas, not a recorded size

    adjusted = _compiler(tmp_path=tmp_path).compile(
        "aspect_ratio", path, _digest(path), (), ActionInput("2x3", "", (("steps", 12),))
    )
    assert _sent(adjusted.records[0])["steps"] == 12


def test_the_effective_settings_preview_shows_the_pictures_settings(tmp_path):
    controller = SimpleNamespace(
        extract_reprocess_baseline=_baseline,
        build_reprocess_config=_desktop,
        _apply_prompt_delta=AppController._apply_prompt_delta,
    )

    preview = AppController.get_review_reprocess_effective_settings_preview(
        controller, image_path=str(_picture(tmp_path)), stages=["img2img"]
    )

    [stage] = preview.stage_settings
    assert (stage.sampler, stage.scheduler, stage.steps, stage.cfg_scale, stage.denoise) == (
        "DPM++ SDE",
        "Karras",
        34,
        4.5,
        0.42,
    )


# -- values the new model or backend cannot use: swapped with a notice, never refused -------------------------------


def test_a_sampling_lock_replaces_the_inherited_values_and_the_summary_says_so(tmp_path):
    compiled = _another_model(tmp_path, _picture(tmp_path), _TURBO)

    [job] = compiled.records
    sent = _sent(job)
    assert (sent["sampler_name"], sent["scheduler"], sent["steps"], sent["cfg_scale"]) == (
        "Euler",
        "Beta",
        9,
        1.0,
    )
    assert (sent["width"], sent["height"]) == _SIZE
    assert any("DPM++ SDE → Euler" in line for line in compiled.lines)


def test_a_sampler_the_backend_does_not_list_is_swapped_with_a_notice(tmp_path):
    compiled = _another_model(tmp_path, _picture(tmp_path, {**_RECORDED, "sampler_name": "res_2s"}))

    [job] = compiled.records
    assert _sent(job)["sampler_name"] == "Euler a"
    assert _sent(job)["steps"] == 34
    assert any("res_2s" in line for line in compiled.lines)


@pytest.mark.parametrize(
    ("recorded", "expected"),
    [("euler", "Euler"), ("DPM++ 2M Karras", "DPM++ 2M Karras")],
)
def test_another_spelling_of_a_listed_sampler_is_not_a_swap(tmp_path, recorded, expected):
    job = _preview(_picture(tmp_path, {**_RECORDED, "sampler_name": recorded}))

    assert _sent(job)["sampler_name"] == expected
    assert not reprocess_config.rework_notice_lines(job.extra_metadata)


def test_a_side_over_the_backends_limit_is_scaled_down_with_a_notice(tmp_path):
    job = _preview(_picture(tmp_path, size=(5000, 2500)))

    assert (_sent(job)["width"], _sent(job)["height"]) == (4096, 2048)
    assert any(
        "4096×2048" in line for line in reprocess_config.rework_notice_lines(job.extra_metadata)
    )
    assert reprocess_config.MAX_REWORK_SIDE == _MAX_IMAGE_DIMENSION


# -- EXIF orientation -------------------------------------------------------------------------------------------------


def _rotated_photo(tmp_path: Path) -> Path:
    path = tmp_path / "photo.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # shown rotated a quarter turn: 120x80 stored, 80x120 on screen
    Image.new("RGB", (120, 80), "#557799").save(path, exif=exif.tobytes())
    return path


def test_an_exif_rotated_picture_is_sized_and_sent_upright(tmp_path):
    path = _rotated_photo(tmp_path)

    job = _preview(path)

    assert (_sent(job)["width"], _sent(job)["height"]) == (80, 120)
    [stage] = job.stage_chain
    assert stage.extra[reprocess_config.EXIF_UPRIGHT_KEY] is True

    def size_of(**options: Any) -> tuple[int, int]:
        data = base64.b64decode(load_image_to_base64(path, **options))
        with Image.open(io.BytesIO(data)) as image:
            return image.size

    assert size_of(upright=True) == (80, 120)
    assert size_of() == (120, 80)  # other callers are unchanged


@pytest.mark.parametrize(
    ("config", "upright"), [({reprocess_config.EXIF_UPRIGHT_KEY: True}, True), ({}, False)]
)
def test_the_img2img_stage_loads_the_source_upright_only_when_asked(
    tmp_path, monkeypatch, config, upright
):
    executor = Pipeline(Mock(), Mock())
    load = Mock(return_value=None)  # no image: the stage stops right after asking for it
    monkeypatch.setattr(executor, "_load_image_base64", load)
    source = tmp_path / "source.png"

    assert executor.run_img2img_stage(source, "p", config, tmp_path / "out", "x") is None

    load.assert_called_once_with(source, **({"upright": True} if upright else {}))


def test_an_upright_picture_needs_no_orientation_flag(tmp_path):
    [stage] = _preview(_picture(tmp_path)).stage_chain

    assert reprocess_config.EXIF_UPRIGHT_KEY not in stage.extra


def test_a_face_fixed_picture_hands_on_its_own_prompt_not_the_face_prompt(tmp_path) -> None:
    """Owner, 2026-12-11: Make Video and a re-work start from the picture's prompt, whether or not ADetailer ran."""

    generated = {"stage": "txt2img", "prompt": "a fox, masterpiece", "negative_prompt": "blurry"}
    face = {**_RECORDED, "prompt": "perfect face", "negative_prompt": "bad eyes"}
    picture = _picture(tmp_path, face, stage="adetailer", history=(generated,))

    baseline = _baseline(picture)

    assert (baseline["prompt"], baseline["negative_prompt"]) == ("a fox, masterpiece", "blurry")
    # A later pass records what this stage was authored with, so the next re-work finds it.
    first, last = extract_stage_history(picture)
    assert first == generated and last["original_prompt"] == "a lighthouse"


def test_another_family_of_model_leaves_the_old_loras_out_and_says_so(tmp_path, monkeypatch):
    """PHONE-SINGLE-LORA-FILTER: a re-work that switches checkpoint uses the pack runs' filter."""

    from src.controller.app_controller_services import pack_run_settings

    monkeypatch.setattr(
        pack_run_settings,
        "_fit_family",
        lambda _context, model: ("z_image" if model == _TURBO else "sdxl", ""),
    )
    recorded = {**_RECORDED, "prompt": "a lighthouse, <lora:made_up_style:0.8>"}
    path = _picture(tmp_path, recorded)
    preview = prepare_review_batch(
        _app(),
        image_paths=[str(path)],
        stages=["img2img"],
        fallback_config=_desktop(["img2img"]),
        model_override=_TURBO,
        prompt_delta="a lighthouse, <lora:made_up_style:0.8>",
        prompt_mode="replace",
    )

    assert not preview.blocked, preview.blocked
    [job] = preview.jobs
    assert "<lora:" not in job.positive_prompt
    assert preview.left_out == {("LoRA", "made_up_style"): "not known to fit this model"}
    assert "made_up_style" in str(job.extra_metadata[reprocess_config.REWORK_NOTICES_KEY])


@pytest.mark.parametrize("refuses", [False, True])
def test_a_rework_names_a_lora_whose_file_has_gone(tmp_path, monkeypatch, refuses):
    """LORA-FITS-LEFT: Forge would skip it without a word; an engine that refuses the job keeps it."""

    from src.controller.app_controller_services import pack_run_settings

    monkeypatch.setattr(pack_run_settings, "MissingLoras", lambda: {"gone_style"}.__contains__)
    monkeypatch.setattr(pack_run_settings, "engine_refuses_missing", lambda *_args: refuses)
    preview = prepare_review_batch(
        _app(),
        image_paths=[str(_picture(tmp_path))],
        stages=["img2img"],
        fallback_config=_desktop(["img2img"]),
        prompt_delta="a lighthouse, <lora:gone_style:0.8>, <lora:made_up_style:0.8>",
        prompt_mode="replace",
    )

    assert not preview.blocked, preview.blocked
    [job] = preview.jobs
    assert "<lora:made_up_style:0.8>" in job.positive_prompt
    assert ("<lora:gone_style" in job.positive_prompt) is refuses
    expected = {} if refuses else {("LoRA", "gone_style"): "its file is not on the PC"}
    assert preview.left_out == expected
    notices = str(job.extra_metadata.get(reprocess_config.REWORK_NOTICES_KEY))
    assert ("gone_style" in notices) is not refuses


def test_a_checkpoint_of_the_same_family_keeps_the_recorded_loras(tmp_path):
    preview = prepare_review_batch(
        _app(),
        image_paths=[str(_picture(tmp_path))],
        stages=["img2img"],
        fallback_config=_desktop(["img2img"]),
        model_override=_NEW,
        prompt_delta="a lighthouse, <lora:made_up_style:0.8>",
        prompt_mode="replace",
    )

    assert "<lora:made_up_style:0.8>" in preview.jobs[0].positive_prompt
    assert preview.left_out == {}
