"""PHONE-AGAIN-RECIPE-REFUSED: a Storyboard take cannot be made again with changes, and the phone is told why."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.pipeline.njr_core_v26 import thaw_json
from src.video import motion_rerun
from tests.app.test_phone_control_clips import Env
from tests.app.test_phone_helpers import DR, K3NK, finished  # noqa: F401  (finished/env fixtures)
from tests.app.test_phone_helpers import _no_rife, env  # noqa: F401


@pytest.fixture
def as_take(monkeypatch):
    """Every finished job reads as a Storyboard take: its video stage carries a ``sequence_metadata`` plan."""

    real = motion_rerun.intent_snapshot

    def take(njr):
        stages = [
            SimpleNamespace(
                stage_type=stage.stage_type,
                extra={**(thaw_json(stage.extra) or {}), "sequence_metadata": {"segments": [{}]}},
            )
            for stage in njr.stage_chain
        ]
        return real(SimpleNamespace(stage_chain=stages))

    monkeypatch.setattr(motion_rerun, "intent_snapshot", take)


def test_again_on_a_take_says_what_it_cannot_do(env: Env, as_take) -> None:
    _parent, clip = finished(env)
    settings = {
        "helper_1": DR,
        "helper_1_high": 0.9,
        "helper_1_low": 0.9,
        "helper_2": K3NK,
        "helper_2_high": 0.6,
        "helper_2_low": 0.6,
    }

    _record, outcome = env.ask("rerun_clip", path=clip, settings=settings)

    assert outcome.outcome == "refused"
    assert outcome.receipt["detail"] == "operation_unsupported"
    hint = outcome.receipt["settings"]["hint"]
    assert "Storyboard" in hint and "Continue" in hint
    assert env.submitted == []
