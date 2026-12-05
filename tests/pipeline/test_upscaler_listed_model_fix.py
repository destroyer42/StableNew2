"""MODEL-FIX: an extras upscale names an upscaler the endpoint lists, or it says so before sending anything.

The product default is "R-ESRGAN 4x+" (A1111's name). The managed Forge lists only the upscalers whose files are installed
and answered the unknown name with an HTTP 500 ``AssertionError`` and no reason (LIM-ZUP).
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image

from src.pipeline.executor import Pipeline

LISTED = [
    {"name": "None"},
    {"name": "Lanczos"},
    {"name": "Nearest"},
    {"name": "4xUltrasharp_4xUltrasharpV10"},
    {"name": "ESRGAN_4x"},
]


def _pipeline(listed) -> tuple[Pipeline, Mock]:
    client = Mock()
    client.get_upscalers.return_value = listed
    return Pipeline(client, Mock()), client


def test_an_unlisted_upscaler_is_named_with_the_listed_ones() -> None:
    pipeline, _client = _pipeline(LISTED)

    reason = pipeline._unavailable_upscaler_reason("R-ESRGAN 4x+")

    assert reason is not None and "R-ESRGAN 4x+" in reason
    assert (
        "Lanczos" in reason and "4xUltrasharp_4xUltrasharpV10" in reason and "ESRGAN_4x" in reason
    )


@pytest.mark.parametrize("name", ["4xUltrasharp_4xUltrasharpV10", "lanczos", " ESRGAN_4x "])
def test_a_listed_upscaler_is_admitted_whatever_its_case(name: str) -> None:
    pipeline, _client = _pipeline(LISTED)

    assert pipeline._unavailable_upscaler_reason(name) is None


@pytest.mark.parametrize("listed", [None, [], "unreadable", [{"other": 1}]])
def test_an_unreadable_or_empty_list_never_blocks(listed) -> None:
    pipeline, _client = _pipeline(listed)

    assert pipeline._unavailable_upscaler_reason("R-ESRGAN 4x+") is None


def test_a_failing_list_read_never_blocks() -> None:
    pipeline, client = _pipeline(LISTED)
    client.get_upscalers.side_effect = RuntimeError("endpoint down")

    assert pipeline._unavailable_upscaler_reason("R-ESRGAN 4x+") is None


def test_the_stage_sends_nothing_and_reports_the_reason(tmp_path: Path) -> None:
    pipeline, client = _pipeline(LISTED)
    source = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "white").save(source)

    result = pipeline.run_upscale_stage(
        source,
        {"upscale_mode": "single", "upscaler": "R-ESRGAN 4x+", "upscaling_resize": 2.0},
        tmp_path,
        "image",
    )

    assert result is None
    client.upscale_image.assert_not_called()
    reason = pipeline.take_no_output_reason()
    assert reason is not None and "R-ESRGAN 4x+" in reason and "Choose one of" in reason
