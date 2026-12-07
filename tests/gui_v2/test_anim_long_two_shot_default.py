"""ANIM-LONG: the two-shot option clamps the driven shot's DEFAULT length to the pairing's cap.

The decision is pure (``two_shot_length_decision``); the card tests use the VUX-7 tab with its scripted preparation.
No GPU, Comfy process or model.
"""

from __future__ import annotations

import pytest

from src.gui.view_contracts.video_driver_card_contract import (
    CLAMP_NONE,
    CLAMP_RESTORE,
    CLAMP_TO_CAP,
    two_shot_length_decision,
)
from tests.gui_v2.test_vux7_driver_card import _choose_driver, _tab
from tests.gui_v2.test_vux9f_two_shot_option import _facts_fields

CAP = 81


def _decide(**kwargs):
    base = {
        "enabled": True,
        "cap_frames": CAP,
        "fps": 24,
        "driven_frames": 121,
        "operator_chose_length": False,
        "clamped_by_option": False,
    }
    base.update(kwargs)
    return two_shot_length_decision(**base)


def test_the_default_driven_length_is_clamped_to_the_cap() -> None:
    decision = _decide()
    assert decision.action == CLAMP_TO_CAP and decision.seconds == pytest.approx(81 / 24)
    assert _decide(driven_frames=81).action == CLAMP_NONE
    assert _decide(driven_frames=49).action == CLAMP_NONE
    assert _decide(driven_frames=None).action == CLAMP_NONE
    assert _decide(clamped_by_option=True).action == CLAMP_NONE  # already done: no loop


def test_an_explicit_length_is_never_changed() -> None:
    assert _decide(operator_chose_length=True).action == CLAMP_NONE
    assert _decide(operator_chose_length=True, clamped_by_option=True).action == CLAMP_NONE


def test_turning_it_off_restores_only_what_the_option_set() -> None:
    assert _decide(enabled=False, clamped_by_option=True).action == CLAMP_RESTORE
    assert _decide(enabled=False).action == CLAMP_NONE
    assert _decide(cap_frames=None, clamped_by_option=True).action == CLAMP_RESTORE
    assert _decide(cap_frames=None).action == CLAMP_NONE


@pytest.fixture
def env(tk_root, tmp_path, monkeypatch):
    built = _tab(tk_root, tmp_path, monkeypatch)
    yield built
    built.tab.destroy()


def _long_driver(env, seconds: float = 6.0) -> None:
    env.state.facts = env.state.facts.__class__(**_facts_fields(env.state.facts, seconds))
    _choose_driver(env)


@pytest.mark.gui
def test_the_card_plans_the_default_driven_shot_at_the_cap_and_gives_it_back_when_off(env) -> None:
    tab, option = env.tab, env.card.two_shot
    _long_driver(env)
    assert (
        env.requests[-1]["frame_count"] == 121
    )  # the whole movement, up to the engine's longest clip

    option.toggle.invoke()
    env.runner.drain()

    assert env.requests[-1]["frame_count"] == CAP
    assert option.view.plan is not None and option.view.plan.shots[0].frame_count == CAP
    assert option.view.refusal == ""
    assert str(tab.queue_workflow_button.cget("state")) == "normal"

    option.toggle.invoke()
    env.runner.drain()
    assert env.requests[-1]["frame_count"] == 121
    assert env.tab._driver_host.requested_seconds is None


@pytest.mark.gui
def test_a_length_the_operator_typed_above_the_cap_is_still_refused(env) -> None:
    tab, option = env.tab, env.card.two_shot
    _long_driver(env)
    option.toggle.invoke()
    env.runner.drain()
    assert env.requests[-1]["frame_count"] == CAP

    tab.motion_intent_panel.enter_duration("5")
    env.runner.drain()

    assert env.requests[-1]["frame_count"] == 121
    assert "A driven shot is at most 81 frames" in option.view.refusal
    assert str(tab.queue_workflow_button.cget("state")) == "disabled"
