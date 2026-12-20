"""LIM-IMAGE item 3: Z-Image img2img on one existing picture (FP8 v5, full precision v3) under the locked recipe.

Hermetic: records come from the real reprocess builder and compiler, admission from the real assessment and validators,
and the request payload from the real ``Pipeline.run_img2img_stage`` with its client call captured. Nothing contacts a
runtime or a GPU.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from src.image_backends.exact_model_profile import resolve_model_profile
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_BF16_PROFILE_V2,
    ZIMAGE_BF16_PROFILE_V3,
    ZIMAGE_BF16_PROFILE_V5,
    ZIMAGE_BF16_PROFILE_V6,
    ZIMAGE_BF16_PROFILE_V7,
    ZIMAGE_PROFILE_V4,
    ZIMAGE_PROFILE_V5,
    ZIMAGE_PROFILE_V6,
    ZIMAGE_PROFILE_V7,
    ZIMAGE_PROFILE_V8,
    ZImageProfileError,
    validate_zimage_img2img,
    validate_zimage_njr,
)
from src.image_backends.operation_compatibility import (
    MASKED_EDIT_UNSUPPORTED,
    SOURCE_IMAGE_COUNT,
    OperationNotSupportedError,
    assess_njr,
    require_njr_operation,
)
from src.image_backends.webui_family_backend import WebUIFamilyImageBackend
from src.pipeline.executor import Pipeline
from src.pipeline.image_admission import require_image_admission
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.policy_warnings import CODE_IMAGE_MODE_UNQUALIFIED, pending_warnings
from src.pipeline.reprocess_builder import ReprocessJobBuilder
from src.pipeline.reprocess_config import REWORK_NOTICES_KEY, rework_notice_lines
from src.pipeline.sampling_lock import LOCK_METADATA_KEY
from tests.pipeline.test_zimage_adetailer_v2 import OWNERS, _dispatched

FP8 = ZIMAGE_PROFILE_V8  # what fresh work freezes (v6 plus the masked edit mode, LIMITS-IMAGE Z3)
FULL = ZIMAGE_BF16_PROFILE_V7
FILES = {"fp8": FP8.transformer.filename, "bf16": FULL.transformer.filename}
CHAINS = [("img2img",), ("img2img", "adetailer")]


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


def rework(
    tmp_path: Path,
    *,
    model: str = FILES["fp8"],
    stages=("img2img",),
    size=(1024, 1024),
    denoise: float | None = 0.55,
    pictures: int = 1,
    img2img: dict | None = None,
    config: dict | None = None,
) -> NormalizedJobRecord:
    images = []
    for number in range(pictures):
        image = tmp_path / f"source{number}.png"
        Image.new("RGB", size).save(image)
        images.append(image)
    block = {"width": size[0], "height": size[1], **(img2img or {})}
    if denoise is not None:
        block["denoising_strength"] = denoise
    return ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=images,
        stages=list(stages),
        config={"model": model, "img2img": block, "adetailer": dict(OWNERS), **(config or {})},
        prompt="a ceramic teapot on a table",
        model=model,
    )


def stored_as(record: NormalizedJobRecord, reference: dict) -> NormalizedJobRecord:
    data = record.to_dict()
    data["workload"]["backend_options"]["image"]["model_profile"] = reference
    return NormalizedJobRecord.from_dict(data)


def img2img_payload(tmp_path: Path, record: NormalizedJobRecord) -> tuple[dict, tuple]:
    """The request the real executor builds for ``record``'s img2img stage (the client call is captured)."""

    source = tmp_path / "in.png"
    Image.new("RGB", (64, 64), "#445566").save(source)
    client = Mock()
    client.get_current_model.return_value = record.base_model
    client.get_current_vae.return_value = "Automatic"
    pipeline = Pipeline(client, Mock())
    request = _dispatched(record, "img2img")
    config = ForgeWebUIImageBackend()._finalize_config(
        request, WebUIFamilyImageBackend._stage_executor_config(request)
    )
    with (
        patch.object(pipeline, "_load_image_base64", return_value="b64"),
        patch.object(pipeline, "_ensure_model_and_vae") as select,
        patch.object(pipeline, "_generate_images_with_progress", return_value=None) as generate,
    ):
        pipeline.run_img2img_stage(source, record.positive_prompt, config, tmp_path / "out", "case")
    return generate.call_args.args[1], select.call_args.args


