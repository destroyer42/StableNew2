"""Puts a help page's words on a control (HELP-WIKI). The look, delay and place stay the tooltip's own."""

from __future__ import annotations

import textwrap
import tkinter as tk

from src.gui.tooltip import Tooltip, attach_tooltip
from src.help_wiki import get, page_of

_WIDTH = 80


def hover_text(help_id: str) -> str:
    """The page's short text, wrapped, and where the longer page is; empty for an id no page has.

    A draft shows its old text as it was, without a wrap or the last line.
    """

    entry, page = get(help_id), page_of(help_id)
    if entry is None or page is None:
        return ""
    if page.header.get("draft"):
        return "\n\n".join(entry.lines)
    parts = [textwrap.fill(line, _WIDTH) for line in entry.lines]
    parts.append(f"Longer page: help/{page.path.parent.name}/{page.path.name}")
    return "\n\n".join(parts)


def attach_help(widget: tk.Widget, help_id: str) -> Tooltip | None:
    """Show the help on hover; an unknown id leaves the control as it was."""

    text = hover_text(help_id)
    return attach_tooltip(widget, text) if text else None


def attach_setting_help(
    tooltips: dict[str, Tooltip], key: str, help_id: str, *widgets: tk.Widget | None
) -> None:
    """Show the help on a setting's label and controls; ``tooltips`` keeps the first one under ``key``."""

    shown = [attach_help(widget, help_id) for widget in widgets if widget is not None]
    if shown and shown[0] is not None:
        tooltips[key] = shown[0]
