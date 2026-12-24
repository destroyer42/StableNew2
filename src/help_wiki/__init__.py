"""HELP-WIKI: the app's help pages (``help/<area>/*.md``), read once and shown by the PC and the phone.

No Tk and no network here. ``src.gui.help_tooltip`` puts a page's words on a PC control; ``python tools/help_wiki.py
build`` writes the same words into the phone's static files.
"""

from __future__ import annotations

from src.help_wiki.pages import HelpEntry, HelpPage, all_pages, as_dict, find, get, page_of

__all__ = ["HelpEntry", "HelpPage", "all_pages", "as_dict", "find", "get", "page_of"]
