"""Prompt Tab Frame v2.6 - Main prompt editing interface with matrix integration.

v2.6 Changes:
- Integrated full Advanced Prompt Pack Editor v2.6 replacing lightweight version
- Advanced editor now provides file operations, validation, model discovery
- Enhanced workflow for comprehensive pack editing and management

Main component for prompt pack editing with slot management, matrix configuration,
LoRA/embedding pickers, and real-time preview.
"""

from __future__ import annotations

import logging
import tkinter as tk
import tkinter.simpledialog
from collections.abc import Sequence
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from src.config.app_config import STABLENEW_WEBUI_ROOT
from src.config.prompting_defaults import DEFAULT_PROMPT_OPTIMIZER_SETTINGS
from src.controller.content_visibility_resolver import (
    REDACTED_TEXT,
    ContentVisibilityResolver,
)
from src.gui.app_state_v2 import AppStateV2
from src.gui.layout_v2 import configure_grid_columns
from src.gui.models.prompt_pack_model import render_prompt_slot_text
from src.gui.prompt_adaptation_dialog import PromptAdaptationDialog
from src.gui.prompt_ai_suggestions import PromptAiSuggestions
from src.gui.prompt_target_presenter import NO_TARGET_LABEL, PromptTargetPresenter
from src.gui.prompt_workspace_state import PromptWorkspaceState
from src.gui.scrolling import enable_mousewheel
from src.gui.theme_v2 import BODY_LABEL_STYLE, PAGE_BODY_LABEL_STYLE, SURFACE_FRAME_STYLE
from src.gui.tooltip import attach_tooltip
from src.gui.ui_tokens import TOKENS
from src.gui.view_contracts.prompt_editor_contract import (
    build_editor_warning_text,
    build_slot_labels,
    find_undefined_slots,
    get_prompt_tab_column_specs,
)
from src.gui.widgets.controlnet_units_panel import ControlNetUnitsPanel
from src.gui.widgets.embedding_picker_panel import EmbeddingPickerPanel
from src.gui.widgets.flow_row_v2 import FlowRow
from src.gui.widgets.lora_picker_panel import LoRAPickerPanel
from src.gui.widgets.matrix_helper_widget import MatrixHelperDialog
from src.gui.widgets.openpose_picker_panel import OpenPosePickerPanel
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.gui_v2.lora_authoring_view import plan_trigger_insertion, split_keywords
from src.gui_v2.matrix_editor_view import matrix_summary_line
from src.gui_v2.prompt_adaptation_preview import build_adaptation_preview
from src.gui_v2.prompt_optimizer_view import (
    LORA_POSITION_HELP,
    LORA_POSITION_LABEL,
    UNKNOWN_POSITION_HELP,
    editor_comparison_lines,
)
from src.gui_v2.prompt_template_view import (
    EXAMPLE_NOTE,
    NO_TEMPLATE_LABEL,
    build_template_preview,
    preview_breakdown,
    seed_template_values,
    template_choices,
    template_guidance,
)
from src.gui_v2.style_consistency_view import (
    SHOW_UNAVAILABLE_LABEL,
    build_style_choices,
    describe_style,
    selector_empty_state,
)
from src.image_backends.image_backend_types import configured_image_backend_id
from src.image_backends.model_policy import resolve_model_policy
from src.prompting.pack_target_readiness import assess_pack_readiness
from src.prompting.prompt_adaptation import PromptAdaptationInput, adapt_prompt_for_target
from src.prompting.prompt_compatibility import (
    PromptStateSnapshot,
    PromptTargetProjection,
    project_prompt_target,
)
from src.promptpacks.paths import resolve_prompt_pack_dir
from src.training.style_lora_manager import ResolvedStyleLoRA, StyleLoRAManager
from src.utils.config import ConfigManager
from src.utils.embedding_prompt_utils import normalize_embedding_entries, render_embedding_reference
from src.utils.file_io import read_prompt_pack
from src.utils.prompt_packs import PromptPackInfo, discover_packs
from src.utils.prompt_templates import list_prompt_templates
from src.utils.prompt_txt_parser import parse_multi_slot_txt

logger = logging.getLogger(__name__)


