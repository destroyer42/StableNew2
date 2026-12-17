"""ANIM-LONG on the phone: "Follow the whole movement", the join blend and the pose cache in ``follow_motion``.

The composed path of ``test_phone_follow`` (real handler, context and admission, the real Video Workflow controller and
its Motion Library, real FFmpeg on clips of a few KB, a stubbed DWPose detector, a runner that must never be called).  No
Comfy, GPU or network.
"""

from __future__ import annotations

from typing import Any

import pytest

from src.app.phone_control.sections_follow import follow_set
from src.pipeline.njr_core_v26 import thaw_json
from src.video import motion_alignment_preparation
from src.video import pose_cache_default as host_default
from src.video.follow_clip import follow_engine
from src.video.sequence_plan import SequencePlan
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_CONTINUE_ID,
)
from tests.app.test_phone_follow import (
    ANIMATE2,
    Env,
    _movie,
    _nobody,
    isolated,  # noqa: F401 - the fixture
    meta,
    needs_ffmpeg,
    stage,
)
from tests.app.test_phone_follow import env as _env  # noqa: F401 - the fixture

env = _env  # the VUX fixture, under this module's name


@pytest.fixture
def ram_class() -> str:
    return "ram_48gb"  # the pose cache starts off; the 64 GB default has its own tests below


@pytest.fixture(autouse=True)
def _declared_host(monkeypatch, ram_class: str) -> None:
    monkeypatch.setattr(host_default, "declared_ram_class", lambda _file=None: ram_class)


def _long(env: Env) -> str:
    """A 10 s movement (240 frames at 24 fps): two parts."""

    return env.import_movement(_movie(env.tmp / "moves" / "long.mp4", frames=240), "Long")


def _plan(job: Any) -> SequencePlan:
    return SequencePlan.from_dict(thaw_json(stage(job)["sequence_metadata"]))


def _queued(env: Env, **settings: Any) -> Any:
    summary, answer = env.queue(**env.settings(**settings))
    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    return summary, env.submitted[-1][0]


def test_the_settings_offer_the_longer_clip_and_the_cache_for_animate2(isolated) -> None:  # noqa: F811
    from src.controller.video_workflow_controller import VideoWorkflowController

    engine = follow_engine(VideoWorkflowController(app_controller=None))
    assert engine is not None and engine.workflow_id == ANIMATE2

    found = {entry["key"]: entry for entry in follow_set(engine)["settings"]}

    assert found["whole_driver"]["kind"] == "toggle" and found["whole_driver"]["default"] is False
    assert found["join_blend"]["min"] == 0 and found["join_blend"]["max"] == 8
    assert found["join_blend"]["default"] == 0 and found["join_blend"]["group"] == "advanced"
    assert found["pose_cache"]["kind"] == "toggle" and found["pose_cache"]["default"] is False


@needs_ffmpeg
@pytest.mark.parametrize(
    ("align", "frames", "windows"),
    [
        # Not lined up: parts of at most 121 frames.
        ("none", [121, 117], [(0, 121), (120, 237)]),
        # Lined up: the same parts (the aligned preparation takes 121 distinct frames).
        ("fit", [121, 117], [(0, 121), (120, 237)]),
    ],
)
def test_a_long_movement_is_queued_as_one_sequence_job(
    env: Env, align: str, frames: list[int], windows: list[tuple[int, int]]
) -> None:
    asset = _long(env)
    summary, job = _queued(
        env, motion_asset=asset, align=align, whole_driver=True, join_blend=4, seed=7
    )

    assert summary["job_count"] == 1
    parts = len(frames)
    assert any(f"whole movement: 9.9 s in {parts} parts" in line for line in summary["lines"])
    assert any("blend" in line for line in summary["lines"])
    assert len(env.submitted) == 1 and len(env.submitted[0]) == 1
    plan = _plan(job)
    assert [(s.workflow_id, s.workflow_version) for s in plan.segments] == [
        # COMFY-0482-PICKER: the drive is its 0.48.2 copy 1.6.0 and its continuation the copy 1.2.0.
        (ANIMATE2, "1.6.0"),
        *[(WAN_ANIMATE2_CONTINUE_ID, "1.2.0")] * (parts - 1),
    ]
    assert [s.frame_count for s in plan.segments] == frames
    assert [s.seam_blend_frames for s in plan.segments] == [0, *[4] * (parts - 1)]
    assert [s.seed for s in plan.segments] == [7 + n for n in range(parts)]
    assert plan.experimental_opt_in is True and plan.plan_origin["kind"] == "whole_driver"
    # Each part follows its own window of the movement, aligned (or not) for it.
    assert [(s.driver.window_start, s.driver.window_end) for s in plan.segments] == windows
    aligned = ["alignment" in (s.driver.prepared_motion_source or {}) for s in plan.segments]
    assert aligned == [align == "fit"] * parts
    assert len({s.driver.pose_sha256 for s in plan.segments}) == parts


