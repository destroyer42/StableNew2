"""PERF-LOCKS: the storyboard dirty poll and the Learning inboxes no longer do avoidable work on the Tk thread.

Pre-fix, in the 2026-11-26..29 logs: the storyboard's 250 ms poll read the whole Video form twice per tick whether or
not its Saved/Unsaved line was on screen (93 UI stalls, 121 s), and activating the Learning tab's inbox parsed every
group's files on the Tk thread (up to 7.6 s).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.gui.views.learning_tab_frame_v2 import LearningTabFrame
from src.gui.views.storyboard_panel_actions import StoryboardPanelActions


def _panel(*, visible: bool, pinned: tuple[str, str] | None = None) -> SimpleNamespace:
    form_reads: list[int] = []

    def read_form():
        form_reads.append(1)
        return "source.png", {"workflow_id": "flow"}

    panel = SimpleNamespace(
        _dirty_label=SimpleNamespace(winfo_viewable=lambda: visible),
        _pinned_workflow=pinned,
        _base_read_form=read_form,
        _base_frame_counts=lambda: {"17 frames": 17},
        _changed=Mock(),
        after=Mock(return_value="after#1"),
        form_reads=form_reads,
    )
    panel._poll_dirty = lambda: StoryboardPanelActions._poll_dirty(panel)
    return panel


@pytest.mark.parametrize("visible", [False, True])
def test_the_dirty_poll_reads_the_form_only_while_its_line_is_on_screen(visible):
    panel = _panel(visible=visible)

    StoryboardPanelActions._poll_dirty(panel)

    assert panel._changed.call_count == (1 if visible else 0)
    panel.after.assert_called_once()  # the poll keeps going either way
    assert panel._dirty_poll == "after#1"


def test_unpinned_frame_counts_do_not_read_the_form_a_second_time():
    panel = _panel(visible=True)

    assert StoryboardPanelActions._frame_counts(panel) == {"17 frames": 17}
    assert panel.form_reads == []


def test_a_pinned_storyboard_for_another_workflow_still_checks_the_form():
    panel = _panel(visible=True, pinned=("other", "1.0.0"))

    assert StoryboardPanelActions._frame_counts(panel) == {"17 frames": 17}
    assert panel.form_reads == [1]


@pytest.mark.parametrize(
    ("method", "reader", "panel_name"),
    [
        ("_refresh_discovered_inbox", "refresh_discovered_inbox", "discovered_inbox_panel"),
        ("_refresh_staged_curation_inbox", "list_staged_curation_handles", "staged_inbox_panel"),
    ],
)
def test_learning_inboxes_are_read_through_the_background_runner(method, reader, panel_name):
    submitted: list[tuple[str, object, object]] = []
    controller = Mock()
    shown = Mock()
    tab = SimpleNamespace(
        learning_controller=controller,
        _inbox_runner=SimpleNamespace(
            submit=lambda key, work, **kwargs: submitted.append((key, work, kwargs["on_result"]))
        ),
        **{panel_name: SimpleNamespace(load_handles=shown)},
    )
    tab._load_inbox_off_thread = lambda *args: LearningTabFrame._load_inbox_off_thread(tab, *args)

    getattr(LearningTabFrame, method)(tab)

    getattr(controller, reader).assert_not_called()  # nothing was read on the calling (Tk) thread
    ((key, work, on_result),) = submitted
    assert key.startswith("learning-inbox:")
    assert work is getattr(controller, reader)
    assert on_result is shown