# -- admission -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("stages", CHAINS, ids=["img2img", "img2img+adetailer"])
@pytest.mark.parametrize("kind,profile", [("fp8", FP8), ("bf16", FULL)])
def test_a_re_work_is_admitted_by_every_check_for_both_files(tmp_path, kind, profile, stages):
    record = rework(tmp_path, model=FILES[kind], stages=stages)

    assert record.stage_chain_labels == list(stages)
    assert record.backend_options["image"]["model_profile"] == profile.reference()
    assert resolve_model_profile(record.backend_options) is profile
    assert assess_njr(record).ready
    require_njr_operation(record)
    validate_zimage_njr(record)
    require_image_admission(record)
    backend = ForgeWebUIImageBackend()
    backend.validate_njr_intent(record, list(stages))
    request = _dispatched(record, "img2img")  # what the runner hands the backend at dispatch
    assert request.stage_chain == stages
    backend._validate_request(request)
    assert record.extra_metadata[LOCK_METADATA_KEY]["stages"] == list(stages)


def test_the_two_new_versions_are_the_old_ones_plus_the_mode():
    assert ZIMAGE_PROFILE_V5.modes == (*ZIMAGE_PROFILE_V4.modes, "img2img")
    assert ZIMAGE_BF16_PROFILE_V3.modes == (*ZIMAGE_BF16_PROFILE_V2.modes, "img2img")
    for new, old in (
        (ZIMAGE_PROFILE_V5, ZIMAGE_PROFILE_V4),
        (ZIMAGE_BF16_PROFILE_V3, ZIMAGE_BF16_PROFILE_V2),
    ):
        assert new.version == old.version + 1
        assert (new.transformer, new.modules, new.vae, new.size_range, new.loras) == (
            old.transformer,
            old.modules,
            old.vae,
            old.size_range,
            old.loras,
        )


@pytest.mark.parametrize("stages", CHAINS, ids=["img2img", "img2img+adetailer"])
def test_the_recipe_is_locked_and_the_denoise_is_the_owners(tmp_path, stages):
    for denoise in (0.05, 0.4, 0.55, 0.7, 0.85, 1.0):
        record = rework(tmp_path, stages=stages, denoise=denoise)
        stage = record.stage_chain[0]
        assert (stage.steps, stage.cfg_scale, stage.sampler_name, stage.scheduler) == (
            9,
            1.0,
            "Euler",
            "Beta",
        )
        assert stage.denoising_strength == denoise and stage.extra["denoising_strength"] == denoise
        assert stage.extra["distilled_cfg_scale"] == 9.0 and stage.extra["negative_prompt"] == ""
        validate_zimage_njr(record)  # no recommended range exists, so every strength in (0, 1] runs


@pytest.mark.parametrize("kind", ["fp8", "bf16"])
def test_the_request_the_executor_sends_carries_the_locked_recipe_and_the_shift(tmp_path, kind):
    record = rework(tmp_path, model=FILES[kind], size=(1024, 1024), denoise=0.65)

    payload, selected = img2img_payload(tmp_path, record)

    assert (
        payload["steps"],
        payload["cfg_scale"],
        payload["sampler_name"],
        payload["scheduler"],
    ) == (
        9,
        1.0,
        "Euler",
        "Beta",
    )
    assert (
        payload["distilled_cfg_scale"] == 9.0
    )  # the shift txt2img ran at, not Forge's default (3.5)
    assert payload["denoising_strength"] == 0.65
    assert payload["init_images"] == ["b64"]
    assert (payload["width"], payload["height"], payload["clip_skip"]) == (1024, 1024, 1)
    assert payload["negative_prompt"] == ""
    assert "mask" not in payload and "alwayson_scripts" not in payload
    assert (payload["batch_size"], payload["n_iter"]) == (1, 1)
    # the pinned checkpoint, VAE-free module set is selected before the request (the executor refuses otherwise)
    assert selected[0] == FILES[kind] and selected[2] == [asset.filename for asset in FP8.modules]


def test_other_models_img2img_requests_do_not_gain_a_shift(tmp_path):
    source = tmp_path / "in.png"
    Image.new("RGB", (64, 64)).save(source)
    client = Mock()
    pipeline = Pipeline(client, Mock())
    config = {"steps": 15, "cfg_scale": 7.0, "denoising_strength": 0.3}
    with (
        patch.object(pipeline, "_load_image_base64", return_value="b64"),
        patch.object(pipeline, "_generate_images_with_progress", return_value=None) as generate,
    ):
        pipeline.run_img2img_stage(source, "a teapot", config, tmp_path / "out", "case")
    assert "distilled_cfg_scale" not in generate.call_args.args[1]


# -- the swaps (size, CLIP skip, VAE, variation seed) ----------------------------------------------------------------


