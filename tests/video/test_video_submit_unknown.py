"""VIDEO-SUBMIT-UNKNOWN: a top-level name no reader knows is refused by name instead of being dropped."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.app.batch_inbox.planning import video_form
from src.app.batch_inbox.schema import CONTINUE_FIELD, VIDEO_FIELD_KEYS, VideoWorkflowIntent
from src.video.video_form_fields import VIDEO_FORM_FIELDS
from tests.helpers.make_video_313 import ANIMATE2_ID, TI2V_ID, make_app, make_image


def _form(controller, workflow_id: str, **extra):
    version = next(
        item["workflow_version"]
        for item in controller.list_workflow_specs()
        if item["workflow_id"] == workflow_id
    )
    return controller.build_default_form_state() | {
        "workflow_id": workflow_id,
        "workflow_version": version,
        "prompt": "turns toward the camera",
        "seed": "7",
        **extra,
    }


def test_an_unknown_name_is_refused_by_name_and_nothing_is_queued(tmp_path: Path) -> None:
    _app, controller, service = make_app(tmp_path)
    source = make_image(tmp_path / "start.png")
    form = _form(controller, TI2V_ID, experimental_opt_in=True, motion_strenght=3)

    with pytest.raises(
        ValueError, match=r"Unknown video setting\(s\): motion_strenght\. Nothing was queued\."
    ):
        controller.submit_video_workflow_job(source_image_path=source, form_data=form)

    assert service.submitted == []


def test_an_engine_control_sent_at_the_top_is_told_where_it_belongs(tmp_path: Path) -> None:
    _app, controller, _service = make_app(tmp_path)
    form = _form(controller, ANIMATE2_ID, experimental_opt_in=True, pose_prompt="waves")

    ok, reason = controller.validate_form_data(form)

    assert not ok
    assert "pose_prompt" in str(reason)
    assert "to be sent inside operator_controls" in str(reason)


def test_the_hint_is_only_for_a_control_of_the_chosen_engine(tmp_path: Path) -> None:
    _app, controller, _service = make_app(tmp_path)

    ok, reason = controller.validate_form_data(
        _form(controller, TI2V_ID, experimental_opt_in=True, pose_prompt="waves")
    )

    assert not ok
    assert "operator_controls" not in str(reason)


def test_every_batch_and_nightly_field_reaches_the_form_under_a_known_name() -> None:
    values = {
        "smooth": True,
        "loras": [{"helper": "x"}],
        "seedvr2": {"enabled": True},
        "mid_anchor_paths": ["a.png"],
    }
    fields = {key: values.get(key, "1") for key in VIDEO_FIELD_KEYS if key != CONTINUE_FIELD}
    # A continuation is built by Continue's own form, never by ``video_form``.

    form = video_form(VideoWorkflowIntent(TI2V_ID, "1.0.0", fields))

    assert set(form) <= VIDEO_FORM_FIELDS, sorted(set(form) - VIDEO_FORM_FIELDS)
