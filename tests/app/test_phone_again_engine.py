"""PHONE-REDO-ENGINE on the PC: Again with changes on another engine and with other finishing passes."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.app.phone_control import clip_again
from src.app.phone_control.sections_engines import engine_catalog
from src.video.motion_rerun import DriverBinding, intent_snapshot
from tests.app.test_phone_control_clips import (  # noqa: F401 - fixtures
    LTX_ID,
    _finished_clip,
    _no_rife,
    env,
    metadata,
    stage,
)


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


def test_another_engine_makes_the_same_seconds_with_lineage(env) -> None:  # noqa: F811
    parent, clip = _finished_clip(env)
    _summary, answer = env.queue("rerun_clip", path=clip, settings={"workflow_id": LTX_ID})

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert stage(job)["workflow_id"] == LTX_ID
    assert job.source.parent_job_id == parent.job_id
    was, now = intent_snapshot(parent), intent_snapshot(job)
    assert abs(was.duration_seconds - now.duration_seconds) < 0.6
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
