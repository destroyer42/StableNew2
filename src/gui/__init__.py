"""GUI module"""

# Import controller-owned runtime modules which don't require tkinter
from src.controller.runtime_state import CancellationError, CancelToken, GUIState, StateManager

# Don't import the main window here, to avoid a tkinter dependency in tests.
# Import it directly: from src.gui.main_window_v2 import MainWindowV2

__all__ = [
    "GUIState",
    "StateManager",
    "CancelToken",
    "CancellationError",
]