@needs_ffmpeg
def test_a_long_movement_that_cannot_be_lined_up_is_still_queued_and_says_so(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env.detect(monkeypatch, _nobody)
    asset = _long(env)

    summary, job = _queued(env, motion_asset=asset, whole_driver=True)

    assert meta(job)["motion_alignment"]["outcome"] == "failed_fallback"
    assert any("Not lined up" in line for line in summary["lines"])
    segments = _plan(job).segments
    assert len(segments) == 2
    assert ["alignment" in (s.driver.prepared_motion_source or {}) for s in segments] == [False] * 2


@needs_ffmpeg
def test_a_line_up_refused_for_too_many_frames_says_so_without_a_path(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(motion_alignment_preparation, "MAX_UNIQUE_SOURCE_FRAMES", 3)

    summary, job = _queued(env, motion_asset=_long(env), whole_driver=True)

    happened = meta(job)["motion_alignment"]
    assert happened["outcome"] == "failed_fallback"
    assert "too many different frames" in happened["reason"]
    shown = [line for line in summary["lines"] if "Not lined up" in line]
    assert shown and all("too many different frames" in line for line in shown)
    assert all(str(env.tmp) not in line and chr(92) not in line for line in summary["lines"])


@needs_ffmpeg
def test_a_movement_that_fits_one_clip_is_queued_as_an_ordinary_clip(env: Env) -> None:
    _summary, job = _queued(env, align="none", whole_driver=True)

    assert "sequence_metadata" not in stage(job)
    assert stage(job)["workflow_id"] == ANIMATE2 and stage(job)["workflow_version"] == "1.6.0"


@needs_ffmpeg
def test_the_pose_cache_runs_the_cache_version_of_a_single_clip(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary, job = _queued(env, align="none", pose_cache=True)

    assert stage(job)["workflow_version"] == "1.7.0" and "sequence_metadata" not in stage(job)
    assert any("Pose cache" in line for line in summary["lines"])
    assert meta(job)["experimental_opt_in"] is True

    # On a 64 GB PC: nothing sent runs the cache, and an explicit off does not.
    monkeypatch.setattr(host_default, "declared_ram_class", lambda _file=None: "ram_64gb")
    summary, job = _queued(env, align="none")
    assert stage(job)["workflow_version"] == "1.7.0"
    assert any("Pose cache on" in line for line in summary["lines"])

    summary, job = _queued(env, align="none", pose_cache=False)
    assert stage(job)["workflow_version"] == "1.6.0"
    assert not any("Pose cache on" in line for line in summary["lines"])


@needs_ffmpeg
def test_the_pose_cache_reaches_every_part_of_a_long_clip(env: Env) -> None:
    asset = _long(env)
    _summary, job = _queued(
        env, motion_asset=asset, align="none", whole_driver=True, pose_cache=True
    )

    assert [s.workflow_version for s in _plan(job).segments] == ["1.7.0", "1.3.0"]
    assert _plan(job).plan_origin["pose_cache"] is True


@needs_ffmpeg
@pytest.mark.parametrize(
    "settings",
    [
        {"join_blend": 4},  # a blend belongs to the whole-movement clip
        {"whole_driver": True, "duration_seconds": 3},  # the whole movement sets its own length
    ],
)
def test_what_the_longer_clip_does_not_take_is_refused(env: Env, settings: dict[str, Any]) -> None:
    _record, outcome = env.ask(**env.settings(align="none", **settings))

    assert outcome.outcome == "refused", outcome.receipt
    assert env.submitted == []


@needs_ffmpeg
def test_the_whole_movement_is_one_job_not_a_group_of_arms(env: Env) -> None:
    _record, outcome = env.ask(
        **env.settings(align="none", whole_driver=True),
        variants={"key": "align", "values": ["fit", "none"]},
    )

    assert outcome.outcome == "refused", outcome.receipt
    assert env.submitted == []


@needs_ffmpeg
def test_a_blend_above_the_bound_is_clamped_and_said(env: Env) -> None:
    _record, outcome = env.ask(**env.settings(align="none", whole_driver=True, join_blend=9))

    assert outcome.outcome == "applied", outcome.receipt
    changes = {entry["key"]: entry for entry in outcome.receipt["action_summary"]["changes"]}
    assert changes["join_blend"]["note"] == "clamped"


@pytest.mark.parametrize("ram_class", ["ram_64gb"])
def test_on_a_64gb_pc_the_phone_offers_the_cache_on(isolated) -> None:  # noqa: F811
    from src.controller.video_workflow_controller import VideoWorkflowController

    engine = follow_engine(VideoWorkflowController(app_controller=None))
    assert engine is not None
    found = {entry["key"]: entry for entry in follow_set(engine)["settings"]}

    assert found["pose_cache"]["default"] is True
