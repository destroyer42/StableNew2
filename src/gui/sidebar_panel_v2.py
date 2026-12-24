"""Present Pipeline working settings, PromptPack selection, base generation values, and run controls."""

from __future__ import annotations

import json
import logging
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from src.controller.content_visibility_resolver import ContentVisibilityResolver
from src.gui.scrolling import enable_mousewheel
from src.gui.settings_actions_presenter import (
    CHANNEL_PACK,
    CHANNEL_SETTINGS,
    SettingsActionsPresenter,
)
from src.gui.stage_cards_v2.base_stage_card_v2 import BaseStageCardV2
from src.gui.theme_v2 import (
    ACCENT_GOLD,
    ASWF_DARK_GREY,
    BACKGROUND_ELEVATED,
    BODY_LABEL_STYLE,
    CARD_FRAME_STYLE,
    HEADING_LABEL_STYLE,
    MUTED_LABEL_STYLE,
    TEXT_PRIMARY,
)
from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts import config_source_contract as source_contract
from src.gui.view_contracts import stale_pack_contract as stale_contract
from src.gui.view_contracts.pipeline_composer_contract import (
    COMPOSER_INTRO,
    GENERATE_STAGE,
    GROUP_ADVANCED,
    GROUP_GENERATE,
    GROUP_IMPROVE,
    IMPROVE_STAGES,
    LEGACY_STAGES,
    REVIEW_HANDOFF_TITLE,
    STAGE_HELP,
    STAGE_LABELS,
    legacy_stage_notice,
    legacy_stage_status,
)
from src.gui.view_contracts.workspace_density_contract import wrap_width
from src.gui.widgets.disclosure_section_v2 import DisclosureSection
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.gui.zone_map_v2 import get_pipeline_stage_order
from src.services.ui_state_store import get_ui_state_store
from src.state.workspace_paths import workspace_paths
from src.utils.atomic_io import atomic_write_text
from src.utils.file_io import read_prompt_pack

from .base_generation_panel_v2 import BaseGenerationPanelV2
from .model_list_adapter_v2 import ModelListAdapterV2
from .output_settings_panel_v2 import OutputSettingsPanelV2
from .prompt_pack_adapter_v2 import PromptPackAdapterV2, PromptPackSummary
from .prompt_pack_list_manager import PromptPackListManager
from .sidebar_pack_fit import SidebarPackFit

logger = logging.getLogger(__name__)

# PR-PERSIST-001: Sidebar state persistence
SIDEBAR_STATE_PATH = workspace_paths.sidebar_state()
#: ``ui_state.json`` key of "Override pack configs with current stages"; off until the operator first turns it on.
OVERRIDE_PACK_CONFIG_STATE_KEY = "override_pack_config"


class _SidebarCard(BaseStageCardV2):
    """Modular card for sidebar sections powered by the base stage card layout."""

    def __init__(
        self,
        master: tk.Misc,
        title: str,
        *,
        build_child: Callable[[ttk.Frame], ttk.Frame],
        collapsible: bool = False,
        **kwargs: Any,
    ) -> None:
        self._build_child = build_child
        self._collapsible = collapsible
        self._toggle_btn: ttk.Button | None = None
        self._visible = True
        super().__init__(master, title=title, **kwargs)

    def _build_header(self) -> None:
        header = ttk.Frame(self, style=CARD_FRAME_STYLE)
        header.grid(row=0, column=0, sticky="ew", padx=4, pady=(2, 4))
        self.columnconfigure(0, weight=1)
        header.columnconfigure(0, weight=1)
        header.columnconfigure(1, weight=0)

        self.title_label = ttk.Label(header, text=self._title, style=HEADING_LABEL_STYLE)
        self.title_label.pack(side="left")
        if self._description:
            self.description_label = ttk.Label(
                header,
                text=self._description,
                style=MUTED_LABEL_STYLE,
                wraplength=420,
                justify="left",
            )
            self.description_label.pack(side="left", padx=(8, 0))
        if self._collapsible:
            self._toggle_btn = ttk.Button(header, text="Hide", width=8, command=self._toggle_body)
            self._toggle_btn.pack(side="right")

    def _build_body(self, parent: ttk.Frame) -> None:
        child = self._build_child(parent)
        self.child = child
        self._apply_dark_styles(child)
        child.pack(fill="both", expand=True)

    def _toggle_body(self) -> None:
        if not self._collapsible or self._toggle_btn is None:
            return
        if self._visible:
            self.body_frame.grid_remove()
            self._toggle_btn.config(text="Show")
        else:
            self.body_frame.grid()
            self._toggle_btn.config(text="Hide")
        self._visible = not self._visible

    def _apply_dark_styles(self, widget: tk.Widget) -> None:
        if isinstance(widget, ttk.Frame):
            widget.configure(style=CARD_FRAME_STYLE)
        for child in widget.winfo_children():
            if isinstance(child, ttk.Combobox):
                child.configure(style="Dark.TCombobox")
            elif isinstance(child, ttk.Spinbox):
                pass
            elif isinstance(child, ttk.Entry):
                child.configure(style="Dark.TEntry")
            elif isinstance(child, ttk.Label):
                child.configure(style=BODY_LABEL_STYLE)
            elif isinstance(child, ttk.Radiobutton):
                child.configure(style="Dark.TRadiobutton")
            elif isinstance(child, ttk.Checkbutton):
                child.configure(style="Dark.TCheckbutton")
            elif isinstance(child, ttk.Frame):
                child.configure(style=CARD_FRAME_STYLE)
            if hasattr(child, "winfo_children"):
                self._apply_dark_styles(child)


