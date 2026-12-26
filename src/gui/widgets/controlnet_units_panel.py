"""Guided authoring of up to two ordered ControlNet units; resource discovery is off Tk, never a compiler.

The slot's ``controlnet.v1`` declaration (a plain JSON value) is the single source of truth. The panel renders it and every
operator edit produces a new declaration that the parent persists through the workspace state (PR-GUI-UX-550 adds the
guided purpose choice, reference-map browser, model guidance and readiness text on top of the PR-IMG-CNET-220 form).
Friendly labels are presentation only: the persisted modality stays ``openpose``, ``canny`` or ``depth``.

Nothing here builds a backend payload, probes Forge, hashes a file on Tk or decides execution. Selecting, refreshing and
inspecting never change or save a declaration; a saved value the resources cannot satisfy is shown with the reason and
kept. The readiness text is the *editor* check; Preview and Forge admission remain the authorities.
"""

from __future__ import annotations

import copy
import queue
import tkinter as tk
from collections.abc import Callable
from functools import partial
from pathlib import Path
from tkinter import ttk
from typing import Any, cast

from src.assets.controlnet_structure import list_controlnet_models
from src.conditioning import identity_unit as face
from src.conditioning.controlnet import CONTRACT, MAX_TOTAL_UNITS, MAX_UNITS, MODALITIES
from src.conditioning.openpose import (
    CONTROL_MODES,
    DEFAULT_GUIDANCE_END,
    DEFAULT_GUIDANCE_START,
    DEFAULT_WEIGHT,
    MAX_WEIGHT,
    MIN_WEIGHT,
    RESIZE_MODES,
)
from src.conditioning.openpose_catalog import (
    LibraryEntry,
    LibraryListing,
    controlnet_folder,
    reference_entries,
    refresh_listing,
)
from src.conditioning.openpose_library import identity_reference_root, library_root
from src.conditioning.pose_advisories import (
    RESIZE_FILL,
    PoseFileFacts,
    library_advisories,
    survey_library,
)
from src.controller.content_visibility_resolver import REDACTED_TEXT, ContentVisibilityResolver
from src.gui.help_tooltip import attach_help
from src.gui.widgets.pose_set_dialog import open_pose_set_dialog
from src.gui.widgets.reference_map_browser import ReferenceMapBrowser, Runner
from src.gui.widgets.reference_map_dialog import ReferenceMapDialog
from src.gui_v2.controlnet_guidance import (
    CONTROL_MODE_HELP,
    EMPTY_LIBRARY_HELP,
    GUIDANCE_HELP,
    MODALITY_GUIDES,
    MODALITY_LABELS,
    NO_PREPROCESSING_NOTE,
    RESIZE_HELP,
    SCOPE_NOTE,
    STRENGTH_HELP,
    accepts_new_unit,
    advanced_is_customized,
    default_weight,
    describe_readiness,
    documented_models,
    guide_text,
    modality_from_label,
    modality_label,
    model_choices,
    new_unit,
    ordered_summary,
    recommended_model,
    target_notice,
    unit_choice_label,
)
from src.image_backends.lora_weight_range import FAMILY_Z_IMAGE
from src.utils.picker_order import in_picker_order, picker_key

_NUMERIC = {
    "weight": (MIN_WEIGHT, MAX_WEIGHT),
    "guidance_start": (0.0, 1.0),
    "guidance_end": (0.0, 1.0),
}
_NUMERIC_DEFAULTS = {
    "weight": DEFAULT_WEIGHT,
    "guidance_start": DEFAULT_GUIDANCE_START,
    "guidance_end": DEFAULT_GUIDANCE_END,
}
#: Wrapped help text follows the panel width between these bounds, so it never forces horizontal scrolling in a narrow
#: window and stays readable in a wide one.
_WRAP_MIN = 200
_WRAP_MAX = 520
_WRAP_MARGIN = 40
_MAP_TITLE = "Reference map (pre-rendered, from models/OpenPose)"
_FACE_TITLE = "Picture of the face (from the face reference folder)"
_NO_FACES = (
    "No face pictures yet. Put one in StableNew's state/identity_references folder and use Refresh."
)
#: InstantID's second half, edited on the same form as its first (INSTANTID-USE).
_KEYPOINT_FIELDS = (
    ("weight", "Keypoints strength", MIN_WEIGHT, MAX_WEIGHT),
    ("guidance_start", "Keypoints guidance start (0–1)", 0.0, 1.0),
    ("guidance_end", "Keypoints guidance end (0–1)", 0.0, 1.0),
)
CONVERTED_NOTE = "Converted from the old OpenPose reference; save the pack to keep it."
_LEFTOVER_NOTE = (
    "This slot also has an old OpenPose reference that could not be turned into a unit (both pose units are in use "
    "or the unit list is not readable). It is kept as saved; Preview refuses this slot until one is removed."
)


