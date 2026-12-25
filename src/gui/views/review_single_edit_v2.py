"""The Review tab's three edits of one picture (FLUX.2 Klein, Ideogram 4.6 and Qwen): their check boxes and form values."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tkinter import ttk
from typing import Any

from src.gui.theme_v2 import SURFACE_FRAME_STYLE
from src.gui.tooltip import attach_tooltip
from src.gui.views.review_klein_engine_v2 import KleinEngineChoice
from src.image_backends.operation_compatibility import OperationAssessment
from src.review.workflow_adapter import ReviewWorkflowAdapter


@dataclass(frozen=True)
class SingleEdit:
    """The edit that is checked: how it marks its picture, and its own words for what it needs."""

    title: str
    needs_one: str
    mark: Callable[[dict[str, dict[str, Any]], list[Path]], dict[str, dict[str, Any]]]

    def problem(self, count: int, instruction: str) -> str:
        """Why this edit cannot start, or ``""``."""

        if count != 1:
            return self.needs_one
        return "" if instruction else "Describe the desired edit in the prompt box."


class SingleEditChoice:
    """The part of ``ReviewTabFrame`` that offers the edits; the frame owns the form it fills and gives back."""

    klein_edit_var: tk.BooleanVar
    ideogram46_edit_var: tk.BooleanVar
    qwen_edit_var: tk.BooleanVar
    stage_img2img_var: tk.BooleanVar
    stage_adetailer_var: tk.BooleanVar
    stage_upscale_var: tk.BooleanVar
    prompt_mode_var: tk.StringVar
    negative_mode_var: tk.StringVar
    batch_size_var: tk.IntVar
    prompt_text: tk.Text
    negative_text: tk.Text
    _klein_snapshot: dict[str, Any] | None
    _prompt_mode_edits: dict[str, str]
    _negative_mode_edits: dict[str, str]
    _prompt_prev_mode: str
    _selected_image_path: Path | None
    _negative_prev_mode: str
    _workflow_adapter: ReviewWorkflowAdapter
    selected_images: list[Path]
    klein_engine: KleinEngineChoice
    _get_text: Callable[[tk.Text], str]
    _sync_edit_box_to_mode: Callable[[str], None]

    _refresh_effective_settings: Callable[[], None]

    def _make_single_edit_vars(self) -> None:
        self.klein_edit_var = tk.BooleanVar(value=False)
        self.ideogram46_edit_var = tk.BooleanVar(value=False)
        self.qwen_edit_var = tk.BooleanVar(value=False)
        self._klein_snapshot = None

    def _watch_single_edits(self) -> None:
        for variable in (self.klein_edit_var, self.ideogram46_edit_var, self.qwen_edit_var):
            variable.trace_add("write", lambda *_, chosen=variable: self._on_edit_toggled(chosen))
            variable.trace_add("write", lambda *_: self._refresh_effective_settings())

    def _comfy_edit_readiness(self) -> OperationAssessment | None:
        """The readiness of the checked edit on ComfyUI, or ``None`` when none is."""

        if self.ideogram46_edit_var.get():
            return self._workflow_adapter.assess_ideogram46_edit()
        if self.klein_edit_var.get() and self.klein_engine.on_comfy:
            return self._workflow_adapter.assess_klein_comfy_edit()
        return self._workflow_adapter.assess_qwen_edit() if self.qwen_edit_var.get() else None

    def _build_single_edit_checks(self, run_box: Any) -> None:
        klein_box = ttk.Frame(run_box, style=SURFACE_FRAME_STYLE)
        klein_box.columnconfigure(0, weight=1)
        klein_box.grid(row=6, column=0, sticky="ew", pady=(6, 0))
        klein_check = ttk.Checkbutton(
            klein_box,
            text="FLUX.2 Klein edit of one picture",
            variable=self.klein_edit_var,
            style="Dark.TCheckbutton",
        )
        klein_check.grid(row=0, column=0, sticky="w")
        attach_tooltip(
            klein_check,
            "Edit exactly one selected image with FLUX.2 Klein 4B FP8 (img2img only, fixed Euler/Beta/"
            "4 steps/CFG 1.0; sizes in steps of 16; 768x1024 and 1024x1024 are tested). It is made with Forge, "
            "which must be the image engine in Settings, unless you choose ComfyUI under it. "
            "Describe the desired edit in the prompt box; it replaces the prompt.",
        )
        self.klein_check = klein_check
        self.klein_engine = KleinEngineChoice(
            klein_box,
            pictures=self._second_picture_choices,
            changed=lambda: self._refresh_effective_settings(),
        )
        self.klein_engine.grid(row=1, column=0, sticky="ew", padx=(20, 0), pady=(4, 0))
        self.klein_engine.grid_remove()
        ideogram46_check = ttk.Checkbutton(
            run_box,
            text="Ideogram 4.6 edit of one picture (ComfyUI)",
            variable=self.ideogram46_edit_var,
            style="Dark.TCheckbutton",
        )
        ideogram46_check.grid(row=7, column=0, sticky="w", pady=(6, 0))
        attach_tooltip(
            ideogram46_check,
            f"Change exactly one selected image with Ideogram 4.6 on ComfyUI, by an instruction such as 'make the "
            f"bicycle red'. Type it in the prompt box; it replaces the prompt. The image needs {self._workflow_adapter.IDEOGRAM46_EDIT_LIMITS}. "
            "No negative prompt, LoRA or mask.",
        )
        self.ideogram46_check = ideogram46_check
        qwen_check = ttk.Checkbutton(
            run_box,
            text="Qwen edit of one picture (ComfyUI)",
            variable=self.qwen_edit_var,
            style="Dark.TCheckbutton",
        )
        qwen_check.grid(row=8, column=0, sticky="w", pady=(6, 0))
        attach_tooltip(
            qwen_check,
            f"Change exactly one selected image with Qwen Image Edit 2511 on ComfyUI (fixed 4 steps), by an instruction "
            f"such as 'make the bicycle red'. Type it in the prompt box; it replaces the prompt. The image needs "
            f"{self._workflow_adapter.QWEN_EDIT_LIMITS}; the result's sides are in steps of 16 pixels. "
            "No negative prompt, LoRA or mask.",
        )
        self.qwen_check = qwen_check

    def _second_picture_choices(self) -> list[Path]:
        """The listed pictures, without the one that is open."""

        return [path for path in self.selected_images if path != self._selected_image_path]

    def _single_edit(self) -> SingleEdit | None:
        """The checked edit, or ``None`` for an ordinary re-work."""

        if self.klein_edit_var.get():
            return SingleEdit(
                "Klein edit",
                "A FLUX.2 Klein edit needs exactly one selected image. With ComfyUI, choose the other picture as "
                "the second reference picture.",
                lambda sources, targets: self._workflow_adapter.with_klein_edit_request(
                    sources, targets, self.klein_engine.request()
                ),
            )
        if self.ideogram46_edit_var.get():
            return SingleEdit(
                "Ideogram 4.6 edit",
                "An Ideogram 4.6 edit needs exactly one selected image.",
                self._workflow_adapter.with_ideogram46_edit_request,
            )
        if self.qwen_edit_var.get():
            return SingleEdit(
                "Qwen edit",
                "A Qwen edit needs exactly one selected image.",
                self._workflow_adapter.with_qwen_edit_request,
            )
        return None

    def _on_edit_toggled(self, chosen: tk.BooleanVar) -> None:
        if chosen.get():
            for other in (self.klein_edit_var, self.ideogram46_edit_var, self.qwen_edit_var):
                if other is not chosen and other.get():
                    other.set(False)  # one edit at a time; this restores the form first
        if chosen is self.klein_edit_var:
            self.klein_engine.show(bool(chosen.get()))
        self._apply_edit_toggle(bool(chosen.get()))

    def _apply_edit_toggle(self, checked: bool) -> None:
        """The single-picture edits (Klein, Ideogram 4.6, Qwen) fix the same form values and give them back afterwards."""

        if checked:
            if self._klein_snapshot is not None:
                return  # a repeated callback while the edit stays checked never overwrites the snapshot
            self._prompt_mode_edits[self._prompt_prev_mode] = self._get_text(self.prompt_text)
            self._negative_mode_edits[self._negative_prev_mode] = self._get_text(self.negative_text)
            self._klein_snapshot = {
                "img2img": self.stage_img2img_var.get(),
                "adetailer": self.stage_adetailer_var.get(),
                "upscale": self.stage_upscale_var.get(),
                "prompt_mode": self.prompt_mode_var.get(),
                "negative_mode": self.negative_mode_var.get(),
                "batch_size": self.batch_size_var.get(),
                "prompt_edits": dict(self._prompt_mode_edits),
                "negative_edits": dict(self._negative_mode_edits),
            }
            self.stage_img2img_var.set(True)
            self.stage_adetailer_var.set(False)
            self.stage_upscale_var.set(False)
            self.prompt_mode_var.set("replace")
            self.negative_mode_var.set("replace")
            self.batch_size_var.set(1)
            return
        snapshot, self._klein_snapshot = (
            self._klein_snapshot,
            None,
        )  # transient: cleared once restored
        if snapshot is None:
            return
        self.stage_img2img_var.set(snapshot["img2img"])
        self.stage_adetailer_var.set(snapshot["adetailer"])
        self.stage_upscale_var.set(snapshot["upscale"])
        self.prompt_mode_var.set(snapshot["prompt_mode"])
        self.negative_mode_var.set(snapshot["negative_mode"])
        self.batch_size_var.set(snapshot["batch_size"])
        # The edit session's own typing must not leak into the ordinary per-mode edits.
        self._prompt_mode_edits = dict(snapshot["prompt_edits"])
        self._negative_mode_edits = dict(snapshot["negative_edits"])
        self._prompt_prev_mode = snapshot["prompt_mode"] or "append"
        self._negative_prev_mode = snapshot["negative_mode"] or "append"
        self._sync_edit_box_to_mode("prompt")
        self._sync_edit_box_to_mode("negative")
