"""Card settings that no request used to read: from the card's saved values to what the engine is sent.

Records come from the real pack, CLI and re-work compilers, dispatch from the real runner and the requests from the real
``Pipeline`` stages; only the network is a fake.
"""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
import requests_mock
from PIL import Image
from requests import HTTPError

from src.api.client import SDWebUIClient
from src.api.forge_client import ForgeWebUIClient
from src.gui.app_state_v2 import PackJobEntry
from src.image_backends.webui_family_backend import WebUIFamilyImageBackend
from src.pipeline.card_settings import card_setting_lines
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.executor import Pipeline
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder
from src.pipeline.reprocess_builder import ReprocessJobBuilder
from src.pipeline.reprocess_config import build_reprocess_config
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.pipeline.test_prompt_pack_job_builder import SequentialIdGenerator, StubConfigManager
from tests.pipeline.test_zimage_adetailer_v2 import _dispatched

URL = "http://127.0.0.1:7860"
MODEL = "base.safetensors"
#: What the cards save when nobody touched these settings.
UPSCALE = {
    "upscaler": "R-ESRGAN 4x+",
    "upscale_mode": "single",
    "upscaling_resize": 2.0,
    "steps": 20,
    "denoising_strength": 0.35,
    "sampler_name": "Euler",
    "scheduler": "Karras",
    "tile_size": 0,
    "face_restore": False,
    "face_restore_method": "CodeFormer",
}
TXT2IMG = {
    "model": MODEL,
    "sampler_name": "Euler",
    "scheduler": "Karras",
    "steps": 20,
    "cfg_scale": 7.0,
    "width": 64,
    "height": 64,
    "seed": 5,
    "enable_hr": True,
    "hr_scale": 2.0,
    "hr_upscaler": "Latent",
    "hires_use_base_model": True,
    "hr_checkpoint_name": "Use base model",
}


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )
    monkeypatch.setattr("src.pipeline.executor.collect_gpu_snapshot", lambda: None)
    monkeypatch.setattr(
        Pipeline, "_ensure_runtime_admissible", lambda *_a, **_k: {"status": "healthy"}
    )


def _png(colour="#445566", size=(64, 64)) -> str:
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


def _pack_job(tmp_path: Path, *, upscale=None, txt2img=None) -> NormalizedJobRecord:
    builder = PromptPackNormalizedJobBuilder(
        config_manager=StubConfigManager(tmp_path),
        job_builder=JobBuilderV2(time_fn=lambda: 1.0, id_fn=SequentialIdGenerator()),
    )
    entry = PackJobEntry(
        pack_id="pack",
        pack_name="Pack",
        config_snapshot={
            "txt2img": {**TXT2IMG, **(txt2img or {})},
            "upscale": {**UPSCALE, **(upscale or {})},
            "pipeline": {"txt2img_enabled": True, "upscale_enabled": True},
        },
        prompt_text="a lighthouse",
        stage_flags={"txt2img": True, "upscale": True},
        randomizer_metadata={"enabled": False},
        pack_row_index=0,
        matrix_slot_values={},
    )
    return builder.build_jobs([entry])[0]


def _cli_job(_tmp_path: Path, *, upscale=None, txt2img=None) -> NormalizedJobRecord:
    config = {
        "txt2img": {**TXT2IMG, **(txt2img or {})},
        "upscale": {"enabled": True, **UPSCALE, **(upscale or {})},
        "pipeline": {"txt2img_enabled": True, "upscale_enabled": True},
    }
    return build_cli_njr(prompt="a lighthouse", config=config, batch_size=1)


def _rework_job(tmp_path: Path, *, upscale=None) -> NormalizedJobRecord:
    source = tmp_path / "source.png"
    source.write_bytes(base64.b64decode(_png()))
    cards = {"txt2img": {"model": MODEL}, "upscale": {**UPSCALE, **(upscale or {})}}
    config = build_reprocess_config(
        ["upscale"],
        current_stage_configs=lambda: cards,
        selected_pack=lambda: None,
        log=lambda _line: None,
    )
    return ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=[source],
        stages=["upscale"],
        config=config,
        prompt="a lighthouse",
        model=MODEL,
    )


