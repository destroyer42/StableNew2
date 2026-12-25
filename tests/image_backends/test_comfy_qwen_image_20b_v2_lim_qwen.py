"""LIM-QWEN: Qwen-Image 20B FP8 v2 (the model card's sizes, a negative prompt, selectable steps); v1 stays as it was.

Offline and CPU-only: profile, graph, compile policy, replay and plan checks. The runner/executor-path payload tests
live beside the backend tests (``test_comfy_image_backend_comfy100.py``).
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from src.image_backends import comfy_qwen_image_catalog as catalog
from src.image_backends import comfy_qwen_image_profile as qwen
from src.image_backends.comfy_image_graphs import (
    QWEN_IMAGE_20B_FP8_T2I,
    QWEN_IMAGE_20B_FP8_T2I_V11,
    QWEN_IMAGE_20B_FP8_T2I_V12,
    ComfyImageGraphError,
    graph_for_profile,
)
from src.image_backends.comfy_qwen_image_profile import (
    LATEST_QWEN_IMAGE_20B_FP8_PROFILE,
    QwenImageProfileError,
    apply_qwen_image_compile_policy,
    qwen_image_profile_for_model,
    qwen_image_profile_for_reference,
    resolve_qwen_image_plan,
    validate_qwen_image_config,
)
from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V1 as V1,
)
from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V2 as V2,
)
from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V3 as V3,
)
from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V4 as V4,
)
from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V5 as V5,
)
from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V6 as V6,
)
from src.image_backends.exact_model_profile import resolve_model_profile
from src.image_backends.model_policy import policy_for_profile

CARD_SIZES = [(1328, 1328), (1664, 928), (928, 1664), (1584, 1056), (1056, 1584)]
FOUR_THREE = [(1472, 1136), (1136, 1472)]
MODEL = "renamed-original.safetensors"


@pytest.fixture(autouse=True)
def _structural_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qwen, "_structural_lookup", lambda name: name == MODEL)
    # Readiness (weights on disk) is the backend's concern and has its own tests.
    import src.image_backends.comfy_image_readiness as readiness

    monkeypatch.setattr(
        readiness,
        "check_installation",
        lambda *a, **k: type("Ready", (), {"ready": True, "summary": ""})(),
    )


def _config(**stage: Any) -> dict[str, Any]:
    return {
        "model": MODEL,
        "txt2img": {"model": MODEL, "width": 1328, "height": 1328, **stage},
    }


def _build(graph, *, negative: str = "", width: int = 1328, height: int = 1328, steps=None):
    return graph.build(
        prompt="a ceramic teapot",
        seed=7,
        width=width,
        height=height,
        filename_prefix="stablenew/job/txt2img",
        negative_prompt=negative,
        steps=steps,
    )


def test_versions_are_published_side_by_side_and_v1_is_untouched() -> None:
    assert (V1.version, V2.version, V3.version, V4.version, V5.version) == (1, 2, 3, 4, 5)
    assert V1.profile_id == V2.profile_id == V3.profile_id == V4.profile_id == V5.profile_id
    assert LATEST_QWEN_IMAGE_20B_FP8_PROFILE is V6
    # Fresh work freezes the latest; a stored reference resolves to exactly the version it names.
    assert qwen_image_profile_for_model(MODEL) is V6
    assert qwen_image_profile_for_reference(V1.reference()) is V1
    assert qwen_image_profile_for_reference(V2.reference()) is V2
    assert qwen_image_profile_for_reference(V3.reference()) is V3
    assert resolve_model_profile({"image": {"model_profile": V1.reference()}}) is V1
    assert resolve_model_profile({"image": {"model_profile": V2.reference()}}) is V2
    assert qwen_image_profile_for_reference(V4.reference()) is V4
    with pytest.raises(QwenImageProfileError, match="v1, v2, v3, v4, v5, v6"):
        qwen_image_profile_for_reference({"id": V1.profile_id, "version": 7})
    # v1's envelope is exactly what it was: the 1 MP set, 20 fixed steps, cfg 4, a negative prompt.
    assert V1.geometries == catalog._GEOMETRIES and V1.steps_range is None
    assert (V1.steps, V1.cfg_scale, V1.graph_version) == (20, 4.0, "1.0.0")
    assert V1.supports_negative_prompt and V2.supports_negative_prompt


def test_v2_admits_the_cards_sizes_in_both_orientations_and_keeps_the_one_megapixel_set() -> None:
    for width, height in CARD_SIZES:
        validate_qwen_image_config(V2, {"width": width, "height": height}, model_name=MODEL)
    assert V2.geometries[0] == (1328, 1328)
    assert set(CARD_SIZES) <= set(V2.geometries) and set(V1.geometries) <= set(V2.geometries)
    # The card's 4:3 sizes are not multiples of 16 (the latent would floor them): not admitted.
    for width, height in ((1472, 1140), (1140, 1472)):
        with pytest.raises(QwenImageProfileError, match="supported sizes"):
            validate_qwen_image_config(V2, {"width": width, "height": height})


@pytest.mark.parametrize(("width", "height"), CARD_SIZES[:3])
def test_old_version_still_refuses_the_cards_sizes(width: int, height: int) -> None:
    with pytest.raises(QwenImageProfileError, match="supported sizes"):
        validate_qwen_image_config(V1, {"width": width, "height": height}, model_name=MODEL)
    config = {**_config(width=width, height=height), "backend_options": {"image": {
        "backend_id": "comfyui", "model_profile": V1.reference()}}}  # fmt: skip
    with pytest.raises(QwenImageProfileError, match="supported sizes"):
        apply_qwen_image_compile_policy(config)
    with pytest.raises(ComfyImageGraphError, match="supported sizes"):
        _build(QWEN_IMAGE_20B_FP8_T2I, width=width, height=height)


def test_v3_adds_the_four_three_sizes_after_the_card_sizes_and_keeps_the_default() -> None:
    """Owner decision 2026-12-05: 1472x1136 and 1136x1472 (the card's 4:3 sizes rounded to multiples of 16)."""

    for width, height in FOUR_THREE:
        assert width % 16 == 0 and height % 16 == 0
        validate_qwen_image_config(V3, {"width": width, "height": height}, model_name=MODEL)
        # Admitted by v3 only: a stored v1 or v2 job keeps its own size set.
        for older in (V1, V2):
            with pytest.raises(QwenImageProfileError, match="supported sizes"):
                validate_qwen_image_config(older, {"width": width, "height": height})
    assert V3.geometries[0] == (1328, 1328)
    assert set(V2.geometries) | set(FOUR_THREE) == set(V3.geometries)
    assert V3.geometries[: len(CARD_SIZES)] == tuple(CARD_SIZES)
    # The card's own non-multiple sizes are still not admitted by any version.
    for width, height in ((1472, 1140), (1140, 1472)):
        with pytest.raises(QwenImageProfileError, match="supported sizes"):
            validate_qwen_image_config(V3, {"width": width, "height": height})
    # Everything else about v3 is v2.
    assert (V3.steps_range, V3.steps, V3.cfg_scale) == (V2.steps_range, V2.steps, V2.cfg_scale)
    for width, height in FOUR_THREE:
        built = _build(QWEN_IMAGE_20B_FP8_T2I_V12, width=width, height=height, steps=24)
        assert built["6"]["inputs"] == {"width": width, "height": height, "batch_size": 1}
        with pytest.raises(ComfyImageGraphError, match="supported sizes"):
            _build(QWEN_IMAGE_20B_FP8_T2I_V11, width=width, height=height)


@pytest.mark.parametrize(("width", "height"), [*CARD_SIZES, *FOUR_THREE])
def test_fresh_compile_freezes_v6_at_the_cards_sizes_and_the_four_three_sizes(
    width: int, height: int
) -> None:
    config = apply_qwen_image_compile_policy(
        _config(width=width, height=height, steps=20, negative_prompt="blurry")
    )
    assert config["backend_options"]["image"]["model_profile"] == V6.reference()
    assert resolve_model_profile(config["backend_options"]) is V6
    stage = config["txt2img"]
    assert (stage["width"], stage["height"], stage["steps"]) == (width, height, 20)
    assert stage["negative_prompt"] == "blurry"  # kept, not cleared


def test_v4_takes_sizes_off_the_list_and_stored_v3_still_refuses_them() -> None:
    """LIMITS-IMAGE Q1/Q2: v4 runs any size the model can take; stored jobs keep their own list."""

    for width, height in ((1536, 1536), (2048, 1152), (640, 640), (1472, 1136)):
        config = apply_qwen_image_compile_policy(_config(width=width, height=height))
        assert (config["txt2img"]["width"], config["txt2img"]["height"]) == (width, height)
        built = _build(graph_for_profile(V4), width=width, height=height, steps=24)
        assert built["6"]["inputs"] == {"width": width, "height": height, "batch_size": 1}
    with pytest.raises(QwenImageProfileError, match="supported sizes"):
        validate_qwen_image_config(V3, {"width": 1536, "height": 1536})
    with pytest.raises(QwenImageProfileError, match="size"):
        validate_qwen_image_config(V4, {"width": 1000, "height": 1000})
    assert (V4.geometries, V4.steps_range, V4.steps, V4.cfg_scale) == (
        V3.geometries,
        V3.steps_range,
        V3.steps,
        V3.cfg_scale,
    )


def test_a_stored_v2_reference_compiles_as_v2_and_refuses_the_four_three_sizes() -> None:
    stored = {"backend_id": "comfyui", "model_profile": V2.reference()}
    config = {**_config(width=1328, height=1328, steps=30), "backend_options": {"image": stored}}
    apply_qwen_image_compile_policy(config)
    assert config["backend_options"]["image"]["model_profile"] == V2.reference()
    assert config["txt2img"]["steps"] == 30
    refused = {**_config(width=1472, height=1136), "backend_options": {"image": stored}}
    with pytest.raises(QwenImageProfileError, match="supported sizes"):
        apply_qwen_image_compile_policy(refused)


def test_a_stored_v1_reference_compiles_as_v1_not_v2() -> None:
    config = {
        **_config(width=1024, height=1024, negative_prompt="blurry"),
        "backend_options": {"image": {"backend_id": "comfyui", "model_profile": V1.reference()}},
    }
    apply_qwen_image_compile_policy(config)
    assert config["backend_options"]["image"]["model_profile"] == V1.reference()
    assert config["txt2img"]["steps"] == 20 and config["txt2img"]["negative_prompt"] == "blurry"


def test_the_negative_text_reaches_the_negative_conditioning_node() -> None:
    for graph in (QWEN_IMAGE_20B_FP8_T2I, QWEN_IMAGE_20B_FP8_T2I_V11, QWEN_IMAGE_20B_FP8_T2I_V12):
        width, height = graph.profile.geometries[0]
        built = _build(graph, negative="blurry, watermark", width=width, height=height)
        ksampler = built["7"]["inputs"]
        node = built[ksampler["negative"][0]]
        assert node["class_type"] == "CLIPTextEncode"
        assert node["inputs"]["text"] == "blurry, watermark"
        assert built[ksampler["positive"][0]]["inputs"]["text"] == "a ceramic teapot"
        assert ksampler["cfg"] == 4.0
        # Without a negative the same node holds the empty string (the card passes an empty negative).
        assert _build(graph, width=width, height=height)["10"]["inputs"]["text"] == ""


def test_a_same_seed_draft_with_and_without_a_negative_differs_only_in_that_node() -> None:
    def compiled(negative: str) -> dict[str, Any]:
        config = _config(width=928, height=1664, steps=30, seed=7, negative_prompt=negative)
        apply_qwen_image_compile_policy(config)
        profile = resolve_model_profile(config["backend_options"])
        stage = config["txt2img"]
        return graph_for_profile(profile).build(
            prompt="a ceramic teapot",
            seed=7,
            width=stage["width"],
            height=stage["height"],
            filename_prefix="stablenew/job/txt2img",
            negative_prompt=stage["negative_prompt"],
            steps=stage["steps"],
        )

    with_negative, without = compiled("blurry"), compiled("")
    assert with_negative != without
    differing = {node for node in with_negative if with_negative[node] != without[node]}
    assert differing == {"10"}
    assert (
        with_negative["10"]["inputs"]["text"] == "blurry" and without["10"]["inputs"]["text"] == ""
    )
    patched = copy.deepcopy(with_negative)
    patched["10"]["inputs"]["text"] = ""
    assert patched == without


def test_v2_steps_are_selectable_in_range_and_v1_steps_stay_fixed() -> None:
    low, high = V2.steps_range or (0, 0)
    assert (low, high) == (10, 50) and low <= V2.steps <= high
    for steps in (low, 20, 35, high):
        validate_qwen_image_config(V2, {"steps": steps})
    for steps in (low - 1, high + 1, 0, 20.0, "20", True):
        with pytest.raises(QwenImageProfileError, match="steps"):
            validate_qwen_image_config(V2, {"steps": steps})
    with pytest.raises(QwenImageProfileError, match="fixed 20"):
        validate_qwen_image_config(V1, {"steps": 30})
    # The chosen count reaches the KSampler; the default and v1 keep 20.
    assert _build(QWEN_IMAGE_20B_FP8_T2I_V11, steps=42)["7"]["inputs"]["steps"] == 42
    assert _build(QWEN_IMAGE_20B_FP8_T2I_V11)["7"]["inputs"]["steps"] == 20
    assert _build(QWEN_IMAGE_20B_FP8_T2I, width=1024, height=1024)["7"]["inputs"]["steps"] == 20
    with pytest.raises(ComfyImageGraphError, match="steps"):
        _build(QWEN_IMAGE_20B_FP8_T2I_V11, steps=51)
    with pytest.raises(ComfyImageGraphError, match="steps"):
        _build(QWEN_IMAGE_20B_FP8_T2I, width=1024, height=1024, steps=30)


def test_compile_keeps_an_admitted_step_count_and_resets_a_carried_one_outside_the_range() -> None:
    kept = apply_qwen_image_compile_policy(_config(steps=35))
    assert kept["txt2img"]["steps"] == 35
    carried = apply_qwen_image_compile_policy({**_config(steps=150), "steps": 150})
    assert carried["txt2img"]["steps"] == 8 and carried["steps"] == 8
    # A flat mirror that disagrees with the stage follows the stage (the stage value is what is dispatched).
    mirrored = apply_qwen_image_compile_policy({**_config(steps=30), "steps": 40})
    assert mirrored["txt2img"]["steps"] == 30 and mirrored["steps"] == 30


def test_plan_carries_the_steps_and_refuses_ones_the_version_cannot_run() -> None:
    plan = resolve_qwen_image_plan(V2, width=1664, height=928, seed=3, steps=28)
    assert (plan.width, plan.height, plan.steps, plan.seed) == (1664, 928, 28, 3)
    assert resolve_qwen_image_plan(V2, width=None, height=None, seed=3).steps == 20
    assert resolve_qwen_image_plan(V1, width=1024, height=1024, seed=3, steps=20).steps == 20
    with pytest.raises(QwenImageProfileError, match="steps"):
        resolve_qwen_image_plan(V1, width=1024, height=1024, seed=3, steps=28)
    with pytest.raises(QwenImageProfileError, match="steps"):
        resolve_qwen_image_plan(V2, width=1328, height=1328, seed=3, steps=9)


def test_graph_versions_are_pinned_and_one_per_profile() -> None:
    assert graph_for_profile(V1) is QWEN_IMAGE_20B_FP8_T2I
    assert graph_for_profile(V2) is QWEN_IMAGE_20B_FP8_T2I_V11
    assert graph_for_profile(V3) is QWEN_IMAGE_20B_FP8_T2I_V12
    assert graph_for_profile(V4).reference()["version"] == "1.3.0"
    assert graph_for_profile(V4).template_sha256 == QWEN_IMAGE_20B_FP8_T2I_V12.template_sha256
    # v2's graph 1.1.0 digest is pinned too, so a stored v2 job's recorded digest still matches; 1.2.0 has the same
    # nodes (its two added sizes live in the profile) and so the same template, under its own version.
    assert (
        QWEN_IMAGE_20B_FP8_T2I_V11.template_sha256
        == "59a0e594da66c7663340b9fdabfc9c9a5b6db16e8e6a8e3aa524c12c193b3d1f"
    )
    assert QWEN_IMAGE_20B_FP8_T2I_V12.template_sha256 == QWEN_IMAGE_20B_FP8_T2I_V11.template_sha256
    assert QWEN_IMAGE_20B_FP8_T2I_V12.reference()["version"] == "1.2.0"
    # Pinned: v1's frozen graph is byte-identical to what stored jobs recorded (any change would be a new version).
    assert (
        QWEN_IMAGE_20B_FP8_T2I.template_sha256
        == "68ac9fef0d85c7e6d852337bc101c683673f272530cf0e529a7a3beaff9bd22a"
    )
    assert QWEN_IMAGE_20B_FP8_T2I_V11.reference()["version"] == "1.1.0"
    assert QWEN_IMAGE_20B_FP8_T2I.reference()["version"] == "1.0.0"
    assert (
        QWEN_IMAGE_20B_FP8_T2I.required_node_classes
        == QWEN_IMAGE_20B_FP8_T2I_V11.required_node_classes
    )


def test_the_policy_projects_the_card_sizes_and_a_selectable_steps_control() -> None:
    from src.image_backends.model_policy import CONTROL_GEOMETRY, CONTROL_STEPS, ControlMode

    policy = policy_for_profile(V2)
    assert policy.profile_ref == V2.reference()
    assert policy.control(CONTROL_STEPS).mode is ControlMode.CONFIGURABLE
    assert policy.control(CONTROL_GEOMETRY).allowed[0] == (1328, 1328)
    assert "1664x928" in policy.note and "10 to 50" in policy.note
    old = policy_for_profile(V1)
    assert (
        old.control(CONTROL_STEPS).mode is ControlMode.FIXED
        and old.control(CONTROL_STEPS).value == 20
    )
    assert (1328, 1328) not in old.control(CONTROL_GEOMETRY).allowed
