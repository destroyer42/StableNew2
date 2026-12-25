"""``stage_duration_ms`` is the backend call's time in milliseconds, read from a clock that cannot jump."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.pipeline.stages import adetailer, upscale
from tests.pipeline.test_stage_artifact_characterization_ch2 import _pipeline, _run_stage

BACKEND_SECONDS = 2.5


@pytest.mark.parametrize(
    ("stage", "config"),
    [("adetailer", {}), ("upscale", {}), ("upscale", {"upscale_mode": "img2img"})],
    ids=["adetailer", "upscale-extras", "upscale-img2img"],
)
def test_stage_duration_is_the_backend_call_in_milliseconds_on_a_monotonic_clock(
    stage: str, config: dict[str, Any], tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    steady = [100.0]
    wall = [1_000_000.0]

    def take_time(call: Any) -> Any:
        def slow(*args: Any, **kwargs: Any) -> Any:
            steady[0] += BACKEND_SECONDS
            wall[0] -= 3600.0  # the PC's clock is set back while the backend works
            return call(*args, **kwargs)

        return slow

    clock = SimpleNamespace(
        monotonic=lambda: steady[0], perf_counter=lambda: steady[0], time=lambda: wall[0]
    )
    for module in (adetailer, upscale):
        monkeypatch.setattr(module, "time", clock)
    pipeline = _pipeline(monkeypatch)
    for owner, name in (
        (pipeline, "_generate_images"),
        (pipeline, "_generate_images_with_progress"),
        (pipeline.client, "upscale_image"),
    ):
        monkeypatch.setattr(owner, name, take_time(getattr(owner, name)))

    result = _run_stage(pipeline, stage, tmp_path, **config)

    assert result is not None
    assert result["stage_duration_ms"] == 2500
