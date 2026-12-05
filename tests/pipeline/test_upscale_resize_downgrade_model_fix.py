"""MODEL-FIX: the unsafe-upscale resize downgrade lands on Forge's size grid and says what it did.

LIM-ZUP asked for 2.0 of a 1024x1024 picture (2048x2048, 4.19 MP, in the "unsafe" band) and every picture came back
1896x1896: the guard lowered the factor to 1.853, StableNew computed 1897 and Forge rounds each side to a multiple of 8
(``round(1024 * 1.853 / 8) * 8``). The guard is unchanged; the factor now lands on the grid and the record names the change.
"""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from src.pipeline.executor import Pipeline


def _forge_side(side: int, scale: float) -> int:
    """Forge's ``Upscaler.upscale``: ``round(side * scale / 8) * 8``."""

    return round(side * scale / 8) * 8


def _downgrade(width: int, height: int, resize: float = 2.0) -> tuple[dict, dict]:
    pipeline = Pipeline(Mock(), Mock())
    config = {"upscaling_resize": resize, "steps": 9}
    assessment = pipeline._assess_stage_pressure(
        stage_name="upscale",
        width=int(width * resize),
        height=int(height * resize),
        batch_size=1,
        steps=9,
    )
    result = pipeline._maybe_autodowngrade_upscale_for_pressure(
        config=config, orig_width=width, orig_height=height, pressure_assessment=assessment
    )
    return config, result


def test_a_1024_square_at_2x_is_lowered_to_exactly_the_size_forge_delivers() -> None:
    config, result = _downgrade(1024, 1024)

    assert (
        _forge_side(1024, config["upscaling_resize"]) == 1896
    )  # what the LIM-ZUP pictures measured
    assert (
        result["width"] == result["height"] == 1896
    )  # the assessment now names the delivered size, not 1897
    assert result["status"] != "unsafe"
    assert result["megapixels"] <= 3.6


def test_the_downgrade_is_recorded_with_the_stage_assessment() -> None:
    _config, result = _downgrade(1024, 1024)

    note = result["resize_downgrade"]
    assert note["requested_resize"] == 2.0
    assert note["applied_resize"] == pytest.approx(1.8516, abs=1e-4)
    assert note["delivered_size"] == [1896, 1896]
    assert "unsafe" in note["reason"]


@pytest.mark.parametrize(
    ("width", "height"), [(1024, 1536), (832, 1216), (1000, 1250), (1344, 768)]
)
def test_non_square_pictures_stay_inside_the_safe_pixel_budget_on_the_grid(
    width: int, height: int
) -> None:
    config, result = _downgrade(width, height)

    delivered = (
        _forge_side(width, config["upscaling_resize"]),
        _forge_side(height, config["upscaling_resize"]),
    )
    assert delivered == tuple(result["resize_downgrade"]["delivered_size"])
    assert delivered[0] * delivered[1] <= 3_600_000
    assert all(side % 8 == 0 for side in delivered)
    assert 1.0 <= config["upscaling_resize"] < 2.0


def test_a_request_inside_the_safe_band_is_not_touched() -> None:
    config, result = _downgrade(1024, 1024, resize=1.5)

    assert config["upscaling_resize"] == 1.5
    assert "resize_downgrade" not in result