def _reloaded(record: NormalizedJobRecord) -> NormalizedJobRecord:
    """The record as the queue store and a Replay read it back."""

    return NormalizedJobRecord.from_dict(json.loads(json.dumps(record.to_dict())))


def _client(*, forge: bool = True) -> Mock:
    client = Mock()
    client.extras_face_restore_supported = not forge
    client.scoped_upscaler_tile = MagicMock()
    client.scoped_upscaler_tile.return_value.__enter__.return_value = None
    client.scoped_upscaler_tile.return_value.__exit__.return_value = False
    client.upscale_image.side_effect = lambda **_k: {"image": _png(size=(128, 128))}
    client.get_current_model.return_value = MODEL
    client.get_current_vae.return_value = "Automatic"
    return client


def _upscale(tmp_path: Path, record: NormalizedJobRecord, client=None):
    """Run the real stage for ``record``; returns (client, redraw payload or None, the manifest's metadata)."""

    source = tmp_path / "in.png"
    source.write_bytes(base64.b64decode(_png()))
    client = client or _client()
    pipeline = Pipeline(client, Mock())
    pipeline._ensure_model_and_vae = Mock()
    pipeline._check_model_drift = Mock(return_value=None)
    pipeline._generate_images = Mock(return_value={"images": [_png(size=(128, 128))]})
    pipeline._write_manifest_file = Mock()
    config = WebUIFamilyImageBackend._stage_executor_config(_dispatched(record, "upscale"))
    assert pipeline.run_upscale_stage(source, config, tmp_path / "out", "case")
    redraw = pipeline._generate_images.call_args
    metadata = pipeline._write_manifest_file.call_args.kwargs["metadata"]
    return client, redraw and redraw.args[1], metadata


JOBS = pytest.mark.parametrize("build", [_pack_job, _cli_job, _rework_job])


@JOBS
def test_tile_size_is_set_around_the_request_only_when_chosen(tmp_path, build):
    plain, _, _ = _upscale(tmp_path, _reloaded(build(tmp_path)))
    plain.scoped_upscaler_tile.assert_not_called()

    tiled, _, metadata = _upscale(tmp_path, _reloaded(build(tmp_path, upscale={"tile_size": 256})))
    tiled.scoped_upscaler_tile.assert_called_once_with(256)
    assert tiled.upscale_image.call_args == plain.upscale_image.call_args
    assert metadata["config"]["upscaler_tile_size"] == 256


@JOBS
@pytest.mark.parametrize(
    ("method", "field"),
    [("CodeFormer", "codeformer_visibility"), ("GFPGAN", "gfpgan_visibility")],
)
def test_face_restore_asks_for_the_chosen_method(tmp_path, build, method, field):
    chosen = {"face_restore": True, "face_restore_method": method}
    plain, _, _ = _upscale(tmp_path, _reloaded(build(tmp_path)), _client(forge=False))
    client, _, metadata = _upscale(
        tmp_path, _reloaded(build(tmp_path, upscale=chosen)), _client(forge=False)
    )
    before, after = plain.upscale_image.call_args.kwargs, client.upscale_image.call_args.kwargs
    assert before["gfpgan_visibility"] == before["codeformer_visibility"] == 0.0
    assert {key for key in after if after[key] != before[key]} == {field}
    assert after[field] == 1.0
    assert "setting_without_effect" not in json.dumps(metadata, default=str)


def test_forge_ignoring_face_restore_is_recorded_with_the_picture(tmp_path):
    record = _pack_job(tmp_path, upscale={"face_restore": True})
    _, _, metadata = _upscale(tmp_path, record, _client(forge=True))
    assert "setting_without_effect" in json.dumps(metadata, default=str)
    assert ForgeWebUIClient.extras_face_restore_supported is False


