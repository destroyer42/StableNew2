"""PHONE-AGAIN-TAKES-3: the desktop's Re-run with tweaks on a Storyboard take, and its compare window with the owner's
four choices.  Real Storyboard service (the ``test_phone_storyboards`` environment); the tweak dialog is a stand-in that
records what it was given.  No GPU, Comfy, FFmpeg or network.
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.continue_clip import inspect_continuation
from src.controller.take_again import (
    TakeAgainRefused,
    pending_remakes,
    settle_takes,
)
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.views.storyboard_compare_window_v2 import REMAKE_CHOICES, StoryboardCompareWindowV2
from src.gui.views.video_workflow_take_again_v2 import (
    TakeAgainDialog,
    TakeAgainHost,
    dialog_values,
)
from tests.app.test_phone_storyboards import _env, _finished_take


def _inline() -> BackgroundWorkRunner:
    return BackgroundWorkRunner(spawn=lambda _name, target: target(), dispatch=lambda fn: fn())


class _Dialog:
    """The tweak dialog's stand-in: it keeps what the host gave it, the test presses OK."""

    def __init__(self, _parent: Any, *, clip: Any, take_motion: bool, on_ok: Any) -> None:
        self.clip, self.take_motion, self.on_ok = clip, take_motion, on_ok
        self.destroyed = False

    def destroy(self) -> None:
        self.destroyed = True


class _Host:
    def __init__(self, env: Any) -> None:
        self.dialogs: list[_Dialog] = []
        self.refused: list[str] = []
        self.queued: list[Any] = []
        self.fallback: list[str] = []

        def ask(parent: Any, **kwargs: Any) -> _Dialog:
            dialog = _Dialog(parent, **kwargs)
            self.dialogs.append(dialog)
            return dialog

        self.host = TakeAgainHost(
            SimpleNamespace(winfo_exists=lambda: True),
            service=lambda: env.service,
            on_queued=self.queued.append,
            on_refused=self.refused.append,
            on_status=lambda _text: None,
            ask=ask,
            runner=_inline(),
        )


def test_the_tweak_dialog_opens_for_a_take_and_does_not_refuse_it(tmp_path: Path) -> None:
    env = _env(tmp_path)
    job = _finished_take(env)
    pc = _Host(env)

    pc.host.open(job, pc.fallback.append)

    assert len(pc.dialogs) == 1 and pc.fallback == [] and pc.refused == []
    assert pc.dialogs[0].clip.job_id == job


def test_a_single_clip_that_is_no_take_goes_to_the_single_clip_rerun(tmp_path: Path) -> None:
    env = _env(tmp_path)  # the source job is a root clip, no take
    pc = _Host(env)

    pc.host.open(env.job_id, pc.fallback.append)

    assert pc.fallback == [env.job_id] and pc.dialogs == [] and pc.refused == []


def test_ok_queues_one_more_take_of_the_same_shot_and_pairs_it(tmp_path: Path) -> None:
    env = _env(tmp_path)
    job = _finished_take(env)
    ((storyboard_id, _t, _u),) = env.store.list_trees()
    (original,) = env.store.load(storyboard_id).takes
    pc = _Host(env)
    pc.host.open(job, pc.fallback.append)
    dialog = pc.dialogs[0]

    dialog.on_ok(
        {"prompt": "a calm harbour", "motion": "", "negative": "", "seconds": "", "seed": "7"}
    )

    assert pc.refused == [] and len(pc.queued) == 1
    takes = env.store.load(storyboard_id).takes
    assert len(takes) == 2 and takes[0] == original
    remade = takes[1]
    assert (remade.parent_id, remade.handoff_index) == (original.parent_id, original.handoff_index)
    assert "a calm harbour" in remade.prompt and remade.seed_intent == "7"
    assert pending_remakes(storyboard_id)[-1] == (original.take_id, remade.take_id)
    assert dialog.destroyed


def test_unchanged_words_remake_the_take_as_it_was(tmp_path: Path) -> None:
    env = _env(tmp_path)
    job = _finished_take(env)
    clip = inspect_continuation(env.service, job)
    entered = {
        "prompt": clip.prompt,
        "motion": clip.motion_phrase,
        "negative": clip.negative_prompt,
        "seconds": "" if clip.seconds is None else f"{clip.seconds:g}",
        "seed": "",
    }

    values, seed = dialog_values(clip, entered, take_motion=False)

    assert values == {} and seed is None


def test_a_length_that_is_no_number_is_refused_in_words(tmp_path: Path) -> None:
    env = _env(tmp_path)
    clip = inspect_continuation(env.service, _finished_take(env))

    with pytest.raises(TakeAgainRefused, match="seconds"):
        dialog_values(clip, {"seconds": "long"}, take_motion=False)


# ----------------------------------------------------------------------------------------------- the compare window


