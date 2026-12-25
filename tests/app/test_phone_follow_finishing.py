"""ANIMATE2-FINISH-LEFT: the finishing choices of a clip that follows a movement, from the phone to the job."""
# ruff: noqa: F811 (imported fixtures are used as arguments)

from __future__ import annotations

from typing import Any

import pytest

from src.app.phone_control import follow_finishing
from src.video import video_workflow_njr_builder as builder
from tests.app.test_phone_follow import (  # noqa: F401 - the fixtures are pytest's to find
    Env,
    _declared_host,
    env,
    isolated,
    meta,
    needs_ffmpeg,
    stage,
)

CHOICES: dict[str, Any] = {
    "upscale": "seedvr2",
    "deflicker": True,
    "deflicker_strength": 2.5,
    "smooth_method": "film",
}


@pytest.fixture
def installed(monkeypatch) -> None:
    """The passes' model files are there: what this PC really has is not the test's business."""

    for module in (follow_finishing, builder):
        monkeypatch.setattr(module, "configured_pass_issues", lambda _pass: ())
        monkeypatch.setattr(module, "configured_upscale_issues", lambda: ())


@needs_ffmpeg
def test_the_set_lists_the_pc_finishing_keys_for_the_follow_engine(env: Env) -> None:
    (found,) = env.handler.setting_sets(env.actions._compiler._context)
    keys = {entry["key"] for entry in found["settings"]}

    assert set(follow_finishing.KEYS) <= keys and "smooth" in keys


@needs_ffmpeg
def test_the_chosen_passes_reach_the_job_on_the_version_that_saves_frames(
    env: Env, installed
) -> None:
    summary, answer = env.queue(**env.settings(align="none", **CHOICES))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    finishing = stage(job)["finishing"]
    assert finishing["upscale"] and finishing["deflicker"]["strength"] == 2.5
    assert stage(job)["interpolation"]["method"] == "film"
    assert stage(job)["workflow_version"] == "1.8.0" and meta(job)["experimental_opt_in"] is True
    changed = {row["key"] for row in summary.get("settings", ())}
    assert not changed or {"upscale", "deflicker"} <= changed
    titles = " ".join(warning["title"] for warning in summary["warnings"])
    assert "FILM" in titles and "eflicker" in titles


@needs_ffmpeg
def test_nothing_chosen_builds_the_job_it_built_before(env: Env) -> None:
    _summary, answer = env.queue(**env.settings(align="none"))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    assert "finishing" not in stage(job) and stage(job)["workflow_version"] != "1.8.0"
    assert "method" not in stage(job)["interpolation"]


@needs_ffmpeg
@pytest.mark.parametrize("asked", [{"upscale": "relayvsr"}, {"smooth_method": "film"}])
def test_a_pass_the_pc_cannot_run_is_refused_in_words(env: Env, monkeypatch, asked) -> None:
    monkeypatch.setattr(
        follow_finishing, "configured_pass_issues", lambda _pass: ("the model file is missing",)
    )

    _record, outcome = env.ask(**env.settings(**asked))

    assert outcome.outcome != "applied" and env.submitted == []
    assert "the model file is missing" in outcome.receipt["settings"]["hint"]


@needs_ffmpeg
def test_a_whole_movement_takes_no_upscale(env: Env) -> None:
    spec = env.handler._engine(env.actions._compiler._context).spec

    assert follow_finishing.refusal(spec, {"upscale": "seedvr2"}, whole=True) == (
        follow_finishing.WHOLE
    )
    assert follow_finishing.refusal(spec, {"smooth_method": "film"}, whole=True) == (
        follow_finishing.WHOLE_FILM
    )
    assert follow_finishing.refusal(spec, {}, whole=True) == ""
