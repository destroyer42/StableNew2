"""MODEL-FIX: the unsafe-upscale resize downgrade lands on Forge's size grid and says what it did.

LIM-ZUP asked for 2.0 of a 1024x1024 picture (2048x2048, 4.19 MP) and every picture came back 1896x1896: the guard then
counted 3.8 MP as unsafe, lowered the factor to 1.853, StableNew computed 1897 and Forge rounds each side to a multiple of 8
(``round(1024 * 1.853 / 8) * 8``). The factor lands on the grid and the record names the change. UPSCALE-OD (owner:
"allow a true 2048") raised the unsafe band to 4.3 MP and the budget to 2048x2048, so that request is admitted whole.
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


def test_a_1024_square_at_2x_is_admitted_as_a_true_2048_with_no_downgrade() -> None:
    config, result = _downgrade(1024, 1024)

    assert config["upscaling_resize"] == 2.0
    assert _forge_side(1024, config["upscaling_resize"]) == 2048
    assert (result["width"], result["height"]) == (2048, 2048)
    assert result["status"] != "unsafe"
    assert "resize_downgrade" not in result


def test_a_larger_target_is_still_lowered_to_the_2048_pixel_budget_and_recorded() -> None:
    config, result = _downgrade(1024, 1024, resize=3.0)  # 3072x3072, far inside the unsafe band

    assert config["upscaling_resize"] == 2.0
    assert (result["width"], result["height"]) == (2048, 2048)
    assert result["status"] != "unsafe"
    note = result["resize_downgrade"]
    assert note["requested_resize"] == 3.0
    assert note["applied_resize"] == 2.0
    assert note["delivered_size"] == [2048, 2048]
    assert note["safe_target_pixels"] == 2048 * 2048
    assert "unsafe" in note["reason"]


@pytest.mark.parametrize(
    ("width", "height"), [(1024, 1536), (1000, 1250), (1200, 1200), (1344, 1024)]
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
    assert delivered[0] * delivered[1] <= 2048 * 2048
    assert all(side % 8 == 0 for side in delivered)
    assert 1.0 <= config["upscaling_resize"] < 2.0


def test_a_request_inside_the_safe_band_is_not_touched() -> None:
    config, result = _downgrade(1024, 1024, resize=1.5)

    assert config["upscaling_resize"] == 1.5
    assert "resize_downgrade" not in result
