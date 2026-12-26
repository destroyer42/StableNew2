"""KLEIN-COMFY-SIZES: the makers' size limits, the versions that carry them and the nearest size that is offered."""

from __future__ import annotations

from dataclasses import replace

import pytest

from src.image_backends import comfy_ideogram46_profile as ideogram
from src.image_backends import comfy_klein_profile as comfy
from src.image_backends import forge_klein_profile as forge
from src.image_backends.size_range import SizeRange, nearest_size, size_allowed, size_refusal

LISTED = ((768, 1024), (1024, 1024))
KLEIN = forge.KLEIN_SIZE_RANGE
IDEOGRAM = ideogram.IDEOGRAM46_SIZE_RANGE


@pytest.mark.parametrize("size", [(576, 1024), (768, 1280), (512, 512), (64, 64), (2048, 2048)])
def test_klein_takes_every_size_its_maker_names(size) -> None:
    assert size_allowed(LISTED, KLEIN, *size)
    assert nearest_size(LISTED, KLEIN, *size) is None  # nothing to offer


@pytest.mark.parametrize("size", [(570, 1000), (48, 1024), (4096, 4096), (1040.0, 1040), (0, 512)])
def test_klein_refuses_a_size_outside_the_limits(size) -> None:
    assert not size_allowed(LISTED, KLEIN, *size)


def test_ideogram_also_limits_the_shape_and_the_total() -> None:
    assert IDEOGRAM.allows(1536, 256) and not IDEOGRAM.allows(1552, 256)
    assert IDEOGRAM.allows(4096, 4096) and not IDEOGRAM.allows(4112, 4096)
    assert not IDEOGRAM.allows(240, 240)


@pytest.mark.parametrize("rule", [KLEIN, IDEOGRAM], ids=["klein", "ideogram"])
@pytest.mark.parametrize(
    "size", [(570, 1000), (1, 1), (5000, 5000), (9000, 300), (300, 9000), (1001, 1003)]
)
def test_the_offered_size_is_always_one_the_model_takes(rule, size) -> None:
    offer = nearest_size(LISTED, rule, *size)
    assert offer is not None and rule.allows(*offer)


def test_the_offer_keeps_the_shape_first() -> None:
    assert nearest_size(LISTED, KLEIN, 570, 1000) == (576, 1008)
    assert nearest_size(LISTED, None, 832, 1216) == (768, 1024)
    assert nearest_size(LISTED, None, 1000, 1000) == (1024, 1024)
    assert nearest_size(LISTED, KLEIN, "570", 1000) is None


def test_the_refusal_names_the_nearest_size_first() -> None:
    text = size_refusal(LISTED, KLEIN, 570, 1000)
    assert text.startswith("size 570x1000 is not supported; the nearest is 576x1008")
    assert "768x1024, 1024x1024" in size_refusal(LISTED, None, 570, 1000)


def test_a_pixel_limit_is_a_total_not_a_side() -> None:
    rule = SizeRange(stride=16, min_side=64, max_side=4096, max_pixels=1024 * 1024)
    assert rule.allows(2048, 512) and not rule.allows(1040, 1024)


@pytest.mark.parametrize(
    ("old", "new", "rule"),
    [
        (forge.KLEIN_PROFILE_V2, forge.KLEIN_PROFILE_V3, KLEIN),
        (comfy.KLEIN_COMFY_PROFILE_V2, comfy.KLEIN_COMFY_PROFILE_V5, KLEIN),
        (comfy.KLEIN_COMFY_PROFILE_V4, comfy.KLEIN_COMFY_PROFILE_V6, KLEIN),
        (ideogram.IDEOGRAM46_PROFILE_V2, ideogram.IDEOGRAM46_PROFILE_V4, IDEOGRAM),
    ],
    ids=["forge", "comfy", "comfy-edit", "ideogram"],
)
def test_a_new_version_is_the_old_one_plus_the_sizes(old, new, rule) -> None:
    assert old.size_range is None  # stored work keeps its two sizes
    assert replace(old, version=new.version, size_range=rule) == new
    assert new.geometries[0] == old.geometries[0]  # the default size is the same


def test_new_work_gets_the_versions_with_the_sizes() -> None:
    assert forge.latest_klein_profile() is forge.KLEIN_PROFILE_V3
    assert comfy.LATEST_KLEIN_COMFY_PROFILE is comfy.KLEIN_COMFY_PROFILE_V8
    assert (
        comfy.KLEIN_COMFY_PROFILE_V8.size_range == comfy.KLEIN_COMFY_PROFILE_V5.size_range == KLEIN
    )
    assert comfy.KLEIN_COMFY_EDIT_PROFILE is comfy.KLEIN_COMFY_PROFILE_V6
    assert ideogram.LATEST_IDEOGRAM46_PROFILE is ideogram.IDEOGRAM46_PROFILE_V4
