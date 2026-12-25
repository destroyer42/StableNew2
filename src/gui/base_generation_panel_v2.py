"""Base generation panel for GUI V2."""

from __future__ import annotations

import logging
import math
import tkinter as tk
from collections.abc import Callable, Iterable, Iterator, Mapping
from tkinter import ttk
from typing import Any

from src.assets.hidden_checkpoints import (
    hidden_reason,
    load_hidden,
    set_show_hidden,
    visible_checkpoints,
)
from src.assets.picker_compatibility import picker_entry, picker_model_family, vae_catalog
from src.config import app_config
from src.controller.app_controller_services.offline_model_lists import forge_note
from src.gui.generation_profile_strip import GenerationProfileStrip
from src.gui.layout_v2 import configure_grid_columns
from src.gui.model_policy_panel_projection import ModelPolicyPanelProjection
from src.gui.model_readiness_presenter import ModelReadinessPresenter
from src.gui.stage_cards_v2.base_stage_card_v2 import BaseStageCardV2
from src.gui.steps_choice import StepsChoice
from src.gui.theme_v2 import BODY_LABEL_STYLE, MUTED_LABEL_STYLE
from src.gui.view_contracts.pipeline_layout_contract import (
    COMPACT_HINT_WRAPLENGTH,
    LABEL_COLUMN_MIN_WIDTH,
    PRIMARY_CONTROL_MIN_WIDTH,
    SECONDARY_CONTROL_MIN_WIDTH,
    get_two_pair_form_column_specs,
)
from src.gui_v2.model_policy_projection import ModelControlProjection
from src.image_backends.model_policy import CONTROL_VAE, ControlMode
from src.prompting.pack_model_settings import SettingsFit, fixed_text
from src.utils import shared_ranges as ranges
from src.utils.picker_order import in_picker_order
from src.utils.webui_resource_names import (
    normalize_vae_config_value,
    strip_webui_resource_suffix,
    vae_names_match,
)

logger = logging.getLogger(__name__)