class ControlNetUnitsPanel(ttk.LabelFrame):
    def __init__(
        self,
        parent: Any,
        *,
        on_change_callback: Callable[[], None] | None = None,
        on_remove_legacy: Callable[[], None] | None = None,
        registry_factory: Callable[[], Any] | None = None,
        runner: Runner | None = None,
        map_service_factory: Callable[[], Any] | None = None,
        forge_data_dir_factory: Callable[[], Any] | None = None,
        lazy: bool = True,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            parent,
            text="Guided ControlNet conditioning (ordered units, SDXL / Forge)",
            padding=6,
            **kwargs,
        )
        self._callback = on_change_callback
        self._remove_legacy_callback = on_remove_legacy
        self._registry_factory = registry_factory
        self._map_service_factory = map_service_factory
        self._creator: ReferenceMapDialog | None = None
        self._raw: Any = None
        self._legacy: Any = None
        self._converted = False
        self._selected = 0
        self._target: Any = None
        self._hidden = False
        self._listing = LibraryListing()
        self._facts: dict[str, PoseFileFacts] = {}
        self._target_size: tuple[int, int] | None = None
        self._models: list[Any] = []
        self._references: tuple[LibraryEntry, ...] = ()
        self._run_cfg: float | None = None
        self._use_cfg: Callable[[float], bool] | None = None
        self._faces: tuple[face.FaceModelChoice, ...] = face.face_model_choices(None)
        self._forge_data_dir_factory = forge_data_dir_factory
        self._loaded = False
        self._scanning = False
        self._first_map_done = not lazy
        self._results: queue.Queue[Any] = queue.Queue()
        self._poll: str | None = None
        self._suppress = False
        self._wrap_labels: list[ttk.Label] = []
        self.variables: dict[str, tk.StringVar] = {}
        self.controls: dict[str, Any] = {}
        self.columnconfigure(0, weight=1)
        self._build_legacy_notice()
        self._build_chooser()
        self._build_unit_bar()
        self.detail = ttk.Frame(self)
        self.detail.columnconfigure(0, weight=1)
        self._build_detail(runner, lazy)
        self._build_readiness()
        self.bind("<Configure>", self._on_resize, add="+")
        if lazy:
            self.bind(
                "<Map>", self._on_first_map, add="+"
            )  # nothing is scanned until the editor is first shown
        self._render()

    # ------------------------------------------------------------------ construction

    def _label(self, parent: tk.Misc, **kwargs: Any) -> ttk.Label:
        label = ttk.Label(parent, justify="left", wraplength=_WRAP_MAX, **kwargs)
        self._wrap_labels.append(label)
        return label

    def _build_legacy_notice(self) -> None:
        self.legacy_frame = ttk.Frame(self)
        self.legacy_var = tk.StringVar()
        self._label(self.legacy_frame, textvariable=self.legacy_var).pack(fill="x")
        # Shown only while the slot still carries the old value; the only thing that clears it.
        self.remove_legacy_button = ttk.Button(
            self.legacy_frame, text="Remove old OpenPose reference", command=self.remove_legacy
        )
        self.legacy_frame.grid(row=0, column=0, sticky="ew", pady=(0, 6))

    def _build_chooser(self) -> None:
        self.chooser = ttk.LabelFrame(self, text="Add a unit that controls…", padding=4)
        self.chooser.grid(row=1, column=0, sticky="ew")
        self.add_buttons: dict[str, ttk.Button] = {}
        # CN-UX: said up front, before any unit is added, when the selected checkpoint cannot run ControlNet at all.
        self.target_notice_var = tk.StringVar(value="")
        self.target_notice_label = self._label(self.chooser, textvariable=self.target_notice_var)
        self.target_notice_label.grid(
            row=0, column=0, columnspan=len(MODALITY_GUIDES), sticky="ew", pady=(0, 4)
        )
        self.target_notice_label.grid_remove()
        for column, guide in enumerate(MODALITY_GUIDES):
            button = ttk.Button(
                self.chooser,
                text=guide.label,
                command=partial(self.add_unit, guide.modality),
            )
            button.grid(row=1, column=column, sticky="ew", padx=2)
            self.chooser.columnconfigure(column, weight=1)
            self.add_buttons[guide.modality] = button
        self.add_identity_button = ttk.Button(
            self.chooser, text=face.LABEL, command=partial(self.add_unit, "identity")
        )
        self.add_identity_button.grid(row=1, column=len(MODALITY_GUIDES), sticky="ew", padx=2)
        self.chooser.columnconfigure(len(MODALITY_GUIDES), weight=1)
        self.add_buttons["identity"] = self.add_identity_button
        self._label(
            self.chooser,
            text="Each unit uses one pre-rendered reference map (a face reference uses one picture of the face). Up to two units, applied in the order shown.",
        ).grid(row=2, column=0, columnspan=len(MODALITY_GUIDES), sticky="ew", pady=(4, 0))

    def _build_unit_bar(self) -> None:
        bar = ttk.Frame(self)
        bar.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        bar.columnconfigure(0, weight=1)
        self.unit_var = tk.StringVar(value="")
        self.unit_combo = ttk.Combobox(bar, textvariable=self.unit_var, state="readonly", width=30)
        self.unit_combo.grid(row=0, column=0, sticky="ew")
        self.unit_combo.bind("<<ComboboxSelected>>", self._select)
        self.unit_buttons: dict[str, ttk.Button] = {}
        for column, (label, command) in enumerate(
            (
                ("Remove", self.remove_unit),
                ("Move up", self.move_up),
                ("Move down", self.move_down),
                ("Refresh", self.refresh_library),
            ),
            1,
        ):
            button = ttk.Button(bar, text=label, command=command)
            button.grid(row=0, column=column, padx=(4, 0))
            self.unit_buttons[label] = button

    def _build_detail(self, runner: Runner | None, lazy: bool) -> None:
        detail = self.detail
        self.enabled_var = tk.BooleanVar(value=True)
        self.enabled_check = ttk.Checkbutton(
            detail,
            text="Enable this unit (a disabled unit is kept but not sent)",
            variable=self.enabled_var,
            command=self._edit,
        )
        self.enabled_check.grid(row=0, column=0, sticky="w")
        purpose = ttk.Frame(detail)
        purpose.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        purpose.columnconfigure(1, weight=1)
        ttk.Label(purpose, text="This unit controls").grid(row=0, column=0, sticky="w")
        self.variables["modality"] = tk.StringVar()
        self.modality_label_var = tk.StringVar()
        self.modality_combo = ttk.Combobox(
            purpose, textvariable=self.modality_label_var, values=MODALITY_LABELS, state="readonly"
        )
        self.modality_combo.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self.modality_combo.bind("<<ComboboxSelected>>", self._on_modality_chosen)
        self.controls["modality"] = self.modality_combo
        self.guide_var = tk.StringVar()
        self._label(detail, textvariable=self.guide_var).grid(
            row=2, column=0, sticky="ew", pady=(2, 0)
        )

        reference = ttk.LabelFrame(detail, text=_MAP_TITLE, padding=4)
        self.reference_frame = reference
        reference.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        reference.columnconfigure(0, weight=1)
        self.browser = ReferenceMapBrowser(
            reference,
            on_select=self._on_map_picked,
            registry_factory=self._registry_factory,
            runner=runner,
            lazy=lazy,
        )
        self.browser.grid(row=0, column=0, sticky="ew")
        self.variables["asset"] = tk.StringVar()
        asset_entry = ttk.Entry(reference, textvariable=self.variables["asset"], state="readonly")
        asset_entry.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.controls["asset"] = asset_entry
        self.create_map_button = ttk.Button(
            reference, text="Create map from image…", command=self.open_map_creator
        )
        self.create_map_button.grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.pose_set_button = ttk.Button(
            reference,
            text="Make pose set…",
            command=lambda: open_pose_set_dialog(
                self, registry_factory=self._registry_factory, on_done=self.refresh_library
            ),
        )
        self.pose_set_button.grid(row=2, column=0, sticky="e", pady=(4, 0))

        model_box = ttk.LabelFrame(
            detail, text="ControlNet model (from models/ControlNet)", padding=4
        )
        model_box.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        model_box.columnconfigure(0, weight=1)
        self.variables["model"] = tk.StringVar()
        self.model_combo = ttk.Combobox(
            model_box, textvariable=self.variables["model"], state="readonly"
        )
        self.model_combo.grid(row=0, column=0, sticky="ew")
        self.model_combo.bind("<<ComboboxSelected>>", self._edit)
        self.controls["model"] = self.model_combo
        self.use_recommended_button = ttk.Button(
            model_box, text="Use recommended", command=self.use_recommended_model
        )
        self.use_recommended_button.grid(row=0, column=1, padx=(4, 0))
        self.model_hint_var = tk.StringVar()
        self._label(model_box, textvariable=self.model_hint_var).grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0)
        )

        strength = ttk.Frame(detail)
        strength.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        strength.columnconfigure(1, weight=1)
        ttk.Label(strength, text=f"Strength ({MIN_WEIGHT:g}–{MAX_WEIGHT:g})").grid(
            row=0, column=0, sticky="w"
        )
        self.variables["weight"] = tk.StringVar()
        self.controls["weight"] = self._number_entry(strength, "weight", MIN_WEIGHT, MAX_WEIGHT)
        self.controls["weight"].grid(row=0, column=1, sticky="w", padx=(6, 0))
        self._label(strength, text=STRENGTH_HELP).grid(row=1, column=0, columnspan=2, sticky="ew")

        self._build_instantid(detail)

        self.advanced_open = False
        self.advanced_button = ttk.Button(detail, text="Advanced ▸", command=self.toggle_advanced)
        self.advanced_button.grid(row=7, column=0, sticky="w", pady=(6, 0))
        self._build_advanced(detail)

    def _build_instantid(self, detail: ttk.Frame) -> None:
        """What only InstantID has: its keypoints half's numbers, and the CFG its settings were checked with."""

        self.instantid_frame = ttk.LabelFrame(detail, text="InstantID", padding=4)
        self.instantid_frame.columnconfigure(1, weight=1)
        self._label(
            self.instantid_frame,
            text="InstantID reads the same picture twice: for the face (Strength above) and for where the eyes, nose "
            "and mouth are (keypoints). Both are added and removed together.",
        ).grid(row=0, column=0, columnspan=2, sticky="ew")
        self.keypoint_vars: dict[str, tk.StringVar] = {}
        for row, (key, label, low, high) in enumerate(_KEYPOINT_FIELDS, 1):
            ttk.Label(self.instantid_frame, text=label).grid(row=row, column=0, sticky="w")
            self.keypoint_vars[key] = tk.StringVar()
            entry = self._number_entry(
                self.instantid_frame, key, low, high, self.keypoint_vars[key], self._edit_keypoints
            )
            entry.grid(row=row, column=1, sticky="w", padx=(6, 0))
            attach_help(
                entry,
                "faces.instantid.keypoints"
                if key == "weight"
                else "faces.instantid.keypoints_window",
            )
        self.cfg_note_var = tk.StringVar()
        self._label(self.instantid_frame, textvariable=self.cfg_note_var).grid(
            row=4, column=0, columnspan=2, sticky="ew", pady=(4, 0)
        )
        self.use_cfg_button = ttk.Button(
            self.instantid_frame,
            text=f"Use CFG {face.INSTANTID_CFG:g}",
            command=self.use_instantid_cfg,
        )
        self.use_cfg_button.grid(row=5, column=0, sticky="w", pady=(4, 0))

    def _build_advanced(self, detail: ttk.Frame) -> None:
        self.advanced = ttk.Frame(detail)
        self.advanced.columnconfigure(1, weight=1)
        self._label(self.advanced, text=GUIDANCE_HELP).grid(
            row=0, column=0, columnspan=2, sticky="ew"
        )
        row = 1
        for key, label in (
            ("guidance_start", "Guidance start (0–1)"),
            ("guidance_end", "Guidance end (0–1)"),
        ):
            ttk.Label(self.advanced, text=label).grid(row=row, column=0, sticky="w")
            self.variables[key] = tk.StringVar()
            self.controls[key] = self._number_entry(self.advanced, key, 0.0, 1.0)
            self.controls[key].grid(row=row, column=1, sticky="w", padx=(6, 0))
            row += 1
        self.control_mode_help_var = tk.StringVar()
        self.resize_help_var = tk.StringVar()
        for key, label, choices, help_var in (
            ("control_mode", "Control mode", CONTROL_MODES, self.control_mode_help_var),
            ("resize_mode", "Resize", RESIZE_MODES, self.resize_help_var),
        ):
            ttk.Label(self.advanced, text=label).grid(row=row, column=0, sticky="w")
            self.variables[key] = tk.StringVar()
            combo = ttk.Combobox(
                self.advanced, textvariable=self.variables[key], values=choices, state="readonly"
            )
            combo.grid(row=row, column=1, sticky="ew", padx=(6, 0))
            combo.bind("<<ComboboxSelected>>", self._edit)
            self.controls[key] = combo
            self._label(self.advanced, textvariable=help_var).grid(
                row=row + 1, column=0, columnspan=2, sticky="ew"
            )
            row += 2

    def _number_entry(
        self,
        parent: tk.Misc,
        key: str,
        low: float,
        high: float,
        variable: tk.StringVar | None = None,
        edit: Callable[..., None] | None = None,
    ) -> ttk.Spinbox:
        edit = edit or self._edit
        spin = ttk.Spinbox(
            parent,
            from_=low,
            to=high,
            increment=0.05,
            textvariable=variable or self.variables[key],
            width=8,
            command=edit,
        )
        spin.bind("<Return>", edit)
        spin.bind("<FocusOut>", edit)
        return spin

    def _build_readiness(self) -> None:
        self.summary_var = tk.StringVar()
        self.status_var = tk.StringVar()
        self.notice_var = tk.StringVar()
        self._label(self, textvariable=self.summary_var).grid(
            row=5, column=0, sticky="ew", pady=(6, 0)
        )
        self._label(self, textvariable=self.status_var).grid(
            row=6, column=0, sticky="ew", pady=(4, 0)
        )
        self._label(self, textvariable=self.notice_var).grid(row=7, column=0, sticky="ew")
        self._label(self, text=NO_PREPROCESSING_NOTE + "\n" + SCOPE_NOTE).grid(
            row=9, column=0, sticky="ew", pady=(4, 0)
        )

    def _on_resize(self, event: Any) -> None:
        if getattr(event, "widget", self) is not self:
            return  # only the panel's own geometry sets the wrap
        wrap = min(_WRAP_MAX, max(_WRAP_MIN, int(event.width) - _WRAP_MARGIN))
        for label in self._wrap_labels:
            label.configure(wraplength=wrap)

    def _on_first_map(self, _event: object | None = None) -> None:
        if self._first_map_done:
            return
        self._first_map_done = True
        self.refresh_library()

    # ------------------------------------------------------------------ public API

    def _units(self) -> list[Any] | None:
        if self._raw is None:
            return []
        if (
            isinstance(self._raw, dict)
            and set(self._raw) == {"contract", "units"}
            and self._raw.get("contract") == CONTRACT
            and isinstance(self._raw.get("units"), list)
            and len(self._raw["units"]) <= MAX_TOTAL_UNITS
            and all(isinstance(unit, dict) for unit in self._raw["units"])
            and sum(
                not str(unit.get("modality")).startswith("identity") for unit in self._raw["units"]
            )
            <= MAX_UNITS
        ):
            return cast(list[Any], self._raw["units"])
        return None

    def set_declaration(self, raw: Any) -> None:
        """Show a slot's declaration (``None`` = none). Never fires the change callback."""

        self._raw = copy.deepcopy(raw)
        self._selected = 0
        self.notice_var.set("")
        self._render()

    def get_declaration(self) -> Any:
        return copy.deepcopy(self._raw)

    def set_legacy_declaration(self, raw: Any) -> None:
        """Tell the panel whether the slot also carries a legacy ``controlnet_openpose`` value (display only)."""

        self._legacy = copy.deepcopy(raw)
        self._render()

    def remove_legacy(self) -> None:
        """The button: forget the slot's old OpenPose value. The ordered units stay exactly as they are."""

        if self._legacy is None:
            return
        self._legacy = None
        self._render()
        if self._remove_legacy_callback is not None:
            self._remove_legacy_callback()

    def set_converted(self, converted: bool) -> None:
        """Say that this slot's unit was converted from a legacy OpenPose reference on load (display only)."""

        self._converted = bool(converted)
        self._render()

    def set_target(self, target: Any) -> None:
        self._target = target
        self._render_target_notice()
        self._status()

    def set_target_size(self, size: tuple[int, int] | None) -> None:
        """The job's image size (read-only context) used to flag maps whose shape will not fit it."""

        if size is not None and min(size) <= 0:
            size = None
        if size == self._target_size:
            return
        self._target_size = size
        self._render_advisories(self._selected_unit() or {})

    def set_run_cfg(self, value: float | None, use: Callable[[float], bool] | None = None) -> None:
        """The CFG in Base Generation (``None``: not known here) and what sets it when the operator asks for that.

        ``use`` answers whether it could: a model that fixes its own CFG says no."""

        self._run_cfg = value
        self._use_cfg = use
        self._render_cfg()

    def use_instantid_cfg(self) -> None:
        """The button: the only thing here that changes the CFG, and it is the visible Base Generation field."""

        if self._use_cfg is not None and not self._use_cfg(face.INSTANTID_CFG):
            self.notice_var.set("This model sets its own CFG, so it was not changed.")

    def _render_cfg(self) -> None:
        checked = f"These InstantID settings were checked at CFG {face.INSTANTID_CFG:g}; a higher CFG makes the colours stronger. "
        if self._run_cfg is None:
            now = "Set the CFG in Base Generation."
        elif self._run_cfg == face.INSTANTID_CFG:
            now = "Base Generation has that CFG now."
        else:
            now = (
                f"Base Generation has CFG {self._run_cfg:g} and keeps it unless you press the button. "
                "CFG counts for every prompt of the run."
            )
        self.cfg_note_var.set(checked + now)
        usable = self._use_cfg is not None and self._run_cfg != face.INSTANTID_CFG
        self.use_cfg_button.configure(state="normal" if usable else "disabled")

    def _render_advisories(self, selected: dict[str, Any]) -> None:
        self.browser.set_advisories(
            library_advisories(
                self._listing.entries,
                self._facts,
                target=self._target_size,
                resize_mode=str(selected.get("resize_mode") or RESIZE_FILL),
                pose_expected=selected.get("modality") == "openpose",
            )
        )

    def _render_target_notice(self) -> None:
        text = target_notice(self._target)
        self.target_notice_var.set(text)
        if text:
            self.target_notice_label.grid()
        else:
            self.target_notice_label.grid_remove()

    def set_content_visibility_mode(self, mode: str) -> None:
        self._hidden = mode == "sfw"
        self._render()

    def _visible(self, name: str) -> bool:
        return not self._hidden or ContentVisibilityResolver("sfw").is_visible({"name": name})

    def _shown(self, name: str) -> str:
        return name if self._visible(name) else REDACTED_TEXT

    def _changed(self) -> None:
        self._render()
        if self._callback is not None:
            self._callback()

    # ------------------------------------------------------------------ unit operations (explicit operator actions)

    def add_unit(self, modality: str = "openpose") -> None:
        units = self._units()
        if (
            units is None
            or len(face.unit_groups(units)) >= (3 if modality == "identity" else 2)
            or self._legacy is not None
            or modality not in (*MODALITIES, "identity")
            or (modality == "identity" and any(u.get("modality") == "identity" for u in units))
        ):
            return
        if modality == "identity":
            ordered = [*face.new_identity_units("", model=self._face_default()), *units]
            self._raw = {"contract": CONTRACT, "units": ordered}
            self._selected = 0
        else:
            self._raw = {"contract": CONTRACT, "units": units + [new_unit(modality)]}
            self._selected = len(units)
        self.notice_var.set("")
        self._changed()

    def remove_unit(self) -> None:
        units = self._units()
        if units is None:
            self._raw = None  # explicit operator removal is the only way to clear malformed intent
        elif units:
            gone = self._group(units)
            units = [unit for index, unit in enumerate(units) if index not in gone]
            self._raw = {"contract": CONTRACT, "units": units} if units else None
        self._selected = max(0, self._selected - 1)
        self.notice_var.set("")
        self._changed()

    def move_up(self) -> None:
        self._swap(-1)

    def move_down(self) -> None:
        self._swap(1)

    def _swap(self, step: int) -> None:
        units = self._units()
        if not units:
            return
        groups = face.unit_groups(units)
        here = groups.index(self._group(units))
        other = here + step
        if 0 <= other < len(groups):
            groups[here], groups[other] = groups[other], groups[here]
            self._raw["units"] = [units[index] for group in groups for index in group]
            self._selected = sum(len(group) for group in groups[:other])
            self._changed()

    def _group(self, units: list[Any]) -> list[int]:
        """The selected unit's positions: its own, and the keypoints half's when it is InstantID."""

        return next(group for group in face.unit_groups(units) if self._selected in group)

    def _keypoints(self) -> dict[str, Any] | None:
        """The keypoints half of the selected InstantID unit."""

        units = self._units()
        group = self._group(units) if units else []
        return cast(dict[str, Any], units[group[1]]) if units and len(group) == 2 else None

    def toggle_advanced(self) -> None:
        self._set_advanced(not self.advanced_open)

    def _set_advanced(self, open_: bool) -> None:
        self.advanced_open = open_
        self.advanced_button.configure(text="Advanced ▾" if open_ else "Advanced ▸")
        if open_:
            self.advanced.grid(row=8, column=0, sticky="ew", pady=(2, 0))
        else:
            self.advanced.grid_remove()

    # ------------------------------------------------------------------ operator-invoked map creation

    def map_attach_plan(self, modality: str) -> tuple[bool, str]:
        """Whether a created ``modality`` map can be attached right now, and the sentence that says how."""

        units = self._units()
        label = modality_label(modality)
        if self._legacy is not None:
            return (
                False,
                "Ordered units cannot be used while this slot has the legacy OpenPose reference.",
            )
        if units is None:
            return False, "The saved ControlNet declaration is invalid; fix or remove it first."
        selected = self._selected_unit()
        if selected is not None and selected.get("modality") == modality:
            return True, f"Save & Use will set the map of unit {self._selected + 1} ({label})."
        if accepts_new_unit(self._raw):
            return True, f"Save & Use will add a new {label} unit with this map."
        return False, f"Both units are in use by other map types; remove one to add a {label} unit."

    def open_map_creator(self) -> None:
        unit = self._selected_unit()
        if unit is None:
            return
        if self._creator is not None:
            try:
                self._creator.lift()
                return
            except tk.TclError:
                self._creator = None
        if self._map_service_factory is not None:
            service = self._map_service_factory()
        else:
            from src.assets import AssetRegistry
            from src.conditioning.reference_map.service import ReferenceMapService

            service = ReferenceMapService(self._registry_factory or AssetRegistry)
        modality = unit.get("modality")
        self._creator = ReferenceMapDialog(
            self,
            service=service,
            modality=modality if isinstance(modality, str) else "canny",
            attach_plan=self.map_attach_plan,
            on_attached=self.attach_created_map,
            redact=self._hidden,
        )

    def attach_created_map(self, saved: Any, prepared: Any) -> None:
        """Attach a freshly saved map as an explicit operator edit; the pack is marked changed like any other edit."""

        modality = str(prepared.modality)
        ok, _ = self.map_attach_plan(modality)
        units = self._units()
        if not ok or units is None:
            return
        selected = self._selected_unit()
        if selected is not None and selected.get("modality") == modality:
            selected["asset"] = saved.identity
        else:
            self._raw = {
                "contract": CONTRACT,
                "units": units + [new_unit(modality, asset=saved.identity)],
            }
            self._selected = len(units)
        self.notice_var.set("")
        self._changed()
        self.refresh_library()

    def use_recommended_model(self) -> None:
        unit = self._selected_unit()
        if unit is None:
            return
        name = recommended_model(str(unit.get("modality")), self._visible_models())
        if name is not None:
            self.variables["model"].set(name)
            self._edit()

    # ------------------------------------------------------------------ edits

    def _select(self, _event: Any = None) -> None:
        groups = face.unit_groups(self._units() or [])
        self._selected = groups[max(0, self.unit_combo.current())][0] if groups else 0
        self.notice_var.set("")
        self._render()

    def _on_modality_chosen(self, _event: Any = None) -> None:
        modality = modality_from_label(self.modality_label_var.get())
        if modality is not None:
            unit = self._selected_unit()
            old = unit.get("modality") if unit else None
            weight = unit.get("weight") if unit else None
            # An untouched strength (still the old purpose's default) follows the new purpose; a set one never moves.
            if (
                isinstance(weight, (int, float))
                and not isinstance(weight, bool)
                and old in MODALITIES
                and weight == default_weight(old)
            ):
                self.variables["weight"].set(f"{default_weight(modality):g}")
            self.variables["modality"].set(modality)
            self._edit()

    def _on_map_picked(self, identity: str) -> None:
        unit = self._selected_unit()
        if self._suppress or unit is None or unit.get("asset") == identity:
            return
        unit["asset"] = identity
        second = self._keypoints()
        if second is not None:
            second["asset"] = identity
        self.notice_var.set("")
        self._changed()

    def _edit(self, _event: Any = None) -> None:
        """Apply only what the operator actually changed; focus changes and unchanged values do nothing."""

        unit = self._selected_unit()
        if self._suppress or unit is None:
            return
        updates: dict[str, Any] = {}
        if self.enabled_var.get() != (unit.get("enabled", True) is True):
            updates["enabled"] = self.enabled_var.get()
        for key, variable in self.variables.items():
            text = variable.get()
            if text == REDACTED_TEXT or key == "asset" or text == str(unit.get(key, "")):
                continue
            if key not in _NUMERIC:
                updates[key] = text
                continue
            try:
                number = float(text)
            except ValueError:
                self._refuse(f"{key.replace('_', ' ')} must be a number")
                return
            if number != unit.get(key, _NUMERIC_DEFAULTS[key]):
                updates[key] = number
        if not updates:
            return
        problem = self._numeric_problem(unit, updates)
        if problem:
            self._refuse(problem)
            return
        if unit.get("modality") == "identity" and "model" in updates:
            units = self._units() or []
            try:
                switched = face.with_face_model(units, self._selected, updates.pop("model"))
            except ValueError as exc:
                self._refuse(str(exc))
                return
            self._raw["units"] = switched
            self._selected = next(
                index for index, item in enumerate(switched) if item.get("modality") == "identity"
            )
            unit = switched[self._selected]
        unit.update(updates)
        second = self._keypoints()
        if second is not None and "enabled" in updates:
            second["enabled"] = updates["enabled"]  # both halves or none
        self.notice_var.set("")
        self._changed()

    def _edit_keypoints(self, _event: Any = None) -> None:
        unit = self._keypoints()
        if self._suppress or unit is None:
            return
        updates: dict[str, Any] = {}
        for key, variable in self.keypoint_vars.items():
            text = variable.get()
            if text == str(unit.get(key, "")):
                continue
            try:
                number = float(text)
            except ValueError:
                self._refuse(f"keypoints {key.replace('_', ' ')} must be a number")
                return
            if number != unit.get(key):
                updates[key] = number
        problem = self._numeric_problem(unit, updates)
        if problem:
            self._refuse("keypoints " + problem)
            return
        if updates:
            unit.update(updates)
            self.notice_var.set("")
            self._changed()

    @staticmethod
    def _numeric_problem(unit: dict[str, Any], updates: dict[str, Any]) -> str:
        for key, (low, high) in _NUMERIC.items():
            if key in updates and not low <= updates[key] <= high:
                return f"{key.replace('_', ' ')} must be between {low:g} and {high:g}"
        merged = {**unit, **updates}
        start, end = merged.get("guidance_start", 0.0), merged.get("guidance_end", 1.0)
        if (
            ("guidance_start" in updates or "guidance_end" in updates)
            and all(isinstance(value, (int, float)) for value in (start, end))
            and not start < end
        ):
            return "guidance start must be lower than guidance end"
        return ""

    def _refuse(self, reason: str) -> None:
        self.notice_var.set(
            "That change was not applied: " + reason + ". The saved value is unchanged."
        )
        self._render()

    # ------------------------------------------------------------------ rendering

    def _selected_unit(self) -> dict[str, Any] | None:
        units = self._units()
        return units[self._selected] if units else None

    def _render(self) -> None:
        self._suppress = True
        try:
            units = self._units()
            self._selected = min(self._selected, max(0, len(units or ()) - 1))
            groups = face.unit_groups(units or ())
            self.unit_combo.configure(
                values=[unit_choice_label(group[0], (units or ())[group[0]]) for group in groups]
            )
            if units:
                self._selected = self._group(units)[0]
                self.unit_combo.current([group[0] for group in groups].index(self._selected))
            else:
                self.unit_var.set(
                    "No units" if units is not None else "Invalid declaration (preserved)"
                )
            self._render_gating(units)
            selected = units[self._selected] if units else {}
            if units:
                self.detail.grid(row=3, column=0, sticky="ew", pady=(6, 0))
            else:
                self.detail.grid_remove()
            self.enabled_var.set(selected.get("enabled", True) is True)
            for key, variable in self.variables.items():
                value = str(selected.get(key, ""))
                variable.set(
                    value
                    if key not in {"model", "asset"} or self._visible(value)
                    else REDACTED_TEXT
                )
            self.modality_label_var.set(modality_label(selected.get("modality", "")))
            self.modality_combo.configure(
                state="disabled" if selected.get("modality") == "identity" else "readonly"
            )
            self.guide_var.set(guide_text(selected.get("modality")))
            self.control_mode_help_var.set(
                CONTROL_MODE_HELP.get(str(selected.get("control_mode")), "")
            )
            self.resize_help_var.set(RESIZE_HELP.get(str(selected.get("resize_mode")), ""))
            self._set_advanced(
                self.advanced_open or (bool(units) and advanced_is_customized(selected))
            )
            self._render_resources(selected)
            self._render_instantid()
            self._status()
        finally:
            self._suppress = False

    def _render_instantid(self) -> None:
        second = self._keypoints()
        if second is None:
            self.instantid_frame.grid_remove()
            return
        for key, variable in self.keypoint_vars.items():
            variable.set(str(second.get(key, "")))
        self._render_cfg()
        self.instantid_frame.grid(row=6, column=0, sticky="ew", pady=(6, 0))

    def _render_gating(self, units: list[Any] | None) -> None:
        legacy = self._legacy is not None
        note = _LEFTOVER_NOTE if legacy else (CONVERTED_NOTE if self._converted else "")
        self.legacy_var.set(note)
        if legacy:
            self.remove_legacy_button.pack(anchor="w", pady=(4, 0))
        else:
            self.remove_legacy_button.pack_forget()
        if note:
            self.legacy_frame.grid()
        else:
            self.legacy_frame.grid_remove()
        room = accepts_new_unit(self._raw) and units is not None and not legacy
        for button in self.add_buttons.values():
            button.configure(state="normal" if room else "disabled")
        groups = face.unit_groups(units or ())
        self.unit_buttons["Remove"].configure(
            state="normal" if self._raw is not None else "disabled"
        )
        self.unit_buttons["Move up"].configure(
            state="normal" if units and self._group(units)[0] != groups[0][0] else "disabled"
        )
        self.unit_buttons["Move down"].configure(
            state="normal" if units and self._group(units) != groups[-1] else "disabled"
        )
        self.unit_combo.configure(state="readonly" if units else "disabled")

    def _render_resources(self, selected: dict[str, Any]) -> None:
        modality = str(selected.get("modality", ""))
        is_face = modality.startswith("identity")
        self.reference_frame.configure(text=_FACE_TITLE if is_face else _MAP_TITLE)
        self.browser.set_folder(identity_reference_root if is_face else None)
        self.browser.set_entries(
            self._references if is_face else self._listing.entries,
            hidden=lambda identity: not self._visible(identity),
            empty_text=_NO_FACES if is_face and self._loaded else self._library_help(),
        )
        self.browser.set_selection(str(selected.get("asset", "")))
        self._render_advisories(selected)
        if modality == "identity":
            self._render_face_resources(selected)
            return
        ranked = sorted(
            (
                choice
                for choice in model_choices(modality, self._models)
                if self._visible(choice.name)
            ),
            key=lambda choice: (not choice.compatible, picker_key(choice.name)),
        )
        self.model_combo.configure(values=[choice.name for choice in ranked])
        recommended = recommended_model(modality, self._visible_models())
        self.use_recommended_button.configure(
            state="normal"
            if recommended is not None and recommended != selected.get("model")
            else "disabled"
        )
        self.model_hint_var.set(self._model_hint(modality, recommended))

    # ------------------------------------------------------------------ face reference (identity) unit

    def _face_choices(self) -> tuple[face.FaceModelChoice, ...]:
        return self._faces

    def _face_default(self) -> str:
        """The design's model when it is installed, else the first installed face model, else the design's."""

        here = [c.key for c in self._faces if c.available and not face.is_instantid(c.key)]
        return face.DEFAULT_MODEL if not here or face.DEFAULT_MODEL in here else here[0]

    def _render_face_resources(self, selected: dict[str, Any]) -> None:
        installed = [c.key for c in self._faces if c.available]
        self.model_combo.configure(values=in_picker_order(installed))
        self.use_recommended_button.configure(state="disabled")
        if not self._loaded:
            hint = "Refresh to list the installed face-reference models."
        else:
            lines = [c.say() for c in self._faces]
            hint = "Face-reference models: " + "; ".join(lines) + "."
            if any(c.unchecked for c in self._faces):
                hint += " " + face.RESOURCE_HINT_UNCHECKED
            if selected.get("model") and selected["model"] not in installed:
                hint += f" The saved model {self._shown(str(selected['model']))} is not installed; it is kept as saved."
        self.model_hint_var.set(hint)

    def _visible_models(self) -> list[Any]:
        """The installed inventory the content policy lets the operator see; recommendations are drawn only from it."""

        return [option for option in self._models if self._visible(option.name)]

    def _library_help(self) -> str:
        if self._scanning:
            return "Scanning the reference-map library…"
        if not self._loaded:
            return "Reference maps are listed when this tab is shown. Use Refresh to scan now."
        if self._listing.error:
            return f"The library scan failed: {self._listing.error}"
        if not self._listing.configured:
            return "Configure the Stable Diffusion WebUI root to use a reference-map library."
        if not self._listing.folder_exists:
            return "models/OpenPose does not exist under the WebUI root. " + EMPTY_LIBRARY_HELP
        return EMPTY_LIBRARY_HELP

    def _model_hint(self, modality: str, recommended: str | None) -> str:
        label = modality_label(modality)
        if getattr(self._target, "family", "") == FAMILY_Z_IMAGE:
            return "Z-Image uses its own lite pose guide; there is no model to choose."
        if not self._loaded:
            return "Refresh to list the installed ControlNet models and check them against this purpose."
        if self._listing.error:
            return (
                f"Resource refresh failed ({self._listing.error}); installed ControlNet models could not be checked. "
                "This does not mean none are installed. Your saved choice is unchanged; refresh to try again."
            )
        if recommended is not None:
            return (
                f"Recommended: {self._shown(recommended)} (positive SDXL structure evidence and documented for "
                f"{label}). Choosing it is up to you; saved choices are never replaced."
            )
        fits = [c.name for c in model_choices(modality, self._visible_models()) if c.compatible]
        if fits:
            return f"Installed models documented for {label}: {', '.join(fits)}. Choose one."
        return (
            f"No installed ControlNet weight is verified for {label}. Admission accepts: "
            f"{', '.join(documented_models(modality)) or 'none'}. Add one to models/ControlNet and refresh; "
            "StableNew never downloads weights."
        )

    def _status(self) -> None:
        readiness = describe_readiness(
            self._raw,
            target=self._target,
            library_identities=self._listing.identities if self._loaded else None,
            library_error=self._listing.error,
            reference_identities=(
                frozenset(entry.identity for entry in self._references) if self._loaded else None
            ),
            models=self._models,
            resources_loaded=self._loaded,
            legacy_present=self._legacy is not None,
            shown=self._shown,
        )
        self.status_var.set(readiness.text)
        self.summary_var.set(ordered_summary(self._raw, self._shown))

    # ------------------------------------------------------------------ resource refresh (worker, then Tk)

    def refresh_library(self) -> None:
        if self._scanning:
            return
        self._scanning = True
        self._render()
        self.status_var.set("Refreshing reference maps and ControlNet models…")

        def work() -> None:
            try:
                from src.assets import AssetRegistry

                registry = (
                    self._registry_factory()
                    if self._registry_factory is not None
                    else AssetRegistry()
                )
                listing = refresh_listing(registry)
                facts = survey_library(
                    library_root(getattr(registry, "webui_root", None)),
                    (entry.identity for entry in listing.entries),
                )
                root = controlnet_folder(registry)
                data = self._forge_data_dir_factory() if self._forge_data_dir_factory else None
                self._results.put(
                    (
                        listing,
                        list_controlnet_models(root),
                        facts,
                        face.face_model_choices(root, Path(data) if data else None),
                        reference_entries(),
                    )
                )
            except Exception as exc:  # noqa: BLE001 - display failure on Tk; preserve authored intent
                self._results.put(
                    (LibraryListing(error=str(exc)), [], {}, face.face_model_choices(None), ())
                )

        from src.utils.thread_registry import get_thread_registry

        get_thread_registry().spawn(
            target=work,
            name="ControlNet-Resources",
            daemon=False,
            purpose="Refresh ControlNet authoring resources",
        )
        self._poll = self.after(40, self._drain)

    def _drain(self) -> None:
        try:
            (
                self._listing,
                self._models,
                self._facts,
                self._faces,
                self._references,
            ) = self._results.get_nowait()
        except queue.Empty:
            self._poll = self.after(40, self._drain)
            return
        self._scanning = False
        self._loaded = True
        self._poll = None
        self._render()  # refresh is a projection: no dirty callback, edits or substitutions

    def destroy(self) -> None:
        if self._creator is not None:
            try:
                self._creator.close()
            except tk.TclError:
                pass
            self._creator = None
        if self._poll is not None:
            self.after_cancel(self._poll)
            self._poll = None
        super().destroy()


__all__ = ["ControlNetUnitsPanel"]