class SidebarPanelV2(ttk.Frame):
    """Container for working settings, PromptPacks, base generation, and pipeline controls."""

    _STAGE_ORDER = get_pipeline_stage_order() or ["txt2img", "img2img", "adetailer", "upscale"]
    _STAGE_LABELS = STAGE_LABELS
    CARD_BASE_WIDTH = 240
    CARD_WIDTH = 80
    _MAX_PREVIEW_CHARS = 4000

    def __init__(
        self,
        master: tk.Misc,
        *,
        controller: object = None,
        app_state: object = None,
        prompt_pack_adapter: PromptPackAdapterV2 | None = None,
        on_apply_pack: Callable[[str, PromptPackSummary | None], None] | None = None,
        on_change: Callable[[], None] | None = None,
        config_manager: Any = None,
        pack_list_manager: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, style=CARD_FRAME_STYLE, padding=8, **kwargs)
        self.controller = controller
        self.app_state = app_state
        controller_packs_dir = getattr(controller, "_packs_dir", None)
        if controller_packs_dir is None:
            controller_packs_dir = getattr(
                getattr(controller, "_config_manager", None), "packs_dir", None
            )
        self.prompt_pack_adapter = prompt_pack_adapter or PromptPackAdapterV2(controller_packs_dir)
        self._on_apply_pack = on_apply_pack
        self._on_change = on_change
        self._content_visibility_mode = str(
            getattr(getattr(self, "app_state", None), "content_visibility_mode", "nsfw") or "nsfw"
        )
        self._app_state_visibility_listener: Callable[[], None] | None = None

        # PR-DEFAULT-ADETAILER: Default to True for visibility
        adetailer_default = bool(getattr(self.app_state, "adetailer_enabled", True))
        self.stage_states: dict[str, tk.BooleanVar] = {
            "txt2img": tk.BooleanVar(value=True),
            "img2img": tk.BooleanVar(value=False),  # Fixed: was True, should be False
            "adetailer": tk.BooleanVar(value=adetailer_default),
            "upscale": tk.BooleanVar(value=False),  # Fixed: was True, should be False
        }
        self.run_mode_var = tk.StringVar(value="queue")
        self.run_scope_var = tk.StringVar(value="full")

        self.columnconfigure(0, weight=1)
        # PR-GUI-H: Now 6 rows (0-5) including reprocess panel
        for i in range(6):
            self.rowconfigure(i, weight=1 if i >= 1 else 0)

        if config_manager is None:
            from src.utils.config import ConfigManager

            config_manager = ConfigManager()
        self.config_manager = config_manager
        self.config_source_label: ttk.Label | None = None
        self.settings_action_label: ttk.Label | None = None
        self.save_startup_defaults_button: ttk.Button | None = None
        self.pack_action_label: ttk.Label | None = None
        self._actions = SettingsActionsPresenter(
            controller_getter=lambda: self.controller,
            confirm=self._confirm_dialog,
            say=self._say_action,
        )
        # Where the working stage settings were last loaded from.
        self._settings_source = source_contract.SettingsSource()

        self.pack_list_manager: PromptPackListManager = pack_list_manager or PromptPackListManager()
        self.pack_list_names = self.pack_list_manager.get_list_names()
        self.pack_list_var = tk.StringVar(
            value=self.pack_list_names[0] if self.pack_list_names else ""
        )
        self.pack_listbox: tk.Listbox | None = None
        self.load_config_button: ttk.Button | None = None
        self.apply_config_button: ttk.Button | None = None
        self.add_to_job_button: ttk.Button | None = None
        self.preview_toggle_button: ttk.Button | None = None

        self._preview_visible = False
        self._preview_frame: ttk.Frame | None = None
        self.pack_preview_text: tk.Text | None = None
        # Hidden compatibility widget for older pipeline/journey touchpoints.
        self.prompt_text: tk.Entry | None = tk.Entry(self)
        self._prompt_summaries: list[PromptPackSummary] = []
        self._manual_pack_names: list[str] | None = None
        self._current_pack_names: list[str] = []
        self.pack_fit = SidebarPackFit(self)
        self._stale_pack_ids: list[str] = []
        self._preview_cache: dict[Path, str] = {}
        self._hidden_prompt_pack_count = 0
        self._pack_list_fell_back = False
        self.pack_status_label: ttk.Label | None = None
        self.pack_list_caption_label: ttk.Label | None = None
        self.override_description_label: ttk.Label | None = None

        self.global_negative_enabled_var = tk.BooleanVar(value=True)  # Default enabled
        self.global_negative_text_var = tk.StringVar(value="")
        self.global_positive_enabled_var = tk.BooleanVar(value=False)
        self.global_positive_text_var = tk.StringVar(value="")

        # Override checkbox for pack config override
        saved_ui = get_ui_state_store().load_state() or {}
        self.override_pack_config_var = tk.BooleanVar(
            value=saved_ui.get(OVERRIDE_PACK_CONFIG_STATE_KEY) is True
        )

        # Load global prompts from config manager
        try:
            if self.config_manager:
                if hasattr(self.config_manager, "get_global_negative_prompt"):
                    global_neg = self.config_manager.get_global_negative_prompt()
                    self.global_negative_text_var.set(global_neg)
                if hasattr(self.config_manager, "get_global_negative_enabled"):
                    self.global_negative_enabled_var.set(
                        bool(self.config_manager.get_global_negative_enabled())
                    )
                if hasattr(self.config_manager, "get_global_positive_prompt"):
                    global_pos = self.config_manager.get_global_positive_prompt()
                    self.global_positive_text_var.set(global_pos)
                if hasattr(self.config_manager, "get_global_positive_enabled"):
                    self.global_positive_enabled_var.set(
                        bool(self.config_manager.get_global_positive_enabled())
                    )
        except Exception:
            # Fail silently if loading fails
            pass

        # Global prompt values are current run intent.  A normal sidebar change
        # asks the existing debounced preview path to rebuild; saving only
        # controls what a later launch starts with.
        for variable in (
            self.global_positive_enabled_var,
            self.global_positive_text_var,
            self.global_negative_enabled_var,
            self.global_negative_text_var,
        ):
            try:
                variable.trace_add("write", lambda *_args: self._emit_change())
            except Exception:
                pass

        self.working_settings_card = _SidebarCard(
            self,
            title="Working Settings",
            build_child=lambda parent: self._build_working_settings_section(parent),
        )
        self.working_settings_card.grid(row=0, column=0, sticky="ew", padx=8, pady=(0, 4))

        self.pack_selector_card = _SidebarCard(
            self,
            title="Pack Selector",
            build_child=lambda parent: self._build_pack_selector_section(parent),
            collapsible=True,
        )
        self.pack_panel = self.pack_selector_card
        self.pack_selector_card.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 4))

        self.model_adapter = ModelListAdapterV2(lambda: getattr(self.controller, "client", None))
        self.sampler_adapter = self.model_adapter

        # PR-GUI-H: Use embed_mode=True to build widgets directly into card body_frame
        self.base_generation_card = _SidebarCard(
            self,
            title="Base Generation",
            build_child=lambda parent: BaseGenerationPanelV2(
                parent,
                controller=self.controller,
                include_vae=True,
                include_refresh=True,
                model_adapter=self.model_adapter,
                vae_adapter=self.model_adapter,
                sampler_adapter=self.sampler_adapter,
                on_change=self._emit_change,
                show_header=False,
                embed_mode=True,
            ),
            collapsible=True,
        )
        self.base_generation_panel = self.base_generation_card.child
        self.pack_fit.follow(self.base_generation_panel)
        self.base_generation_card.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 4))

        self.pipeline_config_card = _SidebarCard(
            self,
            title="Pipeline Config",
            build_child=lambda parent: self._build_pipeline_config_section(parent),
        )
        self.pipeline_config_card.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 4))

        # PR-GUI-H: Use embed_mode=True to build widgets directly into card body_frame
        self.output_settings_card = _SidebarCard(
            self,
            title="Output Settings (saved with pack settings)",
            build_child=lambda parent: OutputSettingsPanelV2(
                parent, embed_mode=True, default_output_dir=self._application_output_dir()
            ),
        )
        self.output_settings_card.grid(row=4, column=0, sticky="ew", padx=8, pady=(0, 4))

        # Reprocess panel for sending existing images through pipeline stages
        # Import inside lambda to avoid circular import at module load time
        def _build_reprocess_panel(parent):
            from src.gui.panels_v2.reprocess_panel_v2 import ReprocessPanelV2

            return ReprocessPanelV2(
                parent,
                controller=self.controller,
                app_state=self.app_state,
                embed_mode=True,
            )

        self.reprocess_card = _SidebarCard(
            self,
            title=REVIEW_HANDOFF_TITLE,
            build_child=_build_reprocess_panel,
            collapsible=True,
        )
        self.reprocess_panel = self.reprocess_card.child
        self.reprocess_card.grid(row=5, column=0, sticky="ew", padx=8, pady=(0, 4))

        self._bind_app_state()
        # PR-PERSIST-001: Restore saved state
        self.restore_state()
        self.sync_override_to_controller()

    def _application_output_dir(self) -> str | None:
        """The saved application default output folder (Engine Settings), or None to use the built-in default."""
        getter = getattr(self.config_manager, "get_setting", None)
        if not callable(getter):
            return None
        try:
            value = getter("output_dir", None)
        except Exception:
            return None
        return value if isinstance(value, str) and value.strip() else None

    def _build_working_settings_section(self, parent: ttk.Frame) -> ttk.Frame:
        frame = ttk.Frame(parent)
        frame.columnconfigure(0, weight=1)
        self.config_source_label = ttk.Label(
            frame,
            text=source_contract.source_status_text(self._settings_source),
            style=MUTED_LABEL_STYLE,
            wraplength=420,
            justify="left",
        )
        self.config_source_label.grid(row=0, column=0, sticky="ew")
        bind_wraplength(self.config_source_label, maximum=420)
        self.save_startup_defaults_button = ttk.Button(
            frame,
            text=source_contract.SAVE_STARTUP_DEFAULTS_LABEL,
            command=self._on_save_startup_defaults,
            style="Dark.TButton",
        )
        self.save_startup_defaults_button.grid(row=1, column=0, sticky="w", pady=(6, 0))
        attach_tooltip(self.save_startup_defaults_button, source_contract.SAVE_STARTUP_DEFAULTS_TIP)
        self.settings_action_label = ttk.Label(
            frame, text="", style=MUTED_LABEL_STYLE, wraplength=420, justify="left"
        )
        self.settings_action_label.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        bind_wraplength(self.settings_action_label, maximum=420)
        return frame

    def _on_save_startup_defaults(self) -> None:
        """Persist the current configuration as the startup defaults and say exactly what happened."""
        saver = getattr(self.controller, "on_save_startup_defaults", None)
        if not callable(saver):
            self._say_action(CHANNEL_SETTINGS, source_contract.startup_save_unavailable_text())
            return
        try:
            ok, message = saver()
        except Exception as exc:  # noqa: BLE001 - the controller reports its own failures; never claim success here
            ok, message = False, str(exc)
        self._say_action(
            CHANNEL_SETTINGS, source_contract.startup_save_result_text(bool(ok), str(message))
        )

    def _update_config_source_label(self) -> None:
        """Show what the working settings were last loaded from."""
        if self.config_source_label:
            self.config_source_label.config(
                text=source_contract.source_status_text(self._settings_source)
            )

    @property
    def settings_source(self) -> source_contract.SettingsSource:
        """Where the working stage settings were last loaded from (read-only; the effective-settings view cites it)."""
        return self._settings_source

    def set_settings_source(self, kind: str, name: str = "") -> None:
        self._settings_source = source_contract.SettingsSource(kind, name)
        self._update_config_source_label()

    _set_settings_source = set_settings_source

    def _build_pack_selector_section(self, parent: ttk.Frame) -> ttk.Frame:
        frame = ttk.Frame(parent)
        frame.columnconfigure(0, weight=1)

        toolbar_row = ttk.Frame(frame)
        toolbar_row.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        toolbar_row.columnconfigure(0, weight=1)
        help_label = ttk.Label(
            toolbar_row,
            text=source_contract.PACK_SELECTOR_HELP,
            style=MUTED_LABEL_STYLE,
            wraplength=360,
            justify="left",
        )
        help_label.grid(row=0, column=0, sticky="ew")
        bind_wraplength(help_label, maximum=420)
        self.refresh_packs_button = ttk.Button(
            toolbar_row,
            text="Refresh",
            width=8,
            command=self.refresh_prompt_packs,
            style="Dark.TButton",
        )
        self.refresh_packs_button.grid(row=0, column=1, sticky="e", padx=(8, 0))

        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        btn_frame.columnconfigure(0, weight=1, uniform="pack_actions")
        btn_frame.columnconfigure(1, weight=1, uniform="pack_actions")
        self.load_config_button = ttk.Button(
            btn_frame,
            text=source_contract.LOAD_PACK_CONFIG_LABEL,
            command=self._on_pack_load_config,
            style="Dark.TButton",
        )
        self.load_config_button.grid(row=0, column=0, sticky="ew", padx=(0, 2), pady=(0, 2))
        self.apply_config_button = ttk.Button(
            btn_frame,
            text=source_contract.SAVE_PACK_CONFIG_LABEL,
            command=self._on_pack_apply_config,
            style="Dark.TButton",
        )
        self.apply_config_button.grid(row=0, column=1, sticky="ew", pady=(0, 2))
        self.add_to_job_button = ttk.Button(
            btn_frame, text="Add to Job", command=self._on_add_to_job, style="Dark.TButton"
        )
        self.add_to_job_button.grid(row=1, column=0, sticky="ew", padx=(0, 2))
        self.pack_action_label = ttk.Label(
            btn_frame, text="", style=MUTED_LABEL_STYLE, wraplength=360, justify="left"
        )
        self.pack_action_label.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        bind_wraplength(self.pack_action_label, maximum=420)
        # Inline, non-modal: shown by Add to Job when the Prompt tab holds unsaved edits to the selected pack.
        self.stale_pack_notice = ttk.Frame(btn_frame)
        self.stale_pack_notice.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.stale_pack_label = ttk.Label(
            self.stale_pack_notice, text="", style=MUTED_LABEL_STYLE, wraplength=360, justify="left"
        )
        self.stale_pack_label.pack(fill="x")
        bind_wraplength(self.stale_pack_label, maximum=420)
        stale_actions = ttk.Frame(self.stale_pack_notice)
        stale_actions.pack(fill="x", pady=(2, 0))
        self.save_and_add_button = ttk.Button(
            stale_actions,
            text=stale_contract.SAVE_AND_ADD_LABEL,
            command=lambda: self._resolve_stale_pack(save_first=True),
            style="Dark.TButton",
        )
        self.save_and_add_button.pack(side="left", padx=(0, 4))
        self.add_saved_button = ttk.Button(
            stale_actions,
            text=stale_contract.ADD_SAVED_LABEL,
            command=lambda: self._resolve_stale_pack(save_first=False),
            style="Dark.TButton",
        )
        self.add_saved_button.pack(side="left")
        self.stale_pack_notice.grid_remove()
        self.preview_toggle_button = ttk.Button(
            btn_frame,
            text="Show Preview",
            command=self._toggle_pack_preview,
            state=tk.DISABLED,
            style="Dark.TButton",
        )
        self.preview_toggle_button.grid(row=1, column=1, sticky="ew")
        attach_tooltip(self.load_config_button, source_contract.LOAD_PACK_CONFIG_TIP)
        attach_tooltip(self.apply_config_button, source_contract.SAVE_PACK_CONFIG_TIP)
        attach_tooltip(self.add_to_job_button, source_contract.ADD_TO_JOB_TIP)
        attach_tooltip(
            self.preview_toggle_button,
            "Shows the first prompt text of the selected PromptPack. It does not generate an image.",
        )
        self.batch_builder_button = ttk.Button(
            btn_frame,
            text="Packs × Models…",
            command=self._open_batch_builder,
            style="Dark.TButton",
        )
        self.batch_builder_button.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        attach_tooltip(
            self.batch_builder_button,
            "Queue several PromptPacks on several models as one named batch, with the exact job and image totals "
            "shown before anything is queued.",
        )

        list_frame = ttk.Frame(frame)
        list_frame.grid(row=2, column=0, sticky="nsew", pady=(0, 8))
        list_frame.columnconfigure(0, weight=1)
        self.pack_list_caption_label = ttk.Label(
            list_frame,
            text=source_contract.pack_list_caption(len(self.pack_list_names)),
            style=MUTED_LABEL_STYLE,
            wraplength=360,
            justify="left",
        )
        self.pack_list_caption_label.grid(row=0, column=0, sticky="ew", pady=(0, 2))
        bind_wraplength(self.pack_list_caption_label, maximum=420)
        self.pack_list_combo = ttk.Combobox(
            list_frame,
            values=self.pack_list_names,
            textvariable=self.pack_list_var,
            state="readonly" if self.pack_list_names else "disabled",
            style="Dark.TCombobox",
        )
        self.pack_list_combo.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        self.pack_list_combo.bind("<<ComboboxSelected>>", self._on_pack_list_selected)

        list_box_frame = ttk.Frame(list_frame)
        list_box_frame.grid(row=2, column=0, sticky="nsew")
        list_box_frame.rowconfigure(0, weight=1)
        list_box_frame.columnconfigure(0, weight=1)
        self.pack_listbox = tk.Listbox(
            list_box_frame,
            selectmode="extended",
            background=ASWF_DARK_GREY,
            foreground=TEXT_PRIMARY,
            selectbackground=ACCENT_GOLD,
            selectforeground=BACKGROUND_ELEVATED,
            borderwidth=0,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BACKGROUND_ELEVATED,
            activestyle="none",
            height=8,
        )
        self.pack_listbox.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            list_box_frame, orient=tk.VERTICAL, command=self.pack_listbox.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.pack_listbox.config(yscrollcommand=scrollbar.set)
        enable_mousewheel(self.pack_listbox)
        self.pack_listbox.bind(
            "<<ListboxSelect>>",
            lambda event: self._on_pack_selection_changed(),
        )
        self.packs_list = self.pack_listbox
        self.pack_status_label = ttk.Label(
            list_frame, text="", style=MUTED_LABEL_STYLE, wraplength=360, justify="left"
        )
        self.pack_status_label.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        bind_wraplength(self.pack_status_label, maximum=420)

        self._preview_frame = ttk.Frame(frame)
        self._preview_frame.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self._preview_frame.columnconfigure(0, weight=1)
        preview_label = ttk.Label(
            self._preview_frame, text="Prompt Preview", style=BODY_LABEL_STYLE
        )
        preview_label.grid(row=0, column=0, sticky="w")
        preview_text_frame = ttk.Frame(self._preview_frame)
        preview_text_frame.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        preview_text_frame.columnconfigure(0, weight=1)
        self.pack_preview_text = tk.Text(
            preview_text_frame,
            height=10,
            wrap="word",
            state="disabled",
            background=BACKGROUND_ELEVATED,
            foreground=TEXT_PRIMARY,
            relief="solid",
            borderwidth=1,
        )
        self.pack_preview_text.grid(row=0, column=0, sticky="nsew")
        preview_scrollbar = ttk.Scrollbar(
            preview_text_frame, orient=tk.VERTICAL, command=self.pack_preview_text.yview
        )
        preview_scrollbar.grid(row=0, column=1, sticky="ns")
        self.pack_preview_text.config(yscrollcommand=preview_scrollbar.set)
        self._preview_frame.grid_remove()
        self._preview_current_path: Path | None = None

        # Global Prompts Section
        global_frame = ttk.LabelFrame(
            frame, text="Global Prompts", padding=8, style="Dark.TLabelframe"
        )
        global_frame.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        global_frame.columnconfigure(1, weight=1)

        # Global Positive
        pos_row = 0
        ttk.Label(global_frame, text="✨ Positive:", style="Dark.TLabel").grid(
            row=pos_row, column=0, sticky="w"
        )
        pos_cb = ttk.Checkbutton(
            global_frame,
            text="Enable",
            variable=self.global_positive_enabled_var,
            style="Dark.TCheckbutton",
        )
        pos_cb.grid(row=pos_row, column=1, sticky="w", padx=(4, 0))

        pos_entry = ttk.Entry(
            global_frame,
            textvariable=self.global_positive_text_var,
            width=30,
            style="Dark.TEntry",
        )
        pos_entry.grid(row=pos_row + 1, column=0, columnspan=2, sticky="ew", pady=(2, 0))

        save_pos_btn = ttk.Button(
            global_frame,
            text="Save Global Positive",
            command=self._save_global_positive,
            width=20,
            style="Dark.TButton",
        )
        save_pos_btn.grid(row=pos_row + 2, column=0, columnspan=2, sticky="ew", pady=(2, 8))

        # Global Negative
        neg_row = 3
        neg_label = ttk.Label(global_frame, text="🛡️ Negative:", style="Dark.TLabel")
        neg_label.grid(row=neg_row, column=0, sticky="w")
        neg_cb = ttk.Checkbutton(
            global_frame,
            text="Enable",
            variable=self.global_negative_enabled_var,
            style="Dark.TCheckbutton",
        )
        neg_cb.grid(row=neg_row, column=1, sticky="w", padx=(4, 0))

        neg_entry = ttk.Entry(
            global_frame,
            textvariable=self.global_negative_text_var,
            width=30,
            style="Dark.TEntry",
        )
        neg_entry.grid(row=neg_row + 1, column=0, columnspan=2, sticky="ew", pady=(2, 0))

        save_neg_btn = ttk.Button(
            global_frame,
            text="Save Global Negative",
            command=self._save_global_negative,
            width=20,
            style="Dark.TButton",
        )
        save_neg_btn.grid(row=neg_row + 2, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        self._global_negative_widgets = (neg_label, neg_cb, neg_entry, save_neg_btn)

        frame.rowconfigure(2, weight=1)
        self._populate_packs_for_selected_list()
        self._update_pack_actions_state()
        return frame

    def _on_pack_selection_changed(self) -> None:
        self._update_pack_actions_state()
        self.pack_fit.show_selected()

    def _on_pack_list_selected(self, event: object | None = None) -> None:
        if event is not None and getattr(event, "widget", None) is self.pack_list_combo:
            try:
                self.pack_list_var.set(self.pack_list_combo.get())
            except Exception:
                pass
        self._populate_packs_for_selected_list()

    def _load_prompt_summaries(self) -> list[PromptPackSummary]:
        if not self.prompt_pack_adapter:
            self._prompt_summaries = []
            return []
        try:
            summaries = self.prompt_pack_adapter.load_summaries()
        except Exception:
            summaries = []
        filtered = self._filter_visible_prompt_summaries(summaries)
        self._hidden_prompt_pack_count = max(0, len(summaries) - len(filtered))
        self._prompt_summaries = filtered
        return filtered

    def _populate_packs_for_selected_list(self) -> None:
        if not self.pack_listbox:
            return
        selected_names = set()
        try:
            selection = self.pack_listbox.curselection()  # type: ignore[no-untyped-call]
            selected_names = {
                self._current_pack_names[i] for i in selection if i < len(self._current_pack_names)
            }
        except Exception:
            selected_names = set()
        summaries = self._load_prompt_summaries() or self._prompt_summaries
        selected_list = (self.pack_list_var.get() or "").strip()
        packs: list[PromptPackSummary] = []
        if selected_list:
            pack_names = self.pack_list_manager.get_list(selected_list) or []
            packs = [summary for summary in summaries if summary.name in pack_names]
        self._pack_list_fell_back = bool(selected_list) and not packs
        if not packs:
            packs = summaries
        if self._manual_pack_names:
            summary_by_name = {summary.name: summary for summary in summaries}
            packs = [summary_by_name[pn] for pn in self._manual_pack_names if pn in summary_by_name]
            self._pack_list_fell_back = False
            if not packs:
                packs = summaries
        self._current_pack_names = self.pack_fit.order(packs)
        self.pack_listbox.delete(0, "end")
        self.pack_fit.fill(self.pack_listbox)
        if selected_names:
            for index, name in enumerate(self._current_pack_names):
                if name in selected_names:
                    self.pack_listbox.selection_set(index)
        self._update_pack_status()
        self._update_pack_actions_state()
        self.pack_fit.show_selected()

    def _update_pack_status(self) -> None:
        """Say how many PromptPacks are listed and why, or why the list is empty."""
        if self.pack_status_label is None:
            return
        selected_list = (self.pack_list_var.get() or "").strip()
        packs_dir = getattr(self.prompt_pack_adapter, "packs_dir", "") or ""
        self.pack_status_label.config(
            text=source_contract.pack_selector_status(
                shown=len(self._current_pack_names),
                hidden_by_visibility=self._hidden_prompt_pack_count,
                packs_dir=str(packs_dir),
                list_name=selected_list if not self._manual_pack_names else "",
                list_matched=not self._pack_list_fell_back,
            )
        )

    def _on_restore_last_run(self) -> None:
        """Handle restore last run button click - delegates to controller."""
        controller = self.controller
        if controller and hasattr(controller, "restore_last_run"):
            try:
                controller.restore_last_run()
            except Exception:
                pass

    def _on_pack_load_config(self) -> None:
        if not self.pack_listbox:
            return
        selection = self.pack_listbox.curselection()  # type: ignore[no-untyped-call]
        if len(selection) != 1:
            return
        pack_id = (
            self._current_pack_names[selection[0]]
            if selection[0] < len(self._current_pack_names)
            else None
        )
        if not pack_id:
            return
        controller = self.controller
        loader = getattr(controller, "on_pipeline_pack_load_config", None)
        if not callable(loader):
            return
        outcome = self._actions.load(
            CHANNEL_PACK,
            f"the saved settings of PromptPack '{pack_id}'",
            lambda: loader(pack_id),
            succeeded=lambda: self._pack_has_saved_config(pack_id),
        )
        if outcome.loaded:
            self._set_settings_source(source_contract.SOURCE_PACK, pack_id)

    def _pack_has_saved_config(self, pack_id: str) -> bool:
        """True when the pack has a saved-settings entry, i.e. a load actually had something to load."""
        loader = getattr(self.config_manager, "load_pack_config", None)
        if not callable(loader):
            return False
        try:
            return loader(pack_id) is not None
        except (OSError, ValueError):
            return False

    def _on_pack_apply_config(self) -> None:
        """Overwrite the saved settings of the selected PromptPacks with the working stage settings (confirmed)."""
        if not self.pack_listbox:
            return
        selection = self.pack_listbox.curselection()  # type: ignore[no-untyped-call]
        pack_ids = [
            self._current_pack_names[i] for i in selection if i < len(self._current_pack_names)
        ]
        applier = getattr(self.controller, "on_pipeline_pack_apply_config", None)
        if not pack_ids or not callable(applier):
            return
        self._actions.apply_to_packs("the current stage settings", pack_ids, applier)

    def _on_add_to_job(self) -> None:
        """Handle 'Add to Job' button click.

        PR-CORE-D/E: PromptPack-only architecture - button should only be enabled when pack(s) selected.
        Routes to controller's on_pipeline_add_packs_to_job.
        """
        logger.debug("[SidebarPanel] _on_add_to_job called")
        if (
            getattr(
                getattr(getattr(self, "app_state", None), "job_draft", None),
                "history_variation",
                None,
            )
            is not None
        ):
            messagebox.showinfo(
                "Add to Job",
                "A History variation is the open Pipeline draft. Add it to the queue, or choose "
                "Discard variation, before adding packs or prompts. Nothing was changed.",
            )
            return
        if not self.pack_listbox:
            logger.debug("[SidebarPanel] No pack_listbox, returning")
            return

        selection = self.pack_listbox.curselection()  # type: ignore[no-untyped-call]
        controller = self.controller
        logger.debug(f"[SidebarPanel] Selection: {selection}, Controller: {controller}")

        # PromptPack-only: This should not execute if button state is correct, but guard anyway
        if not selection:
            logger.debug("[SidebarPanel] No selection, falling back to single prompt handler")
            if controller and hasattr(controller, "add_single_prompt_to_draft"):
                try:
                    controller.add_single_prompt_to_draft()
                except Exception:
                    pass
            return

        # Add selected pack(s) to job draft
        pack_ids = [
            self._current_pack_names[i] for i in selection if i < len(self._current_pack_names)
        ]
        logger.debug(f"[SidebarPanel] Pack IDs to add: {pack_ids}")
        unsaved = stale_contract.unsaved_prompt_tab_pack(
            getattr(getattr(self, "app_state", None), "prompt_workspace_state", None),
            getattr(self, "_prompt_summaries", ()),
            pack_ids,
        )
        if unsaved is not None:
            self._stale_pack_ids = list(pack_ids)
            self.stale_pack_label.config(text=stale_contract.notice_text(unsaved))
            self.stale_pack_notice.grid()
            return
        self._add_packs_to_job(pack_ids)

    def _hide_stale_pack_notice(self) -> None:
        self._stale_pack_ids = []
        self.stale_pack_notice.grid_remove()

    def _resolve_stale_pack(self, *, save_first: bool) -> None:
        """Finish an Add to Job that the notice held back, for the packs captured when it was shown."""
        pack_ids = list(self._stale_pack_ids)
        if not pack_ids:
            self._hide_stale_pack_notice()
            return
        workspace = getattr(getattr(self, "app_state", None), "prompt_workspace_state", None)
        if save_first and workspace is not None and workspace.dirty:
            try:
                workspace.save_current_pack()
            except Exception as exc:  # noqa: BLE001 - nothing is added when the save fails; the notice stays up
                name = getattr(getattr(workspace, "current_pack", None), "name", "") or "the pack"
                self._say_action(CHANNEL_PACK, stale_contract.save_failed_text(name, exc))
                return
        self._hide_stale_pack_notice()
        self._add_packs_to_job(pack_ids)

    def _open_batch_builder(self) -> None:
        """N5: the Packs × Models batch dialog (planning and Queue run in the controller service)."""
        from src.gui.batch_builder_dialog import open_batch_builder

        open_batch_builder(self)

    def _add_packs_to_job(self, pack_ids: list[str]) -> None:
        controller = self.controller
        if controller and hasattr(controller, "on_pipeline_add_packs_to_job"):
            logger.debug(
                f"[SidebarPanel] Calling controller.on_pipeline_add_packs_to_job({pack_ids})"
            )
            try:
                controller.on_pipeline_add_packs_to_job(pack_ids)
                logger.debug("[SidebarPanel] Successfully called on_pipeline_add_packs_to_job")
            except Exception as e:
                import logging

                logger.debug(f"[SidebarPanel] EXCEPTION: {e}")
                logging.exception(f"Error adding packs to job: {e}")
        else:
            logger.debug(
                "[SidebarPanel] Controller missing or doesn't have on_pipeline_add_packs_to_job method"
            )

    def _toggle_pack_preview(self) -> None:
        if not self.preview_toggle_button or not self.pack_listbox:
            return
        selection = self.pack_listbox.curselection()  # type: ignore[no-untyped-call]
        if len(selection) != 1:
            return
        if self._preview_visible:
            self._hide_pack_preview()
        else:
            self._show_pack_preview()

    def _show_pack_preview(self) -> None:
        if not self._preview_frame or not self.preview_toggle_button:
            return
        if not self._refresh_preview_for_current_selection():
            return
        self._preview_frame.grid()
        self._preview_visible = True
        self.preview_toggle_button.config(text="Hide Preview")

    def _hide_pack_preview(self) -> None:
        if not self._preview_frame or not self.preview_toggle_button:
            return
        self._preview_frame.grid_remove()
        self._preview_visible = False
        self._preview_current_path = None
        self.preview_toggle_button.config(text="Show Preview")

    def _update_preview_text(self, summary: PromptPackSummary) -> None:
        if not self.pack_preview_text:
            return
        preview = self._describe_first_prompt(summary)
        try:
            self.pack_preview_text.config(state="normal")
            self.pack_preview_text.delete("1.0", "end")
            self.pack_preview_text.insert("end", preview)
        finally:
            self.pack_preview_text.config(state="disabled")

    def _refresh_preview_for_current_selection(self) -> bool:
        """Ensure the preview text matches the current single selection (no redundant repaint)."""
        summary = self._get_selected_pack_summary()
        if summary is None:
            self._hide_pack_preview()
            return False
        if self._preview_visible and self._preview_current_path == summary.path:
            return True
        self._update_preview_text(summary)
        self._preview_current_path = summary.path
        return True

    def _limit_preview_text(self, preview: str) -> str:
        """Truncate overly large preview strings to keep Tk safe."""
        max_chars = self._MAX_PREVIEW_CHARS
        if len(preview) <= max_chars:
            return preview
        truncated = preview[:max_chars].rstrip()
        return f"{truncated}\n\n[Preview truncated]"

    def _describe_first_prompt(self, summary: PromptPackSummary) -> str:
        cached = self._preview_cache.get(summary.path)
        if cached:
            return cached
        prompts = read_prompt_pack(summary.path)
        if not prompts:
            preview = (
                f"Pack: {summary.name}\nPrompts: {summary.prompt_count}\n\nNo preview available."
            )
            self._preview_cache[summary.path] = preview
            return preview
        block_lines = self._read_first_block(summary.path)
        header = [
            f"Pack: {summary.name}",
            f"Prompts: {summary.prompt_count}",
            "",
        ]
        if block_lines:
            block_content = [line for line in block_lines.splitlines() if line.strip()]
            preview = "\n".join(header + block_content)
        else:
            first = prompts[0]
            positive = (first.get("positive") or "").strip()
            negative = (first.get("negative") or "").strip()
            if positive:
                header.extend(["Positive Prompt:", positive, ""])
            if negative:
                header.extend(["Negative Prompt:", negative, ""])
            preview = "\n".join(header)
        preview = self._limit_preview_text(preview)
        self._preview_cache[summary.path] = preview
        return preview

    def _read_first_block(self, pack_path: Path) -> str:
        try:
            content = pack_path.read_text(encoding="utf-8")
        except Exception:
            return ""
        blocks = [block.strip() for block in content.split("\n\n") if block.strip()]
        if not blocks:
            return ""
        return blocks[0]

    def _update_pack_actions_state(self) -> None:
        if not self.pack_listbox:
            return
        selection = self.pack_listbox.curselection()  # type: ignore[no-untyped-call]
        single = len(selection) == 1
        has_selection = len(selection) > 0
        # A different selection must not inherit the notice raised for the previous one.
        selected_ids = [
            self._current_pack_names[i] for i in selection if i < len(self._current_pack_names)
        ]
        if getattr(self, "_stale_pack_ids", None) and selected_ids != self._stale_pack_ids:
            self._hide_stale_pack_notice()
        if self.load_config_button:
            self.load_config_button.config(state=tk.NORMAL if single else tk.DISABLED)
        if self.apply_config_button:
            self.apply_config_button.config(
                state=tk.NORMAL if has_selection else tk.DISABLED,
                text=source_contract.apply_button_label(len(selection)),
            )
        if self.add_to_job_button:
            # PR-CORE-D/E: PromptPack-only architecture - "Add to Job" requires pack selection
            self.add_to_job_button.config(state=tk.NORMAL if has_selection else tk.DISABLED)
        if self.preview_toggle_button:
            if not single:
                self.preview_toggle_button.config(state=tk.DISABLED)
                if self._preview_visible:
                    self._hide_pack_preview()
            else:
                self.preview_toggle_button.config(state=tk.NORMAL)
                if self._preview_visible:
                    self._refresh_preview_for_current_selection()

    def _get_selected_pack_summary(self) -> PromptPackSummary | None:
        if len(self._current_pack_names) == 0 or not self.pack_listbox:
            return None
        summary_name = None
        selection = self.pack_listbox.curselection()  # type: ignore[no-untyped-call]
        if len(selection) != 1:
            return None
        idx = selection[0]
        if idx < len(self._current_pack_names):
            summary_name = self._current_pack_names[idx]
        if not summary_name:
            return None
        for summary in self._prompt_summaries:
            if summary.name == summary_name:
                return summary
        return None

    def refresh_prompt_packs(self) -> None:
        if not self.prompt_pack_adapter:
            return
        self._preview_cache.clear()
        self._load_prompt_summaries()
        self.pack_list_manager.refresh()  # type: ignore[no-untyped-call]
        self._set_pack_list_values(self.pack_list_manager.get_list_names())
        self._populate_packs_for_selected_list()
        if hasattr(self, "refresh_packs_button"):
            original_text = self.refresh_packs_button.cget("text")
            self.refresh_packs_button.configure(text="Refreshed")
            self.after(1500, lambda: self.refresh_packs_button.configure(text=original_text))

    def _bind_app_state(self) -> None:
        app_state = getattr(self, "app_state", None)
        if app_state is None or not hasattr(app_state, "subscribe"):
            return
        self._app_state_visibility_listener = self._on_content_visibility_mode_changed
        try:
            app_state.subscribe("content_visibility_mode", self._app_state_visibility_listener)
        except Exception:
            self._app_state_visibility_listener = None

    def _filter_visible_prompt_summaries(
        self, summaries: list[PromptPackSummary]
    ) -> list[PromptPackSummary]:
        resolver = ContentVisibilityResolver(self._content_visibility_mode)
        visible: list[PromptPackSummary] = []
        for summary in summaries:
            if resolver.is_visible(self._build_prompt_pack_visibility_item(summary)):
                visible.append(summary)
        return visible

    def _build_prompt_pack_visibility_item(self, summary: PromptPackSummary) -> dict[str, Any]:
        prompt_texts: list[str] = []
        path = getattr(summary, "path", None)
        if isinstance(path, Path) and path.exists():
            try:
                prompts = read_prompt_pack(path)
            except Exception:
                prompts = []
            for prompt in prompts:
                if not isinstance(prompt, dict):
                    continue
                positive = str(prompt.get("positive") or "").strip()
                negative = str(prompt.get("negative") or "").strip()
                if positive:
                    prompt_texts.append(positive)
                if negative:
                    prompt_texts.append(negative)
        prompt_blob = "\n".join(prompt_texts)
        return {
            "name": summary.name,
            "description": summary.description,
            "prompt": prompt_blob,
            "positive_preview": prompt_blob,
        }

    def on_content_visibility_mode_changed(self, mode: str | None = None) -> None:
        self._content_visibility_mode = str(
            mode
            or getattr(getattr(self, "app_state", None), "content_visibility_mode", "nsfw")
            or "nsfw"
        )
        # Visibility changes should rebuild from canonical discovered summaries, not stale
        # controller-pushed name snapshots captured under a different mode.
        self._manual_pack_names = None
        self._populate_packs_for_selected_list()

    def _on_content_visibility_mode_changed(self) -> None:
        self.on_content_visibility_mode_changed()

    def set_pack_names(self, names: list[str]) -> None:
        """Best-effort helper for simple string lists (used by AppController)."""
        selected_names: set[str] = set()
        if self.pack_listbox:
            try:
                selection = self.pack_listbox.curselection()  # type: ignore[no-untyped-call]
                selected_names = {
                    self._current_pack_names[i]
                    for i in selection
                    if i < len(self._current_pack_names)
                }
            except Exception:
                selected_names = set()
        summaries = self._load_prompt_summaries() or self._prompt_summaries
        if summaries:
            available_names = {summary.name for summary in summaries}
            matched_names = [name for name in names if name in available_names]
            # If the controller pushes a stale or partial name list, prefer the sidebar's
            # canonical discovered summaries so visible packs remain selectable.
            self._manual_pack_names = matched_names if len(matched_names) == len(names) else None
        else:
            self._manual_pack_names = list(names)
        self._populate_packs_for_selected_list()
        if selected_names and self.pack_listbox:
            for index, name in enumerate(self._current_pack_names):
                if name in selected_names:
                    self.pack_listbox.selection_set(index)
            self._update_pack_actions_state()

    def _set_pack_list_values(self, names: list[str]) -> None:
        self.pack_list_names = names
        if self.pack_list_combo:
            self.pack_list_combo["values"] = names
            self.pack_list_combo.config(state="readonly" if names else "disabled")
            if names:
                self.pack_list_var.set(names[0])
            else:
                self.pack_list_var.set("")
        if self.pack_list_caption_label is not None:
            self.pack_list_caption_label.config(text=source_contract.pack_list_caption(len(names)))

    def _confirm_dialog(self, title: str, message: str) -> bool:
        """Ask a yes/no question. Tests set ``_confirm_override`` instead of driving a native dialog."""
        override = getattr(self, "_confirm_override", None)
        if callable(override):
            return bool(override(title, message))
        return bool(messagebox.askyesno(title, message, parent=self))

    def _say_action(self, channel: str, text: str) -> None:
        """Show inline (non-modal) feedback next to the controls the action belongs to."""
        label = self.pack_action_label if channel == CHANNEL_PACK else self.settings_action_label
        if label is not None:
            label.config(text=text)

    def _build_stages_section(self, parent: ttk.Frame) -> ttk.Frame:
        """Task-oriented stage composer (PR-GUI-UX-530).

        Generate (txt2img), Improve Result (ADetailer, upscale) and a collapsed Advanced and legacy section
        (img2img). Every checkbox is bound to the same ``stage_states`` flag as before, so grouping and
        collapsing never change which stages are enabled.
        """
        frame = ttk.Frame(parent)
        frame.columnconfigure(0, weight=1)
        self.stage_checkbuttons: dict[str, ttk.Checkbutton] = {}
        self._stage_wrap_labels: list[ttk.Label] = []

        intro = ttk.Label(
            frame, text=COMPOSER_INTRO, style=MUTED_LABEL_STYLE, wraplength=self.CARD_BASE_WIDTH
        )
        intro.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self._stage_wrap_labels.append(intro)

        row = 1
        ttk.Label(frame, text=GROUP_GENERATE, style=HEADING_LABEL_STYLE).grid(
            row=row, column=0, sticky="w"
        )
        row += 1
        row = self._add_stage_checkbutton(frame, GENERATE_STAGE, row)

        ttk.Label(frame, text=GROUP_IMPROVE, style=HEADING_LABEL_STYLE).grid(
            row=row, column=0, sticky="w", pady=(8, 0)
        )
        row += 1
        for stage in self._STAGE_ORDER:
            if stage in IMPROVE_STAGES:
                row = self._add_stage_checkbutton(frame, stage, row)

        self.legacy_stage_section = DisclosureSection(
            frame, title=GROUP_ADVANCED, expanded=False, body_style=CARD_FRAME_STYLE
        )
        self.legacy_stage_section.grid(row=row, column=0, sticky="ew", pady=(8, 0))
        self.legacy_stage_section.body.columnconfigure(0, weight=1)
        self.legacy_stage_notice_label = ttk.Label(
            self.legacy_stage_section.body,
            text="",
            style=MUTED_LABEL_STYLE,
            wraplength=self.CARD_BASE_WIDTH,
        )
        self.legacy_stage_notice_label.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self._stage_wrap_labels.append(self.legacy_stage_notice_label)
        legacy_row = 1
        for stage in LEGACY_STAGES:
            legacy_row = self._add_stage_checkbutton(
                self.legacy_stage_section.body, stage, legacy_row
            )
        for stage in LEGACY_STAGES:
            var = self.stage_states.get(stage)
            if var is not None:
                var.trace_add("write", lambda *_: self._refresh_legacy_stage_summary())
        self._refresh_legacy_stage_summary()

        frame.bind("<Configure>", self._on_stage_section_configure, add="+")
        return frame

    def _add_stage_checkbutton(self, frame: ttk.Frame, stage: str, row: int) -> int:
        var = self.stage_states.get(stage)
        if var is None:
            return row

        def make_toggle_command(stage_name: str) -> Callable[[], None]:
            return lambda: self._on_stage_toggle(stage_name)

        cb = ttk.Checkbutton(
            frame,
            text=self._STAGE_LABELS.get(stage, stage.title()),
            variable=var,
            command=make_toggle_command(stage),
            style="Dark.TCheckbutton",
        )
        cb.grid(row=row, column=0, sticky="w", pady=(2, 0))
        self.stage_checkbuttons[stage] = cb
        help_text = STAGE_HELP.get(stage, "")
        if help_text:
            help_label = ttk.Label(
                frame,
                text=help_text,
                style=MUTED_LABEL_STYLE,
                wraplength=self.CARD_BASE_WIDTH,
                justify="left",
            )
            help_label.grid(row=row + 1, column=0, sticky="ew", padx=(22, 0))
            self._stage_wrap_labels.append(help_label)
            return row + 2
        return row + 1

    def _on_stage_section_configure(self, event: tk.Event) -> None:
        width = wrap_width(int(getattr(event, "width", 0) or 0), margin=32, maximum=420)
        for label in self._stage_wrap_labels:
            try:
                label.configure(wraplength=width)
            except tk.TclError:
                continue

    def _refresh_legacy_stage_summary(self) -> None:
        section = getattr(self, "legacy_stage_section", None)
        if section is None:
            return
        enabled = self.get_enabled_stages()
        status, active = legacy_stage_status(enabled)
        section.set_status(status, active=active)
        self.legacy_stage_notice_label.configure(text=legacy_stage_notice(enabled))

    def _on_stage_toggle(self, stage: str) -> None:
        var = self.stage_states.get(stage)
        if var is None:
            return
        enabled = bool(var.get())
        controller = self.controller
        if controller and hasattr(controller, "on_stage_toggled"):
            try:
                controller.on_stage_toggled(stage, enabled)
            except Exception:
                pass
        self._emit_change()

    def sync_override_to_controller(self) -> None:
        """Tell the controller a restored "on"; its own default is already off."""
        if self.override_pack_config_var.get():
            notify = getattr(self.controller, "on_override_pack_config_changed", None)
            if callable(notify):
                notify(True)

    def _on_override_changed(self) -> None:
        """Called when override pack config checkbox state changes."""
        enabled = bool(self.override_pack_config_var.get())
        get_ui_state_store().update_state({OVERRIDE_PACK_CONFIG_STATE_KEY: enabled})
        if self.override_description_label is not None:
            self.override_description_label.config(
                text=source_contract.override_description(enabled)
            )
        controller = self.controller
        if controller and hasattr(controller, "on_override_pack_config_changed"):
            try:
                controller.on_override_pack_config_changed(enabled)
            except Exception:
                pass
        self._emit_change()

    def _build_run_mode_section(self, parent: ttk.Frame) -> ttk.Frame:
        frame = ttk.Frame(parent)
        self.run_mode_var.set("queue")
        label = ttk.Label(
            frame,
            text="Queue-only execution",
            style="Dark.TLabel",
        )
        label.grid(row=0, column=0, sticky="w", pady=(0, 2))
        return frame

    def _build_run_scope_section(self, parent: ttk.Frame) -> ttk.Frame:
        frame = ttk.Frame(parent)
        for idx, (label, val) in enumerate(
            [
                ("Selected only", "selected"),
                ("From selected", "from_selected"),
                ("Full pipeline", "full"),
            ]
        ):
            rb = ttk.Radiobutton(
                frame,
                text=label,
                value=val,
                variable=self.run_scope_var,
                command=self._emit_change,
                style="Dark.TRadiobutton",
            )
            rb.grid(row=idx, column=0, sticky="w", pady=2)
        return frame

    def _build_pipeline_config_section(self, parent: ttk.Frame) -> ttk.Frame:
        """Pipeline config section with override checkbox and stage toggles.

        PR-CORE1-12: PipelineConfigPanel archived - now using direct stage toggles.
        Added override checkbox to control whether current stage configs override pack configs.
        """
        # Create a frame to hold the pipeline config panel and stage toggles
        frame = ttk.Frame(parent)

        # Override checkbox section
        override_frame = ttk.Frame(frame)
        override_frame.pack(fill="x", pady=(0, 8))
        override_cb = ttk.Checkbutton(
            override_frame,
            text="Override pack configs with current stages",
            variable=self.override_pack_config_var,
            command=self._on_override_changed,
            style="Dark.TCheckbutton",
        )
        override_cb.pack(anchor="w")
        self.override_description_label = ttk.Label(
            override_frame,
            text=source_contract.override_description(bool(self.override_pack_config_var.get())),
            style=MUTED_LABEL_STYLE,
            wraplength=360,
            justify="left",
        )
        self.override_description_label.pack(anchor="w", fill="x", padx=(24, 0))
        bind_wraplength(self.override_description_label, maximum=420)

        # Stage toggles section
        stage_section = ttk.Frame(frame)
        stage_section.pack(fill="x", pady=(0, 8))
        stages_frame = self._build_stages_section(stage_section)
        stages_frame.pack(fill="x")
        # PR-GUI-213: The archived PipelineConfigPanel is no longer part of the
        # active GUI path. Stage toggles and sidebar-driven config are the only
        # supported live surface.
        self.pipeline_config_panel = None

        return frame

        # Prompt Pack Panel (below grid)
        # Removed obsolete code: old layout and duplicate panel instantiations

    # --- Pipeline control helpers -------------------------------------
    def get_enabled_stages(self) -> list[str]:
        return [
            stage
            for stage in self._STAGE_ORDER
            if self.stage_states.get(stage) and bool(self.stage_states[stage].get())
        ]

    def set_stage_state(self, stage: str, enabled: bool, *, emit_change: bool = True) -> None:
        var = self.stage_states.get(stage)
        if var is None:
            return
        normalized = bool(enabled)
        current = bool(var.get())
        if current == normalized:
            return
        var.set(normalized)
        if emit_change:
            self._emit_change()

    def get_run_mode(self) -> str:
        return self.run_mode_var.get()

    def get_run_scope(self) -> str:
        return self.run_scope_var.get()

    def get_job_counts(self) -> tuple[int, int]:
        stages = len(self.get_enabled_stages())
        jobs = max(1, stages)
        images_per_job = 1
        return jobs, images_per_job

    def _emit_change(self) -> None:
        if callable(self._on_change):
            try:
                self._on_change()
            except Exception:
                pass

    def _on_run_mode_change(self) -> None:
        self._refresh_run_mode_widgets()
        self._emit_change()

    # No sidebar Run Now button or Add to Queue button in new layout
    def _refresh_run_mode_widgets(self) -> None:
        pass

    def show_global_negative(self, shown: bool) -> None:
        """Hide the global negative for a model that does not use it (PMF-2B-LEFT).

        Presentation only: the text and the switch are kept, and compile leaves them out of that model's jobs.
        """

        for widget in getattr(self, "_global_negative_widgets", ()):
            if shown:
                widget.grid()  # ``grid_remove`` kept its options
            else:
                widget.grid_remove()

    def get_global_negative_config(self) -> dict[str, object]:
        return {
            "enabled": bool(self.global_negative_enabled_var.get()),
            "text": self.global_negative_text_var.get().strip(),
        }

    def get_global_positive_config(self) -> dict[str, object]:
        return {
            "enabled": bool(self.global_positive_enabled_var.get()),
            "text": self.global_positive_text_var.get().strip(),
        }

    def apply_global_prompt_config(self, config: dict[str, Any] | None) -> None:
        if not config:
            return
        pipeline = config.get("pipeline") or {}
        self.global_positive_enabled_var.set(
            bool(pipeline.get("apply_global_positive_txt2img", False))
        )
        self.global_negative_enabled_var.set(
            bool(pipeline.get("apply_global_negative_txt2img", True))
        )
        if "global_positive_prompt" in config:
            self.global_positive_text_var.set(str(config.get("global_positive_prompt") or ""))
        if "global_negative_prompt" in config:
            self.global_negative_text_var.set(str(config.get("global_negative_prompt") or ""))

    def _save_global_negative(self) -> None:
        """Save global negative prompt to disk."""
        if not self.config_manager:
            return
        if not hasattr(self.config_manager, "save_global_negative_state"):
            return
        text = self.global_negative_text_var.get().strip()
        try:
            self.config_manager.save_global_negative_state(
                text, bool(self.global_negative_enabled_var.get())
            )
        except Exception:
            pass

    def _save_global_positive(self) -> None:
        """Save global positive prompt to disk."""
        if not self.config_manager:
            return
        if not hasattr(self.config_manager, "save_global_positive_state"):
            return
        text = self.global_positive_text_var.get().strip()
        try:
            self.config_manager.save_global_positive_state(
                text, bool(self.global_positive_enabled_var.get())
            )
        except Exception:
            pass

    def get_base_generation_panel(self) -> BaseGenerationPanelV2 | None:
        return getattr(self, "base_generation_panel", None)

    def refresh_base_generation_from_webui(self) -> None:
        panel = self.get_base_generation_panel()
        if panel and hasattr(panel, "refresh_from_adapters"):
            try:
                panel.refresh_from_adapters()
            except Exception:
                pass

    def get_model_overrides(self) -> dict[str, object]:
        panel = getattr(self, "model_manager_panel", None)
        if panel:
            return panel.get_selections()  # type: ignore
        return {}

    def get_base_generation_overrides(self) -> dict[str, object]:
        panel = self.get_base_generation_panel()
        if panel and hasattr(panel, "get_overrides"):
            return panel.get_overrides()
        return {}

    def get_negative_prompt(self) -> str:
        # Negative prompt card removed; always return empty string
        return ""

    def get_resolution(self) -> tuple[int, int]:
        panel = self.get_base_generation_panel()
        if panel:
            overrides = panel.get_overrides()
            width = overrides.get("width", 512)
            height = overrides.get("height", 512)
            if isinstance(width, int) and isinstance(height, int):
                return width, height
        return 512, 512

    def get_resolution_preset(self) -> str:
        panel = self.get_base_generation_panel()
        if panel:
            overrides = panel.get_overrides()
            preset = overrides.get("resolution_preset", "")
            if isinstance(preset, str):
                return preset
        return ""

    def get_output_overrides(self) -> dict[str, object]:
        panel = getattr(self, "output_settings_panel", None)
        if panel:
            return panel.get_output_overrides()  # type: ignore
        return {}

    def save_state(self) -> None:
        """Save sidebar state to disk."""
        try:
            # Get selected pack names
            selected_packs = []
            if self.pack_listbox:
                selection = self.pack_listbox.curselection()
                selected_packs = [
                    self._current_pack_names[i]
                    for i in selection
                    if i < len(self._current_pack_names)
                ]

            state = {
                "selected_list": self.pack_list_var.get() if hasattr(self, "pack_list_var") else "",
                "selected_packs": selected_packs,
                "schema_version": "2.6",
            }
            atomic_write_text(SIDEBAR_STATE_PATH, json.dumps(state, indent=2))
        except Exception as e:
            logger.warning(f"Failed to save sidebar state: {e}")

    def restore_state(self) -> None:
        """Restore sidebar state from disk."""
        if not SIDEBAR_STATE_PATH.exists():
            return

        try:
            state = json.loads(SIDEBAR_STATE_PATH.read_text())

            # Validate schema version
            if state.get("schema_version") != "2.6":
                logger.warning("Unsupported sidebar state schema, ignoring")
                return

            # Restore selected list
            selected_list = state.get("selected_list", "")
            if selected_list and hasattr(self, "pack_list_var"):
                if selected_list in self.pack_list_names:
                    self.pack_list_var.set(selected_list)
                    self._populate_packs_for_selected_list()

            # Restore selected packs (defer to next frame to ensure listbox is populated)
            selected_packs = state.get("selected_packs", [])
            if selected_packs and hasattr(self, "pack_listbox"):

                def restore_selection():
                    try:
                        self.pack_listbox.selection_clear(0, tk.END)
                        for pack_name in selected_packs:
                            if pack_name in self._current_pack_names:
                                idx = self._current_pack_names.index(pack_name)
                                self.pack_listbox.selection_set(idx)
                    except Exception as e:
                        logger.warning(f"Failed to restore pack selection: {e}")

                self.after(100, restore_selection)

            logger.debug(f"Restored sidebar state: {len(selected_packs)} packs selected")
        except Exception as e:
            logger.warning(f"Failed to restore sidebar state: {e}")

    def destroy(self) -> None:
        """Override destroy to save state before cleanup."""
        try:
            self.save_state()
        except Exception:
            pass
        listener = self._app_state_visibility_listener
        app_state = getattr(self, "app_state", None)
        if listener is not None and app_state is not None and hasattr(app_state, "unsubscribe"):
            try:
                app_state.unsubscribe("content_visibility_mode", listener)
            except Exception:
                pass
        super().destroy()


__all__ = ["SidebarPanelV2"]
