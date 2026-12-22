# V2 GUI entrypoint compatibility shim. Superseded implementations remain in
# Git history rather than an active archive tree.

"""Expose the GUI entrypoint class used by ``src.main`` and tests."""

import sys
import tkinter as tk

from src.gui.main_window_v2 import MainWindowV2


ENTRYPOINT_GUI_CLASS = MainWindowV2

# Backfill module alias expected by legacy tests that patch TkDialog dialogs.
sys.modules.setdefault("src.gui.main_window.tk", tk)


def enable_gui_test_mode() -> None:
    """No-op stub retained for legacy (pre-v2) tests."""
    return None


def reset_gui_test_mode() -> None:
    """No-op stub retained for legacy (pre-v2) tests."""
    return None
