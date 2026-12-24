"""Advanced Upscale stage card for V2 GUI."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from src.gui.layout_v2 import configure_grid_columns
from src.gui.stage_cards_v2.base_stage_card_v2 import BaseStageCardV2
from src.gui.stage_cards_v2.validation_result import ValidationResult
from src.gui.theme_v2 import BODY_LABEL_STYLE, SURFACE_FRAME_STYLE
from src.gui.view_contracts.pipeline_layout_contract import get_two_pair_form_column_specs
from src.utils.picker_order import in_picker_order


class AdvancedUpscaleStageCardV2(BaseStageCardV2):
    panel_header = "Upscale Configuration"

    def __init__(
        self, master: tk.Misc, *, controller: Any = None, theme: Any = None, **kwargs: Any
    ) -> None:
        self.controller = controller
        self.theme = theme
        self.current_input_width = 512
        self.current_input_height = 512
        self.final_dimensions_label: ttk.Label | None = None
        self._upscaler_name_map: dict[str, str] = {}
        super().__init__(master, title=self.panel_header, **kwargs)

    def _build_body(self, parent: ttk.Frame) -> None:
        self.upscaler_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="single")
        self.steps_var = tk.IntVar(value=20)
        self.denoise_var = tk.DoubleVar(value=0.35)
        self.factor_var = tk.DoubleVar(value=2.0)
        self.factor_var.trace_add("write", self._on_factor_changed)
        self.tile_size_var = tk.IntVar(value=0)
        self.face_restore_var = tk.BooleanVar(value=False)
        self.face_restore_method_var = tk.StringVar(value="CodeFormer")
        # BUGFIX: Add sampler and scheduler for upscale stage
        self.sampler_var = tk.StringVar(value="Euler a")
        self.scheduler_var = tk.StringVar(value="normal")

        upscaler_label = ttk.Label(parent, text="Upscaler", style=BODY_LABEL_STYLE)
        upscaler_label.grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.upscaler_combo = ttk.Combobox(
            parent,
            textvariable=self.upscaler_var,
            values=[],
            state="readonly",
            width=18,
            style="Dark.TCombobox",
        )
        self.upscaler_combo.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        self._attach_setting_help(
            "upscaler",
            "image.upscale",
            upscaler_label,
            self.upscaler_combo,
        )

        mode_label = ttk.Label(parent, text="Mode", style=BODY_LABEL_STYLE)
        mode_label.grid(row=0, column=2, sticky="w", padx=(0, 4))
        self.mode_combo = ttk.Combobox(
            parent,
            textvariable=self.mode_var,
            values=["single", "batch", "img2img"],
            state="readonly",
            width=12,
            style="Dark.TCombobox",
        )
        self.mode_combo.grid(row=0, column=3, sticky="ew")
        self.mode_var.trace_add("write", self._refresh_mode_state)
        self._attach_setting_help(
            "mode",
            "image.upscale.mode",
            mode_label,
            self.mode_combo,
        )

        steps_label = ttk.Label(parent, text="Steps", style=BODY_LABEL_STYLE)
        steps_label.grid(row=1, column=0, sticky="w", pady=(6, 2))
        self.steps_spin = ttk.Spinbox(
            parent,
            from_=1,
            to=150,
            increment=1,
            textvariable=self.steps_var,
            width=8,
            style="Dark.TSpinbox",
        )
        self.steps_spin.grid(row=1, column=1, sticky="ew", padx=(0, 8))
        self._attach_setting_help(
            "steps",
            "image.upscale.steps",
            steps_label,
            self.steps_spin,
        )
        denoise_label = ttk.Label(parent, text="Denoise", style=BODY_LABEL_STYLE)
        denoise_label.grid(row=1, column=2, sticky="w", pady=(6, 2))
        self.denoise_spin = ttk.Spinbox(
            parent,
            from_=0.0,
            to=1.0,
            increment=0.05,
            textvariable=self.denoise_var,
            width=8,
            style="Dark.TSpinbox",
        )
        self.denoise_spin.grid(row=1, column=3, sticky="ew")
        self._attach_setting_help(
            "denoise",
            "image.upscale.denoise",
            denoise_label,
            self.denoise_spin,
        )

        scale_label = ttk.Label(parent, text="Scale", style=BODY_LABEL_STYLE)
        scale_label.grid(row=2, column=0, sticky="w", pady=(6, 2))
        self._scale_spinbox = ttk.Spinbox(
            parent,
            from_=1.0,
            to=4.0,
            increment=0.1,
            textvariable=self.factor_var,
            width=8,
            style="Dark.TSpinbox",
        )
        self._scale_spinbox.grid(row=2, column=1, sticky="ew", padx=(0, 8))
        self._attach_setting_help(
            "scale",
            "image.upscale.scale",
            scale_label,
            self._scale_spinbox,
        )
        tile_size_label = ttk.Label(parent, text="Tile size", style=BODY_LABEL_STYLE)
        tile_size_label.grid(row=2, column=2, sticky="w", pady=(6, 2))
        self.tile_size_spin = ttk.Spinbox(
            parent,
            from_=0,
            to=4096,
            increment=16,
            textvariable=self.tile_size_var,
            width=8,
            style="Dark.TSpinbox",
        )
        self.tile_size_spin.grid(row=2, column=3, sticky="ew")
        self._attach_setting_help(
            "tile_size",
            "image.upscale.tile_size",
            tile_size_label,
            self.tile_size_spin,
        )

        # BUGFIX: Add sampler and scheduler fields for upscale
        sampler_label = ttk.Label(parent, text="Sampler", style=BODY_LABEL_STYLE)
        sampler_label.grid(row=3, column=0, sticky="w", pady=(6, 2))
        self.sampler_combo = ttk.Combobox(
            parent,
            textvariable=self.sampler_var,
            values=[
                "Euler a",
                "Euler",
                "DPM++ 2M",
                "DPM++ 2M Karras",
                "DPM++ SDE",
                "DPM++ SDE Karras",
                "DDIM",
                "PLMS",
                "UniPC",
            ],
            state="readonly",
            width=18,
            style="Dark.TCombobox",
        )
        self.sampler_combo.grid(row=3, column=1, sticky="ew", padx=(0, 8))
        self._attach_setting_help(
            "sampler",
            "image.sampler",
            sampler_label,
            self.sampler_combo,
        )

        scheduler_label = ttk.Label(parent, text="Scheduler", style=BODY_LABEL_STYLE)
        scheduler_label.grid(row=3, column=2, sticky="w", pady=(6, 2))
        self.scheduler_combo = ttk.Combobox(
            parent,
            textvariable=self.scheduler_var,
            values=["normal", "karras", "exponential", "sgm_uniform"],
            state="readonly",
            width=12,
            style="Dark.TCombobox",
        )
        self.scheduler_combo.grid(row=3, column=3, sticky="ew")
        self._attach_setting_help(
            "scheduler",
            "image.sampler.scheduler",
            scheduler_label,
            self.scheduler_combo,
        )

        # Face restore row with checkbox and method dropdown
        face_restore_frame = ttk.Frame(parent, style=SURFACE_FRAME_STYLE)
        face_restore_frame.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(6, 0))

        face_restore_check = ttk.Checkbutton(
            face_restore_frame,
            text="Face restore",
            variable=self.face_restore_var,
            style="Dark.TCheckbutton",
        )
        face_restore_check.pack(side="left")
        self._attach_setting_help(
            "face_restore",
            "image.upscale.face_restore",
            face_restore_check,
        )

        self.face_restore_method_combo = ttk.Combobox(
            face_restore_frame,
            textvariable=self.face_restore_method_var,
            values=["CodeFormer", "GFPGAN"],
            state="disabled",  # Start disabled
            width=12,
            style="Dark.TCombobox",
        )
        self.face_restore_method_combo.pack(side="left", padx=(8, 0))
        self._attach_setting_help(
            "face_restore_method",
            "image.upscale.face_restore_method",
            self.face_restore_method_combo,
        )

        # Final dimensions display
        final_size_label = ttk.Label(parent, text="Final size", style=BODY_LABEL_STYLE)
        final_size_label.grid(row=5, column=0, sticky="w", pady=(6, 2))
        self.final_dimensions_label = ttk.Label(
            parent,
            text=self._compute_final_size_text(),
            style="Dark.TLabel",
        )
        self.final_dimensions_label.grid(row=5, column=1, columnspan=3, sticky="w", pady=(6, 2))
        self._attach_setting_help(
            "final_size",
            "image.upscale.final_size",
            final_size_label,
            self.final_dimensions_label,
        )

        #: Which settings the chosen mode does not use, in plain words.
        self.mode_note_label = ttk.Label(
            parent, text="", style=BODY_LABEL_STYLE, wraplength=460, justify="left"
        )
        self.mode_note_label.grid(row=6, column=0, columnspan=4, sticky="w", pady=(6, 0))
        self.face_restore_var.trace_add("write", self._refresh_mode_state)
        self._refresh_mode_state()

        configure_grid_columns(parent, get_two_pair_form_column_specs())

    def _refresh_mode_state(self, *_: Any) -> None:
        """Switch off what the mode does not use, and say why. The values stay in the saved settings."""
        if not hasattr(self, "mode_note_label"):
            return
        mode = self.mode_var.get().strip()
        redraws = mode == "img2img"
        for spin in (self.steps_spin, self.denoise_spin):
            spin.configure(state="normal" if redraws else "disabled")
        for combo in (self.sampler_combo, self.scheduler_combo):
            combo.configure(state="readonly" if redraws else "disabled")
        restores = bool(self.face_restore_var.get())
        self.face_restore_method_combo.configure(state="readonly" if restores else "disabled")

        notes = []
        if redraws:
            notes.append("img2img redraws the whole picture at the new size with the model.")
        else:
            notes.append(
                "Steps, Denoise, Sampler and Scheduler are off: only img2img mode redraws the picture."
            )
        if mode == "batch":
            notes.append(
                "Batch sends up to 8 pictures of the same size together. They look the same as in single mode."
            )
        if restores and not redraws:
            notes.append("Forge repairs faces only in img2img mode; in this mode it ignores it.")
        self.mode_note_label.configure(text=" ".join(notes))

    def load_from_config(self, cfg: dict[str, Any]) -> None:
        section = (cfg or {}).get("upscale", {}) or {}
        upscaler_name = section.get("upscaler", "")
        # Find display name for the stored upscaler name
        upscaler_display = next(
            (d for d, n in self._upscaler_name_map.items() if n == upscaler_name), upscaler_name
        )
        self.upscaler_var.set(upscaler_display)
        self.mode_var.set(section.get("upscale_mode", "single"))
        self.steps_var.set(int(self._safe_int(section.get("steps", 20), 20)))
        self.denoise_var.set(float(self._safe_float(section.get("denoising_strength", 0.35), 0.35)))
        self.factor_var.set(
            float(
                self._safe_float(
                    section.get("upscaling_resize", section.get("upscale_factor", 2.0)), 2.0
                )
            )
        )
        self.tile_size_var.set(int(self._safe_int(section.get("tile_size", 0), 0)))
        self.face_restore_var.set(bool(section.get("face_restore", False)))
        self.face_restore_method_var.set(section.get("face_restore_method", "CodeFormer"))
        # BUGFIX: Load sampler and scheduler
        self.sampler_var.set(section.get("sampler_name", "Euler a"))
        self.scheduler_var.set(section.get("scheduler", "normal"))

    def to_config_dict(self) -> dict[str, Any]:
        upscaler_name = self._upscaler_name_map.get(
            self.upscaler_var.get(), self.upscaler_var.get().strip()
        )
        return {
            "upscale": {
                "upscaler": upscaler_name,
                "upscale_mode": self.mode_var.get().strip(),
                "steps": int(self.steps_var.get()),
                "denoising_strength": float(self.denoise_var.get()),
                "upscaling_resize": float(self.factor_var.get()),
                "tile_size": int(self.tile_size_var.get() or 0),
                "face_restore": bool(self.face_restore_var.get()),
                "face_restore_method": self.face_restore_method_var.get(),
                # BUGFIX: Include sampler and scheduler in upscale config
                "sampler_name": self.sampler_var.get(),
                "scheduler": self.scheduler_var.get(),
            }
        }

    def validate(self) -> ValidationResult:
        try:
            factor = float(self.factor_var.get())
        except Exception:
            return ValidationResult(False, "Factor must be numeric")
        if factor < 1.0:
            return ValidationResult(False, "Factor must be >= 1")
        return ValidationResult(True, None)

    def apply_resource_update(self, resources: dict[str, list[Any]] | None) -> None:
        if not resources:
            return
        upscaler_entries = resources.get("upscalers") or []
        values, mapping = self._normalize_dropdown_entries(upscaler_entries)
        self._upscaler_name_map = mapping
        self._set_combo_values(self.upscaler_combo, self.upscaler_var, values)

    @staticmethod
    def _normalize_dropdown_entries(entries: list[Any]) -> tuple[list[str], dict[str, str]]:
        seen: set[str] = set()
        values: list[str] = []
        mapping: dict[str, str] = {}
        for entry in entries:
            display = (
                getattr(entry, "display_name", None) or getattr(entry, "name", None) or str(entry)
            )
            display = str(display).strip()
            if not display or display in seen:
                continue
            seen.add(display)
            values.append(display)
            mapping[display] = getattr(entry, "name", display)
        return values, mapping

    @staticmethod
    def _set_combo_values(combo: ttk.Combobox, var: tk.StringVar, values: list[str]) -> None:
        combo["values"] = in_picker_order(values)  # the fallback below keeps the given order
        if values:
            current = var.get()
            if current in values:
                var.set(current)
            else:
                var.set(values[0])
        else:
            var.set("")

    @staticmethod
    def _safe_int(value: Any, default: int) -> int:
        try:
            return int(value)
        except Exception:
            return default

    @staticmethod
    def _safe_float(value: Any, default: float) -> float:
        try:
            return float(value)
        except Exception:
            return default

    def update_input_dimensions(self, width: int, height: int) -> None:
        """Update the input dimensions and recalculate final size."""
        self.current_input_width = width
        self.current_input_height = height
        self._update_final_dimensions_display()

    def _on_factor_changed(self, *args: Any) -> None:
        """Update final dimensions when upscale factor changes."""
        self._update_final_dimensions_display()

    def _compute_final_size_text(self) -> str:
        """Compute the final size text based on current input dimensions and factor."""
        try:
            factor = float(self.factor_var.get())
            if self.current_input_width <= 0 or self.current_input_height <= 0:
                return "— x —"
            final_width = int(self.current_input_width * factor)
            final_height = int(self.current_input_height * factor)
            if final_width <= 0 or final_height <= 0:
                return "— x —"
            return f"{final_width}x{final_height}"
        except Exception:
            return "— x —"

    def _update_final_dimensions_display(self) -> None:
        """Update the final dimensions label based on current input and factor."""
        if self.final_dimensions_label is None:
            return
        self.final_dimensions_label.config(text=self._compute_final_size_text())
