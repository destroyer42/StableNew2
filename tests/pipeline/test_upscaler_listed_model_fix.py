"""MODEL-FIX: an extras upscale names an upscaler the endpoint lists, or it says so before sending anything.

The product default is "4xUltrasharp_4xUltrasharpV10"; "R-ESRGAN 4x+" is A1111's name. The managed Forge lists only the upscalers whose files are installed
and answered the unknown name with an HTTP 500 ``AssertionError`` and no reason (LIM-ZUP).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

from src.api.client import SDWebUIClient, WebUIPayloadValidationError
from src.pipeline.executor import Pipeline

LISTED = [
    {"name": "None"},
    {"name": "Lanczos"},
    {"name": "Nearest"},
    {"name": "4xUltrasharp_4xUltrasharpV10"},
    {"name": "ESRGAN_4x"},
]


def _client(monkeypatch: pytest.MonkeyPatch, listed: Any) -> SDWebUIClient:
    client = SDWebUIClient()
    monkeypatch.setattr(client, "get_upscalers", lambda: listed)
    return client


def test_an_unlisted_upscaler_is_named_with_the_listed_ones(monkeypatch) -> None:
    reason = _client(monkeypatch, LISTED)._unavailable_upscaler_reason("R-ESRGAN 4x+")

    assert reason is not None and "R-ESRGAN 4x+" in reason
    assert (
        "Lanczos" in reason and "4xUltrasharp_4xUltrasharpV10" in reason and "ESRGAN_4x" in reason
    )


@pytest.mark.parametrize("name", ["4xUltrasharp_4xUltrasharpV10", "lanczos", " ESRGAN_4x "])
def test_a_listed_upscaler_is_admitted_whatever_its_case(monkeypatch, name: str) -> None:
    assert _client(monkeypatch, LISTED)._unavailable_upscaler_reason(name) is None


@pytest.mark.parametrize("listed", [None, [], "unreadable", [{"other": 1}]])
def test_an_unreadable_or_empty_list_never_blocks(monkeypatch, listed) -> None:
    assert _client(monkeypatch, listed)._unavailable_upscaler_reason("R-ESRGAN 4x+") is None


def test_a_failing_list_read_never_blocks(monkeypatch) -> None:
    client = SDWebUIClient()

    def boom() -> list[dict[str, Any]]:
        raise RuntimeError("endpoint down")

    monkeypatch.setattr(client, "get_upscalers", boom)

    assert client._unavailable_upscaler_reason("R-ESRGAN 4x+") is None


def test_the_client_refuses_before_sending_when_asked_to_raise(monkeypatch) -> None:
    client = _client(monkeypatch, LISTED)
    sent = Mock()
    monkeypatch.setattr(client, "_request_context", sent)

    with pytest.raises(WebUIPayloadValidationError, match="Choose one of"):
        client.upscale_image("aGk=", "R-ESRGAN 4x+", 2.0, raise_on_error=True)

    sent.assert_not_called()


def test_the_stage_reports_the_reason_and_produces_no_image(monkeypatch, tmp_path: Path) -> None:
    client = Mock()
    client.upscale_image.side_effect = WebUIPayloadValidationError(
        "The upscaler 'R-ESRGAN 4x+' is not installed on this Forge, so nothing was sent. Choose one of: Lanczos."
    )
    pipeline = Pipeline(client, Mock())
    source = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "white").save(source)

    result = pipeline.run_upscale_stage(
        source,
        {"upscale_mode": "single", "upscaler": "R-ESRGAN 4x+", "upscaling_resize": 2.0},
        tmp_path,
        "image",
    )

    assert result is None
    reason = pipeline.take_no_output_reason()
    assert reason is not None and "R-ESRGAN 4x+" in reason and "Choose one of" in reason
