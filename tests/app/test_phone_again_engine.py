"""PHONE-REDO-ENGINE on the PC: Again with changes on another engine and with other finishing passes."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.app.phone_control import clip_again
from src.app.phone_control.item_settings import HANDLER
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections_engines import engine_catalog, shown_engines
from src.video.motion_rerun import DriverBinding, intent_snapshot
from tests.app.test_phone_control_clips import (  # noqa: F401 - fixtures
    LTX_ID,
    _finished_clip,
    _no_rife,
    env,
    metadata,
    stage,
)
from tests.helpers.review_gateway_fakes import validate_def


def _comparable(njr) -> dict:
    return dict(stage(njr))


def test_the_clips_own_choices_give_the_job_of_today(env) -> None:  # noqa: F811
    parent, clip = _finished_clip(env)
    own = clip_again.finishing_of(intent_snapshot(parent))
    env.queue("rerun_clip", path=clip, settings={"seed": "keep"})
    env.queue(
        "rerun_clip",
        path=clip,
        settings={"seed": "keep", "workflow_id": stage(parent)["workflow_id"], **own},
    )

    (today,), (same,) = env.submitted
    assert _comparable(same) == _comparable(today)


def test_another_engine_keeps_the_frame_count_and_the_lineage(env) -> None:  # noqa: F811
    parent, clip = _finished_clip(env)
    _summary, answer = env.queue("rerun_clip", path=clip, settings={"workflow_id": LTX_ID})

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert stage(job)["workflow_id"] == LTX_ID
    assert job.source.parent_job_id == parent.job_id
    was, now = intent_snapshot(parent), intent_snapshot(job)
    assert now.frame_count == was.frame_count
    assert (now.prompt, now.motion_phrase) == (was.prompt, was.motion_phrase)
    assert any(line.startswith("Engine") for line in metadata(job)["phone_settings_changes"])


def test_smoothing_can_be_turned_off(env) -> None:  # noqa: F811
    _parent, clip = _finished_clip(env)
    _summary, answer = env.queue("rerun_clip", path=clip, settings={"smooth": False})

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert not (stage(job).get("interpolation") or {}).get("enabled")


def test_an_unknown_engine_is_refused(env) -> None:  # noqa: F811
    _parent, clip = _finished_clip(env)
    _record, outcome = env.ask("rerun_clip", path=clip, settings={"workflow_id": "nope"})

    assert outcome.outcome != "applied"


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"end_image_path": "C:/end.png"}, "end picture"),
        ({"driver": DriverBinding("C:/move.mp4", "a" * 64, None)}, "driving video"),
        ({"helper_loras": ({"helper": "x", "high": 1.0, "low": 1.0},)}, "helper LoRAs"),
    ],
)
def test_an_engine_that_cannot_take_the_clips_inputs_says_why(env, change, words) -> None:  # noqa: F811
    parent, _clip = _finished_clip(env)
    snapshot = replace(intent_snapshot(parent), **change)
    engine = next(item for item in engine_catalog().engines if item.workflow_id == LTX_ID)

    why = clip_again.why_not(
        snapshot, SimpleNamespace(backend_defaults={}), engine, snapshot.helper_loras
    )

    assert words in why and engine.label in why


def test_finishing_keeps_the_loop_and_trim(env) -> None:  # noqa: F811
    parent, _clip = _finished_clip(env)
    snapshot = replace(intent_snapshot(parent), finishing={"trim_start": 0.5, "deflicker": True})

    changed = clip_again.with_finishing(snapshot, {"upscale": "relayvsr", "deflicker": False})

    assert changed.finishing == {"trim_start": 0.5, "upscale": True, "upscale_method": "relayvsr"}


def _answer(env, clip, **params):  # noqa: F811
    request = SimpleNamespace(
        settings=(), recipe=None, suggestion="", params={"step": "prepare", **params}
    )
    context = ControlContext(
        app=env.app, host=SimpleNamespace(), output_root=env.root, repository=env.repository
    )
    return HANDLER.compile(context, request, (clip, "d" * 64), lambda: 7).result


@pytest.fixture
def upscale_ready(monkeypatch) -> None:
    """The upscale's ComfyUI files count as installed; the tests' temporary folders have none."""

    monkeypatch.setattr(
        "src.video.video_workflow_njr_builder.configured_upscale_issues", lambda: ()
    )


def test_the_sheet_is_told_the_engines_only_when_it_asks(env, upscale_ready) -> None:  # noqa: F811
    parent, clip = _finished_clip(env, {"upscale": "seedvr2"})

    assert "again" not in _answer(env, clip)
    found = _answer(env, clip, again=True)

    validate_def(found, "control_result_item_settings")
    again = found["again"]
    assert again["engine"] == stage(parent)["workflow_id"]
    assert [row["id"] for row in again["engines"]] == [
        e.key for e in shown_engines(engine_catalog().engines)
    ]
    assert again["finishing"]["upscale"] == "seedvr2"
    rows = {row["id"]: row for row in again["engines"]}
    assert "why" not in rows[LTX_ID]
    assert rows[LTX_ID]["seconds"] == pytest.approx(stage(parent)["frame_count"] / 24, abs=0.06)
    needs_files = rows["wan22_i2v_a14b_4step_v1--1.12.0"]
    assert "Make a clip" in needs_files["why"] and "seconds" not in needs_files


def test_a_clip_with_an_end_picture_says_why_no_other_engine_takes_it(env) -> None:  # noqa: F811
    parent, _clip = _finished_clip(env)
    snapshot = replace(intent_snapshot(parent), end_image_path="C:/end.png")
    catalog = engine_catalog()
    own = catalog.of(snapshot.workflow_id, snapshot.workflow_version)

    rows = clip_again.choices(snapshot, own.spec, catalog.engines)["engines"]

    assert all("end picture" in row["why"] for row in rows if row["id"] != own.key)
    assert not any("why" in row for row in rows if row["id"] == own.key)


def test_upscale_off_on_an_upscaled_clip_is_followed(env, upscale_ready) -> None:  # noqa: F811
    parent, clip = _finished_clip(env, {"upscale": "seedvr2"})
    assert clip_again.finishing_of(intent_snapshot(parent))["upscale"] == "seedvr2"

    _summary, answer = env.queue("rerun_clip", path=clip, settings={"upscale": "off"})

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert clip_again.finishing_of(intent_snapshot(job))["upscale"] == "off"


def test_an_upscaled_clip_is_refused_on_an_engine_that_saves_no_frames(env, upscale_ready) -> None:  # noqa: F811
    _parent, clip = _finished_clip(env, {"upscale": "seedvr2"})
    audio = {"workflow_id": "ltx25_distilled_i2v_audio_v1"}

    _record, refused = env.ask("rerun_clip", path=clip, settings=audio)
    assert refused.outcome == "refused"
    _summary, answer = env.queue("rerun_clip", path=clip, settings={**audio, "upscale": "off"})
    assert answer.outcome == "applied", answer.receipt
