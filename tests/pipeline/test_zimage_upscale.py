"""LIM-ZUP: Z-Image upscaler-model upscale (FP8 v6, full precision v4), alone or as the last stage of a chain.

Hermetic: records come from the real reprocess builder, the CLI/fresh builder and the compiler; admission from the real
assessment and validators; and the request payload from the real runner request, the real Forge backend and the real
``Pipeline.run_upscale_stage`` with the client call captured. Nothing contacts a runtime or a GPU. The tests check the
executor path (what the runner dispatches and what the client is sent), not only admission.
"""

from __future__ import annotations

import base64
import io
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from src.api.webui_runtime_identity import FORGE_WEBUI_IDENTITY, WebUIRuntimeIdentity
from src.image_backends.exact_model_profile import resolve_model_profile
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_BF16_PROFILE_V1,
    ZIMAGE_BF16_PROFILE_V2,
    ZIMAGE_BF16_PROFILE_V3,
    ZIMAGE_BF16_PROFILE_V4,
    ZIMAGE_BF16_PROFILE_V5,
    ZIMAGE_BF16_PROFILE_V6,
    ZIMAGE_BF16_PROFILE_V7,
    ZIMAGE_PROFILE_V1,
    ZIMAGE_PROFILE_V2,
    ZIMAGE_PROFILE_V3,
    ZIMAGE_PROFILE_V4,
    ZIMAGE_PROFILE_V5,
    ZIMAGE_PROFILE_V6,
    ZIMAGE_PROFILE_V7,
    ZIMAGE_PROFILE_V8,
    ZIMAGE_PROFILES,
    ZImageProfileError,
    latest_zimage_profile,
    validate_zimage_njr,
    validate_zimage_upscale,
    zimage_chain_allowed,
)
from src.image_backends.operation_compatibility import (
    SOURCE_IMAGE_COUNT,
    assess_njr,
    require_njr_operation,
)
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.executor import Pipeline
from src.pipeline.image_admission import require_image_admission
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.reprocess_builder import ReprocessJobBuilder
from src.pipeline.sampling_lock import LOCK_METADATA_KEY
from tests.pipeline.test_zimage_adetailer_v2 import OWNERS, _dispatched

FP8 = ZIMAGE_PROFILE_V8
FULL = ZIMAGE_BF16_PROFILE_V7
FILES = {"fp8": FP8.transformer.filename, "bf16": FULL.transformer.filename}
PROFILES = {"fp8": FP8, "bf16": FULL}
UPSCALE = {"upscaler": "R-ESRGAN 4x+", "upscaling_resize": 2.0}
PROMPT = "a ceramic teapot on a table"


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )
    monkeypatch.setattr("src.pipeline.executor.collect_gpu_snapshot", lambda: None)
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


def _png_b64(size=(64, 64)) -> str:
    buffer = io.BytesIO()
    Image.new("RGB", size, "#445566").save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


# -- the three chains the work package names, built by the real builders -------------------------------------------


def reworked(
    tmp_path: Path,
    stages,
    *,
    model: str = FILES["fp8"],
    upscale: dict | None = None,
    pictures: int = 1,
    prompt: str = PROMPT,
) -> NormalizedJobRecord:
    """Review's re-work of one existing picture (the reprocess builder), upscale last."""

    images = []
    for number in range(pictures):
        image = tmp_path / f"source{number}.png"
        Image.new("RGB", (1024, 1024)).save(image)
        images.append(image)
    config = {
        "model": model,
        "upscale": {**UPSCALE, **(upscale or {})},
        "img2img": {"width": 1024, "height": 1024, "denoising_strength": 0.55},
        "adetailer": dict(OWNERS),
    }
    return ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=images, stages=list(stages), config=config, prompt=prompt, model=model
    )