@JOBS
def test_img2img_mode_sends_the_redraw_settings_the_single_mode_ignores(tmp_path, build):
    redraw = {
        "upscale_mode": "img2img",
        "steps": 33,
        "denoising_strength": 0.22,
        "sampler_name": "DPM++ 2M",
        "scheduler": "Exponential",
        "tile_size": 384,
        "face_restore": True,
        "face_restore_method": "GFPGAN",
    }
    client, payload, _ = _upscale(tmp_path, _reloaded(build(tmp_path, upscale=redraw)))
    client.upscale_image.assert_not_called()
    client.scoped_upscaler_tile.assert_not_called()  # the request's own override carries it
    assert (payload["steps"], payload["denoising_strength"]) == (33, 0.22)
    assert (payload["sampler_name"], payload["scheduler"]) == ("DPM++ 2M", "Exponential")
    assert payload["restore_faces"] is True
    assert (payload["width"], payload["height"]) == (128, 128)
    overrides = payload["override_settings"]
    assert overrides["upscaler_for_img2img"] == "R-ESRGAN 4x+"
    assert overrides["ESRGAN_tile"] == 384
    assert overrides["face_restoration_model"] == "GFPGAN"


def test_the_redraw_only_settings_do_not_touch_a_single_mode_request(tmp_path):
    plain, _, _ = _upscale(tmp_path, _pack_job(tmp_path))
    changed, payload, _ = _upscale(
        tmp_path, _pack_job(tmp_path, upscale={"steps": 50, "denoising_strength": 0.9})
    )
    assert payload is None
    assert changed.upscale_image.call_args == plain.upscale_image.call_args


def _old_upscale(tmp_path, mode, **inert):
    base = _pack_job(tmp_path, upscale={"upscale_mode": mode}).to_dict()
    for stage in base["stages"]:
        if stage["stage_type"] == "upscale":
            stage["extra"] = {
                **{k: v for k, v in stage["extra"].items() if not k.startswith("upscale_redraw")},
                **inert,
            }
    return NormalizedJobRecord.from_dict(base)


@pytest.mark.parametrize("mode", ["single", "img2img"])
def test_an_old_job_holding_values_nobody_read_sends_what_it_always_sent(tmp_path, mode):
    inert = {"tile_size": 512, "face_restore": True, "face_restore_method": "GFPGAN"}
    clean, clean_payload, _ = _upscale(tmp_path, _old_upscale(tmp_path, mode))
    held, held_payload, _ = _upscale(tmp_path, _old_upscale(tmp_path, mode, **inert))
    assert held_payload == clean_payload
    assert held.upscale_image.call_args == clean.upscale_image.call_args
    held.scoped_upscaler_tile.assert_not_called()
    if mode == "img2img":
        assert "restore_faces" not in held_payload
        assert "upscaler_for_img2img" not in (held_payload.get("override_settings") or {})


# -- the engine's tile option --------------------------------------------------------------------------------------


def _real_client() -> SDWebUIClient:
    client = SDWebUIClient(base_url=URL)
    client._options_min_interval_seconds = 0.0
    client.set_options_write_enabled(True)
    return client


def _option_writes(mocker) -> list[dict]:
    return [r.json() for r in mocker.request_history if r.method == "POST"]


@pytest.mark.parametrize("fails", [False, True])
def test_the_engines_own_tile_size_comes_back_after_the_request(fails):
    client = _real_client()
    with requests_mock.Mocker() as mocker:
        mocker.get(f"{URL}/sdapi/v1/options", json={"ESRGAN_tile": 768, "samples_save": True})
        mocker.post(f"{URL}/sdapi/v1/options", json={})
        try:
            with client.scoped_upscaler_tile(256) as refused:
                assert refused is None
                assert _option_writes(mocker) == [{"ESRGAN_tile": 256}]
                if fails:
                    raise HTTPError("upscale failed")
        except HTTPError:
            assert fails
        assert _option_writes(mocker) == [{"ESRGAN_tile": 256}, {"ESRGAN_tile": 768}]


def test_a_tile_size_the_engine_already_uses_writes_nothing():
    client = _real_client()
    with requests_mock.Mocker() as mocker:
        mocker.get(f"{URL}/sdapi/v1/options", json={"ESRGAN_tile": 256})
        with client.scoped_upscaler_tile(256) as refused:
            assert refused is None
        assert _option_writes(mocker) == []