def test_each_of_the_four_choices_sets_the_two_takes_marks_like_the_phone(tmp_path: Path) -> None:
    env = _env(tmp_path)
    job = _finished_take(env)
    ((storyboard_id, _t, _u),) = env.store.list_trees()
    pc = _Host(env)
    pc.host.open(job, pc.fallback.append)
    pc.dialogs[0].on_ok({"prompt": "", "motion": "", "negative": "", "seconds": "", "seed": "3"})
    original, remake = pending_remakes(storyboard_id)[-1]
    expected = {
        "original": ("kept", "dropped"),
        "remake": ("dropped", "kept"),
        "both": ("kept", "kept"),
        "neither": ("dropped", "dropped"),
    }
    assert [key for key, _text in REMAKE_CHOICES] == list(expected)

    for choice, (first, second) in expected.items():
        tree = settle_takes(env.store.load(storyboard_id), original, remake, choice)
        marks = {take.take_id: take.mark for take in tree.takes}
        assert (marks[original], marks[remake]) == (first, second), choice


@pytest.mark.gui
def test_the_compare_window_lists_both_takes_and_a_choice_settles_and_closes(
    tk_root: tk.Tk,
) -> None:
    chosen: list[str] = []
    window = StoryboardCompareWindowV2(
        tk_root,
        clips=[("Original", "a.mp4"), ("New take", "b.mp4")],
        preview_fn=lambda _path: SimpleNamespace(ok=False, clip=None, message="stub"),
        on_choice=chosen.append,
    )
    try:
        assert [side.label for side in window.sides] == ["Original", "New take"]
        assert set(window.choice_buttons) == {"original", "remake", "both", "neither"}
        assert [b.cget("text") for b in window.choice_buttons.values()] == [
            "Keep original",
            "Keep new take",
            "Keep both",
            "Keep neither",
        ]
        window.choice_buttons["both"].invoke()
        assert chosen == ["both"] and not window.winfo_exists()
    finally:
        if window.winfo_exists():
            window.destroy()


@pytest.mark.gui
def test_a_plain_column_compare_has_no_choice_buttons(tk_root: tk.Tk) -> None:
    window = StoryboardCompareWindowV2(
        tk_root,
        clips=[("A", "a.mp4"), ("B", "b.mp4")],
        preview_fn=lambda _path: SimpleNamespace(ok=False, clip=None, message="stub"),
    )
    try:
        assert window.choice_buttons == {}
    finally:
        window.destroy()


def test_the_rerun_host_sends_a_take_to_the_dialog_and_a_single_clip_to_the_form(
    tmp_path: Path,
) -> None:
    from src.gui.views.video_workflow_rerun_host import RerunHost

    env = _env(tmp_path)
    job = _finished_take(env)
    pc = _Host(env)
    widget = SimpleNamespace(winfo_exists=lambda: True)
    opened: list[Any] = []
    host = RerunHost(
        widget,
        repository=lambda: env.repository,
        on_opened=opened.append,
        on_refused=pc.refused.append,
        on_status=lambda _text: None,
        runner=_inline(),
        take_again=pc.host,
    )

    host.open(job)

    assert len(pc.dialogs) == 1 and pc.refused == []  # a take: the tweak dialog, no refusal
    host.open(env.job_id)
    assert len(pc.dialogs) == 1  # a single clip: the form path (the single-clip tests cover it)


# ----------------------------------------------------------------------------------------------- picture-prompt syntax


def test_picture_prompt_syntax_typed_in_the_dialog_is_not_sent(tmp_path: Path) -> None:
    env = _env(tmp_path)
    clip = inspect_continuation(env.service, _finished_take(env))
    entered = {
        "prompt": "(a calm harbour:1.2) <lora:film:0.6>",
        "motion": "(slow pan:1.1)",
        "negative": "embedding:bad-hands, (blur:1.3)",
    }

    values, _seed = dialog_values(clip, entered, take_motion=False)

    assert values == {"prompt": "a calm harbour", "motion": "slow pan", "negative": "blur"}


def test_the_dialog_shows_what_will_be_sent(tmp_path: Path, tk_root: tk.Tk) -> None:
    env = _env(tmp_path)
    clip = inspect_continuation(env.service, _finished_take(env))
    dialog = TakeAgainDialog(tk_root, clip=clip, take_motion=False, on_ok=lambda _entered: None)
    try:
        assert dialog.sent.get() == ""  # an untouched dialog remakes the take as it was
        dialog.vars["prompt"].set("(a calm harbour:1.2) <lora:film:0.6>")
        dialog.vars["motion"].set("")
        dialog.vars["negative"].set("(blur:1.3)")
        assert dialog.sent.get().splitlines() == ["Sends: a calm harbour", "Avoid sends: blur"]
        dialog.vars["prompt"].set("a calm harbour")
        dialog.vars["negative"].set("blur")
        assert dialog.sent.get() == ""  # plain words are sent as written
    finally:
        dialog.destroy()