class PromptTabFrame(ttk.Frame):
    def apply_prompt_pack(self, summary) -> None:
        """Apply a PromptPackSummary to the prompt editor fields."""
        if not summary:
            return
        # Update positive prompt
        if hasattr(self, "editor") and hasattr(summary, "prompt"):
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", getattr(summary, "prompt", ""))
        # Update negative prompt if present
        if hasattr(self, "negative_editor") and hasattr(summary, "negative_prompt"):
            self.negative_editor.delete("1.0", "end")
            self.negative_editor.insert("1.0", getattr(summary, "negative_prompt", ""))

    """Prompt tab with slot selection, editor, and metadata preview."""

    def __init__(
        self,
        master: tk.Misc,
        app_state: AppStateV2 | None = None,
        packs_dir: Path | str | None = None,
        *args,
        **kwargs,
    ) -> None:
        super().__init__(master, *args, **kwargs)
        self.workspace_state = PromptWorkspaceState()
        self.app_state = app_state
        self._packs_dir = resolve_prompt_pack_dir(packs_dir)
        self._content_visibility_listener = None
        self._pending_visibility_refresh = False
        self._visible_pack_infos: list[PromptPackInfo] = []
        self._pack_load_prompt_open = False
        self.workspace_state.new_pack("Untitled", slot_count=10)
        if self.app_state is not None:
            try:
                self.app_state.prompt_workspace_state = self.workspace_state
            except Exception:
                pass
            # A saved pack changes what the compiler reads, so a Preview built from it must not stay current.
            self.workspace_state.pack_saved_listener = self.app_state.pack_save_listener(
                self._packs_dir
            )
        self.workspace_state.set_current_slot_index(0)
        self._suppress_editor_change = False
        self._prompt_optimizer_guard = False
        self._prompt_optimizer_vars = self._build_prompt_optimizer_vars()
        self._optimizer_diagnostics_var = tk.BooleanVar(value=False)
        # PR-IMG-130B: read-only projection of the selected model's policy onto this tab (never authoring state).
        self._model_projection = None
        self._prompt_target: PromptTargetProjection | None = None
        #: The last Style Consistency resolution made by the existing availability path (which may scan). The model-target
        #: compatibility analysis reads only this snapshot and never resolves (so it can never initiate a scan).
        self._style_resolution_cache: tuple[str, object] | None = None
        self._prompt_optimizer_widgets: list[ttk.Widget] = []
        #: Cache-only LoRA admission resolver (the existing PR-IMG-117 evidence); tests may inject one.
        self.target_lora_resolver = None
        self._adaptation_dialog: PromptAdaptationDialog | None = None
        self.target_banner_var = tk.StringVar(value=NO_TARGET_LABEL)
        self.target_detail_var = tk.StringVar(value="")
        self.negative_note_var = tk.StringVar(value="")
        self.optimizer_note_var = tk.StringVar(value="")
        self._content_visibility_mode = self._read_content_visibility_mode()

        # Autocomplete for [[slot]] insertion
        self._autocomplete_list: tk.Listbox | None = None
        self._autocomplete_trigger_pos: str | None = None

        # Validation state
        self._undefined_slots: set[str] = set()
        self._template_guard = False
        self._template_field_vars: dict[str, tk.StringVar] = {}
        #: placeholder -> catalog example it was pre-filled with (still unchanged); cleared on load/slot change.
        self._template_seeded: dict[str, str] = {}
        self._template_example_tags: dict[str, ttk.Label] = {}
        self._template_choice_to_id: dict[str, str] = {}
        self._template_id_to_choice: dict[str, str] = {}
        self._prompt_templates = list_prompt_templates()
        self._prompt_template_lookup = {
            definition.id: definition for definition in self._prompt_templates
        }
        self._style_lora_manager = StyleLoRAManager()
        self._style_lora_guard = False
        self._style_lora_none_label = "(None)"
        self._style_definitions = self._style_lora_manager.list_styles()
        self._style_choice_to_id: dict[str, str] = {self._style_lora_none_label: ""}
        self._style_id_to_choice: dict[str, str] = {"": self._style_lora_none_label}

        configure_grid_columns(self, get_prompt_tab_column_specs())
        self.rowconfigure(0, weight=1)

        self.left_frame = ttk.Frame(self, padding=8, style=SURFACE_FRAME_STYLE)
        self.center_frame = ttk.Frame(self, padding=8, style=SURFACE_FRAME_STYLE)
        self.options_scroll = ScrollableFrame(self)
        self.right_frame = self.options_scroll.inner

        self.left_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 4), pady=4)
        self.center_frame.grid(row=0, column=1, sticky="nsew", padx=4, pady=4)
        self.options_scroll.grid(row=0, column=2, sticky="nsew", padx=(4, 0), pady=4)

        self._build_left_panel()
        self._build_center_panel()
        self._build_right_panel()
        self._target_presenter = PromptTargetPresenter(
            banner_var=self.target_banner_var,
            detail_var=self.target_detail_var,
            detail_label=self.target_detail_label,
            negative_note_var=self.negative_note_var,
            optimizer_note_var=self.optimizer_note_var,
            optimizer_widgets=lambda: tuple(self._prompt_optimizer_widgets),
            embedding_picker=lambda: getattr(self, "embedding_picker", None),
            adapt_button=lambda: getattr(self, "adapt_button", None),
        )
        self.bind("<Map>", self._on_map, add="+")
        if self.app_state is not None and hasattr(self.app_state, "subscribe"):
            self._content_visibility_listener = self._on_content_visibility_mode_subscription
            try:
                self.app_state.subscribe(
                    "content_visibility_mode",
                    self._content_visibility_listener,
                )
            except Exception:
                self._content_visibility_listener = None
        self._refresh_editor()
        self._refresh_metadata()
        self.on_content_visibility_mode_changed(self._content_visibility_mode)

    def _read_content_visibility_mode(self) -> str:
        return str(
            getattr(getattr(self, "app_state", None), "content_visibility_mode", "nsfw") or "nsfw"
        )

    def _visibility_resolver(self) -> ContentVisibilityResolver:
        return ContentVisibilityResolver(self._content_visibility_mode)

    def _current_slot_visibility_subject(self) -> dict[str, str]:
        return {
            "name": self.workspace_state.get_current_pack_name(),
            "positive_prompt": self.workspace_state.get_current_prompt_text(),
            "negative_prompt": self.workspace_state.get_current_negative_text(),
        }

    def _set_editor_widget_text(self, widget: tk.Text, value: str, *, readonly: bool) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        if value:
            widget.insert("1.0", value)
        widget.edit_modified(False)
        if readonly:
            widget.configure(state="disabled")

    def on_content_visibility_mode_changed(self, mode: str | None = None) -> None:
        self._content_visibility_mode = str(mode or self._read_content_visibility_mode() or "nsfw")
        if hasattr(self, "ai_suggestions"):
            self.ai_suggestions.visibility_changed()
        self._pending_visibility_refresh = False
        if hasattr(self, "lora_picker"):
            try:
                self.lora_picker.set_content_visibility_mode(self._content_visibility_mode)
            except Exception:
                pass
        if hasattr(self, "openpose_picker"):
            try:
                self.openpose_picker.set_content_visibility_mode(self._content_visibility_mode)
            except Exception:
                pass
        if hasattr(self, "controlnet_picker"):
            self.controlnet_picker.set_content_visibility_mode(self._content_visibility_mode)
        self._refresh_pack_list()
        self._refresh_editor()
        self._refresh_metadata()

    def _on_content_visibility_mode_subscription(self) -> None:
        mode = self._read_content_visibility_mode()
        self._content_visibility_mode = mode
        if hasattr(self, "ai_suggestions"):
            self.ai_suggestions.visibility_changed()
        if not bool(self.winfo_ismapped()):
            self._pending_visibility_refresh = True
            return
        self.on_content_visibility_mode_changed(mode)

    def _on_map(self, _event=None) -> None:
        if not self._pending_visibility_refresh:
            return
        try:
            self.after_idle(
                lambda: self.on_content_visibility_mode_changed(self._content_visibility_mode)
            )
        except Exception:
            self.on_content_visibility_mode_changed(self._content_visibility_mode)

    # Left column -------------------------------------------------------
    def _build_left_panel(self) -> None:
        """Build pack manager and slot list panels.

        v2.6: Comprehensive pack management with load, clone, delete, rename, validate.
        """
        # Pack Manager Section (top)
        pack_header = ttk.Label(self.left_frame, text="Pack Manager", style=BODY_LABEL_STYLE)
        pack_header.pack(anchor="w")

        # Pack management buttons
        pack_btn_frame = ttk.Frame(self.left_frame)
        pack_btn_frame.pack(fill="x", pady=(4, 2))
        ttk.Button(pack_btn_frame, text="New", command=self._on_new_pack, width=6).pack(
            side="left", padx=(0, 2)
        )
        ttk.Button(pack_btn_frame, text="Load", command=self._on_load_selected_pack, width=6).pack(
            side="left", padx=(0, 2)
        )
        ttk.Button(pack_btn_frame, text="Save", command=self._on_save_pack, width=6).pack(
            side="left"
        )

        pack_btn_frame2 = ttk.Frame(self.left_frame)
        pack_btn_frame2.pack(fill="x", pady=(2, 6))
        ttk.Button(pack_btn_frame2, text="Clone", command=self._on_clone_pack, width=6).pack(
            side="left", padx=(0, 2)
        )
        ttk.Button(pack_btn_frame2, text="Rename", command=self._on_rename_pack, width=6).pack(
            side="left", padx=(0, 2)
        )
        ttk.Button(pack_btn_frame2, text="Delete", command=self._on_delete_pack, width=6).pack(
            side="left", padx=(0, 2)
        )
        ttk.Button(pack_btn_frame2, text="Validate", command=self._on_validate_pack, width=7).pack(
            side="left"
        )

        # Pack list (GUI-COMPLETE-760: few requested rows, expanding with the column, so the slot actions below
        # stay in view when the column is short; a tall column still shows more rows of both lists)
        self.pack_listbox = tk.Listbox(
            self.left_frame,
            exportselection=False,
            height=3,
            bg=TOKENS.colors.surface_secondary,
            fg=TOKENS.colors.text_primary,
            selectbackground=TOKENS.colors.accent_primary,
            selectforeground=TOKENS.colors.surface_primary,
            highlightthickness=0,
            borderwidth=0,
        )
        self.pack_listbox.pack(fill="both", expand=True, pady=(0, 8))
        self.pack_listbox.bind("<Double-Button-1>", lambda e: self._on_load_selected_pack())
        enable_mousewheel(self.pack_listbox)
        self._refresh_pack_list()

        # Slot List Section (bottom)
        ttk.Separator(self.left_frame, orient="horizontal").pack(fill="x", pady=(0, 8))

        slot_header = ttk.Label(self.left_frame, text="Prompt Slots", style=BODY_LABEL_STYLE)
        slot_header.pack(anchor="w")

        self.slot_list = tk.Listbox(
            self.left_frame,
            exportselection=False,
            height=4,
            bg=TOKENS.colors.surface_secondary,
            fg=TOKENS.colors.text_primary,
            selectbackground=TOKENS.colors.accent_primary,
            selectforeground=TOKENS.colors.surface_primary,
            highlightthickness=0,
            borderwidth=0,
        )
        for i in range(10):
            self.slot_list.insert("end", f"Prompt {i + 1}")
        self.slot_list.selection_set(0)
        self.slot_list.bind("<<ListboxSelect>>", self._on_slot_select)
        self.slot_list.pack(fill="both", expand=True, pady=(2, 4))
        enable_mousewheel(self.slot_list)

        # GUI-COMPLETE-760: the list asks for few rows (it still expands to fill a tall column) so a short or large-text
        # column keeps Add Slot / Copy / Delete in view; the actions wrap when the column is narrow.
        slot_mgmt_frame = FlowRow(self.left_frame)
        slot_mgmt_frame.pack(fill="x", pady=(0, 4))
        self._slot_actions_row = slot_mgmt_frame
        for text, command in (
            ("Add Slot", self._on_add_slot),
            ("Copy", self._on_copy_slot),
            ("Delete", self._on_delete_slot),
        ):
            slot_mgmt_frame.add(ttk.Button(slot_mgmt_frame, text=text, command=command))

        attach_tooltip(self.slot_list, "Select a prompt slot to edit or apply.")

    # Center column -----------------------------------------------------
    def _build_center_panel(self) -> None:
        # Header frame
        # GUI-COMPLETE-760: wrapping header, so the Adapt / Suggest actions stay reachable at large text sizes.
        header_frame = FlowRow(self.center_frame, gap=8)
        header_frame.pack(fill="x", pady=(0, 4))
        self._header_row = header_frame
        self.pack_name_label = ttk.Label(header_frame, text="Editor", style=PAGE_BODY_LABEL_STYLE)
        header_frame.add(self.pack_name_label)
        self.adapt_button = ttk.Button(
            header_frame,
            text="Adapt for Target…",
            command=self._open_adaptation_preview,
            state="disabled",
        )
        header_frame.add(self.adapt_button)
        self.ai_suggestions = PromptAiSuggestions(self, header_frame)
        self.target_banner_label = ttk.Label(
            header_frame, textvariable=self.target_banner_var, style=PAGE_BODY_LABEL_STYLE
        )
        header_frame.add(self.target_banner_label)
        attach_tooltip(
            self.adapt_button,
            "Preview how this prompt would be adapted for the selected model. Nothing is changed.",
        )
        self.target_detail_label = ttk.Label(
            self.center_frame, textvariable=self.target_detail_var, wraplength=640, justify="left"
        )
        self.target_detail_label.pack(fill="x", pady=(0, 4))

        # Notebook for Prompts vs Matrix tabs
        self.editor_notebook = ttk.Notebook(self.center_frame)
        self.editor_notebook.pack(fill="both", expand=True)

        # Prompts tab
        self.prompts_tab = ttk.Frame(self.editor_notebook)
        self.editor_notebook.add(self.prompts_tab, text="Prompts")
        self._build_prompts_tab()

        # Matrix tab
        from src.gui.widgets.matrix_tab_panel import MatrixTabPanel

        self.matrix_tab_panel = MatrixTabPanel(
            self.editor_notebook,
            workspace_state=self.workspace_state,
            on_matrix_changed=self._on_matrix_changed,
            visibility_mode_provider=lambda: self._content_visibility_mode,
        )
        self.editor_notebook.add(self.matrix_tab_panel, text="Matrix")

    def _build_prompts_tab(self) -> None:
        """Build positive and negative prompt editors in Prompts tab."""
        # Configure grid layout for split view
        self.prompts_tab.rowconfigure(1, weight=3, minsize=126)
        self.prompts_tab.rowconfigure(4, weight=1, minsize=78)
        self.prompts_tab.columnconfigure(0, weight=1)
        self.prompts_tab.columnconfigure(1, weight=1)

        # Positive prompt header (row 0)
        positive_header = ttk.Frame(self.prompts_tab)
        positive_header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 2))
        ttk.Label(positive_header, text="Prompt Details", style=PAGE_BODY_LABEL_STYLE).pack(
            side="left"
        )

        # Quick insert buttons frame (updated dynamically)
        self.positive_quick_insert_frame = ttk.Frame(positive_header)
        self.positive_quick_insert_frame.pack(side="right", padx=(0, 5))

        ttk.Button(
            positive_header,
            text="Insert Slot...",
            command=self._insert_slot_into_positive,
        ).pack(side="right")

        # Positive prompt editor (row 1)
        self.editor = tk.Text(
            self.prompts_tab,
            height=8,
            wrap="word",
            bg=TOKENS.colors.surface_secondary,
            fg=TOKENS.colors.text_primary,
            insertbackground=TOKENS.colors.accent_primary,
            selectbackground=TOKENS.colors.accent_primary,
            selectforeground=TOKENS.colors.surface_primary,
            highlightthickness=0,
            borderwidth=1,
            relief="solid",
        )
        self.editor.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(0, 6))
        self.editor.bind("<<Modified>>", self._on_editor_modified)
        self.editor.bind("<KeyRelease>", self._on_positive_key_release)
        self.editor.bind("<Escape>", lambda e: self._hide_autocomplete())
        self.editor.bind("<FocusOut>", lambda e: self._hide_autocomplete())
        enable_mousewheel(self.editor)
        attach_tooltip(
            self.editor,
            "Freeform prompt text. When a template is selected, this text is appended after the rendered template. Type [[ for slot autocomplete.",
        )

        # Configure tag for matrix token highlighting (darker yellow for dark mode)
        self.editor.tag_config(
            "matrix_token",
            background=TOKENS.colors.surface_tertiary,
            foreground=TOKENS.colors.accent_primary,
        )

        self.template_scroll = ScrollableFrame(self.editor_notebook)
        self.editor_notebook.add(self.template_scroll, text="Template")
        self.template_scroll.inner.columnconfigure(0, weight=1)
        self._build_template_panel()

        # Negative prompt header (row 3)
        negative_header = ttk.Frame(self.prompts_tab)
        negative_header.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 2))
        ttk.Label(negative_header, text="Negative Prompt", style=PAGE_BODY_LABEL_STYLE).pack(
            side="left"
        )
        ttk.Label(
            negative_header, textvariable=self.negative_note_var, wraplength=520, justify="left"
        ).pack(side="left", padx=(8, 0))

        # Quick insert buttons frame (updated dynamically)
        self.negative_quick_insert_frame = ttk.Frame(negative_header)
        self.negative_quick_insert_frame.pack(side="right", padx=(0, 5))

        ttk.Button(
            negative_header,
            text="Insert Slot...",
            command=self._insert_slot_into_negative,
        ).pack(side="right")

        # Negative prompt editor (row 4)
        self.negative_editor = tk.Text(
            self.prompts_tab,
            height=4,
            wrap="word",
            bg=TOKENS.colors.surface_secondary,
            fg=TOKENS.colors.text_primary,
            insertbackground=TOKENS.colors.accent_primary,
            selectbackground=TOKENS.colors.accent_primary,
            selectforeground=TOKENS.colors.surface_primary,
            highlightthickness=0,
            borderwidth=1,
            relief="solid",
        )
        self.negative_editor.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=(0, 6))
        self.negative_editor.bind("<<Modified>>", self._on_negative_modified)
        self.negative_editor.bind("<KeyRelease>", self._on_negative_key_release)
        self.negative_editor.bind("<Escape>", lambda e: self._hide_autocomplete())
        self.negative_editor.bind("<FocusOut>", lambda e: self._hide_autocomplete())
        enable_mousewheel(self.negative_editor)
        attach_tooltip(
            self.negative_editor,
            "Negative prompt to exclude unwanted elements. Type [[ for slot autocomplete.",
        )

        # Configure tag for matrix token highlighting (darker yellow for dark mode)
        self.negative_editor.tag_config(
            "matrix_token",
            background=TOKENS.colors.surface_tertiary,
            foreground=TOKENS.colors.accent_primary,
        )

        self.lora_scroll = ScrollableFrame(self.editor_notebook)
        self.editor_notebook.add(self.lora_scroll, text="LoRAs")
        self.lora_picker = LoRAPickerPanel(
            self.lora_scroll.inner,
            on_change_callback=self._on_loras_changed,
            webui_root=STABLENEW_WEBUI_ROOT or None,
            defer_initial_scan=True,  # AUDIT-23B: startup scheduler
        )
        self.lora_picker.pack(fill="both", expand=True)
        # Override keyword insertion to insert into prompt editor
        self.lora_picker._insert_keywords_to_prompt = self._insert_keywords_to_prompt
        # Style availability follows the picker's tracked discovery; a finished scan never edits the pack.
        self.lora_picker.inventory_listener = self._sync_style_lora_controls_cached

        self.embedding_scroll = ScrollableFrame(self.editor_notebook)
        self.editor_notebook.add(self.embedding_scroll, text="Embeddings")
        self.embedding_picker = EmbeddingPickerPanel(
            self.embedding_scroll.inner,
            on_change_callback=self._on_embeddings_changed,
            webui_root=STABLENEW_WEBUI_ROOT or None,
        )
        self.embedding_picker.pack(fill="both", expand=True)

        self.conditioning_scroll = ScrollableFrame(self.editor_notebook)
        self.editor_notebook.add(self.conditioning_scroll, text="Conditioning")
        self.openpose_picker = OpenPosePickerPanel(
            self.conditioning_scroll.inner,
            on_change_callback=self._on_openpose_changed,
        )
        self.openpose_picker.pack(fill="x", pady=(6, 0))
        self.controlnet_picker = ControlNetUnitsPanel(
            self.conditioning_scroll.inner,
            on_change_callback=self._on_controlnet_changed,
            on_replace_legacy=self._on_replace_legacy_openpose,
        )
        self.controlnet_picker.pack(fill="x", pady=(6, 0))

    def _build_template_panel(self) -> None:
        self.template_panel = ttk.LabelFrame(
            self.template_scroll.inner, text="Cinematic Template", padding=6
        )
        self.template_panel.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.template_panel.columnconfigure(1, weight=1)

        ttk.Label(self.template_panel, text="Template", style=BODY_LABEL_STYLE).grid(
            row=0, column=0, sticky="w", pady=(0, 4)
        )
        #: The stable template id (what the PromptPack stores). The combobox shows the friendly label for it.
        self.template_selector_var = tk.StringVar(value="")
        self.template_choice_var = tk.StringVar(value=NO_TEMPLATE_LABEL)
        self.template_selector = ttk.Combobox(
            self.template_panel,
            textvariable=self.template_choice_var,
            values=[],
            state="readonly",
        )
        self.template_selector.grid(row=0, column=1, sticky="ew", padx=(6, 6), pady=(0, 4))
        self.template_selector.bind("<<ComboboxSelected>>", self._on_template_choice_selected)
        self._rebuild_template_choices("")
        attach_tooltip(
            self.template_selector,
            "Choose a cinematic template. The rendered template is combined with the prompt details editor above.",
        )

        ttk.Button(
            self.template_panel,
            text="Clear",
            command=self._clear_template_selection,
        ).grid(row=0, column=2, sticky="e", pady=(0, 4))

        self.template_description_var = tk.StringVar(value=template_guidance(None, ""))
        ttk.Label(
            self.template_panel,
            textvariable=self.template_description_var,
            wraplength=460,
            justify="left",
        ).grid(row=1, column=0, columnspan=3, sticky="ew", pady=(0, 6))

        self.template_example_note_var = tk.StringVar(value="")
        ttk.Label(
            self.template_panel,
            textvariable=self.template_example_note_var,
            wraplength=460,
            justify="left",
        ).grid(row=2, column=0, columnspan=3, sticky="ew", pady=(0, 4))

        self.template_fields_frame = ttk.Frame(self.template_panel)
        self.template_fields_frame.grid(row=3, column=0, columnspan=3, sticky="ew")
        self.template_fields_frame.columnconfigure(1, weight=1)

        self.template_breakdown_var = tk.StringVar(value="")
        ttk.Label(
            self.template_panel,
            textvariable=self.template_breakdown_var,
            wraplength=460,
            justify="left",
        ).grid(row=4, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Label(
            self.template_panel,
            text="Authored prompt (before model adaptation)",
            style=BODY_LABEL_STYLE,
        ).grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 2))
        self.template_preview = tk.Text(
            self.template_panel,
            height=3,
            wrap="word",
            state="disabled",
            bg=TOKENS.colors.surface_secondary,
            fg=TOKENS.colors.text_primary,
            highlightthickness=0,
            borderwidth=1,
            relief="solid",
        )
        self.template_preview.grid(row=6, column=0, columnspan=3, sticky="ew")
        ttk.Label(
            self.template_panel,
            text=(
                "This is what you wrote, not the final text sent to a model. Use Adapt for Target to see the "
                "model-adapted prompt; Pipeline Preview decides execution readiness."
            ),
            wraplength=460,
            justify="left",
        ).grid(row=7, column=0, columnspan=3, sticky="ew", pady=(2, 0))

    def _mark_pack_modified(self) -> None:
        pack_name = (
            self.workspace_state.current_pack.name if self.workspace_state.current_pack else "None"
        )
        self.pack_name_label.config(text=f"Editor - {pack_name} (modified)")

    def _rebuild_template_choices(self, saved_template_id: str) -> None:
        choices = template_choices(self._prompt_templates, saved_template_id)
        self._template_choice_to_id = {choice.label: choice.template_id for choice in choices}
        self._template_id_to_choice = {choice.template_id: choice.label for choice in choices}
        self.template_selector.configure(values=list(self._template_choice_to_id))

    def _set_template_selection(self, template_id: str) -> None:
        self.template_selector_var.set(template_id)
        self.template_choice_var.set(
            self._template_id_to_choice.get(template_id, NO_TEMPLATE_LABEL)
        )

    def _refresh_template_preview(self) -> None:
        template_id = self.template_selector_var.get().strip()
        preview = build_template_preview(
            template_id,
            self._current_template_values_from_controls(),
            self.workspace_state.get_current_raw_prompt_text(),
            self._prompt_template_lookup,
        )
        authored = self._visibility_resolver().redact_text(
            preview.authored_text, item=self._current_slot_visibility_subject()
        )
        hidden = authored == REDACTED_TEXT
        if not authored:
            authored = (
                "(template selected, fill variables to preview)"
                if template_id
                else "(freeform prompt only)"
            )
        self.template_breakdown_var.set(
            REDACTED_TEXT if hidden else preview_breakdown(preview, template_id)
        )
        self._set_editor_widget_text(self.template_preview, authored, readonly=True)

    def _current_template_values_from_controls(self) -> dict[str, str]:
        return {
            name: variable.get().strip()
            for name, variable in self._template_field_vars.items()
            if name
        }

    def _refresh_template_example_tags(self) -> None:
        """Label only the fields that still hold a catalog example; an edited field is the operator's own text."""

        for placeholder, example in list(self._template_seeded.items()):
            variable = self._template_field_vars.get(placeholder)
            if variable is None or variable.get().strip() != example:
                self._template_seeded.pop(placeholder, None)
        for placeholder, tag in self._template_example_tags.items():
            tag.configure(text="example" if placeholder in self._template_seeded else "")
        self.template_example_note_var.set(EXAMPLE_NOTE if self._template_seeded else "")

    def _render_template_variable_fields(
        self, template_id: str, template_values: dict[str, str] | None = None
    ) -> None:
        for child in self.template_fields_frame.winfo_children():
            child.destroy()
        self.template_fields_frame.columnconfigure(1, weight=1)
        self._template_field_vars = {}
        self._template_example_tags = {}

        definition = self._prompt_template_lookup.get(template_id) if template_id else None
        self.template_description_var.set(template_guidance(definition, template_id))
        if not template_id:
            ttk.Label(
                self.template_fields_frame,
                text="Template variables will appear here when you pick a cinematic template.",
            ).grid(row=0, column=0, sticky="w")
            return

        if definition is None:
            ttk.Label(
                self.template_fields_frame,
                text="The saved template was not found in the template catalog; its saved values are kept.",
            ).grid(row=0, column=0, sticky="w")
            return

        values = dict(template_values or {})
        placeholders = definition.placeholders
        if not placeholders:
            ttk.Label(
                self.template_fields_frame,
                text="This template does not require any variables.",
            ).grid(row=0, column=0, sticky="w")
            return

        for row_index, placeholder in enumerate(placeholders):
            ttk.Label(
                self.template_fields_frame,
                text=placeholder.replace("_", " ").title(),
            ).grid(row=row_index, column=0, sticky="w", padx=(0, 6), pady=2)
            variable = tk.StringVar(value=values.get(placeholder, ""))
            variable.trace_add("write", lambda *_args: self._on_template_fields_changed())
            self._template_field_vars[placeholder] = variable
            ttk.Entry(
                self.template_fields_frame,
                textvariable=variable,
            ).grid(row=row_index, column=1, sticky="ew", pady=2)
            tag = ttk.Label(self.template_fields_frame, text="")
            tag.grid(row=row_index, column=2, sticky="w", padx=(6, 0))
            self._template_example_tags[placeholder] = tag
        self._refresh_template_example_tags()

    def _sync_template_controls(self) -> None:
        """Show the slot's saved template exactly as stored; examples are never applied on load or slot change."""

        slot = self.workspace_state.get_current_slot()
        template_id = str(getattr(slot, "template_id", "") or "") if slot else ""
        template_values = dict(getattr(slot, "template_variables", {}) or {}) if slot else {}
        self._template_guard = True
        try:
            self._template_seeded = {}
            self._rebuild_template_choices(template_id)
            self._set_template_selection(template_id)
            self._render_template_variable_fields(template_id, template_values)
            self._refresh_template_preview()
        finally:
            self._template_guard = False

    def _on_template_choice_selected(self, _event: object | None = None) -> None:
        if self._template_guard:
            return
        self.template_selector_var.set(
            self._template_choice_to_id.get(self.template_choice_var.get(), "")
        )
        self._on_template_selection_changed()

    def _on_template_selection_changed(self, _event=None) -> None:
        if self._template_guard:
            return
        template_id = self.template_selector_var.get().strip()
        definition = self._prompt_template_lookup.get(template_id)
        if template_id and definition is None:
            # A saved template the catalog no longer has: keep it and its stored values untouched.
            self._sync_template_controls()
            return
        # A deliberate template choice: keep what the operator already typed, offer examples only for empty fields.
        template_values, seeded = seed_template_values(
            definition, self._current_template_values_from_controls()
        )
        self.workspace_state.set_slot_template(
            self.workspace_state.get_current_slot_index(),
            template_id,
            template_values,
        )
        self._template_guard = True
        try:
            self._template_seeded = seeded
            self._set_template_selection(template_id)
            self._render_template_variable_fields(template_id, template_values)
            self._refresh_template_preview()
        finally:
            self._template_guard = False
        self._mark_pack_modified()
        self._refresh_metadata()

    def _on_template_fields_changed(self) -> None:
        if self._template_guard:
            return
        template_id = self.template_selector_var.get().strip()
        self.workspace_state.set_slot_template(
            self.workspace_state.get_current_slot_index(),
            template_id,
            self._current_template_values_from_controls(),
        )
        self._refresh_template_example_tags()
        self._refresh_template_preview()
        self._mark_pack_modified()
        self._refresh_metadata()

    def _clear_template_selection(self) -> None:
        self.workspace_state.set_slot_template(
            self.workspace_state.get_current_slot_index(),
            "",
            {},
        )
        self._template_guard = True
        try:
            self._template_seeded = {}
            self._set_template_selection("")
            self._render_template_variable_fields("", {})
            self._refresh_template_preview()
        finally:
            self._template_guard = False
        self._mark_pack_modified()
        self._refresh_metadata()

    # Right column ------------------------------------------------------
    def _build_right_panel(self) -> None:
        self.summary_label = ttk.Label(
            self.right_frame, text="Current Slot Summary", style=BODY_LABEL_STYLE
        )
        self.summary_label.pack(anchor="w", pady=(0, 6))

        style_frame = ttk.LabelFrame(self.right_frame, text="Style Consistency LoRA", padding=6)
        style_frame.pack(fill="x", pady=(0, 6))
        style_frame.columnconfigure(0, weight=1)

        style_selector_row = ttk.Frame(style_frame)
        style_selector_row.pack(fill="x", pady=(0, 4))
        style_selector_row.columnconfigure(0, weight=1)

        self.style_show_all_var = tk.BooleanVar(value=False)
        self.style_lora_var = tk.StringVar(value=self._style_lora_none_label)
        self.style_lora_combo = ttk.Combobox(
            style_selector_row,
            textvariable=self.style_lora_var,
            values=list(self._style_choice_to_id.keys()),
            state="readonly",
        )
        self.style_lora_combo.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.style_lora_combo.bind("<<ComboboxSelected>>", self._on_style_lora_selection_changed)
        attach_tooltip(
            self.style_lora_combo,
            "Apply one curated style LoRA to the whole pack. StableNew adds the style trigger phrase and LoRA token during prompt resolution.",
        )

        ttk.Button(
            style_selector_row,
            text="Clear",
            command=self._clear_style_lora_selection,
            width=6,
        ).grid(row=0, column=1, sticky="e")

        ttk.Checkbutton(
            style_frame,
            text=SHOW_UNAVAILABLE_LABEL,
            variable=self.style_show_all_var,
            command=self._sync_style_lora_controls_cached,
        ).pack(anchor="w", pady=(0, 4))

        self.style_lora_status_var = tk.StringVar(value="No pack-level style LoRA selected.")
        ttk.Label(
            style_frame,
            textvariable=self.style_lora_status_var,
            justify="left",
            wraplength=320,
        ).pack(fill="x")
        self._rebuild_style_choices()
        self._refresh_style_lora_status(resolve=False)

        optimizer_frame = ttk.LabelFrame(self.right_frame, text="Prompt Optimizer", padding=6)
        optimizer_frame.pack(fill="x", pady=(0, 6))
        self._build_prompt_optimizer_panel(optimizer_frame)

        self.meta_text = tk.Text(
            self.right_frame,
            height=12,
            wrap="word",
            state="disabled",
            bg=TOKENS.colors.surface_secondary,
            fg=TOKENS.colors.text_primary,
            highlightthickness=0,
            borderwidth=1,
            relief="solid",
        )
        self.meta_text.pack(fill="both", expand=True)

    def _current_style_base_model(self) -> str | None:
        pack = self.workspace_state.current_pack
        if pack is None:
            return None
        preset_data = getattr(pack, "preset_data", {}) or {}
        if not isinstance(preset_data, dict):
            return None
        txt2img = preset_data.get("txt2img")
        if isinstance(txt2img, dict):
            model_name = str(txt2img.get("model") or txt2img.get("model_name") or "").strip()
            if model_name:
                return model_name
        model_name = str(preset_data.get("model") or preset_data.get("model_name") or "").strip()
        return model_name or None

    def _style_selection_key(self) -> str:
        style_config = self.workspace_state.get_pack_style_lora_config()
        return repr(
            (
                sorted((str(k), repr(v)) for k, v in style_config.items()),
                self._current_style_base_model(),
            )
        )

    def _resolve_selected_style_lora(self) -> ResolvedStyleLoRA | None:
        """The existing Style Consistency availability resolution (may scan LoRA directories, unchanged behavior)."""

        style_config: dict[str, object] = self.workspace_state.get_pack_style_lora_config()
        if not style_config:
            return None
        resolved = self._style_lora_manager.resolve_selection(
            style_config,
            base_model=self._current_style_base_model(),
        )
        self._style_resolution_cache = (self._style_selection_key(), resolved)
        return resolved

    def _cached_style_selection(self) -> tuple[ResolvedStyleLoRA | None, bool]:
        """(resolution, pending) from the last availability resolution; never calls the manager (no scan)."""

        if not self.workspace_state.get_pack_style_lora_config():
            return None, False
        cached = self._style_resolution_cache
        if cached is not None and cached[0] == self._style_selection_key():
            return cached[1], False  # type: ignore[return-value]
        return None, True

    def _style_inventory(self) -> frozenset[str] | None:
        picker = getattr(self, "lora_picker", None)
        return picker.discovered_lora_names() if picker is not None else None

    def _saved_style_id(self) -> str:
        return str(self.workspace_state.get_pack_style_lora_config().get("style_id") or "").strip()

    def _rebuild_style_choices(self) -> None:
        """Available styles, the saved style whatever its state, and the catalog examples only when asked for."""

        choices = build_style_choices(
            self._style_definitions,
            self._style_inventory(),
            self._saved_style_id(),
            bool(self.style_show_all_var.get()),
        )
        self._style_choice_to_id = {choice.label: choice.style_id for choice in choices}
        self._style_id_to_choice = {}
        for choice in choices:
            self._style_id_to_choice.setdefault(choice.style_id.lower(), choice.label)
        self.style_lora_combo.configure(values=list(self._style_choice_to_id))

    def _show_saved_style_choice(self) -> None:
        self._style_lora_guard = True
        try:
            self.style_lora_var.set(
                self._style_id_to_choice.get(
                    self._saved_style_id().lower(), self._style_lora_none_label
                )
            )
        finally:
            self._style_lora_guard = False

    def _sync_style_lora_controls(self) -> None:
        self._rebuild_style_choices()
        self._show_saved_style_choice()
        self._refresh_style_lora_status()

    def _sync_style_lora_controls_cached(self) -> None:
        self._rebuild_style_choices()
        self._show_saved_style_choice()
        self._refresh_style_lora_status(resolve=False)

    def _refresh_style_lora_status(self, *, resolve: bool = True) -> None:
        """``resolve=False`` (inventory, model-target and view refreshes) reads only the recorded resolution."""

        style_config: dict[str, object] = self.workspace_state.get_pack_style_lora_config()
        style_id = self._saved_style_id()
        inventory = self._style_inventory()
        if not style_config:
            self.style_lora_status_var.set(
                selector_empty_state(
                    self._style_definitions, inventory, bool(self.style_show_all_var.get())
                )
                or "No pack-level style LoRA selected."
            )
            return

        if resolve:
            resolved, pending = self._resolve_selected_style_lora(), False
            if resolved is None:
                self.style_lora_status_var.set("No pack-level style LoRA selected.")
                return
        else:
            resolved, pending = self._cached_style_selection()
        definition = next(
            (item for item in self._style_definitions if item.style_id.lower() == style_id.lower()),
            None,
        )
        phrase_visible = definition is None or self._visibility_resolver().is_visible(
            {"name": definition.display_name, "keywords": [definition.trigger_phrase]}
        )
        self.style_lora_status_var.set(
            describe_style(
                style_id,
                self._style_definitions,
                inventory,
                resolved,
                pending=pending,
                phrase_visible=phrase_visible,
            )
        )

    def _on_style_lora_selection_changed(self, _event: object | None = None) -> None:
        if self._style_lora_guard:
            return
        selected_id = self._style_choice_to_id.get(self.style_lora_var.get(), "")
        if selected_id:
            self.workspace_state.set_pack_style_lora_config(
                {
                    "enabled": True,
                    "style_id": selected_id,
                }
            )
        else:
            self.workspace_state.set_pack_style_lora_config(None)
        self._rebuild_style_choices()
        self._show_saved_style_choice()
        self._mark_pack_modified()
        self._refresh_style_lora_status()
        self._refresh_metadata()

    def _clear_style_lora_selection(self) -> None:
        self.workspace_state.set_pack_style_lora_config(None)
        self._rebuild_style_choices()
        self._show_saved_style_choice()
        self._mark_pack_modified()
        self._refresh_style_lora_status()
        self._refresh_metadata()

    def _build_prompt_optimizer_vars(self) -> dict[str, tk.Variable]:
        defaults = dict(DEFAULT_PROMPT_OPTIMIZER_SETTINGS)
        try:
            settings = ConfigManager().load_settings()
            persisted = settings.get("prompt_optimizer") or {}
            if isinstance(persisted, dict):
                defaults.update(persisted)
        except Exception:
            pass
        self._prompt_optimizer_settings = defaults
        return {
            "enabled": tk.BooleanVar(value=bool(defaults["enabled"])),
            "optimize_positive": tk.BooleanVar(value=bool(defaults["optimize_positive"])),
            "optimize_negative": tk.BooleanVar(value=bool(defaults["optimize_negative"])),
            "dedupe_enabled": tk.BooleanVar(value=bool(defaults["dedupe_enabled"])),
            "preserve_lora_relative_order": tk.BooleanVar(
                value=bool(defaults["preserve_lora_relative_order"])
            ),
            "preserve_unknown_order": tk.BooleanVar(value=bool(defaults["preserve_unknown_order"])),
            "enable_score_based_classification": tk.BooleanVar(
                value=bool(defaults["enable_score_based_classification"])
            ),
            "allow_subject_anchor_boost": tk.BooleanVar(
                value=bool(defaults["allow_subject_anchor_boost"])
            ),
            "log_before_after": tk.BooleanVar(value=bool(defaults["log_before_after"])),
            "log_bucket_assignments": tk.BooleanVar(value=bool(defaults["log_bucket_assignments"])),
            "large_chunk_warning_threshold": tk.IntVar(
                value=int(defaults["large_chunk_warning_threshold"])
            ),
            "subject_anchor_boost_min_chunk_count": tk.IntVar(
                value=int(defaults["subject_anchor_boost_min_chunk_count"])
            ),
        }

    def _build_prompt_optimizer_panel(self, parent: tk.Misc) -> None:
        parent.columnconfigure(0, weight=1)
        parent.columnconfigure(1, weight=1)
        checkbox_specs = [
            ("enabled", "Enable"),
            ("optimize_positive", "Positive"),
            ("optimize_negative", "Negative"),
            ("dedupe_enabled", "Dedupe"),
            ("preserve_lora_relative_order", LORA_POSITION_LABEL),
            ("preserve_unknown_order", "Preserve Unknown"),
            ("enable_score_based_classification", "Score-Based"),
            ("log_before_after", "Log Before/After"),
            ("log_bucket_assignments", "Log Buckets"),
        ]
        explanations = {
            "enabled": "Request prompt optimization during stage execution. The authored prompt stays unchanged; model policy and effective job settings remain authoritative.",
            "optimize_positive": "Optimize the positive prompt when optimization is enabled.",
            "optimize_negative": "Optimize the negative prompt when optimization is enabled and the target supports it.",
            "dedupe_enabled": "Remove repeated prompt chunks during optimization.",
            "preserve_lora_relative_order": LORA_POSITION_HELP,
            "preserve_unknown_order": UNKNOWN_POSITION_HELP,
            "enable_score_based_classification": "Use classification scores to assign prompt chunks to ordering buckets.",
            "log_before_after": "Record the prompt text before and after optimization in diagnostic logs.",
            "log_bucket_assignments": "Record optimizer bucket assignments in diagnostic logs.",
        }
        for index, (key, label) in enumerate(checkbox_specs):
            row = index // 2
            column = index % 2
            checkbutton = ttk.Checkbutton(
                parent,
                text=label,
                variable=self._prompt_optimizer_vars[key],
                style="Dark.TCheckbutton",
                command=self._on_prompt_optimizer_config_changed,
            )
            checkbutton.grid(row=row, column=column, sticky="w", padx=2, pady=2)
            self._prompt_optimizer_widgets.append(checkbutton)
            attach_tooltip(checkbutton, explanations[key])

        threshold_row = (len(checkbox_specs) + 1) // 2
        ttk.Label(parent, text="Chunk Warn").grid(
            row=threshold_row, column=0, sticky="w", pady=(4, 2)
        )
        chunk_spin = ttk.Spinbox(
            parent,
            from_=1,
            to=64,
            textvariable=self._prompt_optimizer_vars["large_chunk_warning_threshold"],
            width=8,
            command=self._on_prompt_optimizer_config_changed,
        )
        chunk_spin.grid(row=threshold_row, column=1, sticky="ew", pady=(4, 2))
        self._prompt_optimizer_widgets.append(chunk_spin)
        attach_tooltip(
            chunk_spin,
            "Warn when a prompt contains more than this many parsed chunks. This does not truncate the prompt.",
        )
        ttk.Checkbutton(
            parent,
            text="Show bucket diagnostics",
            variable=self._optimizer_diagnostics_var,
            command=lambda: self._refresh_metadata(scan_style=False),
        ).grid(row=threshold_row + 1, column=0, columnspan=2, sticky="w")
        ttk.Label(
            parent, textvariable=self.optimizer_note_var, wraplength=300, justify="left"
        ).grid(row=threshold_row + 2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(
            parent,
            text="Optimization reorders and deduplicates stage prompts; authored text is preserved. The comparison below is an editor illustration. Check compiled prompts in Pipeline Preview.",
            wraplength=260,
            justify="left",
        ).grid(row=threshold_row + 3, column=0, columnspan=2, sticky="ew", pady=(4, 0))

    def get_prompt_optimizer_config(self) -> dict[str, object]:
        return {
            **self._prompt_optimizer_settings,
            "enabled": bool(self._prompt_optimizer_vars["enabled"].get()),
            "optimize_positive": bool(self._prompt_optimizer_vars["optimize_positive"].get()),
            "optimize_negative": bool(self._prompt_optimizer_vars["optimize_negative"].get()),
            "dedupe_enabled": bool(self._prompt_optimizer_vars["dedupe_enabled"].get()),
            "preserve_lora_relative_order": bool(
                self._prompt_optimizer_vars["preserve_lora_relative_order"].get()
            ),
            "preserve_unknown_order": bool(
                self._prompt_optimizer_vars["preserve_unknown_order"].get()
            ),
            "log_before_after": bool(self._prompt_optimizer_vars["log_before_after"].get()),
            "log_bucket_assignments": bool(
                self._prompt_optimizer_vars["log_bucket_assignments"].get()
            ),
            "large_chunk_warning_threshold": int(
                self._prompt_optimizer_vars["large_chunk_warning_threshold"].get()
            ),
            "enable_score_based_classification": bool(
                self._prompt_optimizer_vars["enable_score_based_classification"].get()
            ),
            "allow_subject_anchor_boost": bool(
                self._prompt_optimizer_vars["allow_subject_anchor_boost"].get()
            ),
            "subject_anchor_boost_min_chunk_count": int(
                self._prompt_optimizer_vars["subject_anchor_boost_min_chunk_count"].get()
            ),
        }

    def apply_prompt_optimizer_config(self, config: dict[str, object] | None) -> None:
        merged = dict(DEFAULT_PROMPT_OPTIMIZER_SETTINGS)
        merged.update(dict(config or {}))
        self._prompt_optimizer_settings = merged
        self._prompt_optimizer_guard = True
        try:
            for key, variable in self._prompt_optimizer_vars.items():
                if key in merged:
                    variable.set(merged[key])
        finally:
            self._prompt_optimizer_guard = False
        self._refresh_metadata(scan_style=False)

    def _on_prompt_optimizer_config_changed(self) -> None:
        if self._prompt_optimizer_guard:
            return
        if self.app_state is not None:
            self.app_state.invalidate_preview()
        self._refresh_metadata(scan_style=False)

    # Event handlers / helpers ------------------------------------------
    def _on_new_pack(self) -> None:
        """Create a new pack.

        A new pack carries no saved settings of its own; it saves them inside its one native JSON document when asked.
        """
        if self.workspace_state.dirty:
            proceed = messagebox.askyesno(
                "Unsaved Changes", "Discard unsaved changes and create a new pack?"
            )
            if not proceed:
                return

        # Ask for pack name
        import tkinter.simpledialog as simpledialog

        pack_name = simpledialog.askstring("New Pack", "Enter pack name:", initialvalue="Untitled")
        if not pack_name:
            return

        # Create new pack
        self.workspace_state.new_pack(pack_name, slot_count=10)

        self.workspace_state.set_current_slot_index(0)
        self.slot_list.selection_clear(0, "end")
        self.slot_list.selection_set(0)
        self._refresh_editor()
        self._refresh_metadata()
        self._refresh_pack_list()
        self.pack_name_label.config(text=f"Editor - {pack_name}")

    def _on_slot_select(self, _event=None) -> None:
        try:
            sel = self.slot_list.curselection()
            if not sel:
                return
            self.workspace_state.set_current_slot_index(int(sel[0]))
            self._refresh_editor()
            self._refresh_metadata()
        except Exception:
            pass

    def _refresh_editor(self) -> None:
        slot = self.workspace_state.get_slot(self.workspace_state.get_current_slot_index())
        mode = self._content_visibility_mode
        positive_text = self._visibility_resolver().redact_text(
            slot.text,
            item=self._current_slot_visibility_subject(),
        )
        negative_text = self.workspace_state.get_current_negative_text_for_mode(mode)
        self._suppress_editor_change = True
        try:
            # Update positive editor
            self._set_editor_widget_text(
                self.editor,
                positive_text or slot.text,
                readonly=positive_text == REDACTED_TEXT,
            )

            # Update negative editor
            self._set_editor_widget_text(
                self.negative_editor,
                negative_text or getattr(slot, "negative", ""),
                readonly=negative_text == REDACTED_TEXT,
            )

            # Update LoRA picker
            if hasattr(self, "lora_picker"):
                loras = getattr(slot, "loras", [])
                self.lora_picker.set_loras(loras)

            # Update embedding picker
            if hasattr(self, "embedding_picker"):
                pos_embeds = getattr(slot, "positive_embeddings", [])
                neg_embeds = getattr(slot, "negative_embeddings", [])
                self.embedding_picker.set_positive_embeddings(pos_embeds)
                self.embedding_picker.set_negative_embeddings(neg_embeds)

            # Update OpenPose picker (a programmatic load: never marks the pack modified)
            if hasattr(self, "openpose_picker"):
                self.openpose_picker.set_declaration(getattr(slot, "openpose", None))
            if hasattr(self, "controlnet_picker"):
                self.controlnet_picker.set_legacy_declaration(getattr(slot, "openpose", None))
                self.controlnet_picker.set_declaration(getattr(slot, "controlnet_units", None))
                self._sync_conditioning_exclusion()

            # Refresh matrix tab if it exists
            if hasattr(self, "matrix_tab_panel"):
                self.matrix_tab_panel.refresh()

            self._sync_template_controls()
            self._sync_style_lora_controls()

            # Apply highlighting and update quick insert buttons
            self._highlight_matrix_tokens()
            self._update_quick_insert_buttons()
            self._validate_matrix_slots()
        finally:
            self._suppress_editor_change = False

    def _on_editor_modified(self, _event=None) -> None:
        if self._suppress_editor_change:
            self.editor.edit_modified(False)
            return
        if not self.editor.edit_modified():
            return
        text = self.editor.get("1.0", "end").rstrip("\n")
        try:
            self.workspace_state.set_slot_text(self.workspace_state.get_current_slot_index(), text)
            # keep UI indicator in sync
            self._mark_pack_modified()
        except Exception:
            pass
        self.editor.edit_modified(False)
        self._highlight_matrix_tokens()
        self._validate_matrix_slots()
        self._refresh_template_preview()
        self._refresh_metadata(scan_style=False)

    def _on_negative_modified(self, _event=None) -> None:
        """Handle edits to negative prompt editor."""
        if self._suppress_editor_change:
            self.negative_editor.edit_modified(False)
            return
        if not self.negative_editor.edit_modified():
            return
        negative_text = self.negative_editor.get("1.0", "end").rstrip("\n")
        try:
            self.workspace_state.set_slot_negative(
                self.workspace_state.get_current_slot_index(), negative_text
            )
            # Update UI indicator
            self._mark_pack_modified()
        except Exception:
            pass
        self.negative_editor.edit_modified(False)
        self._highlight_matrix_tokens()
        self._validate_matrix_slots()
        self._refresh_metadata()

    def _on_loras_changed(self) -> None:
        """Handle changes to LoRA picker."""
        if self._suppress_editor_change:
            return
        try:
            loras = self.lora_picker.get_loras()
            self.workspace_state.set_slot_loras(
                self.workspace_state.get_current_slot_index(), loras
            )
            # Mark dirty
            self._mark_pack_modified()
        except Exception:
            pass
        self._refresh_metadata(scan_style=False)

    def _on_openpose_changed(self) -> None:
        """Persist the OpenPose picker's declaration onto the current slot (a plain JSON value; never prompt text)."""
        if self._suppress_editor_change:
            return
        try:
            self.workspace_state.set_slot_openpose(
                self.workspace_state.get_current_slot_index(),
                self.openpose_picker.get_declaration(),
            )
            self._mark_pack_modified()
        except Exception:
            logger.debug("Could not store the slot's OpenPose declaration", exc_info=True)
        self.controlnet_picker.set_legacy_declaration(self.openpose_picker.get_declaration())
        self._refresh_metadata()

    def _on_controlnet_changed(self) -> None:
        if self._suppress_editor_change:
            return
        self.workspace_state.set_slot_controlnet_units(
            self.workspace_state.get_current_slot_index(), self.controlnet_picker.get_declaration()
        )
        self._mark_pack_modified()
        self._sync_conditioning_exclusion()
        self._refresh_metadata()

    def _on_replace_legacy_openpose(self) -> None:
        """The operator confirmed switching this slot from legacy OpenPose to ordered units (never automatic)."""
        self.openpose_picker.set_declaration(None)
        self._on_openpose_changed()

    def _sync_conditioning_exclusion(self) -> None:
        """Legacy OpenPose and ordered units cannot coexist: tell the legacy picker not to start a second declaration."""
        self.openpose_picker.set_exclusion(
            "This slot uses ordered ControlNet units. Remove them first to use the legacy OpenPose reference."
            if self.controlnet_picker.get_declaration() is not None
            else ""
        )

    def _on_embeddings_changed(self) -> None:
        """Handle changes to embedding picker."""
        if self._suppress_editor_change:
            return
        try:
            pos_embeds = self.embedding_picker.get_positive_embeddings()
            neg_embeds = self.embedding_picker.get_negative_embeddings()
            self.workspace_state.set_slot_embeddings(
                self.workspace_state.get_current_slot_index(), pos_embeds, neg_embeds
            )
            # Mark dirty
            self._mark_pack_modified()
        except Exception:
            pass
        self._refresh_metadata()

    def _insert_keywords_to_prompt(self, keywords: str | Sequence[str]) -> str:
        """Append evidence-backed trigger words to the current slot's positive prompt (an explicit operator action).

        Existing text is never rewritten; words already present, or supplied automatically by the applied Style
        Consistency trigger, are skipped. This edits the working pack (dirty) and nothing else: no save, no job.
        """

        if str(self.editor.cget("state")) == "disabled":
            return "The positive prompt is hidden by the content-visibility setting; nothing was inserted."
        existing = self.editor.get("1.0", "end").rstrip("\n")
        style, _pending = self._cached_style_selection()
        auto_applied = (
            [str(style.trigger_phrase)]
            if style is not None and style.applied and style.trigger_phrase
            else []
        )
        plan = plan_trigger_insertion(
            self.workspace_state.get_current_prompt_text(), split_keywords(keywords), auto_applied
        )
        if plan.inserted:
            self.editor.insert("end-1c", plan.new_text(existing)[len(existing) :])
            self._on_editor_modified()
        slot_number = self.workspace_state.get_current_slot_index() + 1
        return f"Slot {slot_number}: {plan.summary()}"

    def _refresh_metadata(self, *, scan_style: bool = True) -> None:
        """Refresh metadata/preview panel with full prompt preview.

        ``scan_style=False`` (model-target refresh or LoRA/positive-text editing) reuses the last Style Consistency
        resolution: those presentation actions must not initiate another LoRA scan.
        """
        pack = self.workspace_state.current_pack
        slot_index = self.workspace_state.get_current_slot_index()
        resolver = self._visibility_resolver()
        subject = self._current_slot_visibility_subject()

        # Get current slot data
        current_slot = self.workspace_state.get_current_slot() if pack else None
        if not current_slot:
            self.meta_text.config(state="normal")
            self.meta_text.delete("1.0", "end")
            self.meta_text.insert("1.0", "No pack loaded")
            self.meta_text.config(state="disabled")
            return

        # Get matrix config
        matrix_config = self.workspace_state.get_matrix_config()

        # Build preview sections
        dirty = " (modified)" if self.workspace_state.dirty else ""
        resolved_style_lora = (
            self._resolve_selected_style_lora() if scan_style else self._cached_style_selection()[0]
        )
        self._refresh_target_compatibility()
        preview_lines = [
            f"Pack: {pack.name if pack else 'None'}{dirty}",
            f"Slot: {slot_index + 1}",
            "",
            "━━━ FULL PROMPT PREVIEW ━━━",
            "",
        ]

        # Show matrix slots if defined
        if matrix_config and matrix_config.slots:
            preview_lines.append("Matrix Slots:")
            for slot in matrix_config.slots:
                values_preview = ", ".join(slot.values[:3])
                if len(slot.values) > 3:
                    values_preview += f"... ({len(slot.values)} total)"
                preview_lines.append(f"  [[{slot.name}]]: {values_preview}")
            preview_lines.append("")

        # Positive embeddings
        if current_slot.positive_embeddings:
            for emb_name, emb_weight in normalize_embedding_entries(
                current_slot.positive_embeddings
            ):
                preview_lines.append(render_embedding_reference(emb_name, emb_weight))

        template_id = str(getattr(current_slot, "template_id", "") or "")
        if template_id:
            known_template = self._prompt_template_lookup.get(template_id)
            preview_lines.append(
                f"Template: {known_template.label} ({template_id})"
                if known_template
                else f"Template: {template_id}"
            )
            template_values = dict(getattr(current_slot, "template_variables", {}) or {})
            if template_values:
                for key, value in sorted(template_values.items()):
                    preview_lines.append(f"  {key}: {value or '(empty)'}")
            preview_lines.append("")

        if (
            resolved_style_lora
            and resolved_style_lora.applied
            and resolved_style_lora.trigger_phrase
        ):
            preview_lines.append(f"Style Trigger: {resolved_style_lora.trigger_phrase}")

        # Positive prompt
        positive_text = resolver.redact_text(
            self.workspace_state.get_current_prompt_text().strip(),
            item=subject,
        )
        if positive_text:
            preview_lines.append(positive_text)
        else:
            preview_lines.append("(no positive prompt)")

        # LoRAs
        if current_slot.loras:
            lora_line_parts = []
            for lora_name, lora_weight in current_slot.loras:
                if positive_text == REDACTED_TEXT and self._content_visibility_mode == "sfw":
                    lora_line_parts.append(f"<lora:{REDACTED_TEXT}:{lora_weight}>")
                elif resolver.is_visible({"name": lora_name}):
                    lora_line_parts.append(f"<lora:{lora_name}:{lora_weight}>")
                elif self._content_visibility_mode == "sfw":
                    lora_line_parts.append(f"<lora:{REDACTED_TEXT}:{lora_weight}>")
            if resolved_style_lora and resolved_style_lora.applied:
                lora_line_parts.append(
                    f"<lora:{resolved_style_lora.lora_name}:{resolved_style_lora.weight:g}>"
                )
            preview_lines.append(" ".join(lora_line_parts))
        elif resolved_style_lora and resolved_style_lora.applied:
            preview_lines.append(
                f"<lora:{resolved_style_lora.lora_name}:{resolved_style_lora.weight:g}>"
            )

        if resolved_style_lora and not resolved_style_lora.applied and resolved_style_lora.warning:
            preview_lines.append("")
            preview_lines.append(f"Style LoRA Warning: {resolved_style_lora.warning}")

        preview_lines.append("")

        # Negative embeddings
        if current_slot.negative_embeddings:
            for emb_name, emb_weight in normalize_embedding_entries(
                current_slot.negative_embeddings
            ):
                preview_lines.append(f"neg: {render_embedding_reference(emb_name, emb_weight)}")

        # Negative prompt
        negative_text = resolver.redact_text(current_slot.negative.strip(), item=subject)
        if negative_text:
            preview_lines.append(f"neg: {negative_text}")
        else:
            preview_lines.append("neg: (none)")

        # Global negative (if available from app_state)
        if self.app_state and hasattr(self.app_state, "global_negative_prompt"):
            global_neg = getattr(self.app_state, "global_negative_prompt", "")
            if global_neg and global_neg.strip():
                preview_lines.append("")
                target = self._prompt_target
                if target is not None and target.global_negative_note:
                    # The target's policy disables global negatives: stored, shown as not applied, text not repeated.
                    preview_lines.append(target.global_negative_note)
                else:
                    preview_lines.append("Global Negative (appended):")
                    preview_lines.append(f"  {global_neg.strip()}")

        preview_lines.extend(self._openpose_preview_lines(current_slot, resolver))

        preview_lines.extend(
            [
                "",
                "━━━ STATISTICS ━━━",
                f"Positive: {len(positive_text)} chars",
                f"Negative: {len(negative_text)} chars",
                f"LoRAs: {len(current_slot.loras) + (1 if resolved_style_lora and resolved_style_lora.applied else 0)}",
                f"Pos Embeddings: {len(current_slot.positive_embeddings)}",
                f"Neg Embeddings: {len(current_slot.negative_embeddings)}",
            ]
        )

        if matrix_config and matrix_config.slots:
            summary_line = matrix_summary_line(matrix_config)
            if summary_line:
                preview_lines.append(summary_line)

        preview_lines.extend(self._build_prompt_optimizer_preview(positive_text, negative_text))

        self.meta_text.config(state="normal")
        self.meta_text.delete("1.0", "end")
        self.meta_text.insert("1.0", "\n".join(preview_lines))
        self.meta_text.config(state="disabled")

    def _openpose_preview_lines(self, current_slot, resolver) -> list[str]:
        """The effective OpenPose conditioning of this slot, or nothing (no scan, no file read)."""

        raw = getattr(current_slot, "openpose", None)
        if raw is None:
            return []
        from src.gui_v2.openpose_conditioning_view import effective_summary

        lines = ["", "━━━ CONTROLNET OPENPOSE ━━━"]
        picker = getattr(self, "openpose_picker", None)
        view = picker.current_view() if picker is not None else None
        selection = getattr(view, "selection", None)
        if selection is None:
            lines.append("The saved OpenPose declaration is not valid and is kept unchanged.")
            return lines
        shown = resolver.redact_text(selection.asset, item={"name": selection.asset})
        lines.extend(
            line.replace(selection.asset, shown) if shown != selection.asset else line
            for line in effective_summary(selection)
        )
        if not selection.enabled:
            lines.append("Status: switched off for this slot (the selection is kept).")
        elif view.executable:
            lines.append(
                "Status: will be sent to Forge as one ControlNet unit on the base txt2img stage."
            )
        else:
            lines.append("Status: will not run as saved:")
            lines.extend(
                f"  - {line.text.replace(selection.asset, shown)}"
                for line in view.lines
                if line.severity != "ok"
            )
        return lines

    # Model-aware prompt compatibility (PR-IMG-130B) -------------------------
    def on_model_projection(self, projection) -> None:
        """Receive the Base Generation model-policy projection (read-only context; never changes authoring state)."""

        self._model_projection = projection
        if hasattr(self, "lora_picker"):
            self.lora_picker.set_model_policy(
                getattr(projection, "policy", None), getattr(projection, "model_name", "")
            )
        if hasattr(self, "openpose_picker"):
            self.openpose_picker.set_target(getattr(projection, "openpose", None))
        if hasattr(self, "controlnet_picker"):
            self.controlnet_picker.set_target(getattr(projection, "openpose", None))
        self._refresh_style_lora_status(resolve=False)
        self._refresh_metadata(scan_style=False)

    def _snapshot_prompt_state(self) -> PromptStateSnapshot:
        slot = self.workspace_state.get_current_slot()
        resolver = self._visibility_resolver()
        subject = self._current_slot_visibility_subject()
        positive = self.workspace_state.get_current_prompt_text()
        negative = self.workspace_state.get_current_negative_text()
        style, style_pending = self._cached_style_selection()
        global_negative = getattr(getattr(self, "app_state", None), "global_negative_prompt", "")
        return PromptStateSnapshot(
            positive_text=positive,
            negative_text=negative,
            positive_hidden=bool(positive.strip())
            and resolver.redact_text(positive, item=subject) == REDACTED_TEXT,
            negative_hidden=bool(negative.strip())
            and resolver.redact_text(negative, item=subject) == REDACTED_TEXT,
            positive_embedding_count=len(
                normalize_embedding_entries(getattr(slot, "positive_embeddings", []))
            ),
            negative_embedding_count=len(
                normalize_embedding_entries(getattr(slot, "negative_embeddings", []))
            ),
            loras=tuple((str(name), float(weight)) for name, weight in getattr(slot, "loras", [])),
            style_lora=(style.lora_name, float(style.weight))
            if style is not None and style.applied
            else None,
            optimizer_enabled=bool(self._prompt_optimizer_vars["enabled"].get()),
            global_negative_present=bool(str(global_negative or "").strip()),
            style_lora_pending=style_pending,
        )

    def _target_resolver(self):
        if self.target_lora_resolver is None:
            from src.image_backends.forge_klein_lora import RegistryLoraResolver

            self.target_lora_resolver = RegistryLoraResolver(cache_only=True)
        return self.target_lora_resolver

    def _refresh_target_compatibility(self) -> None:
        presenter = getattr(self, "_target_presenter", None)
        if presenter is None:
            return
        projection = self._model_projection
        self._prompt_target = None
        if projection is not None:
            try:
                self._prompt_target = project_prompt_target(
                    projection.policy,
                    projection.model_name,
                    self._snapshot_prompt_state(),
                    lora_resolver=self._target_resolver(),
                )
            except Exception:
                logger.debug("Prompt target compatibility could not be projected", exc_info=True)
        presenter.apply(self._prompt_target)
        if hasattr(self, "ai_suggestions"):
            self.ai_suggestions.refresh()

    # Explicit target adaptation preview (PR-IMG-130C) -----------------------
    def _adaptation_input(self, state: PromptStateSnapshot) -> PromptAdaptationInput:
        """The structured authoring material for the pure adapter (copied values; reads the cached style evidence only)."""

        slot = self.workspace_state.get_current_slot()
        style, _pending = self._cached_style_selection()
        return PromptAdaptationInput(
            positive_text=state.positive_text,
            negative_text=state.negative_text,
            positive_embeddings=tuple(
                normalize_embedding_entries(getattr(slot, "positive_embeddings", []))
            ),
            negative_embeddings=tuple(
                normalize_embedding_entries(getattr(slot, "negative_embeddings", []))
            ),
            loras=state.loras,
            style_lora=state.style_lora,
            style_trigger_phrase=str(style.trigger_phrase or "")
            if style is not None and style.applied
            else "",
            style_lora_pending=state.style_lora_pending,
            optimizer_enabled=state.optimizer_enabled,
            global_negative_present=state.global_negative_present,
        )

    def _open_adaptation_preview(self) -> PromptAdaptationDialog | None:
        """Open the read-only target-adaptation preview. Never edits, dirties or saves the PromptPack; never scans."""

        projection, target = self._model_projection, self._prompt_target
        if projection is None or target is None or not target.adaptation_available:
            return None
        state = self._snapshot_prompt_state()
        source = self._adaptation_input(state)
        plan = adapt_prompt_for_target(
            projection.policy, source, lora_resolver=self._target_resolver()
        )
        model = build_adaptation_preview(
            plan,
            source,
            target_label=target.label,
            positive_hidden=state.positive_hidden,
            negative_hidden=state.negative_hidden,
        )
        if self._adaptation_dialog is not None:
            self._adaptation_dialog.close()
        self._adaptation_dialog = PromptAdaptationDialog(self, model)
        return self._adaptation_dialog

    def _build_prompt_optimizer_preview(self, positive_text: str, negative_text: str) -> list[str]:
        return editor_comparison_lines(
            positive_text,
            negative_text,
            self.get_prompt_optimizer_config(),
            target=self._prompt_target,
            visible=self._content_visibility_mode == "nsfw",
            diagnostics=self._optimizer_diagnostics_var.get(),
        )

    def _open_matrix_helper(self) -> None:
        dialog = MatrixHelperDialog(self, on_apply=self._insert_matrix_expression)
        dialog.grab_set()
        dialog.wait_window(dialog)

    # Pack Management Functions (v2.6) ----------------------------------

    def _refresh_pack_list(self) -> None:
        """Refresh the list of available packs from the packs directory."""
        self.pack_listbox.delete(0, "end")
        packs_dir = self._packs_dir
        if not packs_dir.exists():
            packs_dir.mkdir(parents=True, exist_ok=True)
            self._visible_pack_infos = []
            return

        resolver = self._visibility_resolver()
        visible_infos: list[PromptPackInfo] = []
        for pack_info in discover_packs(packs_dir):
            prompt_lines: list[str] = []
            try:
                prompts = read_prompt_pack(pack_info.path)
            except Exception:
                prompts = []
            for prompt in prompts:
                if not isinstance(prompt, dict):
                    continue
                positive = str(prompt.get("positive") or "").strip()
                negative = str(prompt.get("negative") or "").strip()
                if positive:
                    prompt_lines.append(positive)
                if negative:
                    prompt_lines.append(negative)
            if resolver.is_visible({"name": pack_info.name, "prompt": "\n".join(prompt_lines)}):
                visible_infos.append(pack_info)
                self.pack_listbox.insert("end", pack_info.name)
        self._visible_pack_infos = visible_infos

    def _on_load_selected_pack(self) -> None:
        """Load the selected pack from the pack list."""
        selection = self.pack_listbox.curselection()
        if not selection:
            messagebox.showinfo("Load Pack", "Please select a pack to load.")
            return

        index = int(selection[0])
        if index < 0 or index >= len(self._visible_pack_infos):
            messagebox.showerror("Load Pack", "Selected pack could not be resolved.")
            return
        pack_info = self._visible_pack_infos[index]
        pack_name = pack_info.name
        pack_path = pack_info.path

        # Load replaces the working pack, including when it is the same pack reloaded from disk. The button and the
        # list double-click both land here, so one guard covers both; a second activation that arrives while the
        # question is open is ignored rather than allowed to replace the pack underneath it.
        if self._pack_load_prompt_open:
            return
        if self.workspace_state.dirty:
            self._pack_load_prompt_open = True
            try:
                proceed = messagebox.askyesno(
                    "Unsaved Changes",
                    f"Discard unsaved changes and load pack '{pack_name}'?",
                )
            finally:
                self._pack_load_prompt_open = False
            if not proceed:
                return

        try:
            self.workspace_state.load_pack(str(pack_path))

            self._refresh_slot_list()
            self.workspace_state.set_current_slot_index(0)
            self.slot_list.selection_clear(0, "end")
            self.slot_list.selection_set(0)
            self._refresh_editor()
            self._refresh_metadata()

            self.pack_name_label.config(text=f"Editor - {pack_name}")

        except Exception as e:
            messagebox.showerror("Load Pack", f"Failed to load pack:\\n{str(e)}")

    def _on_clone_pack(self) -> None:
        """Clone the selected pack with a new name."""
        selection = self.pack_listbox.curselection()
        if not selection:
            messagebox.showinfo("Clone Pack", "Please select a pack to clone.")
            return

        pack_name = self.pack_listbox.get(selection[0])
        new_name = tk.simpledialog.askstring(
            "Clone Pack", f"Clone '{pack_name}' as:", initialvalue=f"{pack_name}_copy"
        )

        if not new_name:
            return

        import shutil

        src_json = self._packs_dir / f"{pack_name}.json"
        dest_json = self._packs_dir / f"{new_name}.json"

        if dest_json.exists():
            messagebox.showerror("Clone Pack", f"Pack '{new_name}' already exists.")
            return

        try:
            shutil.copy2(src_json, dest_json)

            self._refresh_pack_list()
            messagebox.showinfo("Clone Pack", f"Pack cloned successfully as '{new_name}'.")
        except Exception as e:
            messagebox.showerror("Clone Pack", f"Failed to clone pack:\\n{str(e)}")

    def _on_rename_pack(self) -> None:
        """Rename the selected pack."""
        selection = self.pack_listbox.curselection()
        if not selection:
            messagebox.showinfo("Rename Pack", "Please select a pack to rename.")
            return

        old_name = self.pack_listbox.get(selection[0])
        new_name = tk.simpledialog.askstring(
            "Rename Pack", f"Rename '{old_name}' to:", initialvalue=old_name
        )

        if not new_name or new_name == old_name:
            return

        old_json = self._packs_dir / f"{old_name}.json"
        new_json = self._packs_dir / f"{new_name}.json"

        if new_json.exists():
            messagebox.showerror("Rename Pack", f"Pack '{new_name}' already exists.")
            return

        try:
            old_json.rename(new_json)

            self._refresh_pack_list()
            messagebox.showinfo("Rename Pack", f"Pack renamed to '{new_name}'.")
        except Exception as e:
            messagebox.showerror("Rename Pack", f"Failed to rename pack:\\n{str(e)}")

    def _on_delete_pack(self) -> None:
        """Delete the selected pack."""
        selection = self.pack_listbox.curselection()
        if not selection:
            messagebox.showinfo("Delete Pack", "Please select a pack to delete.")
            return

        pack_name = self.pack_listbox.get(selection[0])

        if not messagebox.askyesno(
            "Delete Pack",
            f"Are you sure you want to delete '{pack_name}'?\\nThis cannot be undone.",
        ):
            return

        json_path = self._packs_dir / f"{pack_name}.json"

        try:
            json_path.unlink()

            self._refresh_pack_list()
            messagebox.showinfo("Delete Pack", f"Pack '{pack_name}' deleted successfully.")
        except Exception as e:
            messagebox.showerror("Delete Pack", f"Failed to delete pack:\\n{str(e)}")

    def _on_validate_pack(self) -> None:
        """Report structure and target readiness separately, from the editor's in-memory pack (read-only)."""
        selection = self.pack_listbox.curselection()
        json_path = None
        if selection:
            json_path = self._packs_dir / f"{self.pack_listbox.get(selection[0])}.json"
        elif self.workspace_state.current_pack is None:
            messagebox.showinfo("Validate Pack", "Please select a pack to validate.")
            return
        try:
            pack, dirty = self.workspace_state.pack_for_validation(json_path)
            readiness = self._assess_pack_readiness(pack, dirty)
        except Exception as exc:
            messagebox.showerror("Validation Error", f"Failed to validate pack: {exc}")
            return
        text = chr(10).join(
            (f"Pack: {getattr(pack, 'name', '') or '(unnamed)'}", *readiness.lines())
        )
        if not readiness.structure.valid:
            messagebox.showerror("Validation Failed", text)
        elif readiness.refusals or readiness.structure.warnings:
            messagebox.showwarning("Validation: target refusals or warnings", text)
        else:
            messagebox.showinfo("Structure valid", text)

    def _assess_pack_readiness(self, pack, dirty: bool):
        projection = self._model_projection
        policy = projection.policy if projection is not None else resolve_model_policy(None)
        return assess_pack_readiness(
            pack,
            policy,
            model_name=projection.model_name if projection is not None else None,
            backend_id=configured_image_backend_id(),
            dirty=dirty,
            render_text=render_prompt_slot_text,
            lora_resolver=self._target_resolver(),
        )

    def apply_prompt_text(self, prompt: str) -> None:
        text = prompt or ""
        try:
            index = self.workspace_state.get_current_slot_index()
            self.workspace_state.set_slot_text(index, text)
        except Exception:
            pass
        self._refresh_editor()
        self._refresh_metadata()

    def _insert_matrix_expression(self, expression: str) -> None:
        try:
            self.editor.insert("insert", expression)
            self._on_editor_modified()
        except Exception:
            pass

    def _on_open_pack(self) -> None:
        """Open native JSON or explicitly import a flattened TXT PromptPack."""
        path = filedialog.askopenfilename(
            title="Open Prompt Pack",
            filetypes=[("Text Files", "*.txt"), ("JSON Files", "*.json"), ("All Files", "*.*")],
        )
        if not path:
            return

        from pathlib import Path

        file_path = Path(path)

        try:
            # TXT is an explicit import into a new, unsaved native pack.
            if file_path.suffix.lower() == ".txt":
                # Read TXT file
                with open(file_path, encoding="utf-8") as f:
                    txt_content = f.read()

                # Parse into multiple slots
                all_components = parse_multi_slot_txt(txt_content)

                if not all_components:
                    messagebox.showwarning("Open Prompt Pack", "No valid prompts found in file.")
                    return

                pack_name = file_path.stem
                self.workspace_state.new_pack(pack_name, slot_count=len(all_components))

                # Populate a new in-memory native pack; Save As writes JSON only.
                for index, components in enumerate(all_components):
                    if index < len(self.workspace_state.current_pack.slots):
                        slot = self.workspace_state.get_slot(index)
                        slot.text = components.positive_text
                        slot.negative = components.negative_text
                        slot.positive_embeddings = components.positive_embeddings
                        slot.negative_embeddings = components.negative_embeddings
                        slot.loras = components.loras

                # Update slot list
                self._refresh_slot_list()
                self.workspace_state.set_current_slot_index(0)
                self.slot_list.selection_clear(0, "end")
                self.slot_list.selection_set(0)
                self.workspace_state.mark_dirty()
                self._refresh_editor()
                self._refresh_metadata()

            else:
                # User selected JSON directly - load normally
                self.workspace_state.load_pack(path)
                self.workspace_state.set_current_slot_index(0)
                self.slot_list.selection_clear(0, "end")
                self.slot_list.selection_set(0)
                self._refresh_editor()
                self._refresh_metadata()

        except Exception as exc:
            messagebox.showerror("Open Prompt Pack", f"Failed to open pack:\n{exc}")

    def _on_save_pack(self) -> None:
        pack = self.workspace_state.current_pack
        if pack is None:
            return
        path = pack.path
        if not path:
            return self._on_save_pack_as()
        try:
            self.workspace_state.save_current_pack()
            self._refresh_metadata()
            self._refresh_pack_list()  # v2.6: Update pack list after save
        except Exception as exc:
            messagebox.showerror("Save Prompt Pack", f"Failed to save pack:\n{exc}")

    def _on_save_pack_as(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Save Prompt Pack As",
            initialdir=str(self._packs_dir),
            initialfile=f"{self.workspace_state.current_pack.name}.json"
            if self.workspace_state.current_pack is not None
            else "",
            defaultextension=".json",
            filetypes=[("Prompt Packs", "*.json"), ("All Files", "*.*")],
        )
        if not path:
            return
        try:
            self.workspace_state.save_current_pack_as(path)
            self._refresh_metadata()
            self._refresh_pack_list()  # v2.6: Update pack list after save
        except Exception as exc:
            messagebox.showerror("Save Prompt Pack As", f"Failed to save pack:\n{exc}")

    def _on_load_from_txt(self) -> None:
        """Load a .txt pack file and parse it into multiple slots."""
        path = filedialog.askopenfilename(
            title="Load Prompt from TXT",
            filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
        )
        if not path:
            return

        try:
            # Read TXT file
            with open(path, encoding="utf-8") as f:
                txt_content = f.read()

            # Parse into multiple slots
            all_components = parse_multi_slot_txt(txt_content)

            if not all_components:
                messagebox.showwarning("Load from TXT", "No valid prompts found in file.")
                return

            # Adjust pack to have correct number of slots
            current_slot_count = len(self.workspace_state.current_pack.slots)
            needed_slot_count = len(all_components)

            if needed_slot_count > current_slot_count:
                # Add more slots
                for _ in range(needed_slot_count - current_slot_count):
                    self.workspace_state.add_slot()
            elif needed_slot_count < current_slot_count:
                # Remove excess slots
                for _ in range(current_slot_count - needed_slot_count):
                    self.workspace_state.remove_slot(
                        len(self.workspace_state.current_pack.slots) - 1
                    )

            # Populate each slot
            for index, components in enumerate(all_components):
                slot = self.workspace_state.get_slot(index)
                slot.text = components.positive_text
                slot.negative = components.negative_text
                slot.positive_embeddings = components.positive_embeddings
                slot.negative_embeddings = components.negative_embeddings
                slot.loras = components.loras

            # Update slot list display
            self._refresh_slot_list()

            # Mark dirty and refresh UI to first slot
            self.workspace_state.set_current_slot_index(0)
            self.slot_list.selection_clear(0, "end")
            self.slot_list.selection_set(0)
            self.workspace_state.mark_dirty()
            self._refresh_editor()
            self._refresh_metadata()

            # Show confirmation
            total_loras = sum(len(c.loras) for c in all_components)
            total_embeds = sum(
                len(c.positive_embeddings) + len(c.negative_embeddings) for c in all_components
            )
            messagebox.showinfo(
                "Load from TXT",
                f"Loaded {len(all_components)} slot(s) from TXT:\n"
                f"  {total_loras} total LoRA(s)\n"
                f"  {total_embeds} total embedding(s)",
            )
        except Exception as exc:
            messagebox.showerror("Load from TXT", f"Failed to load TXT:\n{exc}")

    def _insert_slot_into_positive(self) -> None:
        """Open slot picker and insert [[slot_name]] into positive editor."""
        matrix_config = self.workspace_state.get_matrix_config()
        if not matrix_config.slots:
            messagebox.showinfo("No Slots", "Define matrix slots in the Matrix tab first.")
            return

        from src.gui.widgets.matrix_slot_picker import MatrixSlotPickerDialog

        def on_select(slot_name: str):
            self.editor.insert("insert", f"[[{slot_name}]]")
            self._on_editor_modified(None)  # Mark dirty

        MatrixSlotPickerDialog(
            self,
            available_slots=matrix_config.get_slot_names(),
            on_select=on_select,
        )

    def _insert_slot_into_negative(self) -> None:
        """Open slot picker and insert [[slot_name]] into negative editor."""
        matrix_config = self.workspace_state.get_matrix_config()
        if not matrix_config.slots:
            messagebox.showinfo("No Slots", "Define matrix slots in the Matrix tab first.")
            return

        from src.gui.widgets.matrix_slot_picker import MatrixSlotPickerDialog

        def on_select(slot_name: str):
            self.negative_editor.insert("insert", f"[[{slot_name}]]")
            self._on_negative_modified(None)  # Mark dirty

        MatrixSlotPickerDialog(
            self,
            available_slots=matrix_config.get_slot_names(),
            on_select=on_select,
        )

    def insert_slot_marker(self, offset: int, text: str) -> bool:
        """Insert ``text`` (a ``[[slot]]`` marker) into the positive editor at character ``offset``, through the same
        editor insert and modified handler the slot picker uses (AI-213). Refuses when ``offset`` is outside the text."""
        if not 0 <= offset <= len(self.editor.get("1.0", "end-1c")):
            return False
        self.editor.insert(f"1.0 + {offset} chars", text)
        self._on_editor_modified(None)
        return True

    def replace_text_span(self, start: int, end: int, expected: str, new: str) -> bool:
        """Replace exactly ``[start, end)`` of the positive editor with ``new``, through the same editor edit and modified
        handler the slot picker uses (AI-230g). Refuses, changing nothing, unless that span currently holds ``expected``."""
        current = self.editor.get("1.0", "end-1c")
        if not 0 <= start <= end <= len(current) or current[start:end] != expected:
            return False
        self.editor.delete(f"1.0 + {start} chars", f"1.0 + {end} chars")
        self.editor.insert(f"1.0 + {start} chars", new)
        self._on_editor_modified(None)
        return True

    def restore_inserted_text(self, original: str) -> bool:
        """Undo an insert into the positive editor (rolls back a failed atomic addition): delete the one contiguous span
        that was added to ``original``. Refuses, changing nothing, when the text is not ``original`` plus one such span."""
        current = self.editor.get("1.0", "end-1c")
        extra = len(current) - len(original)
        if extra < 0:
            return False
        start = 0
        while start < len(original) and current[start] == original[start]:
            start += 1
        if current[:start] + current[start + extra :] != original:
            return False
        if extra:
            self.editor.delete(f"1.0 + {start} chars", f"1.0 + {start + extra} chars")
            self._on_editor_modified(None)
        return True

    def _on_matrix_changed(self) -> None:
        """Called when matrix config changes in Matrix tab."""
        self.workspace_state.mark_dirty()
        # Update quick insert buttons when matrix slots change
        self._update_quick_insert_buttons()
        self._validate_matrix_slots()

    # Matrix Integration Features -----------------------------------

    def _on_positive_key_release(self, event) -> None:
        """Handle key release in positive editor for autocomplete."""
        if event.keysym in ("Up", "Down", "Return", "Escape"):
            if self._autocomplete_list and self._autocomplete_list.winfo_viewable():
                self._handle_autocomplete_nav(event, self.editor)
            return

        # Check if user typed [[ - check both cursor positions (after second [ or at second [)
        try:
            cursor_pos = self.editor.index("insert")
            line, col = map(int, cursor_pos.split("."))

            # First try: check if we're right after [[
            if col >= 2:
                prev_chars = self.editor.get(f"{line}.{col - 2}", f"{line}.{col}")
                if prev_chars == "[[":
                    self._show_autocomplete(self.editor)
                    return

            # Second try: check if we're at the position of second [ (immediately after typing it)
            if col >= 1:
                check_chars = self.editor.get(f"{line}.{col - 1}", f"{line}.{col + 1}")
                if check_chars == "[[":
                    # Move cursor to after [[
                    self.editor.mark_set("insert", f"{line}.{col + 1}")
                    self._show_autocomplete(self.editor)
                    return
        except Exception:
            pass

        # Hide autocomplete if still visible
        if self._autocomplete_list and self._autocomplete_list.winfo_viewable():
            self._hide_autocomplete()

    def _on_negative_key_release(self, event) -> None:
        """Handle key release in negative editor for autocomplete."""
        if event.keysym in ("Up", "Down", "Return", "Escape"):
            if self._autocomplete_list and self._autocomplete_list.winfo_viewable():
                self._handle_autocomplete_nav(event, self.negative_editor)
            return

        # Check if user typed [[ - check both cursor positions (after second [ or at second [)
        try:
            cursor_pos = self.negative_editor.index("insert")
            line, col = map(int, cursor_pos.split("."))

            # First try: check if we're right after [[
            if col >= 2:
                prev_chars = self.negative_editor.get(f"{line}.{col - 2}", f"{line}.{col}")
                if prev_chars == "[[":
                    self._show_autocomplete(self.negative_editor)
                    return

            # Second try: check if we're at the position of second [ (immediately after typing it)
            if col >= 1:
                check_chars = self.negative_editor.get(f"{line}.{col - 1}", f"{line}.{col + 1}")
                if check_chars == "[[":
                    # Move cursor to after [[
                    self.negative_editor.mark_set("insert", f"{line}.{col + 1}")
                    self._show_autocomplete(self.negative_editor)
                    return
        except Exception:
            pass

        # Hide autocomplete if still visible
        if self._autocomplete_list and self._autocomplete_list.winfo_viewable():
            self._hide_autocomplete()

    def _show_autocomplete(self, editor: tk.Text) -> None:
        """Show autocomplete dropdown with available matrix slots."""
        matrix_config = self.workspace_state.get_matrix_config()
        if not matrix_config.slots:
            return

        slot_names = matrix_config.get_slot_names()
        if not slot_names:
            return

        # Store trigger position (should be right after [[)
        cursor_pos = editor.index("insert")
        self._autocomplete_trigger_pos = cursor_pos

        # Create or update listbox
        if self._autocomplete_list is None:
            self._autocomplete_list = tk.Listbox(
                editor,
                height=min(8, len(slot_names)),
                width=20,
                exportselection=False,
                bg=TOKENS.colors.surface_secondary,
                fg=TOKENS.colors.text_primary,
                selectbackground=TOKENS.colors.accent_primary,
                selectforeground=TOKENS.colors.surface_primary,
                highlightthickness=1,
                highlightbackground=TOKENS.colors.border_subtle,
                borderwidth=0,
            )
            self._autocomplete_list.bind(
                "<<ListboxSelect>>", lambda e: self._on_autocomplete_select(editor)
            )
            self._autocomplete_list.bind(
                "<Double-Button-1>", lambda e: self._on_autocomplete_select(editor)
            )
            self._autocomplete_list.bind("<Return>", lambda e: self._on_autocomplete_select(editor))
            self._autocomplete_list.bind("<Escape>", lambda e: self._hide_autocomplete())

        # Populate
        self._autocomplete_list.delete(0, "end")
        for name in slot_names:
            self._autocomplete_list.insert("end", name)

        # Position below cursor
        try:
            bbox = editor.bbox("insert")
            if bbox:
                x, y, width, height = bbox
                self._autocomplete_list.place(x=x, y=y + height, width=200)
            else:
                # Fallback if bbox unavailable (e.g., in tests)
                self._autocomplete_list.place(x=0, y=20, width=200)
            self._autocomplete_list.lift()
            self._autocomplete_list.selection_set(0)
        except Exception:
            # Even if placement fails, make it visible at default position
            self._autocomplete_list.place(x=0, y=20, width=200)
            self._autocomplete_list.selection_set(0)

    def _hide_autocomplete(self) -> None:
        """Hide autocomplete dropdown."""
        if self._autocomplete_list:
            self._autocomplete_list.place_forget()
            self._autocomplete_trigger_pos = None

    def _handle_autocomplete_nav(self, event, editor: tk.Text) -> None:
        """Handle Up/Down/Return in autocomplete list."""
        if not self._autocomplete_list:
            return

        if event.keysym == "Down":
            current = self._autocomplete_list.curselection()
            if current:
                idx = current[0]
                if idx < self._autocomplete_list.size() - 1:
                    self._autocomplete_list.selection_clear(idx)
                    self._autocomplete_list.selection_set(idx + 1)
                    self._autocomplete_list.see(idx + 1)
        elif event.keysym == "Up":
            current = self._autocomplete_list.curselection()
            if current:
                idx = current[0]
                if idx > 0:
                    self._autocomplete_list.selection_clear(idx)
                    self._autocomplete_list.selection_set(idx - 1)
                    self._autocomplete_list.see(idx - 1)
        elif event.keysym == "Return":
            self._on_autocomplete_select(editor)

    def _on_autocomplete_select(self, editor: tk.Text) -> None:
        """Insert selected slot name and close autocomplete."""
        if not self._autocomplete_list:
            return

        selection = self._autocomplete_list.curselection()
        if not selection:
            return

        slot_name = self._autocomplete_list.get(selection[0])

        # Find the correct insertion position
        # The trigger position should be right after [[, but verify
        if self._autocomplete_trigger_pos:
            line, col = map(int, self._autocomplete_trigger_pos.split("."))
            # Check if we're right after [[
            if col >= 2:
                check_text = editor.get(f"{line}.{col - 2}", f"{line}.{col}")
                if check_text == "[[":
                    # Good, we're right after [[
                    insert_pos = self._autocomplete_trigger_pos
                else:
                    # We might be AT the second [, check one position forward
                    check_text2 = editor.get(f"{line}.{col - 1}", f"{line}.{col + 1}")
                    if check_text2 == "[[":
                        # We're between the brackets, move forward one
                        insert_pos = f"{line}.{col + 1}"
                    else:
                        # Just use current position
                        insert_pos = self._autocomplete_trigger_pos
            else:
                insert_pos = self._autocomplete_trigger_pos
        else:
            insert_pos = "insert"

        # Insert slot name
        editor.insert(insert_pos, f"{slot_name}]]")

        # Move cursor to end of inserted text
        if self._autocomplete_trigger_pos:
            line, col = map(int, insert_pos.split("."))
            new_pos = f"{line}.{col + len(slot_name) + 2}"  # +2 for ]]
            editor.mark_set("insert", new_pos)

        # Trigger modified event
        if editor == self.editor:
            self._on_editor_modified()
        else:
            self._on_negative_modified()

        self._hide_autocomplete()
        editor.focus_set()

    def _highlight_matrix_tokens(self) -> None:
        """Apply visual highlighting to [[tokens]] in both editors."""
        import re

        # Pattern for [[token_name]]
        pattern = re.compile(r"\[\[([^\]]+)\]\]")

        # Highlight in positive editor
        self.editor.tag_remove("matrix_token", "1.0", "end")
        text = self.editor.get("1.0", "end")
        for match in pattern.finditer(text):
            start_idx = f"1.0 + {match.start()} chars"
            end_idx = f"1.0 + {match.end()} chars"
            self.editor.tag_add("matrix_token", start_idx, end_idx)

        # Highlight in negative editor
        self.negative_editor.tag_remove("matrix_token", "1.0", "end")
        neg_text = self.negative_editor.get("1.0", "end")
        for match in pattern.finditer(neg_text):
            start_idx = f"1.0 + {match.start()} chars"
            end_idx = f"1.0 + {match.end()} chars"
            self.negative_editor.tag_add("matrix_token", start_idx, end_idx)

    def _update_quick_insert_buttons(self) -> None:
        """Update quick insert buttons for matrix slots."""
        if not hasattr(self, "positive_quick_insert_frame"):
            return

        # Clear existing buttons
        for widget in self.positive_quick_insert_frame.winfo_children():
            widget.destroy()
        for widget in self.negative_quick_insert_frame.winfo_children():
            widget.destroy()

        # Get current slots
        matrix_config = self.workspace_state.get_matrix_config()
        if not matrix_config.slots:
            return

        slot_names = matrix_config.get_slot_names()

        # Limit to first 5 slots for space
        for slot_name in slot_names[:5]:
            # Positive button
            btn_pos = ttk.Button(
                self.positive_quick_insert_frame,
                text=f"[[{slot_name}]]",
                width=12,
                command=lambda s=slot_name: self._quick_insert_slot(self.editor, s),
            )
            btn_pos.pack(side="left", padx=2)

            # Negative button
            btn_neg = ttk.Button(
                self.negative_quick_insert_frame,
                text=f"[[{slot_name}]]",
                width=12,
                command=lambda s=slot_name: self._quick_insert_slot(self.negative_editor, s),
            )
            btn_neg.pack(side="left", padx=2)

    def _quick_insert_slot(self, editor: tk.Text, slot_name: str) -> None:
        """Insert [[slot_name]] at cursor position."""
        editor.insert("insert", f"[[{slot_name}]]")
        if editor == self.editor:
            self._on_editor_modified()
        else:
            self._on_negative_modified()
        editor.focus_set()

    def _validate_matrix_slots(self) -> None:
        """Check for undefined [[tokens]] and show warnings."""
        matrix_config = self.workspace_state.get_matrix_config()
        defined_slots = set(matrix_config.get_slot_names())
        self._undefined_slots = find_undefined_slots(
            positive_text=self.editor.get("1.0", "end"),
            negative_text=self.negative_editor.get("1.0", "end"),
            defined_slots=defined_slots,
        )
        if self._undefined_slots:
            self._show_validation_warning()

    def _show_validation_warning(self) -> None:
        """Show visual indicator for undefined slots (non-blocking)."""
        if not self._undefined_slots:
            return

        pack_name = (
            self.workspace_state.current_pack.name if self.workspace_state.current_pack else "None"
        )
        self.pack_name_label.config(
            text=build_editor_warning_text(
                pack_name=pack_name,
                dirty=bool(self.workspace_state.dirty),
                undefined_slots=self._undefined_slots,
            ),
            foreground=TOKENS.colors.status_error,
        )
        self.after(3000, lambda: self.pack_name_label.config(foreground=""))

    # Slot Management Methods ---------------------------------------

    def _refresh_slot_list(self) -> None:
        """Refresh the slot list display."""
        self.slot_list.delete(0, "end")
        for label in build_slot_labels(len(self.workspace_state.current_pack.slots)):
            self.slot_list.insert("end", label)

    def _on_add_slot(self) -> None:
        """Add a new empty slot."""
        try:
            self.workspace_state.add_slot()
            self._refresh_slot_list()
            # Select the new slot
            new_index = len(self.workspace_state.current_pack.slots) - 1
            self.slot_list.selection_clear(0, "end")
            self.slot_list.selection_set(new_index)
            self.workspace_state.set_current_slot_index(new_index)
            self._refresh_editor()
            self._refresh_metadata()
        except Exception as exc:
            messagebox.showerror("Add Slot", f"Failed to add slot:\n{exc}")

    def _on_copy_slot(self) -> None:
        """Copy the current slot."""
        try:
            current_index = self.workspace_state.get_current_slot_index()
            self.workspace_state.copy_slot(current_index)
            self._refresh_slot_list()
            # Select the new copy
            new_index = current_index + 1
            self.slot_list.selection_clear(0, "end")
            self.slot_list.selection_set(new_index)
            self.workspace_state.set_current_slot_index(new_index)
            self._refresh_editor()
            self._refresh_metadata()
        except Exception as exc:
            messagebox.showerror("Copy Slot", f"Failed to copy slot:\n{exc}")

    def _on_delete_slot(self) -> None:
        """Delete the current slot."""
        try:
            if len(self.workspace_state.current_pack.slots) <= 1:
                messagebox.showwarning("Delete Slot", "Cannot delete the last slot.")
                return

            current_index = self.workspace_state.get_current_slot_index()
            proceed = messagebox.askyesno(
                "Delete Slot", f"Are you sure you want to delete Prompt {current_index + 1}?"
            )
            if not proceed:
                return

            self.workspace_state.remove_slot(current_index)
            self._refresh_slot_list()

            # Select previous slot or first
            new_index = max(0, current_index - 1)
            self.slot_list.selection_clear(0, "end")
            self.slot_list.selection_set(new_index)
            self.workspace_state.set_current_slot_index(new_index)
            self._refresh_editor()
            self._refresh_metadata()
        except Exception as exc:
            messagebox.showerror("Delete Slot", f"Failed to delete slot:\n{exc}")
        self.pack_name_label.config(
            text=f"Editor - {self.workspace_state.current_pack.name if self.workspace_state.current_pack else 'None'} (modified)"
        )

    def destroy(self) -> None:
        if hasattr(self, "ai_suggestions"):
            self.ai_suggestions.destroy()
        if (
            self.app_state is not None
            and self._content_visibility_listener is not None
            and hasattr(self.app_state, "unsubscribe")
        ):
            try:
                self.app_state.unsubscribe(
                    "content_visibility_mode", self._content_visibility_listener
                )
            except Exception:
                pass
            self._content_visibility_listener = None
        super().destroy()


PromptTabFrame = PromptTabFrame
