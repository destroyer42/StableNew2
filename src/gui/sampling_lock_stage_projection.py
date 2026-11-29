"""Shows a model's sampling lock on the img2img, ADetailer and upscale stage cards (Z-Image Turbo).

The Base Generation controls are already fixed by the model policy (``ModelPolicyPanelProjection``). On the other
stage cards each locked control is replaced in place by a read-only value, with one short reason line under the card.
The operator's own values are never written, so no draft, pack or last-run setting changes, and they return when
another checkpoint is selected. Presentation only: the compiler applies the lock whatever the cards hold.
"""

from __future__ import annotations

import logging
import tkinter as tk
from tkinter import ttk
from typing import Any

from src.gui.theme_v2 import BODY_LABEL_STYLE
from src.image_backends.forge_zimage_profile import SamplingLock, turbo_lock_for

logger = logging.getLogger(__name__)

_NOTE_ROW = 90


def lock_note_text(lock: SamplingLock) -> str:
    return (
        f"{lock.label}: sampler, scheduler, steps and CFG are locked ({lock.sampler}, {lock.scheduler}, "
        f"{lock.steps} steps, CFG {lock.cfg_scale:g}). The negative prompt is not sent."
    )


def _controls_bound_to(widgets: Any, variable: Any) -> list[Any]:
    found = []
    for widget in widgets or ():
        try:
            if str(widget.cget("textvariable")) == str(variable):
                found.append(widget)
        except (tk.TclError, AttributeError):
            continue
    return found


def _img2img_controls(card: Any, lock: SamplingLock) -> list[tuple[Any, str]]:
    return [
        (getattr(card, "sampler_combo", None), lock.sampler),
        (getattr(card, "steps_combo", None), str(lock.steps)),
        (getattr(card, "cfg_slider", None), f"{lock.cfg_scale:g}"),
    ]


def _upscale_controls(card: Any, lock: SamplingLock) -> list[tuple[Any, str]]:
    return [
        (getattr(card, "steps_spin", None), str(lock.steps)),
        (getattr(card, "sampler_combo", None), lock.sampler),
        (getattr(card, "scheduler_combo", None), lock.scheduler),
    ]


def _adetailer_controls(card: Any, lock: SamplingLock) -> list[tuple[Any, str]]:
    found: list[tuple[Any, str]] = []
    for prefix, widgets in (
        ("face", getattr(card, "_face_widgets", ())),
        ("hands", getattr(card, "_hand_widgets", ())),
    ):
        for name, value in (
            ("sampler", lock.sampler),
            ("scheduler", lock.scheduler),
            ("steps", str(lock.steps)),
            ("cfg", f"{lock.cfg_scale:g}"),
        ):
            variable = getattr(card, f"{prefix}_{name}_var", None)
            found += [(widget, value) for widget in _controls_bound_to(widgets, variable)]
    return found


class SamplingLockStageProjection:
    """A read-only observer of the base model selection (``ModelPolicyPanelProjection.add_listener``)."""

    def __init__(self, pipeline_tab: Any) -> None:
        self._pipeline_tab = pipeline_tab
        self._base_model = ""
        #: card name -> (the lock shown, the cover labels, the covered widgets)
        self._shown: dict[str, tuple[SamplingLock, list[Any], list[Any]]] = {}
        self._traced: set[str] = set()

    def apply(self, projection: Any) -> None:
        self._base_model = str(getattr(projection, "model_name", "") or "")
        self.refresh()

    def _card(self, name: str) -> Any:
        return getattr(getattr(self._pipeline_tab, "stage_cards_panel", None), f"{name}_card", None)

    def _watch(self, name: str, card: Any, attribute: str) -> None:
        variable: Any = getattr(card, attribute, None)
        key = f"{name}.{attribute}"
        if key in self._traced or not hasattr(variable, "trace_add"):
            return
        self._traced.add(key)
        variable.trace_add("write", lambda *_: card.after_idle(self.refresh))

    def refresh(self) -> None:
        base = self._base_model
        img2img, adetailer, upscale = (
            self._card("img2img"),
            self._card("adetailer"),
            self._card("upscale"),
        )
        if img2img is not None:
            self._show("img2img", img2img, turbo_lock_for(base), _img2img_controls)
        if adetailer is not None:
            self._watch("adetailer", adetailer, "stage_model_override_var")
            override = ""
            normalize = getattr(adetailer, "_normalize_stage_model_override", None)
            variable = getattr(adetailer, "stage_model_override_var", None)
            if callable(normalize) and variable is not None:
                override = normalize(variable.get())
            self._show(
                "adetailer", adetailer, turbo_lock_for(override or base), _adetailer_controls
            )
        if upscale is not None:
            self._watch("upscale", upscale, "mode_var")
            mode = getattr(upscale, "mode_var", None)
            samples = mode is not None and str(mode.get()).strip() == "img2img"
            self._show(
                "upscale", upscale, turbo_lock_for(base) if samples else None, _upscale_controls
            )

    def _show(self, name: str, card: Any, lock: SamplingLock | None, controls: Any) -> None:
        shown = self._shown.get(name)
        if shown is not None and shown[0] == lock:
            return
        if shown is not None:
            self._release(name)
        if lock is None:
            return
        covers: list[Any] = []
        covered: list[Any] = []
        try:
            for widget, value in controls(card, lock):
                info = widget.grid_info() if widget is not None else None
                if not info:
                    continue
                label = ttk.Label(widget.master, text=f"{value} (locked)", style=BODY_LABEL_STYLE)
                label.grid(
                    **{
                        key: info[key]
                        for key in ("row", "column", "columnspan", "sticky", "padx", "pady")
                        if key in info
                    }
                )
                widget.grid_remove()
                covers.append(label)
                covered.append(widget)
            note = ttk.Label(
                card.body_frame,
                text=lock_note_text(lock),
                style=BODY_LABEL_STYLE,
                wraplength=460,
                justify="left",
            )
            note.grid(row=_NOTE_ROW, column=0, columnspan=4, sticky="w", pady=(6, 0))
            covers.append(note)
        except (tk.TclError, AttributeError):
            logger.debug("Could not show the sampling lock on the %s card", name, exc_info=True)
        self._shown[name] = (lock, covers, covered)

    def _release(self, name: str) -> None:
        _lock, covers, covered = self._shown.pop(name)
        for label in covers:
            try:
                label.destroy()
            except tk.TclError:
                logger.debug("Could not remove a lock label", exc_info=True)
        for widget in covered:
            try:
                widget.grid()  # ``grid_remove`` kept its options
            except tk.TclError:
                logger.debug("Could not restore a locked control", exc_info=True)


__all__ = ["SamplingLockStageProjection", "lock_note_text"]