def fresh(
    *, model: str = FILES["fp8"], adetailer: bool = False, upscale: dict | None = None, extra=None
) -> NormalizedJobRecord:
    """A fresh job from txt2img (the CLI builder, the same compile as the desktop pipeline), upscale last."""

    config = {
        "txt2img": {
            "model": model,
            "steps": 30,
            "cfg_scale": 7.0,
            "width": 1024,
            "height": 1024,
            "seed": 5,
            **(extra or {}),
        },
        "pipeline": {
            "txt2img_enabled": True,
            "adetailer_enabled": adetailer,
            "upscale_enabled": True,
        },
        "upscale": {"enabled": True, **UPSCALE, **(upscale or {})},
        **({"adetailer": {"adetailer_enabled": True, **OWNERS}} if adetailer else {}),
    }
    return build_cli_njr(prompt=PROMPT, config=config, batch_size=1)


CHAINS = {
    "upscale alone": lambda tmp, model: reworked(tmp, ("upscale",), model=model),
    "txt2img+upscale": lambda tmp, model: fresh(model=model),
    "txt2img+adetailer+upscale": lambda tmp, model: fresh(model=model, adetailer=True),
    "img2img+upscale": lambda tmp, model: reworked(tmp, ("img2img", "upscale"), model=model),
    "img2img+adetailer+upscale": lambda tmp, model: reworked(
        tmp, ("img2img", "adetailer", "upscale"), model=model
    ),
    "adetailer+upscale": lambda tmp, model: reworked(tmp, ("adetailer", "upscale"), model=model),
}
EXPECTED = {
    "upscale alone": ["upscale"],
    "txt2img+upscale": ["txt2img", "upscale"],
    "txt2img+adetailer+upscale": ["txt2img", "adetailer", "upscale"],
    "img2img+upscale": ["img2img", "upscale"],
    "img2img+adetailer+upscale": ["img2img", "adetailer", "upscale"],
    "adetailer+upscale": ["adetailer", "upscale"],
}


def stored_as(record: NormalizedJobRecord, reference: dict) -> NormalizedJobRecord:
    data = record.to_dict()
    data["workload"]["backend_options"]["image"]["model_profile"] = reference
    return NormalizedJobRecord.from_dict(data)


def with_upscale_extra(record: NormalizedJobRecord, **changes) -> NormalizedJobRecord:
    """The same record with its upscale stage's settings changed (a stored job someone edited)."""

    data = record.to_dict()
    for stage in data["stages"]:
        if stage["stage_type"] == "upscale":
            stage["extra"] = {**stage["extra"], **changes}
    return NormalizedJobRecord.from_dict(data)


def upscale_request(tmp_path: Path, record: NormalizedJobRecord):
    """The request the real runner hands the Forge backend for the upscale stage, with a real picture to enlarge."""

    source = tmp_path / "in.png"
    Image.new("RGB", (64, 64), "#445566").save(source)
    return replace(_dispatched(record, "upscale"), input_image_path=source)


def sent_to_forge(tmp_path: Path, record: NormalizedJobRecord):
    """Run the real backend and the real ``Pipeline.run_upscale_stage``; return (result, client, pipeline, select)."""

    client = Mock()
    client.probe_runtime_identity.return_value = WebUIRuntimeIdentity(FORGE_WEBUI_IDENTITY)
    client.get_current_model.return_value = record.base_model
    client.get_current_vae.return_value = "Automatic"
    client.upscale_image.return_value = {"image": _png_b64((128, 128))}
    pipeline = Pipeline(client, Mock())
    transition = Mock()
    transition.prepare_for.return_value = Mock(ready=True)
    backend = ForgeWebUIImageBackend(transition=transition)
    request = replace(
        upscale_request(tmp_path, record), output_dir=tmp_path / "out", image_name="case"
    )
    with patch.object(pipeline, "_ensure_model_and_vae") as select:
        result = backend.execute(pipeline, request)
    return result, client, pipeline, select


# -- admission by every check, for both files ------------------------------------------------------------------------


