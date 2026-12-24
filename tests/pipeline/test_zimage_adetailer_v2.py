"""Z-Image profile v2: ADetailer after txt2img in the same job, under the sampling lock. v1 stays as published."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.image_backends.exact_model_profile import resolve_model_profile
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.image_backends.forge_zimage_profile import (
    SAMPLING_OPTIONS,
    ZIMAGE_BF16_PROFILE_V3,
    ZIMAGE_PROFILE_V1,
    ZIMAGE_PROFILE_V2,
    ZIMAGE_PROFILE_V8,
    ZImageProfileError,
    validate_zimage_njr,
)
from src.image_backends.operation_compatibility import assess_njr
from src.pipeline.adetailer_checkpoint import (
    CHECKPOINT_SELECTION_KEY,
    ADetailerCheckpointSelection,
)
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.image_admission import require_image_admission
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.pipeline.sampling_lock import LOCK_METADATA_KEY
from tests.pipeline.test_zimage_turbo_adetailer_payload import assert_locked_passes, forge_payload

MODEL = ZIMAGE_PROFILE_V1.transformer.filename
OWNERS = {
    "adetailer_enabled": True,
    "enable_face_pass": True,
    "enable_hands_pass": True,
    "adetailer_model": "face_yolov8n.pt",
    "adetailer_steps": 28,
    "adetailer_cfg": 7.0,
    "adetailer_sampler": "DPM++ 2M Karras",
    "adetailer_denoise": 0.27,
    "adetailer_hands_denoise": 0.41,
    "adetailer_confidence": 0.44,
    "ad_mask_blur": 9,
}


@pytest.fixture(autouse=True)
def _forge(monkeypatch):
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )
    monkeypatch.setattr("src.pipeline.executor.collect_gpu_snapshot", lambda: None)


def _record(adetailer: dict | None = None, *, detailed: bool = True) -> NormalizedJobRecord:
    section = {
        "model": MODEL,
        "steps": 30,
        "cfg_scale": 7.0,
        "width": 1024,
        "height": 1024,
        "seed": 5,
    }
    config = {
        "txt2img": section,
        "pipeline": {"txt2img_enabled": True, "adetailer_enabled": detailed},
        **({"adetailer": {**OWNERS, **(adetailer or {})}} if detailed else {}),
    }
    return build_cli_njr(prompt="a ceramic teapot on a table", config=config, batch_size=1)


def _reference(record):
    return record.backend_options["image"]["model_profile"]


def test_fresh_work_with_adetailer_freezes_the_latest_version_and_passes_every_admission_check():
    record = _record()
    assert record.stage_chain_labels == ["txt2img", "adetailer"]
    assert _reference(record) == ZIMAGE_PROFILE_V8.reference()
    assert resolve_model_profile(record.backend_options) is ZIMAGE_PROFILE_V8
    validate_zimage_njr(record)
    assert assess_njr(record).ready
    require_image_admission(record)
    assert record.extra_metadata[LOCK_METADATA_KEY]["stages"] == ["txt2img", "adetailer"]


def test_both_adetailer_passes_reach_forge_locked_with_the_owners_denoise_and_masks(
    tmp_path, monkeypatch
):
    from src.pipeline.executor import Pipeline

    monkeypatch.setattr(
        Pipeline,
        "_ensure_runtime_admissible",
        lambda *_a, **_k: {
            "schema": "stablenew.runtime-admission.v1",
            "status": "healthy",
            "reasons": [],
            "cause_codes": [],
        },
    )
    assert_locked_passes(forge_payload(tmp_path, _record()))


def _request(record, **changes):
    stage = record.stage_chain[1].to_dict()
    values = {
        "stage_name": "adetailer",
        "stage_config": stage,
        "execution_config": record.config,
        "backend_options": record.backend_options,
        "prompt": record.positive_prompt,
        "negative_prompt": record.negative_prompt,
        "input_image_path": "txt2img.png",
        "selected_model": MODEL,
    }
    return SimpleNamespace(**{**values, **changes})


def test_the_backend_accepts_the_adetailer_stage_of_a_v2_job_and_only_that():
    record = _record()
    ForgeWebUIImageBackend._validate_zimage_adetailer_request(ZIMAGE_PROFILE_V2, _request(record))
    with pytest.raises(ZImageProfileError, match="v1 has no ADetailer"):
        ForgeWebUIImageBackend._validate_zimage_adetailer_request(
            ZIMAGE_PROFILE_V1, _request(record)
        )
    with pytest.raises(ZImageProfileError, match="needs the picture"):
        ForgeWebUIImageBackend._validate_zimage_adetailer_request(
            ZIMAGE_PROFILE_V2, _request(record, input_image_path=None)
        )


def _dispatched(record, stage_name):
    """The request the real runner builds for one stage of ``record``."""

    seen = []
    backend = SimpleNamespace(execute=lambda _pipeline, request: seen.append(request))
    stage_config = PipelineRunner._stage_config_for_njr(record, stage_name)
    PipelineRunner._execute_image_backend(
        SimpleNamespace(_image_backends={"forge_webui": backend}, _pipeline=None),
        backend_id="forge_webui",
        stage_name=stage_name,
        njr=record,
        stage_config=stage_config,
        run_dir=Path("."),
        input_image_path=Path("txt2img.png"),
        image_name="x",
        prompt=record.positive_prompt,
        negative_prompt=record.negative_prompt,
        cancel_token=None,
        selected_model=PipelineRunner._selected_stage_model(stage_name, stage_config, njr=record),
        selected_vae=None,
    )
    return seen[0]


@pytest.mark.parametrize("chain", [("txt2img",), ()], ids=["not-in-chain", "unknown"])
def test_the_adetailer_stage_is_judged_with_the_jobs_chain(chain):
    request = _dispatched(_record(), "adetailer")
    assert request.stage_chain == ("txt2img", "adetailer")
    backend = ForgeWebUIImageBackend()
    backend._validate_request(request)
    with pytest.raises(ZImageProfileError, match="with ADetailer after it from v2"):
        backend._validate_request(replace(request, stage_chain=chain))


def test_the_backend_accepts_the_adetailer_stage_of_a_re_work_that_has_no_txt2img():
    request = _dispatched(_record(), "adetailer")
    backend = ForgeWebUIImageBackend()
    # Returns nothing and raises on a refusal.
    assert backend._validate_request(replace(request, stage_chain=("adetailer",))) is None


def test_the_options_are_read_back_before_an_adetailer_pass_is_sent():
    from src.image_backends.forge_zimage_profile import verify_zimage_dispatch_state

    job = {"backend_options": _record().backend_options}
    options = {
        **SAMPLING_OPTIONS,
        "sd_model_checkpoint": MODEL,
        "forge_additional_modules": [asset.filename for asset in ZIMAGE_PROFILE_V2.modules],
    }
    client = Mock(get_options=Mock(return_value=options))
    assert verify_zimage_dispatch_state(job, client)["verified_before_dispatch"]
    client.get_options.return_value = {**options, "forge_additional_modules": []}
    with pytest.raises(ZImageProfileError, match="module"):
        verify_zimage_dispatch_state(job, client)


@pytest.mark.parametrize(
    "change,match",
    [
        (
            {
                CHECKPOINT_SELECTION_KEY: ADetailerCheckpointSelection(
                    "explicit", "other.safetensors"
                ).to_dict()
            },
            "must use the job's checkpoint",
        ),
        ({"adetailer_prompt": "face <lora:detail:1>"}, "adapter"),
    ],
    ids=["another-checkpoint", "lora-in-prompt"],
)
def test_what_stays_refused_in_the_adetailer_stage(change, match):
    with pytest.raises(ValueError, match=match):
        validate_zimage_njr(_record(change))


def test_the_owners_weighted_adetailer_wording_is_not_refused():
    # Returns nothing and raises on a refusal.
    assert validate_zimage_njr(_record({"adetailer_prompt": "(detailed eyes:1.2)"})) is None


def test_a_txt2img_only_job_still_works_and_a_stored_v1_job_replays_as_v1():
    record = _record(detailed=False)
    validate_zimage_njr(record)
    snapshot = record.to_dict()
    for holder in (snapshot["workload"], snapshot["workload"]["config"]):
        options = holder.get("backend_options")
        if options:
            options["image"]["model_profile"] = ZIMAGE_PROFILE_V1.reference()
    stored = NormalizedJobRecord.from_dict(snapshot)
    validate_zimage_njr(stored)
    replayed = compile_replay_intent(ReplayIntent(record=stored))
    assert _reference(replayed) == ZIMAGE_PROFILE_V1.reference()
    assert resolve_model_profile(replayed.backend_options) is ZIMAGE_PROFILE_V1


def test_v1_never_gains_the_stage():
    record = _record()
    snapshot = record.to_dict()
    snapshot["workload"]["backend_options"]["image"]["model_profile"] = (
        ZIMAGE_PROFILE_V1.reference()
    )
    stored = NormalizedJobRecord.from_dict(snapshot)
    with pytest.raises(ZImageProfileError):
        validate_zimage_njr(stored)
    assert not assess_njr(stored).ready


def _rework(tmp_path, *, pictures=1, stages=("adetailer",), model=MODEL):
    from PIL import Image

    from src.pipeline.reprocess_builder import ReprocessJobBuilder

    images = []
    for number in range(pictures):
        image = tmp_path / f"source{number}.png"
        Image.new("RGB", (1024, 1024)).save(image)
        images.append(image)
    return ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=images,
        stages=list(stages),
        config={"model": model, "adetailer": dict(OWNERS)},
        prompt="a ceramic teapot",
        model=model,
    )


def test_adetailer_alone_on_an_existing_picture_is_admitted_under_the_locked_recipe(tmp_path):
    record = _rework(tmp_path)

    assert record.stage_chain_labels == ["adetailer"]
    assert assess_njr(record).ready
    validate_zimage_njr(record)
    require_image_admission(record)
    ForgeWebUIImageBackend().validate_njr_intent(record, ["adetailer"])
    request = _dispatched(record, "adetailer")  # what the runner hands the backend at dispatch
    assert request.stage_chain == ("adetailer",)
    ForgeWebUIImageBackend()._validate_request(request)
    stage = record.stage_chain[0]
    assert (stage.extra["adetailer_steps"], stage.extra["adetailer_cfg"]) == (9, 1.0)
    assert stage.extra["distilled_cfg_scale"] == 9.0
    assert record.extra_metadata[LOCK_METADATA_KEY]["stages"] == ["adetailer"]


def test_the_re_work_of_the_full_precision_file_is_admitted_too(tmp_path):
    record = _rework(tmp_path, model=ZIMAGE_BF16_PROFILE_V3.transformer.filename)

    assert assess_njr(record).ready
    validate_zimage_njr(record)


def test_the_real_blocks_of_a_re_work_stay_refusals(tmp_path):
    two_pictures = _rework(tmp_path, pictures=2)
    assert "source_image_count" in assess_njr(two_pictures).codes()
    with pytest.raises(ZImageProfileError):
        validate_zimage_njr(two_pictures)
    # img2img alone is a mode from FP8 v5 (LIM-IMAGE item 3) but never for a stored v4, and v1 (no ADetailer stage)
    # never gains one
    assert assess_njr(_rework(tmp_path, stages=("img2img",))).ready
    v4 = _rework(tmp_path, stages=("img2img",)).to_dict()
    v4["workload"]["backend_options"]["image"]["model_profile"] = {
        "id": "z_image_turbo_fp8_scaled",
        "version": 4,
    }
    assert not assess_njr(NormalizedJobRecord.from_dict(v4)).ready
    v1 = _rework(tmp_path).to_dict()
    v1["workload"]["backend_options"]["image"]["model_profile"] = ZIMAGE_PROFILE_V1.reference()
    stored = NormalizedJobRecord.from_dict(v1)
    assert not assess_njr(stored).ready
    with pytest.raises(ZImageProfileError):
        validate_zimage_njr(stored)


def test_a_re_work_selects_the_checkpoint_and_modules_before_the_options_are_read_back():
    """Nothing earlier in a re-work job loaded the Z-Image files, so the backend does, like txt2img would."""

    request = _dispatched(_record(), "adetailer")
    request = replace(request, stage_chain=("adetailer",))
    order: list[str] = []
    pipeline = Mock()
    pipeline._ensure_model_and_vae.side_effect = lambda *a, **k: order.append(("select", a))
    options = {
        **SAMPLING_OPTIONS,
        "sd_model_checkpoint": MODEL,
        "forge_additional_modules": [asset.filename for asset in ZIMAGE_PROFILE_V2.modules],
    }
    pipeline.client.get_options.side_effect = lambda: order.append("read") or options
    backend = ForgeWebUIImageBackend()
    from unittest.mock import patch

    with (
        patch("src.image_backends.forge_webui_backend.verify_zimage_assets", return_value={}),
        patch.object(ForgeWebUIImageBackend, "_assert_assets_listed"),
        patch("src.image_backends.forge_webui_backend.check_klein_host_memory"),
        patch.object(ForgeWebUIImageBackend, "_emit_memory_warning"),
    ):
        backend._before_dispatch(pipeline, request)

    assert order[0][0] == "select" and order[1] == "read"
    transformer, vae, modules = order[0][1]
    assert (transformer, vae) == (MODEL, None)
    assert list(modules) == [asset.filename for asset in ZIMAGE_PROFILE_V2.modules]


def test_the_forge_projection_keeps_the_owners_adetailer_settings():
    from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend as Forge
    from tests.pipeline.test_zimage_turbo_adetailer_payload import executor_config

    record = _record()
    config = executor_config(record, "adetailer")
    backend = SimpleNamespace(
        _profile_for=Forge._profile_for, _identity={}, _controlnet_units={}, _openpose={}
    )
    request = _request(record, job_id=record.job_id, seed=5, width=1024, height=1024)
    projected = Forge._finalize_config(backend, request, config)
    assert (projected["model"], projected["steps"], projected["cfg_scale"]) == (MODEL, 9, 1.0)
    assert (projected["adetailer_denoise"], projected["adetailer_hands_denoise"]) == (0.27, 0.41)
    assert (projected["adetailer_confidence"], projected["ad_mask_blur"]) == (0.44, 9)
    assert projected["adetailer_enabled"] is True
