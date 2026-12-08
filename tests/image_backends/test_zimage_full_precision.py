"""The full-precision Z-Image Turbo transformer has its own exact profile; the FP8 file's references keep meaning."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from src.image_backends.exact_model_profile import model_profile_for_model, resolve_model_profile
from src.image_backends.forge_zimage_profile import (
    SAMPLING_OPTIONS,
    ZIMAGE_BF16_PROFILE_V6,
    ZIMAGE_PROFILE_V1,
    ZIMAGE_PROFILE_V2,
    ZIMAGE_PROFILE_V7,
    ZImageProfileError,
    apply_zimage_compile_policy,
    validate_zimage_njr,
    verify_zimage_dispatch_state,
)
from src.image_backends.model_policy import resolve_model_policy
from src.image_backends.model_readiness import ReadinessStatus, assess_model_readiness
from src.image_backends.operation_compatibility import assess_njr
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.image_admission import require_image_admission
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.sampling_lock import LOCK_METADATA_KEY
from src.services.model_file_health import _profile_modules

FULL = ZIMAGE_BF16_PROFILE_V6
FP8 = ZIMAGE_PROFILE_V7
MODEL = FULL.transformer.filename


@pytest.fixture(autouse=True)
def _forge(monkeypatch):
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


def _record(model: str = MODEL, *, adetailer: bool = False) -> NormalizedJobRecord:
    config = {
        "txt2img": {
            "model": model,
            "seed": 5,
            "steps": 30,
            "cfg_scale": 7.0,
            "width": 1024,
            "height": 1024,
        },
        "pipeline": {"txt2img_enabled": True, "adetailer_enabled": adetailer},
        **(
            {"adetailer": {"enabled": True, "adetailer_model": "face_yolov8n.pt"}}
            if adetailer
            else {}
        ),
    }
    return build_cli_njr(prompt="a ceramic teapot on a table", config=config, batch_size=1)


def test_the_full_weights_are_pinned_with_the_fp8_files_encoder_and_vae():
    assert (FULL.profile_id, FULL.version) == ("z_image_turbo_bf16", 6)
    assert (MODEL, FULL.transformer.size) == ("zImageTurbo_turbo.safetensors", 12_309_866_400)
    assert len(FULL.transformer.sha256) == 64 and FULL.transformer.sha256 != FP8.transformer.sha256
    assert FULL.modules == FP8.modules and FULL.modes == FP8.modes == (
        "txt2img",
        "adetailer",
        "img2img",
        "upscale",
        "masked_edit",
    )
    assert _profile_modules(MODEL) == FP8.modules


def test_the_picker_and_policy_see_a_ready_exact_profile():
    for name in (MODEL, FULL.transformer.logical_name, f"sub\\{MODEL} [0123456789]"):
        assert model_profile_for_model(name) == FULL.reference()
        policy = resolve_model_policy(name)
        assert policy.profile_ref == FULL.reference() and policy.qualified and not policy.refusal
        assert policy.stages == resolve_model_policy(FP8.transformer.filename).stages
    assert (
        MODEL in resolve_model_policy(MODEL).note
        and "No GPU qualification" in resolve_model_policy(MODEL).note
    )
    ready = assess_model_readiness(
        MODEL, checkpoint=None, catalog=None, selected=None, profile_available=True
    )
    assert ready.status is ReadinessStatus.PROFILE_AVAILABLE
    # A name close to either file is still no profile.
    for name in ("zImageTurbo_turbo_v2.safetensors", "zImageTurbo.safetensors"):
        assert model_profile_for_model(name) is None
        assert resolve_model_policy(name).profile_ref is None


@pytest.mark.parametrize("adetailer", [False, True], ids=["txt2img", "adetailer"])
def test_fresh_work_freezes_the_full_profile_under_the_lock(adetailer):
    record = _record(adetailer=adetailer)
    assert record.base_model == MODEL
    assert record.backend_options["image"]["model_profile"] == FULL.reference()
    assert resolve_model_profile(record.backend_options) is FULL
    assert (
        record.steps,
        record.cfg_scale,
        record.sampler_name,
        record.scheduler,
        record.negative_prompt,
    ) == (9, 1.0, "Euler", "Beta", "")
    assert record.extra_metadata[LOCK_METADATA_KEY]["note"] == "locked by the Z-Image Turbo profile"
    validate_zimage_njr(record)
    assert assess_njr(record).ready
    require_image_admission(record)
    stored = NormalizedJobRecord.from_dict(record.to_dict())
    assert stored.backend_options["image"]["model_profile"] == FULL.reference()
    validate_zimage_njr(stored)


def test_the_fp8_file_is_unchanged():
    record = _record(FP8.transformer.filename)
    assert record.backend_options["image"]["model_profile"] == FP8.reference()
    assert FP8.reference() == {"id": "z_image_turbo_fp8_scaled", "version": 7}
    for old in (ZIMAGE_PROFILE_V1, ZIMAGE_PROFILE_V2):
        assert resolve_model_profile({"image": {"model_profile": old.reference()}}) is old
        assert old.qualification_status == "one_generation_observed; INSTRUMENTATION_GAP"


@pytest.mark.parametrize(
    "model,reference",
    [
        (MODEL, ZIMAGE_PROFILE_V1.reference()),
        (MODEL, ZIMAGE_PROFILE_V2.reference()),
        (FP8.transformer.filename, FULL.reference()),
    ],
    ids=["full-under-v1", "full-under-v2", "fp8-under-full"],
)
def test_a_reference_never_moves_a_job_to_the_other_transformer(model, reference):
    config = {
        "txt2img": {"model": model},
        "backend_options": {"image": {"model_profile": reference}},
    }
    with pytest.raises(ZImageProfileError, match="cannot run under the frozen"):
        apply_zimage_compile_policy(config)
    snapshot = _record(model).to_dict()
    snapshot["workload"]["backend_options"]["image"]["model_profile"] = reference
    stored = NormalizedJobRecord.from_dict(snapshot)
    with pytest.raises(ZImageProfileError):
        validate_zimage_njr(stored)  # the Forge backend's own NJR check, before any dispatch


def test_one_configuration_cannot_name_both_files():
    with pytest.raises(ZImageProfileError, match="conflicting checkpoint"):
        apply_zimage_compile_policy(
            {"model": MODEL, "txt2img": {"model": FP8.transformer.filename}}
        )


def test_the_readback_requires_the_profiles_own_transformer():
    job = {"backend_options": _record().backend_options}
    options = {
        **SAMPLING_OPTIONS,
        "sd_model_checkpoint": f"{MODEL} [0123456789]",
        "forge_additional_modules": [asset.filename for asset in FULL.modules],
    }
    client = Mock(get_options=Mock(return_value=options))
    assert verify_zimage_dispatch_state(job, client)["checkpoint"] == MODEL
    client.get_options.return_value = {**options, "sd_model_checkpoint": FP8.transformer.filename}
    with pytest.raises(ZImageProfileError, match="drifted"):
        verify_zimage_dispatch_state(job, client)