@pytest.mark.parametrize("name", CHAINS)
@pytest.mark.parametrize("kind", ["fp8", "bf16"])
def test_every_chain_is_admitted_by_every_check_and_freezes_the_new_version(tmp_path, kind, name):
    record = CHAINS[name](tmp_path, FILES[kind])

    assert record.stage_chain_labels == EXPECTED[name]
    assert record.backend_options["image"]["model_profile"] == PROFILES[kind].reference()
    assert resolve_model_profile(record.backend_options) is PROFILES[kind]
    assert assess_njr(record).ready
    require_njr_operation(record)
    validate_zimage_njr(record)
    require_image_admission(record)
    backend = ForgeWebUIImageBackend()
    backend.validate_njr_intent(record, EXPECTED[name])
    for stage in EXPECTED[name]:  # what the runner hands the backend at each dispatch
        backend._validate_request(
            upscale_request(tmp_path, record)
            if stage == "upscale"
            else replace(
                _dispatched(record, stage),
                input_image_path=None if stage == "txt2img" else Path("in.png"),
            )
        )


def test_the_new_versions_are_the_old_ones_plus_the_mode_and_the_latest_is_what_fresh_work_freezes():
    assert (
        ZIMAGE_PROFILE_V6.version == ZIMAGE_PROFILE_V5.version + 1
        and ZIMAGE_BF16_PROFILE_V4.version == ZIMAGE_BF16_PROFILE_V3.version + 1
    )
    assert ZIMAGE_PROFILE_V6.modes == (*ZIMAGE_PROFILE_V5.modes, "upscale")
    assert ZIMAGE_BF16_PROFILE_V4.modes == (*ZIMAGE_BF16_PROFILE_V3.modes, "upscale")
    for new, old in (
        (ZIMAGE_PROFILE_V6, ZIMAGE_PROFILE_V5),
        (ZIMAGE_BF16_PROFILE_V4, ZIMAGE_BF16_PROFILE_V3),
    ):
        assert (
            new.transformer,
            new.modules,
            new.vae,
            new.size_range,
            new.loras,
            new.max_loras,
        ) == (
            old.transformer,
            old.modules,
            old.vae,
            old.size_range,
            old.loras,
            old.max_loras,
        )
        assert (new.sampler, new.scheduler, new.steps, new.cfg_scale, new.distilled_cfg_scale) == (
            old.sampler,
            old.scheduler,
            old.steps,
            old.cfg_scale,
            old.distilled_cfg_scale,
        )
    assert (
        latest_zimage_profile(FILES["fp8"]) is FP8 and latest_zimage_profile(FILES["bf16"]) is FULL
    )
    assert {tuple(p.reference().values()) for p in ZIMAGE_PROFILES if "upscale" in p.modes} == {
        tuple(p.reference().values())
        for p in (
            ZIMAGE_PROFILE_V6,
            ZIMAGE_PROFILE_V7,
            FP8,
            ZIMAGE_BF16_PROFILE_V4,
            ZIMAGE_BF16_PROFILE_V5,
            ZIMAGE_BF16_PROFILE_V6,
            FULL,
        )
    }


@pytest.mark.parametrize(
    "stages,allowed",
    [
        (("upscale",), True),
        (("txt2img", "upscale"), True),
        (("txt2img", "adetailer", "upscale"), True),
        (("adetailer", "upscale"), True),
        (("img2img", "upscale"), True),
        (("img2img", "adetailer", "upscale"), True),
        (("upscale", "upscale"), False),  # twice
        (("upscale", "adetailer"), False),  # not last
        (("upscale", "img2img"), False),
        (("txt2img", "upscale", "adetailer"), False),
        (("txt2img", "img2img", "upscale"), False),  # a txt2img chain with img2img stays refused
        ((), False),
    ],
)
def test_the_chains_the_new_versions_admit(stages, allowed):
    assert zimage_chain_allowed(FP8, stages) is allowed
    assert zimage_chain_allowed(FULL, stages) is allowed