class BaseGenerationPanelV2(BaseStageCardV2):
    """Expose shared image-generation defaults for the active pipeline UI."""

    MIN_DIMENSION = 64
    MAX_DIMENSION = 4096
    GEOMETRY_HELP = (
        "Width and height are the source of truth. "
        "The size shortcut is only a helper for common resolution pairs."
    )
    LABEL_COLUMN_MIN_WIDTH = LABEL_COLUMN_MIN_WIDTH
    PRIMARY_CONTROL_MIN_WIDTH = PRIMARY_CONTROL_MIN_WIDTH
    SECONDARY_CONTROL_MIN_WIDTH = SECONDARY_CONTROL_MIN_WIDTH
    FORM_COLUMN_SPECS = get_two_pair_form_column_specs(
        primary_weight=3,
        secondary_weight=2,
        primary_min_width=160,
    )

    def __init__(
        self,
        master: tk.Misc,
        *,
        models: Iterable[str] | None = None,
        vaes: Iterable[str] | None = None,
        samplers: Iterable[str] | None = None,
        include_vae: bool = False,
        include_refresh: bool = False,
        model_adapter: object | None = None,
        vae_adapter: object | None = None,
        sampler_adapter: object | None = None,
        controller: object | None = None,
        on_change: Callable[[], None] | None = None,
        show_header: bool = True,
        embed_mode: bool = False,
        **kwargs: object,
    ) -> None:
        self._include_vae = include_vae
        self._include_refresh = include_refresh
        self._model_adapter = model_adapter
        self._vae_adapter = vae_adapter
        self._sampler_adapter = sampler_adapter
        self._controller = controller
        self._models = models
        self._vaes = vaes
        self._samplers = samplers
        # Menu presentation only: never published as resource availability or used for admission.
        self._scheduler_options: tuple[str, ...] = ()
        self._embed_mode = embed_mode
        self._on_change = on_change
        self._sync_enabled = False
        self._model_name_map: dict[str, str] = {}
        self._vae_name_map: dict[str, str] = {"No VAE (model default)": ""}
        self._preset_map: dict[str, tuple[int, int]] = {
            "512x512 (1:1)": (512, 512),
            "640x640 (1:1)": (640, 640),
            "768x768 (1:1)": (768, 768),
            "832x1216 (3:4)": (832, 1216),
            "896x1152 (7:9)": (896, 1152),
            "1024x1024 (1:1)": (1024, 1024),
            "1152x896 (9:7)": (1152, 896),
        }
        self._preset_reverse_map = {sizes: label for label, sizes in self._preset_map.items()}

        cfg = self._get_current_config()
        model_name = self._coerce_string(
            getattr(cfg, "model_name", None), app_config.get_core_model_name()
        )
        vae_name = self._coerce_string(
            getattr(cfg, "vae_name", None), app_config.get_core_vae_name()
        )
        sampler_name = self._coerce_string(
            getattr(cfg, "sampler_name", None), app_config.get_core_sampler_name()
        )
        scheduler_name = self._coerce_string(getattr(cfg, "scheduler_name", None), "")
        steps = self._coerce_int(getattr(cfg, "steps", None), app_config.get_core_steps())
        cfg_scale = self._coerce_float(
            getattr(cfg, "cfg_scale", None), app_config.get_core_cfg_scale()
        )
        width = self._coerce_int(getattr(cfg, "width", None), 768)
        height = self._coerce_int(getattr(cfg, "height", None), 768)
        seed = getattr(cfg, "seed", None)

        self.model_var = tk.StringVar(value=str(model_name))
        self.vae_var = tk.StringVar(value=str(vae_name))
        self.sampler_var = tk.StringVar(value=str(sampler_name))
        self.scheduler_var = tk.StringVar(value=str(scheduler_name))
        self.steps_var = tk.IntVar(value=int(steps))
        self.cfg_var = tk.DoubleVar(value=float(cfg_scale))
        subseed = self._coerce_int(getattr(cfg, "subseed", None), -1)
        subseed_strength = self._coerce_float(getattr(cfg, "subseed_strength", None), 0.0)

        self.width_var = tk.StringVar(value=str(int(width)))
        self.height_var = tk.StringVar(value=str(int(height)))
        self.seed_var = tk.StringVar(value="" if seed is None else str(seed))
        self.subseed_var = tk.StringVar(value="" if int(subseed) < 0 else str(int(subseed)))
        self.subseed_strength_var = tk.StringVar(value=str(float(subseed_strength)))
        self.resolution_preset_var = tk.StringVar(
            value=self._preset_label_from_dimensions(int(width), int(height))
        )

        self._model_combo: ttk.Combobox | None = None
        self._vae_combo: ttk.Combobox | None = None
        self._sampler_combo: ttk.Combobox | None = None
        self._scheduler_combo: ttk.Combobox | None = None
        self._preset_combo: ttk.Combobox | None = None
        self._width_combo: ttk.Combobox | None = None
        self._height_combo: ttk.Combobox | None = None
        self._steps_spin: ttk.Spinbox | None = None
        self._cfg_spin: ttk.Spinbox | None = None
        self._helper_label: ttk.Label | None = None
        self._picker_resources: dict[str, list[Any]] = {}
        self._vae_issue = ""
        self._compact_hint_labels: list[ttk.Label] = []
        #: Run setting -> its label and fields, for hiding what the chosen model does not use (PMF-2).
        self._setting_widgets: dict[str, tuple[tk.Widget, ...]] = {}
        self._dimension_validate_cmd = None

        if embed_mode:
            ttk.Frame.__init__(self, master)
            self._title = "Base Generation"
            self._description = None
            self._show_header = False
            self.body_frame = self
            self._build_body(self)
        else:
            super().__init__(master, title="Base Generation", show_header=show_header, **kwargs)

        self._sync_enabled = False
        self.refresh_from_adapters()
        self.apply_from_overrides(
            {
                "model": model_name,
                "vae": vae_name,
                "sampler": sampler_name,
                "scheduler": scheduler_name,
                "steps": steps,
                "cfg_scale": cfg_scale,
                "width": width,
                "height": height,
                "seed": seed,
            }
        )
        self._sync_enabled = True
        self._attach_change_traces()
        # PR-IMG-130A: truthful model-policy controls (fixed/restricted/unsupported per selected model family).
        self._model_policy_projection = ModelPolicyPanelProjection(self)
        self.model_var.trace_add("write", lambda *_: self._model_policy_projection.refresh())
        self._model_policy_projection.refresh()
        if self._vae_combo is not None:
            self._vae_combo.bind("<<ComboboxSelected>>", self._on_vae_chosen, add="+")
        # PR-IMG-MODELS-150: explicit, read-only, background readiness check (nothing runs until the button is pressed).
        self._model_readiness = ModelReadinessPresenter(
            self, self.body_frame, controller=self._controller
        )

    def _build_body(self, parent: ttk.Frame) -> None:
        self._configure_layout_columns(parent)

        row_idx = 0
        helper = ttk.Label(
            parent,
            text=self.GEOMETRY_HELP,
            style=MUTED_LABEL_STYLE,
            wraplength=420,
            justify="left",
        )
        helper.grid(row=row_idx, column=0, columnspan=4, sticky="ew", pady=(0, 8))
        self._helper_label = helper
        row_idx += 1

        model_values = in_picker_order(self._build_model_values())
        self._model_combo = self._build_combo(parent, self.model_var, model_values)
        self._build_full_width_row(
            parent,
            "Model",
            self._model_combo,
            row_idx,
            help_key="model",
            help_id="image.model",
        )
        self._model_combo.bind("<<ComboboxSelected>>", self._on_model_chosen, add="+")
        row_idx += 1

        # DATA-HOLES: shown only when a checkpoint is hidden (it never worked or is in "Not Working").
        self._show_hidden_var = tk.BooleanVar(value=load_hidden().show_hidden)
        self._show_hidden_check = ttk.Checkbutton(
            parent,
            variable=self._show_hidden_var,
            command=self._on_show_hidden_toggled,
        )
        self._show_hidden_check.grid(row=row_idx, column=1, columnspan=3, sticky="w", pady=(0, 4))
        self._show_hidden_check.grid_remove()
        row_idx += 1

        self._profile_strip = GenerationProfileStrip(
            parent, controller_getter=self._profile_controller
        )
        self._profile_strip.grid(row=row_idx, column=0, columnspan=4, sticky="ew", pady=(0, 4))
        row_idx += 1

        if self._include_vae:
            vae_values = in_picker_order(self._build_vae_values())
            self._vae_combo = self._build_combo(parent, self.vae_var, vae_values)
            self._setting_widgets["vae"] = self._build_full_width_row(
                parent,
                "VAE",
                self._vae_combo,
                row_idx,
                help_key="vae",
                help_id="image.model.vae",
            )
            row_idx += 1

        self._fixed_label = ttk.Label(
            parent, style=BODY_LABEL_STYLE, wraplength=420, justify="left"
        )
        self._fixed_label.grid(row=row_idx, column=0, columnspan=4, sticky="ew", pady=(0, 4))
        self._fixed_label.grid_remove()
        row_idx += 1

        self._sampler_combo = self._build_combo(parent, self.sampler_var, [])
        if self._samplers:
            self._sampler_combo["values"] = tuple(in_picker_order(self._samplers))
        else:
            self._sampler_combo["values"] = tuple(
                in_picker_order(
                    self._names_from_adapter(
                        self._sampler_adapter,
                        "get_sampler_names",
                        "get_available_samplers",
                    )
                )
            )
        self._build_sampler_row(parent, row_idx)
        row_idx += 2
        self._build_resolution_row(parent, row_idx)
        row_idx += 2
        self._build_seed_row(parent, row_idx)

    def _build_sampler_row(self, parent: ttk.Frame, row_idx: int) -> None:
        sampler_label = ttk.Label(parent, text="Sampler", style=BODY_LABEL_STYLE)
        sampler_label.grid(row=row_idx, column=0, sticky="w", padx=(0, 4), pady=(0, 4))
        self._sampler_combo.grid(row=row_idx, column=1, sticky="ew", padx=(0, 4), pady=(0, 4))
        self._attach_setting_help(
            "sampler",
            "image.sampler",
            sampler_label,
            self._sampler_combo,
        )
        if self._sampler_combo is not None:
            self._setting_widgets["sampler"] = (sampler_label, self._sampler_combo)

        scheduler_values = in_picker_order(self._available_schedulers())
        self._scheduler_combo = self._build_combo(parent, self.scheduler_var, scheduler_values)
        scheduler_label = ttk.Label(parent, text="Scheduler", style=BODY_LABEL_STYLE)
        scheduler_label.grid(row=row_idx, column=2, sticky="w", padx=(0, 4), pady=(0, 4))
        self._scheduler_combo.grid(row=row_idx, column=3, sticky="ew", pady=(0, 4))
        self._attach_setting_help(
            "scheduler",
            "image.sampler.scheduler",
            scheduler_label,
            self._scheduler_combo,
        )
        self._setting_widgets["scheduler"] = (scheduler_label, self._scheduler_combo)

        steps_label = ttk.Label(parent, text="Steps", style=BODY_LABEL_STYLE)
        steps_label.grid(row=row_idx + 1, column=0, sticky="w", padx=(0, 4), pady=(0, 4))
        self._steps_spin = self._build_spin(
            parent,
            self.steps_var,
            from_=ranges.MIN_STEPS,
            to=ranges.MAX_STEPS,
            increment=1,
            width=6,
        )
        self._steps_spin.grid(row=row_idx + 1, column=1, sticky="ew", padx=(0, 4), pady=(0, 4))
        self._attach_setting_help(
            "steps",
            "image.steps",
            steps_label,
            self._steps_spin,
        )
        self._setting_widgets["steps"] = (steps_label, self._steps_spin)
        self._steps_choice = StepsChoice(self._steps_spin, self.steps_var)

        cfg_label = ttk.Label(parent, text="CFG", style=BODY_LABEL_STYLE)
        cfg_label.grid(row=row_idx + 1, column=2, sticky="w", padx=(0, 4), pady=(0, 4))
        self._cfg_spin = self._build_spin(
            parent, self.cfg_var, from_=ranges.MIN_CFG, to=ranges.MAX_CFG, increment=0.5, width=6
        )
        self._cfg_spin.grid(row=row_idx + 1, column=3, sticky="ew", pady=(0, 4))
        self._attach_setting_help(
            "cfg",
            "image.cfg",
            cfg_label,
            self._cfg_spin,
        )
        self._setting_widgets["cfg_scale"] = (cfg_label, self._cfg_spin)

    def _build_resolution_row(self, parent: ttk.Frame, row_idx: int) -> None:
        preset_label = ttk.Label(parent, text="Size shortcut", style=BODY_LABEL_STYLE)
        preset_label.grid(row=row_idx, column=0, sticky="w", padx=(0, 4), pady=(0, 4))
        self._preset_combo = self._build_combo(
            parent, self.resolution_preset_var, tuple(self._preset_map.keys())
        )
        self._preset_combo.grid(row=row_idx, column=1, columnspan=3, sticky="ew", pady=(0, 4))
        self._preset_combo.bind("<<ComboboxSelected>>", self._on_resolution_preset_selected)
        self._attach_setting_help(
            "preset",
            "image.size",
            preset_label,
            self._preset_combo,
        )
        self._setting_widgets["preset"] = (preset_label, self._preset_combo)

        width_label = ttk.Label(parent, text="Width", style=BODY_LABEL_STYLE)
        width_label.grid(row=row_idx + 1, column=0, sticky="w", padx=(0, 4), pady=(0, 4))
        width_values = [
            str(i) for i in range(ranges.MIN_CREATE_SIDE, ranges.MAX_CREATE_SIDE + 1, 128)
        ]
        self._width_combo = self._build_numeric_combo(parent, self.width_var, width_values)
        self._width_combo.grid(row=row_idx + 1, column=1, sticky="ew", padx=(0, 4), pady=(0, 4))
        self._attach_setting_help(
            "width",
            "image.size.width",
            width_label,
            self._width_combo,
        )
        self._setting_widgets["width"] = (width_label, self._width_combo)

        height_label = ttk.Label(parent, text="Height", style=BODY_LABEL_STYLE)
        height_label.grid(row=row_idx + 1, column=2, sticky="w", padx=(0, 4), pady=(0, 4))
        height_values = [
            str(i) for i in range(ranges.MIN_CREATE_SIDE, ranges.MAX_CREATE_SIDE + 1, 128)
        ]
        self._height_combo = self._build_numeric_combo(parent, self.height_var, height_values)
        self._height_combo.grid(row=row_idx + 1, column=3, sticky="ew", pady=(0, 4))
        self._attach_setting_help(
            "height",
            "image.size.height",
            height_label,
            self._height_combo,
        )
        self._setting_widgets["height"] = (height_label, self._height_combo)

    def _build_seed_row(self, parent: ttk.Frame, row_idx: int) -> None:
        seed_label = ttk.Label(parent, text="Seed", style=BODY_LABEL_STYLE)
        seed_label.grid(row=row_idx, column=0, sticky="w", padx=(0, 4), pady=(0, 4))
        seed_entry = ttk.Entry(parent, textvariable=self.seed_var, style="Dark.TEntry")
        seed_entry.grid(row=row_idx, column=1, sticky="ew", padx=(0, 4), pady=(0, 4))
        self._attach_setting_help(
            "seed",
            "image.seed",
            seed_label,
            seed_entry,
        )
        seed_hint = ttk.Label(
            parent,
            text="Blank or -1 = random.",
            style=MUTED_LABEL_STYLE,
        )
        seed_hint.grid(row=row_idx, column=2, sticky="ew", padx=(0, 8), pady=(0, 4))
        self._compact_hint_labels.append(seed_hint)
        seed_button = ttk.Button(parent, text="Rand", width=6, command=self._randomize_seed)
        seed_button.grid(row=row_idx, column=3, sticky="w", pady=(0, 4))

        subseed_label = ttk.Label(parent, text="Subseed", style=BODY_LABEL_STYLE)
        subseed_label.grid(row=row_idx + 1, column=0, sticky="w", padx=(0, 4), pady=(0, 4))
        subseed_entry = ttk.Entry(parent, textvariable=self.subseed_var, style="Dark.TEntry")
        subseed_entry.grid(row=row_idx + 1, column=1, sticky="ew", padx=(0, 4), pady=(0, 4))
        self._attach_setting_help(
            "subseed",
            "image.seed.subseed",
            subseed_label,
            subseed_entry,
        )
        subseed_hint = ttk.Label(
            parent,
            text="Blank or -1 = a new one.",
            style=MUTED_LABEL_STYLE,
        )
        subseed_hint.grid(row=row_idx + 1, column=2, sticky="ew", padx=(0, 8), pady=(0, 4))
        self._compact_hint_labels.append(subseed_hint)
        subseed_button = ttk.Button(parent, text="Rand", width=6, command=self._randomize_subseed)
        subseed_button.grid(row=row_idx + 1, column=3, sticky="w", pady=(0, 4))
        row = (subseed_label, subseed_entry, subseed_hint, subseed_button)
        self._setting_widgets["subseed"] = row

        subseed_strength_label = ttk.Label(parent, text="Subseed Strength", style=BODY_LABEL_STYLE)
        subseed_strength_label.grid(row=row_idx + 2, column=0, sticky="w", padx=(0, 4), pady=(0, 4))
        self._compact_hint_labels.append(subseed_strength_label)
        subseed_strength_entry = ttk.Entry(
            parent, textvariable=self.subseed_strength_var, style="Dark.TEntry"
        )
        subseed_strength_entry.grid(
            row=row_idx + 2,
            column=1,
            columnspan=3,
            sticky="ew",
            padx=(0, 4),
            pady=(0, 4),
        )
        self._attach_setting_help(
            "subseed_strength",
            "image.seed.subseed_strength",
            subseed_strength_label,
            subseed_strength_entry,
        )
        self._setting_widgets["subseed_strength"] = (subseed_strength_label, subseed_strength_entry)

    def show_settings_fit(self, fit: SettingsFit) -> None:
        """Hide the settings the chosen model does not use and say its fixed values in one line (PMF-2).

        The variables are not touched: ``ModelPolicyPanelProjection`` keeps and restores the operator's values.
        """

        hidden = set(fit.hidden)
        if {"width", "height"} <= hidden:
            hidden.add("preset")  # the shortcut only fills in width and height
        for key, widgets in self._setting_widgets.items():
            for widget in widgets:
                if key in hidden:
                    widget.grid_remove()
                else:
                    widget.grid()  # ``grid_remove`` kept its options
        text = fixed_text(fit.fixed)
        self._fixed_label.configure(text=text)
        if text:
            self._fixed_label.grid()
        else:
            self._fixed_label.grid_remove()

    def show_step_choices(self, choices: tuple[tuple[int, str], ...]) -> None:
        """A few plain step choices in the Steps box's place; none restores the box."""
        self._steps_choice.show(choices)

    def set_compact_layout(self, compact: bool) -> None:
        """Wrap the unwrapped hint labels while the Pipeline is narrow (PR-GUI-100); reversible, no widget moves."""
        for label in self._compact_hint_labels:
            label.configure(wraplength=COMPACT_HINT_WRAPLENGTH if compact else 0)

    def _configure_layout_columns(self, parent: ttk.Frame) -> None:
        configure_grid_columns(
            parent,
            self.FORM_COLUMN_SPECS,
        )

    def _attach_change_traces(self) -> None:
        for var in (
            self.model_var,
            self.vae_var,
            self.sampler_var,
            self.scheduler_var,
            self.steps_var,
            self.cfg_var,
            self.width_var,
            self.height_var,
            self.seed_var,
            self.subseed_var,
            self.subseed_strength_var,
        ):
            try:
                var.trace_add("write", lambda *_: self._on_value_changed())
            except Exception:
                pass

    def _profile_controller(self) -> Any:
        return getattr(self._controller, "generation_profiles", None)

    def _on_model_chosen(self, _event: object = None) -> None:
        """The operator picked a checkpoint: let the profile controller apply that model's preferred profile."""
        self._vae_issue = ""
        profiles = self._profile_controller()
        if profiles is not None:
            try:
                profiles.on_model_chosen(self._normalize_model_name(self.model_var.get()))
            except Exception:  # noqa: BLE001 - a profile problem never blocks choosing a model
                logger.debug("generation profile application failed", exc_info=True)

        self._refresh_picker_status()

    def _on_vae_chosen(self, _event: object = None) -> None:
        self._vae_issue = ""
        profiles = self._profile_controller()
        if profiles is not None:
            profiles.note_vae_chosen()
        self._show_picker_status()

    def _on_value_changed(self) -> None:
        if not self._sync_enabled:
            return
        strip = getattr(self, "_profile_strip", None)
        if strip is not None:
            strip.schedule_refresh()
        controller = self._controller
        model_name = self._normalize_model_name(self.model_var.get())
        vae_name = self._normalize_vae_name(self.vae_var.get())
        if controller is not None:
            try:
                if hasattr(controller, "on_model_selected"):
                    controller.on_model_selected(model_name)
            except Exception:
                pass
            try:
                if hasattr(controller, "on_vae_selected"):
                    controller.on_vae_selected(vae_name)
            except Exception:
                pass
            try:
                if hasattr(controller, "on_sampler_selected"):
                    controller.on_sampler_selected(self.sampler_var.get().strip())
            except Exception:
                pass
            try:
                if hasattr(controller, "on_scheduler_selected"):
                    controller.on_scheduler_selected(self.scheduler_var.get().strip())
            except Exception:
                pass
            try:
                if hasattr(controller, "on_resolution_changed"):
                    controller.on_resolution_changed(
                        self._safe_int(self.width_var.get(), 768),
                        self._safe_int(self.height_var.get(), 768),
                    )
            except Exception:
                pass
        self._update_current_config()
        if callable(self._on_change):
            try:
                self._on_change()
            except Exception:
                pass

    def _update_current_config(self) -> None:
        controller = self._controller
        if controller is None:
            return
        state = getattr(controller, "state", None)
        cfg = getattr(state, "current_config", None)
        if cfg is None:
            return
        try:
            cfg.model_name = self._normalize_model_name(self.model_var.get())
            cfg.vae_name = self._normalize_vae_name(self.vae_var.get())
            cfg.sampler_name = self.sampler_var.get().strip()
            cfg.scheduler_name = self.scheduler_var.get().strip()
            cfg.steps = self._safe_int(self.steps_var.get(), 20)
            cfg.cfg_scale = self._safe_float(self.cfg_var.get(), 7.0)
            cfg.width = self._safe_int(self.width_var.get(), 768)
            cfg.height = self._safe_int(self.height_var.get(), 768)
            seed_text = str(self.seed_var.get()).strip()
            if not seed_text or seed_text == "-1":
                cfg.seed = None
            else:
                cfg.seed = self._safe_int(seed_text, -1)
            subseed_text = str(self.subseed_var.get()).strip()
            cfg.subseed = (
                -1 if not subseed_text or subseed_text == "-1" else self._safe_int(subseed_text, -1)
            )
            cfg.subseed_strength = self._safe_float(self.subseed_strength_var.get(), 0.0)
        except Exception:
            pass

    def _get_current_config(self) -> Any | None:
        controller = self._controller
        if not controller:
            return None
        state = getattr(controller, "state", None)
        if not state:
            return None
        return getattr(state, "current_config", None)

    def _available_schedulers(self) -> tuple[str, ...]:
        controller = self._controller
        if controller and hasattr(controller, "get_available_schedulers"):
            try:
                values = [str(v) for v in (controller.get_available_schedulers() or []) if v]
                return tuple(values)
            except Exception:
                return ()
        return ()

    def refresh_from_adapters(self) -> None:
        # READY observers must project the same published catalogs as resource listeners.
        # AppController has no scheduler adapter accessor; querying it again used to
        # erase the scheduler list after a successful resource publication.
        resources = self._published_resources()
        if resources is not None:
            self.apply_resource_update(resources)
            return
        try:
            models = self._build_model_values()
            vaes = self._build_vae_values()
            samplers = self._names_from_adapter(
                self._sampler_adapter,
                "get_sampler_names",
                "get_available_samplers",
            )
            schedulers = self._available_schedulers()
            self._update_combo(self._model_combo, self.model_var, models)
            self._update_combo(self._vae_combo, self.vae_var, vaes)
            self._update_combo(self._sampler_combo, self.sampler_var, samplers)
            self._update_combo(self._scheduler_combo, self.scheduler_var, schedulers)
        except Exception:
            pass

    def _published_resources(self) -> dict[str, list[Any]] | None:
        resources = getattr(getattr(self._controller, "app_state", None), "resources", None)
        if not isinstance(resources, Mapping):
            return None
        catalogs = {}
        for key in ("models", "vaes", "samplers", "schedulers"):
            entries = resources.get(key, [])
            if not isinstance(entries, (list, tuple)):
                return None
            catalogs[key] = list(entries)
        return catalogs

    def apply_resource_update(self, resources: dict[str, list[Any]]) -> None:
        """Project catalogs without replacing operator intent or bypassing model policy."""
        sync_enabled = self._sync_enabled
        self._sync_enabled = False
        try:
            self._apply_resource_catalogs(resources)
        finally:
            self._sync_enabled = sync_enabled
        self._update_current_config()

    def _show_hidden_count(self, count: int) -> None:
        check = getattr(self, "_show_hidden_check", None)
        if check is None:
            return
        if not count:
            check.grid_remove()
            return
        check.configure(text=f"Show hidden checkpoints ({count})")
        check.grid()

    def _on_show_hidden_toggled(self) -> None:
        try:
            set_show_hidden(self._show_hidden_var.get())
        except OSError:
            logger.warning("The hidden checkpoint setting could not be saved", exc_info=True)
            self._show_hidden_var.set(load_hidden().show_hidden)
            return
        if models := self._picker_resources.get("models"):
            self.apply_resource_update({"models": models})

    def _apply_resource_catalogs(self, resources: dict[str, list[Any]]) -> None:
        entries = resources.get("models")
        if entries:
            self._picker_resources["models"] = entries
            current = self.model_var.get()
            identity = self._normalize_model_name(current)
            mapping: dict[str, str] = {}
            hidden_list = load_hidden()
            hidden_count = 0
            for entry in entries:
                evidence = getattr(entry, "picker", None)
                if evidence is not None and evidence.excluded:
                    continue
                internal = str(getattr(entry, "name", entry))
                if hidden_reason(entry, hidden_list):
                    hidden_count += 1
                    # The checkpoint already selected stays offered, so a saved choice is not lost.
                    if not hidden_list.show_hidden and internal != identity:
                        continue
                display = strip_webui_resource_suffix(getattr(entry, "display_name", internal))
                if evidence is not None:
                    if evidence.refusal:
                        # N1: an unqualified model runs with a warning; only a real block says it cannot run.
                        display += " (unqualified)" if evidence.warning else " (unsupported)"
                    elif not evidence.recognized:
                        display += " (unverified)"
                if display in mapping and mapping[display] != internal:
                    display = f"{display} [{internal}]"
                mapping[display] = internal
            from src.image_backends.model_backend_routing import offered_backend_models

            for display, internal in offered_backend_models():
                mapping.setdefault(display, internal)
            matches = [display for display, internal in mapping.items() if identity == internal]
            if not matches and identity:
                entry = picker_entry(entries, identity)
                if entry is not None and not getattr(
                    getattr(entry, "picker", None), "excluded", False
                ):
                    name = str(getattr(entry, "name", entry))
                    matches = [display for display, internal in mapping.items() if name == internal]
            self._model_name_map = mapping
            self._show_hidden_count(hidden_count)
            if self._model_combo is not None:
                self._model_combo["values"] = tuple(in_picker_order(mapping))
                if len(matches) == 1:
                    self.model_var.set(matches[0])
                elif identity:
                    # Preserve the saved internal name without offering the excluded or absent file.
                    if current in mapping:
                        self.model_var.set(identity)
                    self._model_name_map[self.model_var.get()] = identity
                elif mapping:
                    self.model_var.set(next(iter(mapping)))
        if resources.get("vaes"):
            self._picker_resources["vaes"] = resources["vaes"]
        for key, combo, variable in (
            ("samplers", self._sampler_combo, self.sampler_var),
            ("schedulers", self._scheduler_combo, self.scheduler_var),
        ):
            if resources.get(key):
                values = [str(getattr(entry, "name", entry)) for entry in resources[key]]
                self._update_combo(combo, variable, values)
            elif key == "schedulers":
                # A saved config can restore an empty widget from its last displayed menu.
                # Authoritative AppState remains empty so consumers still invalidate stale work.
                self._update_combo(combo, variable, self._scheduler_options)
        projection = getattr(self, "_model_policy_projection", None)
        if projection is not None:
            projection.refresh()  # resource delivery must never unlock/overwrite fixed controls
        self._refresh_picker_status()

    def _refresh_picker_status(self) -> None:
        model = self._normalize_model_name(self.model_var.get())
        projection = getattr(self, "_model_policy_projection", None)
        policy = projection.last_projection.policy if projection is not None else None
        family = picker_model_family(self._picker_resources.get("models", ()), model, policy)
        entries = self._picker_resources.get("vaes", ())
        options = vae_catalog(entries, family)
        if options is not None and self._vae_combo is not None:
            default = "No VAE (model default)"
            current = self._normalize_vae_name(self.vae_var.get())
            mapping = {default: ""}
            for entry in entries:
                name = str(getattr(entry, "name", entry))
                if name in options.offered:
                    label = normalize_vae_config_value(getattr(entry, "display_name", name)) or name
                    if name not in options.verified and getattr(entry, "picker", None) is not None:
                        label += " (unverified)"
                    if label in mapping and mapping[label] != name:
                        label = f"{label} [{name}]"
                    mapping[label] = name
            self._vae_combo["values"] = tuple(in_picker_order(mapping))
            self._vae_name_map = mapping
            if policy is None or policy.control(CONTROL_VAE).mode is ControlMode.CONFIGURABLE:
                selected = options.resolve(current)
                if selected is None:
                    self._vae_issue = f"VAE '{current}' was reset to model default because it is incompatible or unavailable."
                label = next(
                    (label for label, name in mapping.items() if name == selected), default
                )
                if self.vae_var.get() != label:
                    self.vae_var.set(label)
        self._show_picker_status()

    def _show_picker_status(self) -> None:
        helper = self._helper_label
        if helper is None:
            return
        projection = getattr(self, "_model_policy_projection", None)
        projected = projection.last_projection if projection is not None else None
        entries = self._picker_resources.get("models", ())
        model = self._normalize_model_name(self.model_var.get())
        entry = picker_entry(entries, model) if model else None
        refusal = getattr(getattr(entry, "picker", None), "refusal", "")
        if projected and projected.constrained and not refusal:
            return  # The executable policy owns its controls and explanation.
        if refusal:
            text = refusal
        elif projected and projected.blocking:
            text = projected.blocking
        elif (
            entries
            and model
            and self._model_combo is not None
            and self.model_var.get() not in self._model_combo["values"]
        ):
            text = self._unavailable_model_message(self.model_var.get())
        else:
            text = forge_note(self._controller) or self._vae_issue or self.GEOMETRY_HELP
        helper.configure(text=text)

    @staticmethod
    def _unavailable_model_message(model: str) -> str:
        return (
            f"Selected model unavailable: {model}. Refresh resources or select an available model."
        )

    def _names_from_adapter(
        self,
        adapter: object | None,
        adapter_method_name: str,
        controller_method_name: str | None = None,
    ) -> list[str]:
        if self._controller is not None and controller_method_name is not None:
            controller_method = getattr(self._controller, controller_method_name, None)
            if controller_method is not None and callable(controller_method):
                try:
                    result = controller_method()
                    if result:
                        names: list[str] = []
                        for item in result:
                            if hasattr(item, "display_name") and item.display_name:
                                names.append(str(item.display_name))
                            elif hasattr(item, "name") and item.name:
                                names.append(str(item.name))
                            else:
                                names.append(str(item))
                        return [name for name in names if name]
                except Exception:
                    pass
        if adapter is None:
            return []
        method = getattr(adapter, adapter_method_name, None)
        if method is None or not callable(method):
            return []
        try:
            result = method()
            return [str(name) for name in (result or []) if name]
        except Exception:
            return []

    def _update_combo(
        self,
        combo: ttk.Combobox | None,
        variable: tk.Variable,
        values: Iterable[str],
        *,
        selection: str | None = None,
    ) -> None:
        if combo is None:
            return
        current = str(variable.get())
        new_values = tuple(values)
        if not new_values:
            return  # missing/failed resource response is not an instruction to clear intent
        if variable is self.scheduler_var:
            self._scheduler_options = new_values
        # Only what is shown is sorted: the fallback below stays the backend's own first entry.
        combo["values"] = tuple(in_picker_order(new_values))
        reverse_lookup = {}
        if variable is self.model_var:
            reverse_lookup = {
                internal: display for display, internal in self._model_name_map.items()
            }
        elif variable is self.vae_var:
            reverse_lookup = {internal: display for display, internal in self._vae_name_map.items()}
        if current in new_values:
            return
        elif selection is not None:
            variable.set(selection)
        elif current in reverse_lookup and reverse_lookup[current] in new_values:
            variable.set(reverse_lookup[current])
        elif variable is self.model_var and current:
            if self._helper_label is not None:
                self._helper_label.configure(text=self._unavailable_model_message(current))
        elif new_values:
            variable.set(new_values[0])

    def _build_full_width_row(
        self,
        parent: ttk.Frame,
        label: str,
        widget: tk.Widget,
        row_idx: int,
        *,
        help_key: str | None = None,
        help_id: str | None = None,
    ) -> tuple[tk.Widget, ...]:
        label_widget = ttk.Label(parent, text=label, style=BODY_LABEL_STYLE)
        label_widget.grid(row=row_idx, column=0, sticky="w", padx=(0, 8), pady=(0, 4))
        widget.grid(row=row_idx, column=1, columnspan=3, sticky="ew", pady=(0, 4))
        if help_key and help_id:
            self._attach_setting_help(help_key, help_id, label_widget, widget)
        return (label_widget, widget)

    def _build_combo(
        self,
        parent: ttk.Frame,
        variable: tk.Variable,
        values: Iterable[str],
        *,
        readonly: bool = True,
    ) -> ttk.Combobox:
        return ttk.Combobox(
            parent,
            textvariable=variable,
            values=tuple(values),
            state="readonly" if readonly else "normal",
            style="Dark.TCombobox",
        )

    def _build_numeric_combo(
        self, parent: ttk.Frame, variable: tk.StringVar, values: Iterable[str]
    ) -> ttk.Combobox:
        combo = self._build_combo(parent, variable, values, readonly=False)
        if self._dimension_validate_cmd is None:
            self._dimension_validate_cmd = parent.register(self._validate_dimension_input)
        combo.configure(
            validate="key",
            validatecommand=(self._dimension_validate_cmd, "%P"),
        )
        combo.bind("<<ComboboxSelected>>", self._on_dimension_commit)
        combo.bind("<FocusOut>", self._on_dimension_commit)
        combo.bind("<Return>", self._on_dimension_commit)
        return combo

    def _build_spin(
        self,
        parent: ttk.Frame,
        variable: tk.Variable,
        *,
        from_: float,
        to: float,
        increment: float,
        width: int | None = None,
    ) -> ttk.Spinbox:
        kwargs: dict[str, Any] = {
            "from_": from_,
            "to": to,
            "increment": increment,
            "textvariable": variable,
            "style": "Dark.TSpinbox",
        }
        if width:
            kwargs["width"] = width
        return ttk.Spinbox(parent, **kwargs)

    def _on_resolution_preset_selected(self, _event: object = None) -> None:
        preset = self.resolution_preset_var.get()
        width, height = self._preset_map.get(preset, self._parse_preset_label(preset))
        self.width_var.set(str(width))
        self.height_var.set(str(height))
        self._sync_resolution_label_from_dimensions()

    def _on_dimension_commit(self, _event: object = None) -> None:
        self.width_var.set(str(self._normalize_dimension_value(self.width_var.get(), 768)))
        self.height_var.set(str(self._normalize_dimension_value(self.height_var.get(), 768)))
        self._sync_resolution_label_from_dimensions()

    def _sync_resolution_label_from_dimensions(self) -> None:
        width = self._normalize_dimension_value(self.width_var.get(), 768)
        height = self._normalize_dimension_value(self.height_var.get(), 768)
        target = self._preset_label_from_dimensions(width, height)
        if self.resolution_preset_var.get() != target:
            self.resolution_preset_var.set(target)

    def _randomize_seed(self) -> None:
        import random

        self.seed_var.set(str(random.randint(0, ranges.MAX_IMAGE_SEED)))

    def _randomize_subseed(self) -> None:
        import random

        self.subseed_var.set(str(random.randint(0, ranges.MAX_IMAGE_SEED)))

    def _validate_dimension_input(self, proposed: str) -> bool:
        if proposed == "":
            return True
        if not proposed.isdigit():
            return False
        try:
            return int(proposed) <= self.MAX_DIMENSION
        except ValueError:
            return False

    def _normalize_dimension_value(self, value: object, default: int) -> int:
        normalized = self._safe_int(value, default)
        return max(self.MIN_DIMENSION, min(self.MAX_DIMENSION, normalized))

    def get_overrides(self) -> dict[str, object]:
        width = self._safe_int(self.width_var.get(), 768)
        height = self._safe_int(self.height_var.get(), 768)
        seed_text = str(self.seed_var.get()).strip()
        seed_value: int | None
        if not seed_text or seed_text == "-1":
            seed_value = None
        else:
            seed_value = self._safe_int(seed_text, -1)
        subseed_text = str(self.subseed_var.get()).strip()
        subseed_value = (
            -1 if not subseed_text or subseed_text == "-1" else self._safe_int(subseed_text, -1)
        )
        return {
            "model": self._normalize_model_name(self.model_var.get()),
            "model_name": self._normalize_model_name(self.model_var.get()),
            "vae_name": self._normalize_vae_name(self.vae_var.get()),
            "vae": self._normalize_vae_name(self.vae_var.get()),
            "sampler": self.sampler_var.get().strip(),
            "scheduler": self.scheduler_var.get().strip(),
            "steps": self._safe_int(self.steps_var.get(), 20),
            "cfg_scale": self._safe_float(self.cfg_var.get(), 7.0),
            "resolution_preset": self._preset_value_from_label(
                self._preset_label_from_dimensions(width, height)
            ),
            "width": width,
            "height": height,
            "ratio": self._format_ratio(width, height),
            "seed": seed_value,
            "subseed": subseed_value,
            "subseed_strength": self._safe_float(self.subseed_strength_var.get(), 0.0),
        }

    def apply_from_overrides(self, overrides: dict[str, object]) -> None:
        if not overrides:
            return
        self._sync_enabled = False
        try:
            model_value = str(
                overrides.get("model") or overrides.get("model_name") or self.model_var.get()
            )
            model_display = self._display_model_name(model_value)
            self.model_var.set(model_display)
            vae_value = str(overrides.get("vae") or overrides.get("vae_name") or self.vae_var.get())
            vae_display = self._display_vae_name(vae_value)
            self.vae_var.set(vae_display)
            self.sampler_var.set(
                str(
                    overrides.get("sampler")
                    or overrides.get("sampler_name")
                    or self.sampler_var.get()
                )
            )
            self.scheduler_var.set(str(overrides.get("scheduler") or self.scheduler_var.get()))
            self.steps_var.set(self._safe_int(overrides.get("steps", self.steps_var.get()), 20))
            self.cfg_var.set(self._safe_float(overrides.get("cfg_scale", self.cfg_var.get()), 7.0))
            width = overrides.get("width")
            height = overrides.get("height")
            if width is not None and height is not None:
                self.width_var.set(str(self._safe_int(width, 768)))
                self.height_var.set(str(self._safe_int(height, 768)))
                self.resolution_preset_var.set(
                    self._preset_label_from_dimensions(
                        self._safe_int(width, 768), self._safe_int(height, 768)
                    )
                )
            else:
                preset = overrides.get("resolution_preset")
                if preset:
                    self.resolution_preset_var.set(self._preset_label_from_value(str(preset)))
                    self._on_resolution_preset_selected()
            seed = overrides.get("seed")
            self.seed_var.set("" if seed in (None, "", -1, "-1") else str(self._safe_int(seed, -1)))
            subseed = overrides.get("subseed")
            self.subseed_var.set(
                "" if subseed in (None, "", -1, "-1") else str(self._safe_int(subseed, -1))
            )
            subseed_strength = overrides.get("subseed_strength")
            if subseed_strength is not None:
                self.subseed_strength_var.set(str(self._safe_float(subseed_strength, 0.0)))
        finally:
            self._sync_enabled = True
        resources = self._published_resources()
        if resources is not None:
            self.apply_resource_update(resources)
        projection = getattr(self, "_model_policy_projection", None)
        if projection is not None:
            projection.refresh()
        self._refresh_picker_status()
        self._update_current_config()
        if callable(self._on_change):
            try:
                self._on_change()
            except Exception:
                pass

    def apply_profile_values(self, values: Mapping[str, object]) -> None:
        """Set only the named working values (profile setting names, plus ``model``); every other control is untouched."""
        if not values:
            return
        self._sync_enabled = False
        try:
            if values.get("model"):
                self.model_var.set(self._display_model_name(str(values["model"])))
            if "vae" in values and values["vae"] is not None:
                self.vae_var.set(self._display_vae_name(values["vae"]))
            if values.get("sampler_name"):
                self.sampler_var.set(str(values["sampler_name"]))
            if values.get("scheduler") is not None and "scheduler" in values:
                self.scheduler_var.set(str(values["scheduler"]))
            if values.get("steps") is not None:
                self.steps_var.set(self._safe_int(values["steps"], 20))
            if values.get("cfg_scale") is not None:
                self.cfg_var.set(self._safe_float(values["cfg_scale"], 7.0))
            if values.get("width") is not None:
                self.width_var.set(str(self._safe_int(values["width"], 768)))
            if values.get("height") is not None:
                self.height_var.set(str(self._safe_int(values["height"], 768)))
            if values.get("width") is not None or values.get("height") is not None:
                self.resolution_preset_var.set(
                    self._preset_label_from_dimensions(
                        self._safe_int(self.width_var.get(), 768),
                        self._safe_int(self.height_var.get(), 768),
                    )
                )
        finally:
            self._sync_enabled = True
        projection = getattr(self, "_model_policy_projection", None)
        if projection is not None:
            projection.refresh()
        self._refresh_picker_status()
        self._update_current_config()
        if callable(self._on_change):
            try:
                self._on_change()
            except Exception:  # noqa: BLE001
                logger.debug("change callback failed after applying profile values", exc_info=True)

    def project_checkpoint_candidates(
        self, model_names: Iterable[str]
    ) -> Iterator[ModelControlProjection]:
        """Expose the Base Generation policy and backend authority for read-only candidate discovery."""
        return self._model_policy_projection.project_checkpoint_candidates(model_names)

    def model_choices(self) -> list[tuple[str, str]]:
        """The checkpoints the picker offers, as ``(display, internal name)`` (N5 batch builder)."""
        return list(self._model_name_map.items())

    def selected_model_name(self) -> str:
        """The picked checkpoint's internal name ('' when none)."""
        return self._normalize_model_name(self.model_var.get())

    def _normalize_model_name(self, raw: object) -> str:
        value = str(raw or "").strip()
        if not value:
            return ""
        return self._model_name_map.get(value, value)

    def _normalize_vae_name(self, raw: object) -> str:
        value = str(raw or "").strip()
        if not value:
            return ""
        if value in self._vae_name_map:
            return self._vae_name_map[value]
        return normalize_vae_config_value(value)

    def _display_model_name(self, internal_name: object) -> str:
        value = str(internal_name or "").strip()
        if not value:
            return ""
        for display, internal in self._model_name_map.items():
            if internal == value:
                return display
        return value

    def _display_vae_name(self, internal_name: object) -> str:
        value = str(internal_name or "").strip()
        if not value:
            return "No VAE (model default)"
        matches = [display for display, internal in self._vae_name_map.items() if internal == value]
        if not matches:
            matches = [
                display
                for display, internal in self._vae_name_map.items()
                if vae_names_match(internal, value)
            ]
        return matches[0] if len(matches) == 1 else value

    @staticmethod
    def _safe_int(value: object, default: int) -> int:
        try:
            return int(float(str(value)))
        except Exception:
            return default

    @staticmethod
    def _safe_float(value: object, default: float) -> float:
        try:
            return float(str(value))
        except Exception:
            return default

    @staticmethod
    def _coerce_string(value: object, default: str) -> str:
        if value is None:
            return default
        if isinstance(value, str):
            return value or default
        return default

    @classmethod
    def _coerce_int(cls, value: object, default: int) -> int:
        if value is None:
            return default
        return cls._safe_int(value, default)

    @classmethod
    def _coerce_float(cls, value: object, default: float) -> float:
        if value is None:
            return default
        return cls._safe_float(value, default)

    @staticmethod
    def _format_ratio(width: int, height: int) -> str:
        if width <= 0 or height <= 0:
            return "1:1"
        divisor = math.gcd(width, height) or 1
        return f"{width // divisor}:{height // divisor}"

    def _preset_value_from_label(self, label: str) -> str:
        return label.split(" ", 1)[0]

    def _preset_label_from_value(self, value: str) -> str:
        try:
            width, height = map(int, value.split("x"))
        except Exception:
            return value
        return self._preset_label_from_dimensions(width, height)

    def _preset_label_from_dimensions(self, width: int, height: int) -> str:
        return self._preset_reverse_map.get(
            (width, height),
            f"{width}x{height} ({self._format_ratio(width, height)})",
        )

    def _parse_preset_label(self, label: str) -> tuple[int, int]:
        try:
            base = label.split(" ", 1)[0]
            width, height = map(int, base.split("x"))
            return width, height
        except Exception:
            return 768, 768

    def _build_model_values(self) -> tuple[str, ...]:
        controller = self._controller
        if controller is not None and hasattr(controller, "list_models"):
            values: list[str] = []
            mapping: dict[str, str] = {}
            try:
                for item in visible_checkpoints(
                    controller.list_models() or [], keep=(str(self.model_var.get()),)
                ):
                    display = (
                        getattr(item, "display_name", None)
                        or getattr(item, "name", None)
                        or str(item)
                    )
                    internal = getattr(item, "name", None) or str(item)
                    if display:
                        values.append(str(display))
                        mapping[str(display)] = str(internal)
            except Exception:
                values = []
                mapping = {}
            if values:
                self._model_name_map = mapping
                return self._with_backend_models(values)
        values = tuple(
            self._models
            or self._names_from_adapter(self._model_adapter, "get_model_names", "list_models")
        )
        self._model_name_map = {value: value for value in values}
        return self._with_backend_models(list(values))

    def _with_backend_models(self, values: list[str]) -> tuple[str, ...]:
        """Append installed models that run on their own backend (PR-IMG-120 Ideogram 4); they never need the WebUI."""

        from src.image_backends.model_backend_routing import offered_backend_models

        for display, internal in offered_backend_models():
            if display not in self._model_name_map:
                values.append(display)
                self._model_name_map[display] = internal
        return tuple(values)

    def _build_vae_values(self) -> tuple[str, ...]:
        controller = self._controller
        if controller is not None and hasattr(controller, "list_vaes"):
            values = ["No VAE (model default)"]
            mapping: dict[str, str] = {"No VAE (model default)": ""}
            try:
                for item in controller.list_vaes() or []:
                    display = (
                        getattr(item, "display_name", None)
                        or getattr(item, "name", None)
                        or str(item)
                    )
                    internal = getattr(item, "name", None) or str(item)
                    if display:
                        values.append(str(display))
                        mapping[str(display)] = str(internal)
            except Exception:
                values = ["No VAE (model default)"]
                mapping = {"No VAE (model default)": ""}
            self._vae_name_map = mapping
            return tuple(values)
        values = tuple(
            self._vaes or self._names_from_adapter(self._vae_adapter, "get_vae_names", "list_vaes")
        )
        full_values = ("No VAE (model default)",) + values
        self._vae_name_map = {"No VAE (model default)": "", **{value: value for value in values}}
        return full_values


__all__ = ["BaseGenerationPanelV2"]
