"""ANIM-LONG: the pure whole-driver planner -- the even split, the driver windows, the cap, the join blend and the
per-segment preparation requests.  No GPU, runtime or network; nothing is read from disk.
"""

from __future__ import annotations

import pytest

from src.video.motion_intent import LengthPolicy
from src.video.whole_driver_plan import (
    MAX_JOIN_BLEND_FRAMES,
    WHOLE_DRIVER_MAX_FRAMES,
    WholeDriverRefused,
    driver_frames_at_rate,
    plan_whole_driver,
    segment_driver_requests,
    split_units,
)

POLICY = LengthPolicy(minimum=17, maximum=121, step=4, offset=1, fps=24, default=81)
FIRST = ("first_wf", "1.0.0")
LATER = ("later_wf", "2.0.0")


def _plan(frames: int, **kwargs):
    return plan_whole_driver(frames, POLICY, first=FIRST, continuation=LATER, **kwargs)


def test_split_units_is_even_and_front_loads_the_extra_step() -> None:
    assert split_units(30, 30) == [30]
    assert split_units(31, 30) == [16, 15]
    assert split_units(120, 30) == [30, 30, 30, 30]
    assert split_units(61, 30) == [21, 20, 20]
    assert sum(split_units(97, 30)) == 97


def test_a_short_driver_is_one_clip() -> None:
    plan = _plan(97)
    assert plan.single_clip
    assert [s.frame_count for s in plan.segments] == [97]
    assert plan.total_frames == 97
    assert plan.advisory == ""


def test_the_driver_is_followed_once_in_order_with_overlap_one() -> None:
    plan = _plan(241)
    frames = [s.frame_count for s in plan.segments]
    assert frames == [121, 121]
    assert (121 - 1) + (121 - 1) + 1 == plan.total_frames == 241
    first, second = plan.segments
    assert (first.window_start, first.window_end) == (0, 121)
    # the carried frame is conditioned on the last driver frame of the window before it
    assert (second.window_start, second.window_end) == (120, 241)
    assert (first.overlap_frames, second.overlap_frames) == (0, 1)
    assert first.output_start == 0 and first.output_frames == 121
    assert second.output_start == 121 and second.output_frames == 120
    assert plan.advisory


def test_every_planned_length_is_4n_plus_1_and_legal() -> None:
    for driver in range(17, 490):
        plan = _plan(driver)
        for segment in plan.segments:
            assert segment.frame_count in POLICY.legal()
        assert plan.total_frames <= min(driver, WHOLE_DRIVER_MAX_FRAMES)
        assert (plan.total_frames - 1) % 4 == 0
        assert plan.total_frames > min(driver, WHOLE_DRIVER_MAX_FRAMES) - 4
        # no gap and no repeat in the output timeline
        cursor = 0
        for segment in plan.segments:
            assert segment.output_start == cursor
            cursor += segment.output_frames
        assert cursor == plan.total_frames


def test_segments_are_split_evenly() -> None:
    plan = _plan(300)
    counts = [s.frame_count for s in plan.segments]
    assert len(counts) == 3
    assert max(counts) - min(counts) <= 4


def test_the_cap_is_four_full_segments_and_the_rest_is_noted() -> None:
    plan = _plan(600)
    assert plan.total_frames == WHOLE_DRIVER_MAX_FRAMES == 481
    assert [s.frame_count for s in plan.segments] == [121, 121, 121, 121]
    assert plan.unused_driver_frames == 119
    assert any("not used" in note for note in plan.notes)
    assert plan.timeline()[0].startswith("0.0-")


def test_a_driver_shorter_than_a_clip_is_refused() -> None:
    with pytest.raises(WholeDriverRefused) as raised:
        _plan(10)
    assert raised.value.code == "too_short"
    with pytest.raises(WholeDriverRefused) as none:
        _plan(0)
    assert none.value.code == "driver"


def test_the_engine_must_generate_4n_plus_1() -> None:
    odd = LengthPolicy(minimum=16, maximum=120, step=4, offset=0, fps=24, default=80)
    with pytest.raises(WholeDriverRefused) as raised:
        plan_whole_driver(200, odd, first=FIRST, continuation=LATER)
    assert raised.value.code == "request"


def test_the_join_blend_is_per_later_segment_and_bounded() -> None:
    plan = _plan(241, join_blend_frames=4)
    assert [s.blend_frames for s in plan.segments] == [0, 4]
    assert plan.join_blend_frames == 4
    assert [s.blend_frames for s in _plan(241).segments] == [0, 0]
    for bad in (-1, MAX_JOIN_BLEND_FRAMES + 1, 2.5, True):
        with pytest.raises(WholeDriverRefused) as raised:
            _plan(241, join_blend_frames=bad)
        assert raised.value.code == "blend"


def test_the_first_and_later_workflows_and_the_cache_flag_are_carried() -> None:
    plan = _plan(241, cache=True)
    assert plan.cache is True
    assert [(s.workflow_id, s.workflow_version) for s in plan.segments] == [FIRST, LATER]


def test_driver_frames_at_rate() -> None:
    assert driver_frames_at_rate(240, 24.0, fps=24) == 240
    assert driver_frames_at_rate(300, 30.0, fps=24) == 240
    assert driver_frames_at_rate(300, 30.0, fps=24, start_s=2.0) == 192
    assert driver_frames_at_rate(300, 30.0, fps=24, end_s=5.0) == 120
    assert driver_frames_at_rate(300, 30.0, fps=24, convert=False) == 300
    assert driver_frames_at_rate(300, 30.0, fps=24, convert=False, start_s=1.0, end_s=4.0) == 90
    assert driver_frames_at_rate(None, 30.0, fps=24) is None
    assert driver_frames_at_rate(100, None, fps=24) is None
    assert driver_frames_at_rate(100, 0, fps=24) is None


def test_segment_driver_requests_in_frames_and_in_seconds() -> None:
    plan = _plan(241)
    base = {
        "cover": (480, 832),
        "start": 99,
        "end": 5,
        "unit": "seconds",
        "driver_length_mode": "x",
    }
    frames = segment_driver_requests(plan, base, start=10)
    assert frames[0]["start"] == 10 and frames[0]["end"] == 131
    assert frames[1]["start"] == 130 and frames[1]["end"] == 251
    assert all(r["unit"] == "frames" and r["fps_conversion"] == "none" for r in frames.values())
    assert all(r["cover"] == (480, 832) and "driver_length_mode" not in r for r in frames.values())

    seconds = segment_driver_requests(plan, base, start=1.0, convert=True)
    assert seconds[0]["start"] == 1.0 and seconds[0]["unit"] == "seconds"
    assert seconds[1]["start"] == pytest.approx(1.0 + 120 / 24)
    assert all(
        r["fps_conversion"] == "workflow_rate" and r["end"] is None for r in seconds.values()
    )