# -- (a) upscale alone on an existing Z-Image picture ----------------------------------------------------------------


@pytest.mark.parametrize("kind", ["fp8", "bf16"])
def test_a_alone_the_request_the_executor_sends_is_the_extras_upscale_and_never_the_checkpoint(
    tmp_path, kind
):
    record = reworked(tmp_path, ("upscale",), model=FILES[kind], upscale={"upscaling_resize": 1.5})

    result, client, pipeline, select = sent_to_forge(tmp_path, record)

    kwargs = client.upscale_image.call_args.kwargs
    assert kwargs["upscaler"] == "R-ESRGAN 4x+" and kwargs["upscaling_resize"] == 1.5
    assert kwargs["image_base64"] and kwargs["raise_on_error"] is True
    assert (kwargs["gfpgan_visibility"], kwargs["codeformer_visibility"]) == (0.0, 0.0)
    assert (
        "denoising_strength" not in kwargs
        and "sampler_name" not in kwargs
        and "steps" not in kwargs
    )
    # nothing of the Z-Image bundle is selected, read back or sampled
    select.assert_not_called()
    client.get_options.assert_not_called()
    client.txt2img.assert_not_called()
    client.img2img.assert_not_called()
    assert not any(call[0] in {"txt2img", "img2img"} for call in client.method_calls)
    assert result is not None and result.backend_metadata["zimage_profile"]["mode"] == "upscale"
    evidence = result.backend_metadata["zimage_profile"]
    assert evidence["checkpoint_run"] is False and "asset_identity" not in evidence
    assert evidence["model_profile"] == PROFILES[kind].reference()
    assert evidence["requested_parameters"]["upscaler"] == "R-ESRGAN 4x+"
    assert (
        "steps" not in evidence["requested_parameters"]
    )  # no recipe is claimed for a pixel operation


def test_a_alone_has_no_sampling_lock_and_needs_no_prompt(tmp_path):
    record = reworked(tmp_path, ("upscale",), prompt="")

    assert (
        LOCK_METADATA_KEY not in record.extra_metadata
    )  # nothing samples, so there is nothing to lock
    validate_zimage_njr(record)
    ForgeWebUIImageBackend()._validate_request(upscale_request(tmp_path, record))


def test_a_alone_takes_exactly_one_picture(tmp_path):
    two = reworked(tmp_path, ("upscale",), pictures=2)

    assert SOURCE_IMAGE_COUNT in assess_njr(two).codes()
    with pytest.raises(ZImageProfileError):
        validate_zimage_njr(two)
    with pytest.raises(ZImageProfileError):
        ForgeWebUIImageBackend()._validate_request(
            replace(
                upscale_request(tmp_path, reworked(tmp_path, ("upscale",))), input_image_path=None
            )
        )


# -- (b) txt2img, then upscale ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["fp8", "bf16"])
def test_b_txt2img_then_upscale_samples_locked_then_enlarges_with_the_upscaler_model(
    tmp_path, kind
):
    record = fresh(model=FILES[kind])

    assert record.stage_chain_labels == ["txt2img", "upscale"]
    assert record.extra_metadata[LOCK_METADATA_KEY]["stages"] == [
        "txt2img"
    ]  # the upscale is not a sampling stage
    txt2img = replace(_dispatched(record, "txt2img"), input_image_path=None)
    assert (txt2img.sampler, txt2img.scheduler, txt2img.steps, txt2img.cfg_scale) == (
        "Euler",
        "Beta",
        9,
        1.0,
    )
    assert txt2img.stage_chain == ("txt2img", "upscale")
    ForgeWebUIImageBackend()._validate_request(
        txt2img
    )  # the txt2img stage of a chain that ends in upscale

    result, client, _pipeline, select = sent_to_forge(tmp_path, record)

    kwargs = client.upscale_image.call_args.kwargs
    assert (kwargs["upscaler"], kwargs["upscaling_resize"]) == ("R-ESRGAN 4x+", 2.0)
    select.assert_not_called()  # txt2img selected the bundle earlier in the same job; the upscale selects nothing
    client.get_options.assert_not_called()
    assert result.backend_metadata["zimage_profile"]["checkpoint_run"] is False


