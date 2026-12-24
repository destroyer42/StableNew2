"""REDO-FINISHING-KNOBS: a clip made again keeps its finishing numbers."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app.phone_control import clip_again
from src.app.phone_control.item_settings import HANDLER
from src.app.phone_control.plan import ControlContext
from src.video.motion_rerun import intent_snapshot, rerun_form_state
from tests.app.test_phone_control_clips import (  # noqa: F401 - fixtures
    LTX_ID,
    _finished_clip,
    _no_rife,
    env,
    stage,
)
from tests.helpers.review_gateway_fakes import validate_def

ENGINE_JS = (
    Path(__file__).resolve().parents[2]
    / "services/review_gateway/review_gateway/static/features/clips/again_engine.js"
)
NO_HELPERS = {"workflow_id": LTX_ID, "helper_1": "none"}

KNOBS = {
    "upscale": "relayvsr",
    "upscale_detail": 0.4,
    "deflicker": True,
    "deflicker_strength": 0.0,
    "deflicker_threshold": 0.25,
    "deflicker_direction": "forward",
}


@pytest.fixture(autouse=True)
def passes_ready(monkeypatch) -> None:
    """The passes' ComfyUI files count as installed; the tests' temporary folders have none."""

    monkeypatch.setattr(
        "src.video.video_workflow_njr_builder.configured_pass_issues", lambda _pass: ()
    )


def test_again_keeps_the_finishing_numbers(env) -> None:  # noqa: F811
    parent, clip = _finished_clip(env, KNOBS)

    _summary, answer = env.queue("rerun_clip", path=clip, settings={"seed": "keep"})

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert stage(job)["finishing"] == stage(parent)["finishing"]
    assert stage(job)["finishing"]["upscale"]["detail"] == 0.4
    deflicker = stage(job)["finishing"]["deflicker"]
    assert (deflicker["strength"], deflicker["threshold"]) == (0.0, 0.25)
    assert deflicker["direction"] == "forward"


def test_the_sheet_and_the_desktop_re_run_form_state_the_numbers(env) -> None:  # noqa: F811
    parent, _clip = _finished_clip(env, KNOBS)
    snapshot = intent_snapshot(parent)

    own = clip_again.finishing_of(snapshot)
    form = rerun_form_state(snapshot)["finishing"]

    for key, value in KNOBS.items():
        if key not in ("upscale", "deflicker"):
            assert own[key] == value == form[key]


def test_a_clip_without_numbers_gains_none(env) -> None:  # noqa: F811
    parent, clip = _finished_clip(env, {"upscale": "relayvsr", "deflicker": True})

    env.queue("rerun_clip", path=clip, settings={"seed": "keep"})

    ((job,),) = env.submitted
    assert stage(job)["finishing"] == stage(parent)["finishing"]
    assert set(intent_snapshot(job).finishing) == {"upscale", "upscale_method", "deflicker"}


def test_the_sheet_is_told_the_numbers(env) -> None:  # noqa: F811
    _parent, clip = _finished_clip(env, KNOBS)
    request = SimpleNamespace(
        settings=(), recipe=None, suggestion="", params={"step": "prepare", "again": True}
    )
    context = ControlContext(
        app=env.app, host=SimpleNamespace(), output_root=env.root, repository=env.repository
    )

    found = HANDLER.compile(context, request, (clip, "d" * 64), lambda: 7).result

    validate_def(found, "control_result_item_settings")
    assert found["again"]["finishing"]["upscale_detail"] == 0.4
    assert found["again"]["finishing"]["deflicker_strength"] == 0.0


def test_helper_loras_leave_for_another_engine_only_when_the_phone_says_so(env) -> None:  # noqa: F811
    parent, clip = _finished_clip(env, {"helper_1": "dr34ml4y-i2v-v2"})
    assert stage(parent)["helper_loras"]

    _record, refused = env.ask("rerun_clip", path=clip, settings={"workflow_id": LTX_ID})
    assert refused.outcome == "refused"
    _summary, answer = env.queue("rerun_clip", path=clip, settings=NO_HELPERS)

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert stage(job)["workflow_id"] == LTX_ID and not stage(job).get("helper_loras")


def test_the_page_knows_the_pcs_words_for_an_engine_without_helpers() -> None:
    template = clip_again.HELPERS.replace("{label}", "${label}")

    assert f"helpersWhy = (label) => `{template}`;" in ENGINE_JS.read_text(encoding="utf-8")
