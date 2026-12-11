"""PHONE-HELPER-GLOBALS: "none" for helper LoRAs on a Continue means none.

An explicit empty choice used to reach the submission as ``None`` (``helpers or None``), and the form was then seeded
from the Storyboard root's settings, so a root that carried helpers brought them back. A clip's own empty record had
the same effect. The real builder, registry and tree store over the PR-VID-STORY-380 fakes; no GPU, Comfy or network.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from src.app.phone_control.continue_sets import ContinueAsk
from src.controller.continue_clip import branch_take, continue_clip, inspect_continuation
from src.video.wan_helper_loras import HELPER_LORAS_KEY
from tests.controller.test_cont_1_continue_keeps_identity import (
    HELPERS,
    _compile,
    _desktop,
    _setup,
    _source_form,
    _stage,
)
from tests.helpers.storyboard_380 import finish_take

ROOT_HELPERS = ({"helper": "dr34ml4y-i2v-v2", "high": 1.0, "low": 1.0},)


def _root_carries_helpers(env: Any) -> None:
    """Make every loaded Storyboard root hold helper LoRAs in its settings, as an older or edited file may."""

    real = env.service.store.load

    def load(storyboard_id: str) -> Any:
        tree = real(storyboard_id)
        settings = (*tree.root.settings, (HELPER_LORAS_KEY, ROOT_HELPERS))
        return replace(tree, root=replace(tree.root, settings=settings))

    env.service.store.load = load


def _helpers(njr: Any) -> Any:
    return _stage(njr).get(HELPER_LORAS_KEY)


@pytest.mark.parametrize("empty", [[], ()])
def test_an_explicit_none_beats_a_root_that_carries_helpers(tmp_path: Path, empty: Any) -> None:
    env = _setup(tmp_path)
    _root_carries_helpers(env)

    njr = _desktop(env, env.job_id, "sits down", helper_loras=empty)

    assert not _helpers(njr)


def test_the_phone_none_beats_a_root_that_carries_helpers(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    _root_carries_helpers(env)

    compiled = _compile(env, env.job_id, "sits down", ask=ContinueAsk(helpers=[]))
    assert compiled.build is not None
    compiled.build(env.admit)

    assert not _helpers(env.queued[-1])
    assert any("Helpers: none" in line for line in compiled.lines)


def test_a_clip_with_no_helpers_gets_none_even_when_the_root_carries_some(tmp_path: Path) -> None:
    form = _source_form()
    del form[HELPER_LORAS_KEY]
    env = _setup(tmp_path, form)
    _root_carries_helpers(env)

    njr = _desktop(env, env.job_id, "sits down")

    assert not _helpers(njr)


def test_a_branch_of_a_clip_with_no_helpers_gets_none(tmp_path: Path) -> None:
    form = _source_form()
    del form[HELPER_LORAS_KEY]
    env = _setup(tmp_path, form)
    first = _desktop(env, env.job_id, "sits down")
    finish_take(env.repository, tmp_path, first.job_id)
    _root_carries_helpers(env)

    clip = inspect_continuation(env.service, first.job_id)
    result = branch_take(env.service, clip, motion_phrase="stands up", admit=env.admit)

    assert result.job_ids
    assert not _helpers(env.queued[-1])


def test_a_chosen_helper_set_still_replaces_the_clips_own(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    _root_carries_helpers(env)
    other = [{"helper": "dr34ml4y-i2v-v2", "high": 0.5, "low": 0.3}]

    njr = _desktop(env, env.job_id, "sits down", helper_loras=other)

    assert [(s["high"], s["low"]) for s in _helpers(njr)] == [(0.5, 0.3)]
    assert HELPERS != other  # the clip's own were 0.6/0.4


def test_continue_clip_keeps_the_clips_own_when_nothing_is_said(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    _root_carries_helpers(env)
    clip = inspect_continuation(env.service, env.job_id)

    continue_clip(env.service, clip, prompt=clip.prompt, motion_phrase="sits down", admit=env.admit)

    assert [(s["high"], s["low"]) for s in _helpers(env.queued[-1])] == [(0.6, 0.4)]