def test_b_txt2img_adetailer_then_upscale_keeps_every_earlier_stage_judged_as_before(tmp_path):
    record = fresh(adetailer=True)

    assert record.stage_chain_labels == ["txt2img", "adetailer", "upscale"]
    assert record.extra_metadata[LOCK_METADATA_KEY]["stages"] == ["txt2img", "adetailer"]
    backend = ForgeWebUIImageBackend()
    backend._validate_request(_dispatched(record, "adetailer"))
    backend._validate_request(upscale_request(tmp_path, record))


# -- (c) img2img, then upscale ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["fp8", "bf16"])
def test_c_img2img_then_upscale_runs_img2img_locked_then_the_extras_upscale(tmp_path, kind):
    record = reworked(tmp_path, ("img2img", "upscale"), model=FILES[kind])

    assert record.extra_metadata[LOCK_METADATA_KEY]["stages"] == ["img2img"]
    img2img = _dispatched(record, "img2img")
    assert img2img.stage_chain == ("img2img", "upscale")
    assert (img2img.sampler, img2img.scheduler, img2img.steps, img2img.cfg_scale) == (
        "Euler",
        "Beta",
        9,
        1.0,
    )
    ForgeWebUIImageBackend()._validate_request(img2img)

    result, client, pipeline, select = sent_to_forge(tmp_path, record)

    kwargs = client.upscale_image.call_args.kwargs
    assert (kwargs["upscaler"], kwargs["upscaling_resize"]) == ("R-ESRGAN 4x+", 2.0)
    select.assert_not_called()
    assert result is not None


# -- stored jobs: the old versions keep refusing ----------------------------------------------------------------------


OLD = [
    ("fp8-v1", ZIMAGE_PROFILE_V1),
    ("fp8-v2", ZIMAGE_PROFILE_V2),
    ("fp8-v3", ZIMAGE_PROFILE_V3),
    ("fp8-v4", ZIMAGE_PROFILE_V4),
    ("fp8-v5", ZIMAGE_PROFILE_V5),
    ("bf16-v1", ZIMAGE_BF16_PROFILE_V1),
    ("bf16-v2", ZIMAGE_BF16_PROFILE_V2),
    ("bf16-v3", ZIMAGE_BF16_PROFILE_V3),
]


@pytest.mark.parametrize("name", ["upscale alone", "txt2img+upscale", "img2img+upscale"])
@pytest.mark.parametrize("label,profile", OLD, ids=[label for label, _ in OLD])
def test_stored_older_versions_keep_refusing_upscale_at_every_gate(tmp_path, name, label, profile):
    stored = stored_as(CHAINS[name](tmp_path, profile.transformer.filename), profile.reference())

    assert resolve_model_profile(stored.backend_options) is profile
    assert not assess_njr(stored).ready
    with pytest.raises(ZImageProfileError):
        validate_zimage_njr(stored)
    with pytest.raises(ZImageProfileError):
        ForgeWebUIImageBackend().validate_njr_intent(stored, EXPECTED[name])
    with pytest.raises(
        ZImageProfileError, match="no upscale mode|supports the upscaler-model upscale"
    ):
        ForgeWebUIImageBackend()._validate_request(upscale_request(tmp_path, stored))


def test_older_versions_report_why_in_the_operator_words():
    assert not zimage_chain_allowed(ZIMAGE_PROFILE_V5, ("upscale",))
    with pytest.raises(ZImageProfileError, match="FP8 v6 and full precision v4"):
        validate_zimage_upscale({}, ZIMAGE_PROFILE_V5)


