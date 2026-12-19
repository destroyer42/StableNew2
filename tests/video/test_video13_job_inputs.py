"""VIDEO-13-JOB-INPUTS: RelayVSR detail and Deflicker strength, direction and threshold as job inputs.

No ComfyUI is contacted: these read the graphs the builders write and the checks a job makes. Ranges are the
nodes' own (ComfyUI 0.48.2 ``VSRDecode`` and ``VideoDeflicker``).
"""

from __future__ import annotations

import json

import pytest

from src.video.clip_finishing import ClipFinishError, normalize_finishing
from src.video.comfy_finishing_passes import (
    DEFLICKER_DIRECTION,
    DEFLICKER_STRENGTH,
    DEFLICKER_THRESHOLD,
    RELAYVSR_DETAIL,
    build_deflicker_prompt,
    build_relayvsr_prompt,
    checked_deflicker,
    checked_detail,
)

_DEFLICKER_DEFAULT = {
    "optical_flow": ["3", 0],
    "images": ["2", 0],
    "strength": 1.0,
    "direction": "bidirectional",
    "threshold": 0.1,
}


def _dump(graph: object) -> str:
    return json.dumps(graph, sort_keys=False)


def test_default_graphs_are_byte_identical_to_the_explicit_defaults() -> None:
    assert _dump(build_deflicker_prompt("a.mp4", filename_prefix="p")) == _dump(
        build_deflicker_prompt(
            "a.mp4",
            filename_prefix="p",
            strength=DEFLICKER_STRENGTH,
            direction=DEFLICKER_DIRECTION,
            threshold=DEFLICKER_THRESHOLD,
        )
    )
    assert _dump(build_relayvsr_prompt("a.mp4", seed=3, filename_prefix="p")) == _dump(
        build_relayvsr_prompt("a.mp4", seed=3, filename_prefix="p", detail=RELAYVSR_DETAIL)
    )


def test_the_default_node_inputs_are_what_they_were_before() -> None:
    deflicker = build_deflicker_prompt("a.mp4", filename_prefix="p")["4"]
    assert deflicker["inputs"] == _DEFLICKER_DEFAULT
    decode = build_relayvsr_prompt("a.mp4", seed=3, filename_prefix="p")["7"]
    assert decode["inputs"] == {
        "vae": ["5", 0],
        "samples": ["6", 0],
        "images": ["2", 0],
        "detail": 1.0,
    }


def test_given_values_reach_the_node_inputs() -> None:
    inputs = build_deflicker_prompt(
        "a.mp4", filename_prefix="p", strength=7.5, direction="forward", threshold=0.4
    )["4"]["inputs"]
    assert (inputs["strength"], inputs["direction"], inputs["threshold"]) == (7.5, "forward", 0.4)
    decode = build_relayvsr_prompt("a.mp4", seed=3, filename_prefix="p", detail=0.35)["7"]
    assert decode["inputs"]["detail"] == 0.35


@pytest.mark.parametrize("value", [-0.01, 1.01, float("nan"), "x", True])
def test_detail_out_of_range_is_refused(value) -> None:
    with pytest.raises(ValueError):
        checked_detail(value)


@pytest.mark.parametrize(
    "block",
    [
        {"strength": -1},
        {"strength": 100.1},
        {"threshold": 1.5},
        {"threshold": -0.1},
        {"direction": "backward"},
        {"strength": "abc"},
    ],
)
def test_deflicker_out_of_range_is_refused(block) -> None:
    with pytest.raises(ValueError):
        checked_deflicker(block)


def test_the_range_ends_are_allowed_and_blank_means_default() -> None:
    assert checked_detail("") is None and checked_detail(None) is None
    assert checked_detail(0) == 0.0 and checked_detail(1) == 1.0
    assert checked_deflicker({}) == {}
    assert checked_deflicker({"strength": 100, "threshold": 0, "direction": "Forward"}) == {
        "strength": 100.0,
        "threshold": 0.0,
        "direction": "forward",
    }


def test_the_job_request_carries_the_knobs_only_for_a_pass_that_is_on() -> None:
    request = normalize_finishing(
        {
            "upscale": True,
            "upscale_method": "relayvsr",
            "upscale_detail": "0.5",
            "deflicker": True,
            "deflicker_strength": 3,
            "deflicker_direction": "forward",
        }
    )
    assert request is not None
    assert request.upscale_detail == 0.5
    assert dict(request.deflicker_knobs) == {"strength": 3.0, "direction": "forward"}
    # SeedVR2 has no detail knob and an off deflicker ignores its knobs.
    other = normalize_finishing(
        {"upscale": True, "upscale_detail": 0.5, "deflicker_strength": 3, "loop_mode": "ping_pong"}
    )
    assert other is not None and other.upscale_detail is None and other.deflicker_knobs == ()


def test_the_job_refuses_a_value_outside_the_node_range() -> None:
    with pytest.raises(ClipFinishError):
        normalize_finishing({"upscale": True, "upscale_method": "relayvsr", "upscale_detail": 2})
    with pytest.raises(ClipFinishError):
        normalize_finishing({"deflicker": True, "deflicker_threshold": 5})