def test_a_tile_size_that_may_not_be_written_is_a_warning_and_the_picture_is_still_made(tmp_path):
    real = _real_client()
    real.set_options_write_enabled(False)
    client = _client()
    client.scoped_upscaler_tile = real.scoped_upscaler_tile
    with requests_mock.Mocker() as mocker:
        mocker.get(f"{URL}/sdapi/v1/options", json={"ESRGAN_tile": 768})
        _, _, metadata = _upscale(tmp_path, _pack_job(tmp_path, upscale={"tile_size": 256}), client)
        assert _option_writes(mocker) == []
    client.upscale_image.assert_called_once()
    assert "may not be written" in json.dumps(metadata, default=str)


# -- batch mode ----------------------------------------------------------------------------------------------------


def _run_batch(tmp_path: Path, sizes, *, mode="batch", fail=False):
    """The real runner and stage over several inputs; returns (client, output colours in input order)."""

    colours = ["#ff0000", "#00ff00", "#0000ff", "#ffff00"]
    inputs = []
    for index, size in enumerate(sizes):
        path = tmp_path / "src" / f"in_{index}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(_png(colours[index], size)))
        inputs.append(str(path))
    client = _client()
    # Each output is its own input, so a mixed-up answer shows.
    client.upscale_image.side_effect = lambda **k: {"image": k["image_base64"]}
    client.upscale_images.side_effect = (
        HTTPError("no batch") if fail else lambda **k: list(k["images_base64"])
    )
    runner = PipelineRunner(client, Mock(), runs_base_dir=str(tmp_path / "runs"))
    runner._pipeline._ensure_model_and_vae = Mock()
    runner._pipeline._check_model_drift = Mock(return_value=None)
    extra = next(
        s.extra
        for s in _pack_job(tmp_path, upscale={"upscale_mode": mode}).stage_chain
        if s.stage_type == "upscale"
    )
    record = make_pipeline_njr(
        job_id="batch",
        path_output_dir=str(tmp_path / "runs"),
        filename_template="{seed}",
        stage_chain=[make_stage_config("upscale", extra=dict(extra))],
        input_image_paths=inputs,
        start_stage="upscale",
    )
    result = runner.run_njr(record, cancel_token=None)
    assert result.success, result.error
    seen = []
    for path in result.output_paths:
        with Image.open(path) as picture:
            seen.append("#" + bytes(picture.convert("RGB").getpixel((1, 1))).hex())
    assert seen == colours[: len(sizes)]
    return client


def test_batch_mode_shares_one_request_and_single_mode_does_not(tmp_path):
    sizes = [(64, 64)] * 3
    batch = _run_batch(tmp_path / "a", sizes)
    assert len(batch.upscale_images.call_args.kwargs["images_base64"]) == 3
    batch.upscale_images.assert_called_once()
    batch.upscale_image.assert_not_called()

    single = _run_batch(tmp_path / "b", sizes, mode="single")
    single.upscale_images.assert_not_called()
    assert single.upscale_image.call_count == 3


def test_a_picture_of_another_size_starts_its_own_request(tmp_path):
    client = _run_batch(tmp_path, [(64, 64), (64, 64), (96, 64)])
    assert len(client.upscale_images.call_args.kwargs["images_base64"]) == 2
    client.upscale_image.assert_called_once()


def test_a_failed_batch_request_falls_back_to_one_picture_at_a_time(tmp_path):
    client = _run_batch(tmp_path, [(64, 64), (64, 64)], fail=True)
    assert client.upscale_image.call_count == 2


def test_the_batch_request_and_a_short_answer():
    client = _real_client()
    client._unavailable_upscaler_reason = lambda _name: None
    with requests_mock.Mocker() as mocker:
        mocker.post(f"{URL}/sdapi/v1/extra-batch-images", json={"images": ["x", "y"]})
        assert client.upscale_images(["YQ==", "Yg=="], "R-ESRGAN 4x+", 2.0) == ["x", "y"]
        sent = mocker.last_request.json()
        assert [item["data"].rsplit(",", 1)[-1] for item in sent["imageList"]] == ["YQ==", "Yg=="]
        assert (sent["upscaler_1"], sent["upscaling_resize"]) == ("R-ESRGAN 4x+", 2.0)
        with pytest.raises(ValueError, match="one picture for each"):
            client.upscale_images(["YQ=="], "R-ESRGAN 4x+", 2.0)


