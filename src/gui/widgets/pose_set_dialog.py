"""The "Make pose set" dialog (REFPACK-POSE-SET): choose body poses, head angles and a size; the app draws the OpenPose
pictures into ``models/OpenPose/app_made`` (no download, no GPU). The drawing runs on a worker; Tk only shows the result.
"""

from __future__ import annotations

import queue
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from src.conditioning import pose_draw
from src.conditioning.openpose import ConditioningError


def angle_label(yaw: int, pitch: int) -> str:
    return pose_draw.angle_words(yaw, pitch).capitalize()


def result_text(result: Any) -> str:
    return (
        f"{len(result.written)} new, {len(result.present)} already there, "
        f"{len(result.rewritten)} redrawn. The OpenPose picker can choose from the set now."
    )


class PoseSetDialog(tk.Toplevel):
    """Pick poses and angles, press Make. ``maker`` is ``make_pose_set``; ``on_done`` runs on Tk after a good make."""

    def __init__(
        self,
        parent: Any,
        *,
        maker: Callable[..., Any] | None = None,
        registry_factory: Callable[[], Any] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Make pose set")
        self.transient(parent)
        if maker is None:
            from src.conditioning.pose_set_service import make_pose_set

            maker = make_pose_set
        self._maker: Callable[..., Any] = maker
        self._registry_factory = registry_factory
        self._on_done = on_done
        self._results: queue.Queue[tuple[Any, Exception | None]] = queue.Queue()
        self._poll: str | None = None
        self.body_vars = {key: tk.BooleanVar(value=True) for key in pose_draw.BODIES}
        self.angle_vars = {angle: tk.BooleanVar(value=True) for angle in pose_draw.ANGLES}
        self.width_var = tk.StringVar(value=str(pose_draw.DEFAULT_SIZE[0]))
        self.height_var = tk.StringVar(value=str(pose_draw.DEFAULT_SIZE[1]))
        self.status_var = tk.StringVar(
            value="Draws OpenPose skeletons from keypoints into models/OpenPose/app_made."
        )
        body = ttk.Frame(self, padding=8)
        body.grid(row=0, column=0, sticky="nsew")
        bodies = ttk.LabelFrame(body, text="Body poses", padding=4)
        bodies.grid(row=0, column=0, sticky="nw")
        for row, (key, label) in enumerate(pose_draw.BODIES.items()):
            ttk.Checkbutton(bodies, text=label, variable=self.body_vars[key]).grid(
                row=row, column=0, sticky="w"
            )
        angles = ttk.LabelFrame(body, text="Head angles", padding=4)
        angles.grid(row=0, column=1, sticky="nw", padx=(8, 0))
        for row, angle in enumerate(pose_draw.ANGLES):
            ttk.Checkbutton(angles, text=angle_label(*angle), variable=self.angle_vars[angle]).grid(
                row=row % 8, column=row // 8, sticky="w"
            )
        size = ttk.Frame(body)
        size.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(size, text="Size").grid(row=0, column=0)
        ttk.Entry(size, textvariable=self.width_var, width=6).grid(row=0, column=1, padx=4)
        ttk.Label(size, text="x").grid(row=0, column=2)
        ttk.Entry(size, textvariable=self.height_var, width=6).grid(row=0, column=3, padx=4)
        ttk.Label(size, text=f"({pose_draw.MIN_SIDE}-{pose_draw.MAX_SIDE} pixels a side)").grid(
            row=0, column=4
        )
        ttk.Label(body, textvariable=self.status_var, wraplength=420).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(8, 0)
        )
        buttons = ttk.Frame(body)
        buttons.grid(row=3, column=0, columnspan=2, sticky="e", pady=(8, 0))
        self.make_button = ttk.Button(buttons, text="Make pose set", command=self.make)
        self.make_button.grid(row=0, column=0)
        ttk.Button(buttons, text="Close", command=self.destroy).grid(row=0, column=1, padx=(4, 0))

    def choice(self) -> tuple[list[str], list[tuple[int, int]], tuple[int, int]]:
        bodies = [key for key, var in self.body_vars.items() if var.get()]
        angles = [angle for angle, var in self.angle_vars.items() if var.get()]
        size = (int(self.width_var.get()), int(self.height_var.get()))
        return bodies, angles, size

    def make(self) -> None:
        try:
            bodies, angles, size = self.choice()
            pose_draw.selection(bodies, angles, size)
        except (ValueError, pose_draw.PoseDrawError) as exc:
            self.status_var.set(str(exc) or "Size must be two whole numbers.")
            return
        self.make_button.state(["disabled"])
        count = len(bodies) * len(angles)
        self.status_var.set(f"Drawing {count} pictures…")

        def work() -> None:
            try:
                self._results.put(
                    (
                        self._maker(bodies, angles, size, registry_factory=self._registry_factory),
                        None,
                    )
                )
            except (OSError, ValueError, ConditioningError) as exc:  # shown in the dialog
                self._results.put((None, exc))

        from src.utils.thread_registry import get_thread_registry

        get_thread_registry().spawn(
            target=work,
            name="PoseSet-Make",
            daemon=False,
            purpose="Draw the OpenPose pose set into the library",
        )
        self._poll = self.after(40, self._drain)

    def _drain(self) -> None:
        try:
            result, error = self._results.get_nowait()
        except queue.Empty:
            self._poll = self.after(40, self._drain)
            return
        self._poll = None
        self.make_button.state(["!disabled"])
        if error is not None:
            self.status_var.set(f"Could not make the set: {error}")
            return
        self.status_var.set(result_text(result))
        if self._on_done is not None:
            self._on_done()

    def destroy(self) -> None:
        if self._poll is not None:
            try:
                self.after_cancel(self._poll)
            except tk.TclError:
                pass
            self._poll = None
        super().destroy()


def open_pose_set_dialog(
    parent: Any,
    *,
    registry_factory: Callable[[], Any] | None = None,
    on_done: Callable[[], None] | None = None,
) -> PoseSetDialog:
    return PoseSetDialog(parent, registry_factory=registry_factory, on_done=on_done)


__all__ = ["PoseSetDialog", "open_pose_set_dialog"]
