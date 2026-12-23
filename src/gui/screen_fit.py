"""Size a dialog to the screen it opens on: never taller than the usable height, still resizable."""

from __future__ import annotations

import sys
import tkinter as tk

#: Room kept for the window's own title bar and borders, which a Tk geometry height does not include.
_TITLE_ALLOWANCE = 48


def work_area(widget: tk.Misc) -> tuple[int, int, int, int]:
    """``(left, top, width, height)`` of the usable area (no taskbar) of the screen showing ``widget``."""

    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class _MonitorInfo(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            user32 = ctypes.WinDLL("user32")  # a private handle: the prototypes below stay ours
            user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.MonitorFromWindow.restype = wintypes.HANDLE
            user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]
            info = _MonitorInfo()
            info.cbSize = ctypes.sizeof(info)
            monitor = user32.MonitorFromWindow(widget.winfo_id(), 2)  # 2: the nearest monitor
            if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                area = info.rcWork
                return area.left, area.top, area.right - area.left, area.bottom - area.top
        except (OSError, AttributeError, tk.TclError):
            pass
    # Elsewhere Tk only knows the whole screen; leave room for a panel or taskbar.
    return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight() - 48


def fit_window_to_screen(
    window: tk.Tk | tk.Toplevel,
    *,
    content_width: int,
    content_height: int,
    parent: tk.Misc,
    min_width: int = 520,
    min_height: int = 360,
) -> None:
    """Give ``window`` its content's size, cut down to what the screen holding ``parent`` can show."""

    left, top, area_width, area_height = work_area(parent)
    usable_height = area_height - _TITLE_ALLOWANCE
    width = min(max(content_width, min_width), area_width)
    height = min(content_height, usable_height)
    centred = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    x = min(max(centred, left), left + area_width - width)
    y = top + max(0, (usable_height - height) // 2)
    window.geometry(f"{width}x{height}+{x}+{y}")
    window.minsize(min(min_width, width), min(min_height, height))
    window.resizable(True, True)


__all__ = ["fit_window_to_screen", "work_area"]