# -- hires model ---------------------------------------------------------------------------------------------------


def _txt2img_payload(tmp_path: Path, record: NormalizedJobRecord) -> dict:
    class Sent(Exception):
        pass

    sent: list[dict] = []

    def send(*args, **kwargs):
        sent.extend(v for v in (*args, *kwargs.values()) if isinstance(v, dict) and "prompt" in v)
        raise Sent

    pipeline = Pipeline(MagicMock(), MagicMock())
    for name in ("_ensure_model_and_vae", "_ensure_hypernetwork", "_check_model_drift"):
        setattr(pipeline, name, MagicMock())
    pipeline._admit_stage = MagicMock(return_value=({}, {}))
    pipeline._generate_images_with_progress = send
    request = _dispatched(record, "txt2img")
    config = WebUIFamilyImageBackend._txt2img_executor_config(request)
    try:
        pipeline.run_txt2img_stage(request.prompt, "", config, tmp_path, "image")
    except Sent:
        pass
    return sent[0]


OTHER = {"hires_use_base_model": False, "hr_checkpoint_name": "other.safetensors"}


@pytest.mark.parametrize("build", [_pack_job, _cli_job])
def test_the_hires_model_reaches_the_request_and_nothing_else_changes(tmp_path, build):
    plain = _txt2img_payload(tmp_path, _reloaded(build(tmp_path)))
    other = _txt2img_payload(tmp_path, _reloaded(build(tmp_path, txt2img=OTHER)))
    assert "hr_checkpoint_name" not in plain
    assert other.pop("hr_checkpoint_name") == "other.safetensors"
    # Forge answers a hires request without this field with an error, so every hires job sends it.
    assert plain["hr_additional_modules"] == ["Use same choices"]
    assert other == plain


def test_a_job_without_a_hires_pass_names_no_hires_modules(tmp_path):
    payload = _txt2img_payload(tmp_path, _pack_job(tmp_path, txt2img={"enable_hr": False}))
    assert payload["enable_hr"] is False
    assert "hr_additional_modules" not in payload


@pytest.mark.parametrize(
    "neutral",
    [
        {**OTHER, "hires_use_base_model": True},
        {**OTHER, "hr_checkpoint_name": MODEL},
        {**OTHER, "hr_checkpoint_name": "Use base model"},
        {**OTHER, "hr_checkpoint_name": ""},
        {**OTHER, "enable_hr": False},
    ],
)
def test_the_hires_model_is_not_sent_when_it_names_no_other_model(tmp_path, neutral):
    payload = _txt2img_payload(tmp_path, _pack_job(tmp_path, txt2img=neutral))
    assert "hr_checkpoint_name" not in payload


def test_an_old_job_holding_a_hires_model_nobody_read_does_not_send_it(tmp_path):
    record = _pack_job(tmp_path, txt2img=OTHER)

    def without(value):
        if isinstance(value, dict):
            return {k: without(v) for k, v in value.items() if k != "hr_second_pass_model"}
        return [without(v) for v in value] if isinstance(value, list) else value

    data = json.loads(json.dumps(record.to_dict()))
    assert without(data) != data
    payload = _txt2img_payload(tmp_path, NormalizedJobRecord.from_dict(without(data)))
    assert "hr_checkpoint_name" not in payload


# -- summary -------------------------------------------------------------------------------------------------------


def test_the_summary_names_only_what_acts():
    assert card_setting_lines(TXT2IMG, {**UPSCALE, "tile_size": 512, "face_restore": True}) == []


def test_the_job_details_list_the_acting_settings(tmp_path):
    from src.gui.preview_panel_v2 import PreviewPanelV2

    panel = SimpleNamespace(
        _content_visibility_mode="nsfw", _truncate_text=lambda text, size: str(text)[:size]
    )
    record = _pack_job(
        tmp_path,
        upscale={"upscale_mode": "batch", "tile_size": 256, "face_restore": True},
        txt2img=OTHER,
    )
    text = "\n".join(PreviewPanelV2._format_job_details(panel, record, 1))
    assert "txt2img → upscale" in text
    for part in ("other.safetensors", "tile 256px", "CodeFormer", "in batches"):
        assert part in text
