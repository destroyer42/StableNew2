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
    ZIMAGE_PROFILE_V1,
    ZIMAGE_PROFILE_V2,
    ZIMAGE_PROFILE_V4,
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
    assert _reference(record) == ZIMAGE_PROFILE_V4.reference()
    assert resolve_model_profile(record.backend_options) is ZIMAGE_PROFILE_V4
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


@pytest.mark.parametrize(
    "chain", [("adetailer",), ("txt2img",), ()], ids=["alone", "not-in-chain", "unknown"]
)
def test_the_adetailer_stage_is_judged_with_the_jobs_chain_and_never_alone(chain):
    request = _dispatched(_record(), "adetailer")
    assert request.stage_chain == ("txt2img", "adetailer")
    backend = ForgeWebUIImageBackend()
    backend._validate_request(request)
    with pytest.raises(ZImageProfileError, match="with ADetailer after it from v2"):
        backend._validate_request(replace(request, stage_chain=chain))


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
    validate_zimage_njr(_record({"adetailer_prompt": "(detailed eyes:1.2)"}))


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


def test_adetailer_alone_on_an_existing_picture_is_still_refused(tmp_path):
    from PIL import Image

    from src.pipeline.reprocess_builder import ReprocessJobBuilder

    image = tmp_path / "source.png"
    Image.new("RGB", (1024, 1024)).save(image)
    record = ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=[image],
        stages=["adetailer"],
        config={"model": MODEL, "adetailer": dict(OWNERS)},
        prompt="a ceramic teapot",
        model=MODEL,
    )
    assert not assess_njr(record).ready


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