def test_a_size_clip_skip_vae_and_variation_seed_the_profile_cannot_take_are_swapped_and_said(
    tmp_path,
):
    asked = {"width": 1000, "height": 1500, "clip_skip": 2, "vae": "sdxl_vae.safetensors", "subseed": 5,
             "subseed_strength": 0.3}  # fmt: skip
    block = {**asked}
    record = rework(tmp_path, size=(1000, 1500), img2img=block)

    stage = record.stage_chain[0]
    assert (stage.extra["width"], stage.extra["height"]) == (
        992,
        1488,
    )  # multiples of 16, same shape
    assert stage.extra["clip_skip"] == 1 and not stage.extra.get("vae")
    assert (stage.extra["subseed"], stage.extra["subseed_strength"]) == (-1, 0.0)
    notices = record.extra_metadata[REWORK_NOTICES_KEY]
    joined = "\n".join(notices)
    assert "1000x1500" in joined and "992x1488" in joined
    assert "CLIP skip 2" in joined and "vae" in joined and "subseed" in joined
    assert any(
        "Z-Image Turbo" in line or "locked" in line
        for line in rework_notice_lines(record.extra_metadata)
    )
    validate_zimage_njr(record)
    assert (
        block["width"] == 1000 and block["clip_skip"] == 2
    )  # the caller's configuration is not changed


def test_an_admitted_picture_changes_nothing_and_is_not_noticed(tmp_path):
    record = rework(tmp_path, size=(1024, 1024))

    assert (record.stage_chain[0].extra["width"], record.stage_chain[0].extra["height"]) == (
        1024,
        1024,
    )
    assert not record.extra_metadata.get(REWORK_NOTICES_KEY)


def test_another_model_is_not_adapted_by_the_z_image_swap(tmp_path):
    record = rework(
        tmp_path, model="ordinary.safetensors", size=(1000, 1500), img2img={"clip_skip": 2}
    )

    stage = record.stage_chain[0]
    assert (stage.extra["width"], stage.extra["height"], stage.extra["clip_skip"]) == (
        1000,
        1500,
        2,
    )
    assert not pending_warnings(record)


# -- warn, do not block (N1) -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["fp8", "bf16"])
def test_an_unrated_img2img_travels_to_preview_as_a_warning_not_a_block(tmp_path, kind):
    record = rework(tmp_path, model=FILES[kind])

    [warning] = pending_warnings(record)
    assert warning.code == CODE_IMAGE_MODE_UNQUALIFIED and "img2img" in warning.subject
    assert "no qualified range" in warning.why
    assert assess_njr(record).ready  # a warning, never a refusal


def test_only_an_img2img_re_work_carries_it(tmp_path):
    assert not pending_warnings(rework(tmp_path, stages=("adetailer",)))
    assert not pending_warnings(rework(tmp_path, model="ordinary.safetensors"))


# -- real blocks stay real -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("denoise", [0.0, -0.1, 1.2])
def test_a_denoise_outside_zero_to_one_is_refused(tmp_path, denoise):
    record = rework(tmp_path, denoise=denoise)

    with pytest.raises(ZImageProfileError, match="denoise"):
        validate_zimage_njr(record)
    with pytest.raises(ZImageProfileError, match="denoise"):
        validate_zimage_img2img({}, denoise, FP8)


MASKS = ["mask_image_path", "mask_path", "image_edit_inputs"]


def masked_rework(tmp_path, key, **kwargs):
    value = "mask.png" if key != "image_edit_inputs" else {"mode": "outpaint"}
    return rework(tmp_path, img2img={key: value}, **kwargs)


@pytest.mark.parametrize("key", MASKS)
@pytest.mark.parametrize("kind", ["fp8", "bf16"])
def test_a_mask_or_canvas_extension_runs_with_a_warning(tmp_path, kind, key):
    record = masked_rework(tmp_path, key, model=FILES[kind])

    assert assess_njr(record).ready
    require_njr_operation(record)
    validate_zimage_njr(record)
    ForgeWebUIImageBackend().validate_njr_intent(record, ["img2img"])
    [warning] = pending_warnings(record)
    assert warning.code == CODE_IMAGE_MODE_UNQUALIFIED and "masked edit" in warning.subject
    assert warning.title == "Z-Image masked inpaint and outpaint are not qualified yet."


def test_the_masked_edit_versions_are_the_previous_ones_plus_the_mode():
    for new, old in (
        (ZIMAGE_PROFILE_V7, ZIMAGE_PROFILE_V6),
        (ZIMAGE_BF16_PROFILE_V6, ZIMAGE_BF16_PROFILE_V5),
    ):
        assert new.version == old.version + 1
        assert new.modes == (*old.modes, "masked_edit")
        assert (new.transformer, new.modules, new.vae, new.size_range, new.loras) == (
            old.transformer,
            old.modules,
            old.vae,
            old.size_range,
            old.loras,
        )