def test_a_stored_older_job_replays_unchanged_where_it_always_did(tmp_path):
    record = reworked(tmp_path, ("img2img",))
    stored = stored_as(record, ZIMAGE_PROFILE_V5.reference())

    assert resolve_model_profile(stored.backend_options) is ZIMAGE_PROFILE_V5
    assert assess_njr(stored).ready
    validate_zimage_njr(stored)
    ForgeWebUIImageBackend().validate_njr_intent(stored, ["img2img"])


# -- what stays refused, with the reason ------------------------------------------------------------------------------


def test_hires_fix_is_refused_with_its_reason_alone_and_with_the_upscale():
    with pytest.raises(
        ZImageProfileError, match="hires fix re-samples the picture with the Z-Image checkpoint"
    ):
        build_cli_njr(
            prompt=PROMPT,
            config={
                "txt2img": {
                    "model": FILES["fp8"],
                    "width": 1024,
                    "height": 1024,
                    "enable_hr": True,
                },
                "pipeline": {"txt2img_enabled": True},
            },
            batch_size=1,
        )
    with pytest.raises(
        ZImageProfileError, match="hires fix re-samples the picture with the Z-Image checkpoint"
    ):
        fresh(extra={"enable_hr": True})


def test_the_diffusion_upscale_mode_is_refused_at_compile_and_at_every_later_gate(tmp_path):
    with pytest.raises(
        ZImageProfileError, match="re-samples the picture with the Z-Image checkpoint"
    ):
        fresh(upscale={"upscale_mode": "img2img"})

    good = reworked(tmp_path, ("upscale",))
    edited = with_upscale_extra(good, upscale_mode="img2img")  # a stored job someone changed
    with pytest.raises(ZImageProfileError, match="diffusion upscale"):
        validate_zimage_njr(edited)
    with pytest.raises(ZImageProfileError, match="diffusion upscale"):
        ForgeWebUIImageBackend()._validate_request(upscale_request(tmp_path, edited))
    with pytest.raises(ZImageProfileError, match="diffusion upscale"):
        validate_zimage_upscale({"upscale_mode": "img2img"}, FP8)
    validate_zimage_upscale({"upscale_mode": "single"}, FP8)
    validate_zimage_upscale({}, FP8)  # single is the default


def test_a_latent_upscaler_is_refused_because_it_needs_the_checkpoint(tmp_path):
    with pytest.raises(ZImageProfileError, match="latent"):
        fresh(upscale={"upscaler": "Latent (nearest)"})
    edited = with_upscale_extra(reworked(tmp_path, ("upscale",)), upscaler="Latent")
    with pytest.raises(ZImageProfileError, match="latent"):
        validate_zimage_njr(edited)


def test_an_upscale_that_is_not_last_or_that_follows_nothing_it_may_follow_stays_refused(tmp_path):
    for stages in (("upscale", "adetailer"), ("upscale", "img2img"), ("upscale", "upscale")):
        record = reworked(tmp_path, stages)
        assert not assess_njr(record).ready, stages
        with pytest.raises(ZImageProfileError):
            validate_zimage_njr(record)


def test_the_backend_refuses_an_upscale_stage_outside_its_chain(tmp_path):
    record = reworked(tmp_path, ("upscale",))
    request = upscale_request(tmp_path, record)
    backend = ForgeWebUIImageBackend()
    backend._validate_request(request)
    with pytest.raises(ZImageProfileError, match="last stage"):
        backend._validate_request(replace(request, stage_chain=("upscale", "adetailer")))
    with pytest.raises(ZImageProfileError, match="last stage"):
        backend._validate_request(replace(request, stage_chain=("txt2img",)))
    with pytest.raises(ZImageProfileError):
        backend._validate_request(replace(request, input_image_path=None))


def test_other_models_upscale_requests_do_not_change(tmp_path):
    record = reworked(tmp_path, ("upscale",), model="ordinary.safetensors")

    assert not record.backend_options["image"].get("model_profile")
    assert assess_njr(record).ready  # an ordinary checkpoint was never narrowed
    validate_zimage_njr(record)  # a no-op for another model
