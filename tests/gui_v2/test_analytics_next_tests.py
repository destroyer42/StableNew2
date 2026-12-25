"""Analytics > Next tests: the rows, what is said under them, and a click that opens the model."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from src.gui.views import analytics_next_tests as ant


def test_a_picked_row_says_its_lines_and_opens_that_model(tk_root: Any) -> None:
    opened: list[tuple[Any, str]] = []
    owner = SimpleNamespace()
    pane = ant.NextTestsPane(
        tk_root, owner=lambda: owner, opener=lambda who, name: opened.append((who, name))
    )
    pane.set_rows([("alpha.safetensors", "Try steps", "Ready", "1", "Try steps: why")])

    pane.tree.selection_set("0")
    pane._select()
    pane.open_selected()

    assert pane.detail_var.get() == "Try steps: why"
    assert opened == [(owner, "alpha.safetensors")]
    pane.destroy()


def test_without_a_learning_tab_it_says_so(tk_root: Any) -> None:
    pane = ant.NextTestsPane(tk_root, owner=lambda: None)

    pane.shown()

    assert pane.status_var.get() == ant.UNAVAILABLE
    pane.destroy()
