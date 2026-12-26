"""COMPOSE-SCENE-FORM on the phone: Follow a movement with a setting picture queues the still first, carrying the clip.

The composed path of ``test_phone_follow``. No ComfyUI, GPU or network.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.app.phone_control import follow_scene
from src.app.phone_control.follow import FollowHandler
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.prep_worker import PrepWorker
from src.controller.scene_clip_service import (
    SCENE_CLIP_KEY,
    SCENE_INSTRUCTION,
    SCENE_LINES,
    submit_clip,
)
from src.image_backends import comfy_qwen_edit
from src.pipeline.njr_core_v26 import thaw_json
from src.video.motion_alignment_support import OUTCOME_FIELD, OUTCOME_OFF
from tests.app.test_phone_follow import (
    ANIMATE2,
    RUN,
    Env,
    _declared_host,  # noqa: F401 - the fixture
    _digest,
    _movie,
    isolated,  # noqa: F401 - the fixture
    meta,
    needs_ffmpeg,
    stage,
)
from tests.app.test_phone_follow import env as _env  # noqa: F401 - the fixture
from tests.helpers.review_gateway_fakes import validate_def

SETTING_ID = "b" * 32


@pytest.fixture
def env(_env: Env, monkeypatch: pytest.MonkeyPatch) -> Env:  # noqa: F811
    """The PC of ``test_phone_follow`` with the edit's files, and a published picture of a place."""

    monkeypatch.setattr(comfy_qwen_edit, "qwen_edit_files_problem", lambda *_a: None)
    _env.app.extract_reprocess_baseline = lambda _path: {"model": "sdxl"}
    _env.app.sync_queue_state_after_direct_submission = lambda: None
    _env.place = _env.root / RUN / "place.png"
    Image.new("RGB", (640, 512), "green").save(_env.place)
    digest = _digest(_env.place)
    _env.ledger.mark_published(
        SETTING_ID, "1", f"{RUN}/place.png", digest, "image", "published", "2026-12-04T12:00:00Z"
    )
    return _env


def _with(env: Env, **values: Any) -> dict[str, Any]:
    named = {"setting_library_id": SETTING_ID, "setting_sha256": _digest(env.place)}
    return env.settings(**{**named, **values})


def _carried(still: Any) -> dict[str, Any]:
    return thaw_json(still.extra_metadata[SCENE_CLIP_KEY])


@needs_ffmpeg
def test_with_a_setting_the_still_is_queued_and_carries_the_clip(env: Env) -> None:
    summary, answer = env.queue(**_with(env, seed=5))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    assert summary["job_count"] == 1
    assert summary["lines"][1:3] == list(SCENE_LINES)
    assert any("lined up with the new picture" in line for line in summary["lines"])
    assert "Setting picture" in {change["label"] for change in summary["changes"]}
    ((still,),) = env.submitted
    assert still.positive_prompt == SCENE_INSTRUCTION
    assert [Path(path) for path in still.input_image_paths] == [env.image]
    request = _carried(still)
    assert request["form"]["workflow_id"] == ANIMATE2 and request["form"]["seed"] == "5"
    assert request["window"] and OUTCOME_FIELD not in request["form"]


@needs_ffmpeg
def test_the_clip_of_the_still_is_the_clip_the_same_form_makes_from_that_picture(env: Env) -> None:
    """The hand-over, with the real controller: only the start picture and where it came from differ."""

    env.queue(**env.settings(seed=11))
    env.queue(**_with(env, seed=11))
    (plain,), (still,) = env.submitted
    assert SCENE_CLIP_KEY not in plain.extra_metadata

    submit_clip(env.controller, _carried(still), env.image, still.job_id, threading.Event())

    clip = env.submitted[-1][0]
    for key in ("workflow_id", "workflow_version", "frame_count", "seed", "prompt"):
        assert stage(clip)[key] == stage(plain)[key], key
    assert stage(clip)["operator_controls"] == stage(plain)["operator_controls"]
    assert stage(clip)["motion_source_preparation"] == stage(plain)["motion_source_preparation"]
    assert meta(clip)["motion_library_asset"] == meta(plain)["motion_library_asset"]


@needs_ffmpeg
def test_not_lining_up_is_kept_for_the_clip(env: Env) -> None:
    _summary, answer = env.queue(**_with(env, align="none"))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((still,),) = env.submitted
    request = _carried(still)
    assert request["window"] is None
    assert request["form"][OUTCOME_FIELD]["outcome"] == OUTCOME_OFF


@needs_ffmpeg
def test_a_whole_movement_is_planned_again_for_the_still(env: Env) -> None:
    asset = env.import_movement(_movie(env.tmp / "moves" / "long.mp4", frames=240), "Long")

    _summary, answer = env.queue(**_with(env, motion_asset=asset, whole_driver=True, join_blend=4))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((still,),) = env.submitted
    request = _carried(still)
    assert request["window"] is None and request["whole"]["join_blend_frames"] == 4


@needs_ffmpeg
@pytest.mark.parametrize("what", ["gone", "changed", "unusable"])
def test_a_setting_that_cannot_be_used_is_refused_in_words(env: Env, monkeypatch, what) -> None:
    asked = _with(env, align="none")
    if what == "gone":
        asked["settings"]["setting_library_id"] = "c" * 32
    elif what == "changed":
        Image.new("RGB", (640, 512), "red").save(env.place)
    else:
        monkeypatch.setattr(comfy_qwen_edit, "qwen_edit_files_problem", lambda *_a: "No files.")

    _record, outcome = env.ask(**asked)

    assert outcome.outcome == "refused" and env.submitted == []
    result = outcome.receipt["result"]["follow_motion"]
    validate_def(result, "control_result_follow_motion")
    code = {"gone": "setting_missing"}.get(what, f"setting_{what}")
    assert result["code"] == code
    assert str(env.tmp) not in str(outcome.receipt)


@needs_ffmpeg
def test_half_a_setting_or_variations_with_one_are_refused(env: Env) -> None:
    half = _with(env)
    del half["settings"]["setting_sha256"]
    varied = _with(env)
    varied["variants"] = {"key": "align", "values": ["fit", "none"]}

    for asked in (half, varied):
        _record, outcome = env.ask(**asked)
        assert outcome.outcome == "refused", outcome.receipt
    assert env.submitted == []


@pytest.mark.parametrize("problem", [None, "No files."])
def test_the_pc_says_whether_it_takes_a_setting_to_a_gateway_that_knows_it(
    monkeypatch, problem
) -> None:
    monkeypatch.setattr(comfy_qwen_edit, "qwen_edit_files_problem", lambda *_a: problem)
    sources = FollowHandler(PrepWorker()).section_sources(ControlContext())
    [source] = [found for found in sources if found.feature == "follow_setting"]

    [section] = source.build()

    validate_def(dict(section.body), "section_body_follow_setting")
    assert section.name == "follow_setting" and section.body == {"offered": problem is None}
    assert follow_scene.offered() is (problem is None)
