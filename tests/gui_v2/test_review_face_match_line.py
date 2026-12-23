"""REFPACK-FACE-SCREEN: the Review tab's face match line shows what the service says and its switch is the service's."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from typing import Any

import pytest

from src.gui.views.review_face_match_v2 import FaceMatchLine
from src.gui.views.review_provenance_v2 import ProvenanceArea


class Service:
    def __init__(self) -> None:
        self.enabled = True
        self.shown: list[Path | None] = []
        self.line = "Face match: checking…"

    def show(self, path: Path | None) -> None:
        self.shown.append(path)

    def line_for(self, _path: Path) -> str:
        return self.line if self.enabled else ""

    def set_enabled(self, enabled: bool) -> str:
        self.enabled = enabled
        return ""


@pytest.mark.gui
def test_the_line_follows_the_file_and_the_switch(tk_root: tk.Tk) -> None:
    service = Service()
    line = FaceMatchLine(tk_root, lambda: service, row=0, column=0)
    assert not line.grid_info()
    line.show(Path("a.png"))
    line.show(Path("a.png"))
    assert service.shown == [Path("a.png")]
    assert line.grid_info() and line.text.cget("text") == "Face match: checking…"
    service.line = "Face match: fair (0.41)"
    line._refresh()
    assert line.text.cget("text") == "Face match: fair (0.41)"
    line.switch.invoke()
    assert service.enabled is False and line.text.cget("text") == "" and line._after is None
    line.show(None)
    assert not line.grid_info()
    line.destroy()


@pytest.mark.gui
def test_without_the_service_nothing_is_shown(tk_root: tk.Tk) -> None:
    nothing: Any = None
    line = FaceMatchLine(tk_root, lambda: nothing, row=0, column=0)
    line.show(Path("a.png"))
    assert not line.grid_info()
    line.destroy()


@pytest.mark.gui
def test_the_line_stands_above_the_provenance_and_takes_no_room_when_empty(tk_root: tk.Tk) -> None:
    service = Service()
    area = ProvenanceArea(tk_root, tk.StringVar(tk_root), lambda: service, row=5)
    assert area.grid_info()["row"] == 5 and not area.face_match.grid_info()
    area.face_match.show(Path("a.png"))
    box = area.text.master
    assert area.face_match.grid_info()["row"] < box.grid_info()["row"]
    area.destroy()
