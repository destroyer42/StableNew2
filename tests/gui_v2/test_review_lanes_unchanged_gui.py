"""SYNC-SPEED-3 (1): the Review lane filter and view are read and rebuilt only when the lanes changed (temporary roots)."""

# ruff: noqa: F811

from __future__ import annotations

import pytest

from src.gui.views.review_lanes_v2 import LaneChoice
from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
from src.review import review_desk_lanes
from tests.gui_v2.test_review_lanes_e_gui import _open
from tests.gui_v2.test_review_lifecycle_621_gui import _png  # noqa: F401


@pytest.mark.gui
def test_an_unchanged_refresh_neither_reads_the_lanes_nor_rebuilds_the_screens(
    tk_root, tmp_path, monkeypatch
):
    reads: list[int] = []
    real = review_desk_lanes.read_desk_lanes
    monkeypatch.setattr(
        review_desk_lanes, "read_desk_lanes", lambda *a, **k: reads.append(1) or real(*a, **k)
    )
    tab = ReviewTabFrame(tk_root)
    try:
        _paths, _writer = _open(tab, tmp_path)
        assert tab._decide_current("retain", lane=LaneChoice("rework", "fix_hands"))
        tab._lanes.refresh()
        tab._lanes.choose_lane("rework")
        rebuilt: list[int] = []
        real_panel = tab._lanes._show_panel
        monkeypatch.setattr(tab._lanes, "_show_panel", lambda: rebuilt.append(1) or real_panel())
        first = len(reads)
        assert first >= 1 and tab._lanes.lane_var.get() == "Rework (1)"

        for _ in range(4):
            tab._lanes.refresh()  # the 5 s timer, a tab switch: nothing was decided meanwhile

        assert len(reads) == first and rebuilt == []
        assert tab._lanes.lane_var.get() == "Rework (1)"

        assert tab._decide_current("retain", lane=LaneChoice("gallery"))
        tab._lanes.refresh()

        assert len(reads) > first and rebuilt  # a new decision is read and shown
        assert "Gallery (1)" in tab._lanes.lane_box.cget("values")
    finally:
        tab.destroy()
