"""PR-IMG-MODELS-158: the shared, read-only operation assessment projects exact-profile policy and nothing else."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from PIL import Image

import src.image_backends.operation_compatibility as module
from src.image_backends.forge_klein_profile import KLEIN_EDIT_METADATA_KEY
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V1 as ZP
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_PROFILE_V3,
    ZIMAGE_PROFILE_V4,
    ZIMAGE_PROFILE_V5,
    ZIMAGE_PROFILE_V6,
    ZImageProfileError,
)
from src.image_backends.model_policy import policy_for_profile, resolve_model_policy
from src.image_backends.operation_compatibility import (
    BACKEND_MISMATCH,
    GEOMETRY_UNSUPPORTED,
    MASKED_EDIT_UNSUPPORTED,
    MODE_NOT_REQUESTED,
    SOURCE_IMAGE_COUNT,
    STAGE_CHAIN_UNSUPPORTED,
    STAGE_UNSUPPORTED,
    OperationNotSupportedError,
    OperationRequest,
    assess_njr,
    assess_operation,
    explicit_single_reference_edit,
    require_njr_operation,
)
from src.pipeline.reprocess_builder import ReprocessJobBuilder, ReprocessSourceItem

KLEIN = "flux-2-klein-4b-fp8.safetensors"
ZIMAGE = ZP.transformer.filename


def sdxl_policy():
    from types import SimpleNamespace

    compat = SimpleNamespace(
        status=SimpleNamespace(value="resolved"), family=SimpleNamespace(value="sdxl")
    )
    return resolve_model_policy("ordinary.safetensors", family_lookup=lambda name: compat)


def request(*stages, **kw):
    return OperationRequest(
        stages=tuple(stages), backend_id=kw.pop("backend_id", "forge_webui"), **kw
    )


def test_zimage_admits_only_forge_txt2img_at_its_qualified_geometry():
    policy = resolve_model_policy(ZIMAGE)
    assert assess_operation(policy, request("txt2img", width=1024, height=1024)).ready
    # The latest version admits a size range, which its validator judges; this preflight restricts no choice.
    assert assess_operation(policy, request("txt2img", width=576, height=1024)).ready
    listed = policy_for_profile(ZIMAGE_PROFILE_V3)
    wrong = assess_operation(listed, request("txt2img", width=576, height=1024))
    assert wrong.codes() == (GEOMETRY_UNSUPPORTED,) and "1024x1024" in wrong.explain()
    assert assess_operation(policy, request("txt2img", backend_id="a1111_webui")).codes() == (
        BACKEND_MISMATCH,
    )
    # LIM-ZUP: the upscaler-model upscale is alone on one existing picture, or the last stage of an admitted chain
    assert assess_operation(policy, request("upscale", input_image_count=1)).ready
    assert assess_operation(policy, request("txt2img", "upscale")).ready
    assert assess_operation(policy, request("txt2img", "adetailer", "upscale")).ready
    assert assess_operation(policy, request("img2img", "upscale", input_image_count=1)).ready
    assert assess_operation(policy, request("upscale")).codes() == (SOURCE_IMAGE_COUNT,)
    assert assess_operation(policy, request("upscale", input_image_count=2)).codes() == (
        SOURCE_IMAGE_COUNT,
    )
    assert assess_operation(policy, request("txt2img", "upscale", input_image_count=1)).codes() == (
        SOURCE_IMAGE_COUNT,
    )
    assessment = assess_operation(policy, request("upscale", "adetailer", input_image_count=1))
    assert assessment.codes() == (STAGE_CHAIN_UNSUPPORTED,)  # not the last stage
    assert "Z-Image" in assessment.explain()
    assert assess_operation(policy, request("txt2img", "img2img", "upscale")).codes() == (
        STAGE_UNSUPPORTED,  # img2img is a re-work stage only, upscale or not
    )
    # ... and a stored v5 (before the mode existed) still refuses it
    assert assess_operation(
        policy_for_profile(ZIMAGE_PROFILE_V5), request("upscale", input_image_count=1)
    ).codes() == (STAGE_UNSUPPORTED,)
    assert assess_operation(policy, request("txt2img", "img2img")).codes() == (STAGE_UNSUPPORTED,)
    # LIM-IMAGE item 3: img2img on exactly one existing picture, with or without ADetailer after it
    assert assess_operation(policy, request("img2img", input_image_count=1)).ready
    assert assess_operation(policy, request("img2img", "adetailer", input_image_count=1)).ready
    assert assess_operation(policy, request("img2img", input_image_count=2)).codes() == (
        SOURCE_IMAGE_COUNT,
    )
    assert assess_operation(policy, request("img2img")).codes() == (SOURCE_IMAGE_COUNT,)
    masked = assess_operation(policy, request("img2img", input_image_count=1, masked=True))
    assert masked.ready  # LIMITS-AUDIT Z3: masked inpaint and outpaint run, warned at Preview
    assert assess_operation(
        policy_for_profile(ZIMAGE_PROFILE_V6),
        request("img2img", input_image_count=1, masked=True),
    ).codes() == (MASKED_EDIT_UNSUPPORTED,)  # a stored v6 predates the mode
    # ... and a stored v4 (before the mode existed) still refuses it
    assert assess_operation(
        policy_for_profile(ZIMAGE_PROFILE_V4), request("img2img", input_image_count=1)
    ).codes() == (STAGE_UNSUPPORTED,)
    # v2: ADetailer after txt2img in the same job, or alone on exactly one existing picture (a face-fix re-work).
    assert assess_operation(policy, request("txt2img", "adetailer")).ready
    assert assess_operation(policy, request("adetailer", input_image_count=1)).ready
    assert assess_operation(policy, request("adetailer", input_image_count=2)).codes() == (
        SOURCE_IMAGE_COUNT,
    )
    assert assess_operation(policy, request("adetailer")).codes() == (SOURCE_IMAGE_COUNT,)
    # v1 has no ADetailer stage at all, so it never gains one
    assert not assess_operation(
        policy_for_profile(ZP), request("adetailer", input_image_count=1)
    ).ready


def test_zimage_never_treats_img2img_as_an_edit_even_when_requested():
    # A plain re-work is admitted (LIM-IMAGE item 3); the single-reference edit flag adds nothing and is no Klein edit.
    policy = resolve_model_policy(ZIMAGE)
    assert assess_operation(
        policy, request("img2img", single_reference_edit=True, input_image_count=1)
    ).ready
    assert (
        MODE_NOT_REQUESTED
        not in assess_operation(policy, request("img2img", input_image_count=1)).codes()
    )
    stored_v4 = policy_for_profile(ZIMAGE_PROFILE_V4)
    assert (
        STAGE_UNSUPPORTED
        in assess_operation(
            stored_v4, request("img2img", single_reference_edit=True, input_image_count=1)
        ).codes()
    )


def test_klein_edit_is_explicit_and_single_reference():
    policy = resolve_model_policy(KLEIN)
    assert assess_operation(policy, request("txt2img", width=768, height=1024)).ready
    assert assess_operation(
        policy, request("img2img", single_reference_edit=True, input_image_count=1)
    ).ready
    assert assess_operation(policy, request("img2img", input_image_count=1)).codes() == (
        MODE_NOT_REQUESTED,
    )
    assert assess_operation(
        policy, request("img2img", single_reference_edit=True, input_image_count=2)
    ).codes() == (SOURCE_IMAGE_COUNT,)
    assert not assess_operation(policy, request("adetailer", input_image_count=1)).ready
    assert assess_operation(policy, request("txt2img", "img2img")).codes() == (
        STAGE_CHAIN_UNSUPPORTED,
    )
    assert STAGE_UNSUPPORTED in assess_operation(policy, request("img2img", "upscale")).codes()


@pytest.mark.parametrize(
    "stages", [("img2img",), ("adetailer",), ("upscale",), ("img2img", "adetailer", "upscale")]
)
def test_ordinary_models_are_never_narrowed(stages):
    for policy in (
        sdxl_policy(),
        resolve_model_policy("unknown.safetensors"),
        resolve_model_policy(None),
    ):
        assert assess_operation(
            policy, request(*stages, backend_id="a1111_webui", input_image_count=5)
        ).ready


def test_assessment_is_pure_and_owns_no_model_table():
    source = inspect.getsource(module)
    for token in (
        "1024",
        "768",
        "Euler",
        "z_image",
        "zimage",
        "flux-2",
        "open(",
        "requests",
        "tkinter",
    ):
        assert token not in source, token


def test_explicit_edit_flag_comes_only_from_frozen_review_metadata():
    frozen = {
        "reprocess": {
            "source_items": [
                {"metadata": {KLEIN_EDIT_METADATA_KEY: {"mode": "single_reference_edit"}}}
            ]
        }
    }
    assert explicit_single_reference_edit(frozen)
    for metadata in (
        None,
        {},
        {
            "reprocess": {"source_items": [{"metadata": {KLEIN_EDIT_METADATA_KEY: True}}]}
        },  # a request, not frozen evidence
        {"reprocess": {"source_items": [{"metadata": {}}]}},
        {"reprocess": {"source_items": [frozen["reprocess"]["source_items"][0], {"metadata": {}}]}},
    ):
        assert not explicit_single_reference_edit(metadata)


def _png(tmp_path: Path, size=(1024, 1024)) -> Path:
    path = tmp_path / "source.png"
    Image.new("RGB", size, (10, 20, 30)).save(path)
    return path


def _njr(tmp_path, model, stages, *, metadata=None):
    item = ReprocessSourceItem(
        input_image_path=str(_png(tmp_path)),
        prompt="a teapot",
        model=model,
        metadata=metadata or {},
    )
    plan = ReprocessJobBuilder().build_grouped_reprocess_jobs(
        items=[item],
        stages=list(stages),
        fallback_config={},
        batch_size=1,
        output_dir=str(tmp_path / "out"),
    )
    return plan.jobs[0]


def test_assessment_and_backend_agree_for_a_zimage_reprocess_njr(tmp_path):
    njr = _njr(
        tmp_path, ZIMAGE, ["upscale", "adetailer"]
    )  # an upscale that is not last stays refused
    assert not assess_njr(njr).ready
    with pytest.raises(OperationNotSupportedError):
        require_njr_operation(njr)
    with pytest.raises(
        ZImageProfileError
    ):  # the backend still refuses independently (final authority)
        ForgeWebUIImageBackend().validate_njr_intent(njr, ["upscale", "adetailer"])


def test_assessment_and_backend_agree_that_a_zimage_upscale_reprocess_njr_is_admitted(tmp_path):
    njr = _njr(tmp_path, ZIMAGE, ["upscale"])
    assert assess_njr(njr).ready
    require_njr_operation(njr)
    ForgeWebUIImageBackend().validate_njr_intent(njr, ["upscale"])


def test_assessment_and_backend_agree_that_a_zimage_img2img_reprocess_njr_is_admitted(tmp_path):
    njr = _njr(tmp_path, ZIMAGE, ["img2img"])
    assert assess_njr(njr).ready
    require_njr_operation(njr)
    ForgeWebUIImageBackend().validate_njr_intent(njr, ["img2img"])


def test_assessment_accepts_the_ordinary_and_explicit_klein_njrs(tmp_path):
    assert assess_njr(
        _njr(tmp_path, "ordinary.safetensors", ["img2img", "adetailer", "upscale"])
    ).ready
    edit = _njr(tmp_path, KLEIN, ["img2img"], metadata={KLEIN_EDIT_METADATA_KEY: True})
    assert assess_njr(edit).ready
    free_form = _njr(tmp_path, KLEIN, ["img2img"])
    assert assess_njr(free_form).codes() == (MODE_NOT_REQUESTED,)