@pytest.mark.parametrize("key", MASKS)
@pytest.mark.parametrize(
    "kind,reference",
    [("fp8", ZIMAGE_PROFILE_V6.reference()), ("bf16", ZIMAGE_BF16_PROFILE_V5.reference())],
    ids=["fp8-v6", "bf16-v5"],
)
def test_a_stored_version_without_the_masked_mode_keeps_refusing_it(tmp_path, kind, reference, key):
    record = stored_as(masked_rework(tmp_path, key, model=FILES[kind]), reference)

    assessment = assess_njr(record)
    assert not assessment.ready and MASKED_EDIT_UNSUPPORTED in assessment.codes()
    with pytest.raises(OperationNotSupportedError):
        require_njr_operation(record)
    with pytest.raises(ZImageProfileError):  # the backend refuses independently (final authority)
        ForgeWebUIImageBackend().validate_njr_intent(record, ["img2img"])


def test_two_pictures_and_chains_with_other_stages_are_still_refused(tmp_path):
    two = rework(tmp_path, pictures=2)
    assert SOURCE_IMAGE_COUNT in assess_njr(two).codes()
    with pytest.raises(ZImageProfileError):
        validate_zimage_njr(two)

    # upscale is admitted from FP8 v6 (LIM-ZUP) only as the last stage; the other orders stay refused
    for stages in (("upscale", "img2img"), ("upscale", "adetailer"), ("adetailer", "img2img")):
        record = rework(tmp_path, stages=stages)
        assert not assess_njr(record).ready, stages
        with pytest.raises(ZImageProfileError):
            validate_zimage_njr(record)


def test_the_backend_refuses_an_img2img_stage_outside_its_chain(tmp_path):
    from dataclasses import replace

    record = rework(tmp_path)
    request = _dispatched(record, "img2img")
    backend = ForgeWebUIImageBackend()
    backend._validate_request(request)
    with pytest.raises(ZImageProfileError, match="img2img"):
        backend._validate_request(replace(request, stage_chain=("txt2img",)))
    with pytest.raises(ZImageProfileError, match="img2img"):
        backend._validate_request(replace(request, input_image_path=None))
    with pytest.raises(ZImageProfileError):
        backend._validate_request(replace(request, negative_prompt="blurry, bad hands"))


@pytest.mark.parametrize(
    "reference",
    [
        {"id": "z_image_turbo_fp8_scaled", "version": 4},
        {"id": "z_image_turbo_fp8_scaled", "version": 3},
        {"id": "z_image_turbo_fp8_scaled", "version": 1},
        {"id": "z_image_turbo_bf16", "version": 2},
        {"id": "z_image_turbo_bf16", "version": 1},
    ],
    ids=["fp8-v4", "fp8-v3", "fp8-v1", "bf16-v2", "bf16-v1"],
)
def test_stored_versions_from_before_the_mode_keep_refusing_it(tmp_path, reference):
    stored = stored_as(rework(tmp_path), reference)

    assert not assess_njr(stored).ready
    with pytest.raises(ZImageProfileError):
        validate_zimage_njr(stored)
    with pytest.raises(ZImageProfileError):
        ForgeWebUIImageBackend().validate_njr_intent(stored, ["img2img"])


def test_a_stored_v4_re_work_of_adetailer_replays_unchanged(tmp_path):
    record = rework(tmp_path, stages=("adetailer",))
    stored = stored_as(record, ZIMAGE_PROFILE_V4.reference())

    assert resolve_model_profile(stored.backend_options) is ZIMAGE_PROFILE_V4
    assert assess_njr(stored).ready
    validate_zimage_njr(stored)
    ForgeWebUIImageBackend().validate_njr_intent(stored, ["adetailer"])
    with contextlib.suppress(Exception):
        assert NormalizedJobRecord.from_dict(stored.to_dict()).to_dict() == stored.to_dict()


@pytest.mark.parametrize("kind", ["fp8", "bf16"])
def test_reviews_outpaint_editor_prepares_a_z_image_job_with_the_warning(
    tmp_path, monkeypatch, kind
):
    from src.controller import outpaint_edit_service as service
    from src.pipeline import image_edit_inputs as inputs
    from src.pipeline.outpaint_canvas import Extents

    monkeypatch.setattr(inputs, "default_snapshot_root", lambda: tmp_path / "snapshots")
    source = tmp_path / "original.png"
    Image.new("RGB", (1024, 1024), "#445566").save(source)

    preview = service.prepare_outpaint_edit(
        source_path=str(source),
        source_sha256=inputs.read_source(source).sha256,
        settings=service.OutpaintSettings(
            "the table continues", Extents(left=128, right=0, top=0, bottom=0), 0.8, 6
        ),
        fallback_config={
            "model": FILES[kind],
            "backend_options": {"image": {"backend_id": "forge_webui"}},
        },
        baseline={"model": FILES[kind]},
    )

    require_image_admission(preview.job)
    ForgeWebUIImageBackend().validate_njr_intent(preview.job, ["img2img"])
    assert (preview.job.config["img2img"]["width"], preview.job.config["img2img"]["height"]) == (
        1152,
        1024,
    )
    [warning] = pending_warnings(preview.job)
    assert "masked edit" in warning.subject
