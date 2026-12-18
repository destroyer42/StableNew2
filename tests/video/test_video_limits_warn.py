"""VIDEO-LIMITS-WARN: four limits carried into newer versions warn instead of refusing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.pipeline.policy_warnings import SURFACE_PHONE, accepted_warning_records
from src.video.video_workflow_njr_builder import WARNING_SURFACE_FIELD, VideoWorkflowNjrBuilder
from src.video.workflow_frame_count import frame_count_advisory, frame_count_projection
from src.video.workflow_registry import build_default_workflow_registry, latest_spec_per_workflow
from src.video.workflow_warnings import (
    CODE_VIDEO_LENGTH_NOT_RUN,
    CODE_VIDEO_SIZE_NOT_RUN,
    length_not_run_warning,
    source_size_warning,
    source_size_warning_for_path,
)
from tests.video.test_lim_video_sizes import _form, _png, _stage, builder  # noqa: F401

REGISTRY = build_default_workflow_registry()
TI2V = "wan22_ti2v_5b_i2v_v1"
ANIMATE = "wan_animate2_prompt_i2v_v1"
CANNY = "wan22_fun_control_5b_canny_i2v_v1"
A14B = "wan22_i2v_a14b_4step_v1"
#: (workflow id, the version with the refusal, the version that warns, the size a square picture now gets)
MOVED = [
    (TI2V, "1.7.0", "1.8.0", (640, 640)),
    (ANIMATE, "1.4.0", "1.5.0", (624, 624)),
    (CANNY, "1.2.0", "1.3.0", (640, 640)),
    (A14B, "1.8.0", "1.9.0", (624, 624)),
    # VIDEO-LIMITS-A14B-OLD: the three-pass 1.6.0 and the 260412 4-step 1.7.0
    (A14B, "1.6.0", "1.13.0", (624, 624)),
    (A14B, "1.7.0", "1.14.0", (624, 624)),
]


def _spec(workflow_id: str, version: str) -> Any:
    return REGISTRY.get(workflow_id, version, allow_experimental=True)


@pytest.mark.parametrize(("workflow_id", "old", "new", "square"), MOVED)
def test_a_new_size_warns_and_the_old_version_is_as_it_was(workflow_id, old, new, square) -> None:
    before, after = _spec(workflow_id, old), _spec(workflow_id, new)
    assert "aspect_targets" not in before.backend_defaults["source_preparation"]
    assert source_size_warning(before, 1024, 1024) is None

    warning = source_size_warning(after, 1024, 1024)
    assert warning is not None and warning.code == CODE_VIDEO_SIZE_NOT_RUN
    assert f"{square[0]}x{square[1]}" in warning.title
    assert "offered 480x832, 832x480 only until now" in warning.why
    assert "have been run" not in warning.why  # several of these were never run at any size
    assert "runs it anyway" in warning.fix
    assert source_size_warning(after, 720, 1280) is None
    assert source_size_warning(after, 1920, 1080) is None

    assert after.backend_defaults["prompt_template"] == before.backend_defaults["prompt_template"]
    assert after.input_bindings == before.input_bindings
    assert after.dependency_specs == before.dependency_specs


@pytest.mark.parametrize("workflow_id", [TI2V, CANNY])
def test_the_5b_sizes_stay_on_the_engines_32_step(workflow_id) -> None:
    version = "1.8.0" if workflow_id == TI2V else "1.3.0"
    for size in _spec(workflow_id, version).backend_defaults["source_preparation"][
        "aspect_targets"
    ]:
        assert size["width"] % 32 == 0 and size["height"] % 32 == 0


@pytest.mark.parametrize(
    ("workflow_id", "old", "new", "past"),
    [
        (CANNY, "1.2.0", "1.3.0", 49),
        (A14B, "1.8.0", "1.9.0", 121),
        (A14B, "1.6.0", "1.13.0", 121),
        (A14B, "1.7.0", "1.14.0", 121),
    ],
)
def test_a_longer_clip_is_offered_with_the_same_words_as_the_form(
    workflow_id, old, new, past
) -> None:
    before = frame_count_projection(_spec(workflow_id, old))
    after = frame_count_projection(_spec(workflow_id, new))
    assert before["choices"][-1]["frames"] == past
    assert after["choices"][-1]["frames"] == 241
    assert after["preset_maximum"] == past  # a motion preset still stops where it did
    assert after["default"] == before["default"]

    assert length_not_run_warning(_spec(workflow_id, new), past) is None
    warning = length_not_run_warning(_spec(workflow_id, new), past + 4)
    assert warning is not None and warning.code == CODE_VIDEO_LENGTH_NOT_RUN
    # The PC form and the phone read this advisory from the same projection.
    assert warning.why == frame_count_advisory(after, past + 4)


@pytest.mark.parametrize(
    ("workflow_id", "old", "new", "square"), [m for m in MOVED if m[0] != CANNY]
)
@pytest.mark.parametrize("surface", ["desktop", SURFACE_PHONE])
def test_the_job_is_admitted_with_the_warning_on_both_surfaces(
    builder: VideoWorkflowNjrBuilder,  # noqa: F811
    tmp_path: Path,
    workflow_id,
    old,
    new,
    square,
    surface,
) -> None:
    start = _png(tmp_path / "start.png", (1024, 1024))
    frames = 125 if workflow_id == A14B else 49
    form = _form((workflow_id, new), frame_count=frames, **{WARNING_SURFACE_FIELD: surface})

    built = builder.build_job(form, builder.freeze_inputs(start, form))

    assert built.source_preparation["target_dimensions"] == {
        "width": square[0],
        "height": square[1],
    }
    stage = _stage(built.njr)
    assert stage["frame_count"] == frames and stage["workflow_version"] == new
    records = accepted_warning_records(built.njr.extra_metadata)
    codes = {item["code"] for item in records}
    assert CODE_VIDEO_SIZE_NOT_RUN in codes
    assert (CODE_VIDEO_LENGTH_NOT_RUN in codes) == (workflow_id == A14B)
    expected = source_size_warning_for_path(
        _spec(workflow_id, new).backend_defaults["source_preparation"],
        f"{workflow_id}@{new}",
        start,
    )
    size_record = next(item for item in records if item["code"] == CODE_VIDEO_SIZE_NOT_RUN)
    assert expected is not None and size_record["why"] == expected.why


def test_no_picker_or_default_version_moved() -> None:
    latest = {
        s.workflow_id: s.workflow_version
        for s in latest_spec_per_workflow(REGISTRY.list_offerable_specs("comfy"))
    }
    # COMFY-0482-PICKER: the 0.48.2 copies are the picker's versions (TI2V 1.7.0, prompt 1.4.0, A14B 1.5.0); the canny
    # one has no run copy and keeps 1.1.0. None of the new LIMITS-WARN versions moved a default.
    assert (latest[TI2V], latest[ANIMATE], latest[CANNY], latest[A14B]) == (
        "1.7.0",
        "1.4.0",
        "1.1.0",
        "1.5.0",
    )
    for workflow_id, _old, new, _square in MOVED:
        assert _spec(workflow_id, new).backend_defaults.get("make_video_default") is not True
