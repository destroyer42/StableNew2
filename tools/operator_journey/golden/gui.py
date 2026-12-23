"""Small operator-level helpers shared by the golden journeys (visible controls only)."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Any

from tools.operator_journey.golden.session import GoldenRun, JourneyAbort
from tools.operator_journey.tk_driver import JourneyTimeout, iter_widgets


def choose_source_image(run: GoldenRun, tab: Any, image: Path) -> None:
    """Pick the source picture with the Source card's own button and wait until the tab shows it."""

    run.answer_file(str(image))
    run.driver.invoke(tab.change_source_button, label="Source image: Change")
    run.driver.wait_until(
        lambda: Path(tab.source_image_var.get()).resolve() == image.resolve(),
        timeout=10,
        description="the chosen source image is shown",
    )


def open_motion_library(run: GoldenRun) -> Any:
    """Open the Motion Library's own tab and return its panel."""

    run.driver.select_tab(run.window.center_notebook, "Motion Library")
    run.driver.pump(0.3)
    library = run.window.motion_library_tab.panel
    if not library.winfo_viewable():
        # The page reads the library the first time it is shown; a hidden window is never shown.
        run.driver.invoke(library.refresh_button, label="Motion Library: Refresh")
    return library


def library_clip(library: Any, name: str) -> str | None:
    """The asset id of the first listed clip whose name contains ``name``."""

    for asset_id in library.clip_grid.ids():
        if name in library.clip_grid.name_of(asset_id):
            return str(asset_id)
    return None


def select_library_clip(run: GoldenRun, library: Any, asset_id: str, *, label: str) -> None:
    """Click a clip's tile (a hidden window has no pointer target, so the tile's own handler is called)."""

    tile = library.clip_grid.tile(asset_id)
    if tile is None:
        raise JourneyAbort(f"{label}: clip {asset_id!r} is not listed")
    if tile.winfo_viewable():
        run.driver.click(tile, label=label)
        return
    library.clip_grid.select(asset_id)
    run.driver.trace.record("select_library_clip", label=label, asset_id=asset_id)
    run.driver.pump(0.1)


def accept_import_options(run: GoldenRun, *, label: str) -> None:
    """Press Import in the library's "Import as" dialog once it opens.

    Call this before clicking the import button: that dialog is modal, so the click does not return while it is up."""

    def attempt(remaining: int) -> None:
        for widget in iter_widgets(run.root):
            if isinstance(widget, tk.Toplevel) and widget.title().startswith("Import "):
                button = run.driver.find_button(widget, "Import")
                run.driver.trace.record("invoke", label=label)
                button.invoke()  # type: ignore[attr-defined]
                return
        if remaining:
            run.root.after(50, attempt, remaining - 1)

    run.root.after(50, attempt, 600)


def set_toggle(run: GoldenRun, parent: tk.Misc, text: str, wanted: bool) -> None:
    """Click a checkbutton only if it is not already in the wanted state."""

    d = run.driver
    button = d.find(parent, (ttk.Checkbutton, tk.Checkbutton), text=text)
    if bool(int(d.root.getvar(str(button.cget("variable"))))) != wanted:  # type: ignore[attr-defined]
        d.invoke(button, label=f"toggle {text}")


def combo_for(run: GoldenRun, parent: tk.Misc, variable: tk.Variable) -> ttk.Combobox:
    return run.driver.find(parent, ttk.Combobox, textvariable=variable)  # type: ignore[return-value]


def visible_text(root: tk.Misc, *, contains: str) -> str | None:
    """The first visible label/text whose content contains ``contains`` (what the operator can read)."""

    for widget in iter_widgets(root):
        try:
            if not widget.winfo_viewable():
                continue
            if isinstance(widget, (ttk.Label, tk.Label)):
                text = str(widget.cget("text"))
            elif isinstance(widget, tk.Text):
                text = widget.get("1.0", "end-1c")
            else:
                continue
        except tk.TclError:
            continue
        if contains in text:
            return text
    return None


def wait_text(
    run: GoldenRun, root: tk.Misc, needle: str, *, description: str, timeout: float = 20
) -> str:
    try:
        return run.driver.wait_until(
            lambda: visible_text(root, contains=needle), timeout=timeout, description=description
        )
    except JourneyTimeout as exc:
        raise JourneyAbort(str(exc)) from exc


def select_history_row(run: GoldenRun, job_id: str) -> Any:
    """Open the pipeline History list and click the row for ``job_id`` like an operator."""

    panel = run.window.pipeline_tab.history_panel
    run.driver.invoke(panel.refresh_btn, label="Refresh History")

    def row() -> str | None:
        return next((item for item, job in panel._item_to_job.items() if job == job_id), None)

    iid = run.driver.wait_until(row, timeout=20, description=f"History lists job {job_id}")
    run.driver.select_tree_row(panel.history_tree, iid, label=f"History row {job_id}")
    return panel
