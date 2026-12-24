"""Puts a help page's words on a control (HELP-WIKI). The look, delay and place stay the tooltip's own."""

from __future__ import annotations

import textwrap
import tkinter as tk

from src.gui.tooltip import Tooltip, attach_tooltip
from src.help_wiki import HelpEntry, HelpPage, get, page_of

_WIDTH = 80
MORE = "F1: more"


def _has_more(entry: HelpEntry, page: HelpPage) -> bool:
    """Whether the page says something the hover does not; a setting's page always does."""

    extra = ("measured", "related", "links")
    return bool(
        entry.id != page.id
        or page.blocks
        or page.settings
        or any(page.header.get(key) for key in extra)
    )


def hover_text(help_id: str) -> str:
    """The page's short text, wrapped, and "F1: more" when its page says more; empty for an id no page has.

    A draft shows its old text as it was, without a wrap or the last line.
    """

    entry, page = get(help_id), page_of(help_id)
    if entry is None or page is None:
        return ""
    if page.header.get("draft"):
        return "\n\n".join(entry.lines)
    parts = [textwrap.fill(line, _WIDTH) for line in entry.lines]
    if _has_more(entry, page):
        parts.append(MORE)
    return "\n\n".join(parts)


def attach_help(widget: tk.Widget, help_id: str) -> Tooltip | None:
    """Show the help on hover and its page on F1; an unknown id leaves the control as it was."""

    text = hover_text(help_id)
    if not text:
        return None
    widget._help_id = help_id  # type: ignore[attr-defined]
    return attach_tooltip(widget, text)


def help_id_of(widget: tk.Misc | None) -> str | None:
    """The help id of a control, or of the nearest one around it that has one."""

    while widget is not None:
        found = getattr(widget, "_help_id", None)
        if found:
            return str(found)
        widget = widget.master
    return None


def attach_setting_help(
    tooltips: dict[str, Tooltip], key: str, help_id: str, *widgets: tk.Widget | None
) -> None:
    """Show the help on a setting's label and controls; ``tooltips`` keeps the first one under ``key``."""

    shown = [attach_help(widget, help_id) for widget in widgets if widget is not None]
    if shown and shown[0] is not None:
        tooltips[key] = shown[0]
