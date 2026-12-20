"""StableNew V2 theme definitions and helpers."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from src.gui import design_system_v2 as design_system
from src.gui.ui_tokens import NOTICE_KINDS, TOKENS

BACKGROUND_DARK = TOKENS.colors.surface_primary
BACKGROUND_ELEVATED = TOKENS.colors.surface_secondary
TEXT_PRIMARY = TOKENS.colors.text_primary
TEXT_MUTED = TOKENS.colors.text_muted
TEXT_DISABLED = TOKENS.colors.text_disabled
BORDER_SUBTLE = TOKENS.colors.border_subtle
ACCENT_GOLD = TOKENS.colors.accent_primary
ACCENT_GOLD_HOVER = TOKENS.colors.accent_primary_hover
SURFACE_HOVER = TOKENS.colors.surface_hover
SURFACE_SELECTED = TOKENS.colors.surface_selected
SURFACE_TERTIARY = TOKENS.colors.surface_tertiary
SELECTED_HOVER = (
    design_system.Colors.SECONDARY_HOVER
)  # hovering an already-selected header or toggle
FOCUS_RING = TOKENS.colors.focus_ring
PADDING_SM = TOKENS.spacing.sm
PADDING_MD = TOKENS.spacing.md
ASWF_BLACK = BACKGROUND_DARK
ASWF_DARK_GREY = BACKGROUND_ELEVATED
ASWF_MED_GREY = "#3A393D"
ASWF_LIGHT_GREY = "#4A4950"
ASWF_GOLD = ACCENT_GOLD
ASWF_ERROR_RED = TOKENS.colors.status_error
ASWF_OK_GREEN = TOKENS.colors.status_success
EXPANDER_ICON_COLLAPSED = "▸"
EXPANDER_ICON_EXPANDED = "▾"
VALIDATION_NORMAL_BG = BACKGROUND_ELEVATED
VALIDATION_NORMAL_FG = TEXT_PRIMARY
VALIDATION_WARN_BG = ASWF_GOLD
VALIDATION_WARN_FG = TEXT_PRIMARY
VALIDATION_ERROR_BG = ASWF_ERROR_RED
VALIDATION_ERROR_FG = TEXT_PRIMARY

# PR-PIPE-003: Feedback colors for visual polish
HIGHLIGHT_SUCCESS = TOKENS.colors.status_success  # Green flash for successful operations
HIGHLIGHT_MOVE = TOKENS.colors.status_info  # Blue flash for move operations
HIGHLIGHT_WARNING = TOKENS.colors.status_warning  # Orange for warnings
HIGHLIGHT_DURATION_MS = 300  # Default flash duration

CARD_FRAME_STYLE = design_system.CARD_FRAME
SURFACE_FRAME_STYLE = design_system.SECTION_FRAME
BODY_LABEL_STYLE = design_system.BODY_LABEL
MUTED_LABEL_STYLE = design_system.MUTED_LABEL
HEADING_LABEL_STYLE = design_system.HEADING_LABEL
SUBHEADING_LABEL_STYLE = design_system.SUBHEADING_LABEL
PAGE_BODY_LABEL_STYLE = design_system.PAGE_BODY_LABEL
PAGE_MUTED_LABEL_STYLE = design_system.PAGE_MUTED_LABEL
PAGE_RADIOBUTTON_STYLE = design_system.PAGE_RADIOBUTTON
DANGER_BUTTON_STYLE = design_system.DANGER_BUTTON
PRIMARY_BUTTON_STYLE = design_system.PRIMARY_BUTTON
SECONDARY_BUTTON_STYLE = design_system.SECONDARY_BUTTON
GHOST_BUTTON_STYLE = design_system.GHOST_BUTTON


def _configure_base_widget_styles(style: ttk.Style) -> None:
    style.configure("TFrame", background=BACKGROUND_DARK)
    style.configure(
        "TLabel",
        background=BACKGROUND_DARK,
        foreground=design_system.Colors.TEXT_PRIMARY,
    )
    style.map("TLabel", foreground=[("disabled", TEXT_DISABLED)], embossed=[("disabled", 0)])
    style.configure(
        "TButton",
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
        focusthickness=1,
    )
    style.map(
        "TButton",
        background=[
            ("disabled", BACKGROUND_ELEVATED),
            ("pressed", SURFACE_SELECTED),
            ("active", SURFACE_HOVER),
        ],
        foreground=[("disabled", TEXT_DISABLED)],
        bordercolor=[("focus", FOCUS_RING)],
        embossed=[("disabled", 0)],
    )
    style.configure(
        "TLabelframe",
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
        borderwidth=1,
        relief="solid",
    )
    style.configure(
        "TLabelframe.Label",
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        font=(design_system.Typography.FAMILY, design_system.Typography.SM, "bold"),
    )
    style.configure("TNotebook", background=BACKGROUND_DARK, borderwidth=0)
    style.configure(
        "TNotebook.Tab",
        background=SURFACE_TERTIARY,
        foreground=TEXT_MUTED,
        bordercolor=BORDER_SUBTLE,
    )
    # PR-GUI-400: selected differs by fill, text color and edge, so it never rests on one subtle cue.
    style.map(
        "TNotebook.Tab",
        background=[("selected", SURFACE_SELECTED), ("active", SURFACE_HOVER)],
        foreground=[
            ("disabled", TEXT_DISABLED),
            ("selected", ACCENT_GOLD),
            ("active", TEXT_PRIMARY),
        ],
        bordercolor=[("selected", ACCENT_GOLD)],
        embossed=[("disabled", 0)],
    )


def _configure_global_colors(root: tk.Tk | tk.Toplevel) -> None:
    try:
        root.configure(bg=BACKGROUND_DARK)
    except Exception:
        pass

    # Configure dark-mode for Combobox popup listbox (Tk option database)
    try:
        root.option_add("*TCombobox*Listbox.background", BACKGROUND_ELEVATED)
        root.option_add("*TCombobox*Listbox.foreground", TEXT_PRIMARY)
        root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_GOLD)
        root.option_add("*TCombobox*Listbox.selectForeground", TEXT_PRIMARY)
    except Exception:
        pass


def _configure_fonts(root: tk.Tk | tk.Toplevel) -> None:
    family = f"{{{design_system.Typography.FAMILY}}}"
    root.option_add("*Font", f"{family} {design_system.Typography.SM}")
    root.option_add("*TEntry.Font", f"{family} {design_system.Typography.SM}")
    root.option_add("*Text.Font", f"{family} {design_system.Typography.SM}")
    root.option_add("*Treeview.Font", f"{family} {design_system.Typography.SM}")
    root.option_add("*Heading.Font", f"{family} {design_system.Typography.LG} bold")


def _configure_entry_styles(style: ttk.Style) -> None:
    style.configure(
        "TEntry",
        fieldbackground=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        borderwidth=1,
        relief="solid",
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", BACKGROUND_DARK)],
        foreground=[("disabled", TEXT_DISABLED)],
        bordercolor=[("focus", FOCUS_RING)],
        lightcolor=[("focus", FOCUS_RING)],
    )

    # Explicit Dark.TEntry style for consistent dark-mode entries
    style.configure(
        "Dark.TEntry",
        fieldbackground=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
        insertcolor=design_system.Colors.TEXT_PRIMARY,
    )
    style.map(
        "Dark.TEntry",
        fieldbackground=[("disabled", BACKGROUND_DARK), ("readonly", BACKGROUND_ELEVATED)],
        foreground=[("disabled", TEXT_DISABLED)],
        bordercolor=[("focus", FOCUS_RING)],
        lightcolor=[("focus", FOCUS_RING)],
    )

    style.configure(
        "TCombobox",
        fieldbackground=BACKGROUND_ELEVATED,
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
        arrowcolor=design_system.Colors.TEXT_PRIMARY,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("disabled", BACKGROUND_DARK), ("readonly", BACKGROUND_ELEVATED)],
        background=[("readonly", BACKGROUND_ELEVATED)],
        foreground=[("disabled", TEXT_DISABLED)],
        bordercolor=[("focus", FOCUS_RING)],
        lightcolor=[("focus", FOCUS_RING)],
        arrowcolor=[("disabled", TEXT_DISABLED)],
    )

    style.configure(
        "Dark.TCombobox",
        fieldbackground=BACKGROUND_ELEVATED,
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
        arrowcolor=design_system.Colors.TEXT_PRIMARY,
    )
    style.map(
        "Dark.TCombobox",
        fieldbackground=[("disabled", BACKGROUND_DARK), ("readonly", BACKGROUND_ELEVATED)],
        background=[("readonly", BACKGROUND_ELEVATED)],
        foreground=[("disabled", TEXT_DISABLED)],
        bordercolor=[("focus", FOCUS_RING)],
        lightcolor=[("focus", FOCUS_RING)],
        arrowcolor=[("disabled", TEXT_DISABLED)],
    )
    # Combobox popup listbox styling (note: actual popup styling requires tk option_add)
    style.configure(
        "Dark.TCombobox.Listbox",
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        selectbackground=design_system.Colors.PRIMARY_ACCENT,
        selectforeground=design_system.Colors.TEXT_PRIMARY,
    )

    style.configure(
        "TSpinbox",
        fieldbackground=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
    )
    style.map(
        "TSpinbox",
        fieldbackground=[("disabled", BACKGROUND_DARK), ("readonly", BACKGROUND_ELEVATED)],
        foreground=[("disabled", TEXT_DISABLED)],
        bordercolor=[("focus", FOCUS_RING)],
        lightcolor=[("focus", FOCUS_RING)],
    )

    style.configure(
        "Dark.TSpinbox",
        fieldbackground=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
    )
    style.map(
        "Dark.TSpinbox",
        fieldbackground=[("disabled", BACKGROUND_DARK), ("readonly", BACKGROUND_ELEVATED)],
        foreground=[("disabled", TEXT_DISABLED)],
        bordercolor=[("focus", FOCUS_RING)],
        lightcolor=[("focus", FOCUS_RING)],
    )

    style.configure(
        "TCheckbutton",
        background=BACKGROUND_DARK,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
    )
    style.map(
        "TCheckbutton",
        background=[("active", BACKGROUND_DARK)],
        foreground=[("disabled", TEXT_DISABLED)],
        indicatorcolor=[
            ("selected", ACCENT_GOLD),
            ("alternate", ACCENT_GOLD),
            ("!selected", TEXT_MUTED),
        ],
        indicatorbackground=[
            ("selected", BACKGROUND_DARK),
            ("!selected", BACKGROUND_DARK),
        ],
        embossed=[("disabled", 0)],
    )

    style.configure(
        "Dark.TCheckbutton",
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
    )
    style.map(
        "Dark.TCheckbutton",
        background=[("active", BACKGROUND_ELEVATED)],
        foreground=[("disabled", TEXT_DISABLED)],
        indicatorcolor=[
            ("selected", ACCENT_GOLD),
            ("alternate", ACCENT_GOLD),
            ("!selected", TEXT_MUTED),
        ],
        indicatorbackground=[
            ("selected", BACKGROUND_ELEVATED),
            ("!selected", BACKGROUND_ELEVATED),
        ],
        embossed=[("disabled", 0)],
    )

    # PR-GUI-400: radiobuttons were never themed and fell back to Tk's light-gray default behind their labels.
    for radio_style, radio_surface in (
        ("TRadiobutton", BACKGROUND_ELEVATED),
        ("Dark.TRadiobutton", BACKGROUND_ELEVATED),
        (design_system.PAGE_RADIOBUTTON, BACKGROUND_DARK),
    ):
        style.configure(
            radio_style,
            background=radio_surface,
            foreground=design_system.Colors.TEXT_PRIMARY,
            bordercolor=BORDER_SUBTLE,
        )
        style.map(
            radio_style,
            background=[("active", radio_surface)],
            foreground=[("disabled", TEXT_DISABLED)],
            indicatorcolor=[
                ("selected", ACCENT_GOLD),
                ("alternate", ACCENT_GOLD),
                ("!selected", TEXT_MUTED),
            ],
            indicatorbackground=[("selected", radio_surface), ("!selected", radio_surface)],
            embossed=[("disabled", 0)],
        )

    style.configure(
        "Dark.TLabel",
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
    )
    style.map("Dark.TLabel", foreground=[("disabled", TEXT_DISABLED)], embossed=[("disabled", 0)])

    style.configure(
        "Dark.Horizontal.TScale",
        troughcolor=BACKGROUND_ELEVATED,
        background=BACKGROUND_DARK,
        bordercolor=BORDER_SUBTLE,
    )
    style.configure(
        "Dark.Vertical.TScale",
        troughcolor=BACKGROUND_ELEVATED,
        background=BACKGROUND_DARK,
        bordercolor=BORDER_SUBTLE,
    )
    # PR-GUI-400: the theme's default focus line is black, which vanishes on these surfaces (checked with real Tab
    # key events: checkbuttons and sliders showed no focus at all). Use the focus ring color; the slider thumb also
    # turns gold while focused so the cue does not rest on a one-pixel dotted line.
    for focusable in (
        "TCheckbutton",
        "Dark.TCheckbutton",
        "TRadiobutton",
        "Dark.TRadiobutton",
        design_system.PAGE_RADIOBUTTON,
        "TScale",
        "Dark.Horizontal.TScale",
        "Dark.Vertical.TScale",
    ):
        style.configure(focusable, focuscolor=FOCUS_RING)
    for scale_style in ("Dark.Horizontal.TScale", "Dark.Vertical.TScale"):
        style.map(scale_style, background=[("focus", ACCENT_GOLD)])

    style.configure(
        "Dark.TButton",
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
        focusthickness=1,
    )
    style.map(
        "Dark.TButton",
        background=[
            ("pressed", SURFACE_SELECTED),
            ("selected active", SELECTED_HOVER),
            ("selected", SURFACE_SELECTED),
            ("active", SURFACE_HOVER),
        ],
        foreground=[("disabled", TEXT_DISABLED)],
        bordercolor=[
            ("focus", ACCENT_GOLD)
        ],  # PR-GUI-110: keyboard focus is visible, not a 1 px grey ring
        embossed=[("disabled", 0)],
    )

    # PR-GUI-110: collapsible-section headers (left aligned; the accent variant marks non-default hidden content).
    for disclosure_style, disclosure_foreground in (
        ("Disclosure.TButton", design_system.Colors.TEXT_PRIMARY),
        ("DisclosureActive.TButton", ACCENT_GOLD),
    ):
        style.configure(
            disclosure_style,
            background=BACKGROUND_ELEVATED,
            foreground=disclosure_foreground,
            bordercolor=BORDER_SUBTLE,
            focusthickness=1,
            anchor="w",
            padding=(6, 2),
        )
        style.map(
            disclosure_style,
            background=[
                ("selected active", SELECTED_HOVER),
                ("selected", SURFACE_SELECTED),
                ("active", SURFACE_HOVER),
            ],
            foreground=[("disabled", TEXT_DISABLED)],
            bordercolor=[("focus", ACCENT_GOLD)],
            embossed=[("disabled", 0)],
        )

    # PR-GUI-DARKMODE-002: LabelFrame styles for dark mode
    style.configure(
        "Dark.TLabelframe",
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        bordercolor=BORDER_SUBTLE,
        borderwidth=1,
        relief="solid",
    )
    style.configure(
        "Dark.TLabelframe.Label",  # Style for the label text
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        font=(design_system.Typography.FAMILY, design_system.Typography.SM, "bold"),
    )

    # Slider value label style for numeric displays next to sliders
    style.configure(
        "SliderValue.TLabel",
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        font=(design_system.Typography.FAMILY, design_system.Typography.SM),
        anchor="e",
        width=6,
    )


def _configure_treeview_styles(style: ttk.Style) -> None:
    style.configure(
        "Treeview",
        background=BACKGROUND_ELEVATED,
        fieldbackground=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_PRIMARY,
        borderwidth=0,
    )
    style.configure(
        "Treeview.Heading", background=BACKGROUND_DARK, foreground=design_system.Colors.TEXT_PRIMARY
    )


def _configure_statusbar_styles(style: ttk.Style) -> None:
    style.configure(
        "StatusBar.TFrame",
        background=BACKGROUND_ELEVATED,
        borderwidth=1,
        relief="solid",
        bordercolor=BORDER_SUBTLE,
    )
    style.configure(
        "StatusBar.TLabel",
        background=BACKGROUND_ELEVATED,
        foreground=design_system.Colors.TEXT_MUTED,
    )
    style.configure(
        "Status.TLabel", background=BACKGROUND_ELEVATED, foreground=design_system.Colors.TEXT_MUTED
    )
    style.configure(
        "StatusStrong.TLabel",
        background=BACKGROUND_ELEVATED,
        foreground=ACCENT_GOLD,
        font=(design_system.Typography.FAMILY, design_system.Typography.MD, "bold"),
    )
    style.configure(
        "SubmissionError.TLabel",
        background=BACKGROUND_ELEVATED,
        foreground=ASWF_ERROR_RED,
        font=(design_system.Typography.FAMILY, design_system.Typography.MD, "bold"),
    )


def _configure_notice_styles(style: ttk.Style) -> None:
    """Inline notices: a tinted frame, an accent edge bar, a bold role word and the message (never color alone)."""

    for kind in NOTICE_KINDS:
        role = TOKENS.notices.role(kind)
        names = design_system.notice_style_names(kind)
        style.configure(names.frame, background=role.background)
        style.configure(names.bar, background=role.accent)
        style.configure(names.message, background=role.background, foreground=role.foreground)
        style.configure(
            names.prefix,
            background=role.background,
            foreground=role.label_foreground,
            font=(
                design_system.Typography.FAMILY,
                design_system.Typography.SM,
                design_system.Typography.BOLD,
            ),
        )


def _configure_progress_styles(style: ttk.Style) -> None:
    style.configure(
        "Horizontal.TProgressbar",
        troughcolor=BACKGROUND_ELEVATED,
        background=design_system.Colors.PRIMARY_ACCENT,
    )


VALIDATION_STATE_PALETTE: dict[str, dict[str, str]] = {
    "normal": {"background": VALIDATION_NORMAL_BG, "foreground": VALIDATION_NORMAL_FG},
    "warn": {"background": VALIDATION_WARN_BG, "foreground": VALIDATION_WARN_FG},
    "error": {"background": VALIDATION_ERROR_BG, "foreground": VALIDATION_ERROR_FG},
}


def get_validation_palette(state: str = "normal") -> dict[str, str]:
    """Return the canonical colors used for a validation state."""
    return VALIDATION_STATE_PALETTE.get(state, VALIDATION_STATE_PALETTE["normal"]).copy()


def apply_validation_colors(widget: tk.Widget, state: str = "normal") -> None:
    """Apply validation-themed colors to the provided widget if possible."""
    palette = get_validation_palette(state)
    colors: dict[str, str] = {}
    colors["background"] = palette["background"]
    colors["foreground"] = palette["foreground"]
    if isinstance(widget, (tk.Entry, tk.Text, tk.Listbox, tk.Label)):
        colors["insertbackground"] = palette["foreground"]
    try:
        widget.configure(**colors)
    except Exception:
        pass


def apply_toplevel_theme(window: tk.Tk | tk.Toplevel) -> ttk.Style:
    style = apply_theme(window)
    try:
        window.configure(bg=BACKGROUND_DARK)
    except Exception:
        pass
    return style


def style_text_widget(widget: tk.Text, *, elevated: bool = False) -> None:
    background = BACKGROUND_ELEVATED if elevated else BACKGROUND_DARK
    try:
        widget.configure(
            bg=background,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            selectbackground=ACCENT_GOLD,
            selectforeground=TEXT_PRIMARY,
            highlightbackground=BORDER_SUBTLE,
            highlightcolor=ACCENT_GOLD_HOVER,
            highlightthickness=1,
            relief="solid",
            borderwidth=1,
        )
    except Exception:
        pass


def style_listbox_widget(widget: tk.Listbox, *, elevated: bool = True) -> None:
    background = BACKGROUND_ELEVATED if elevated else BACKGROUND_DARK
    try:
        widget.configure(
            bg=background,
            fg=TEXT_PRIMARY,
            selectbackground=ACCENT_GOLD,
            selectforeground=TEXT_PRIMARY,
            highlightbackground=BORDER_SUBTLE,
            highlightcolor=ACCENT_GOLD_HOVER,
            highlightthickness=1,
            relief="solid",
            borderwidth=1,
        )
    except Exception:
        pass


def style_canvas_widget(widget: tk.Canvas, *, elevated: bool = False) -> None:
    background = BACKGROUND_ELEVATED if elevated else BACKGROUND_DARK
    try:
        widget.configure(
            bg=background,
            highlightbackground=BORDER_SUBTLE,
            highlightcolor=ACCENT_GOLD_HOVER,
        )
    except Exception:
        pass


def init_theme(root: tk.Tk | tk.Toplevel) -> ttk.Style:
    style = ttk.Style(master=root)
    for candidate in ("alt", "clam"):
        try:
            style.theme_use(candidate)
            break
        except tk.TclError:
            continue
    _configure_global_colors(root)
    _configure_fonts(root)
    design_system.apply_design_system(style)
    _configure_base_widget_styles(style)
    style.configure("Panel.TFrame", background=BACKGROUND_ELEVATED)
    _configure_entry_styles(style)
    _configure_treeview_styles(style)
    _configure_statusbar_styles(style)
    _configure_notice_styles(style)
    _configure_progress_styles(style)
    return style


def apply_theme(root: tk.Tk | tk.Toplevel) -> ttk.Style:
    return init_theme(root)


class Theme:
    def apply_ttk_styles(self, root_or_style: tk.Tk | ttk.Style) -> None:
        try:
            style: ttk.Style
            if isinstance(root_or_style, ttk.Style):
                style = root_or_style
            else:
                style = ttk.Style(master=root_or_style)
            design_system.apply_design_system(style)
        except Exception:
            pass

    def apply_root(self, root: tk.Tk) -> None:
        try:
            init_theme(root)
        except Exception:
            pass


__all__ = [
    "init_theme",
    "apply_theme",
    "Theme",
    "BACKGROUND_DARK",
    "BACKGROUND_ELEVATED",
    "BORDER_SUBTLE",
    "TEXT_PRIMARY",
    "TEXT_MUTED",
    "TEXT_DISABLED",
    "ACCENT_GOLD",
    "ACCENT_GOLD_HOVER",
    "CARD_FRAME_STYLE",
    "SURFACE_FRAME_STYLE",
    "BODY_LABEL_STYLE",
    "MUTED_LABEL_STYLE",
    "HEADING_LABEL_STYLE",
    "SUBHEADING_LABEL_STYLE",
    "PAGE_BODY_LABEL_STYLE",
    "PAGE_MUTED_LABEL_STYLE",
    "PAGE_RADIOBUTTON_STYLE",
    "DANGER_BUTTON_STYLE",
    "SURFACE_HOVER",
    "SURFACE_SELECTED",
    "FOCUS_RING",
    "PRIMARY_BUTTON_STYLE",
    "SECONDARY_BUTTON_STYLE",
    "GHOST_BUTTON_STYLE",
    "STATUS_LABEL_STYLE",
    "STATUS_STRONG_LABEL_STYLE",
    "SUBMISSION_ERROR_LABEL_STYLE",
    "SLIDER_VALUE_LABEL_STYLE",
    "DARK_ENTRY_STYLE",
    "DARK_COMBOBOX_STYLE",
    "DARK_SPINBOX_STYLE",
    "DARK_CHECKBUTTON_STYLE",
    "DARK_LABEL_STYLE",
    "DARK_SCALE_STYLE",
    "DARK_BUTTON_STYLE",
    "PADDING_MD",
    "PADDING_SM",
    "ASWF_BLACK",
    "ASWF_DARK_GREY",
    "ASWF_MED_GREY",
    "ASWF_LIGHT_GREY",
    "ASWF_GOLD",
    "ASWF_ERROR_RED",
    "ASWF_OK_GREEN",
    "VALIDATION_NORMAL_BG",
    "VALIDATION_NORMAL_FG",
    "VALIDATION_WARN_BG",
    "VALIDATION_WARN_FG",
    "VALIDATION_ERROR_BG",
    "VALIDATION_ERROR_FG",
    "EXPANDER_ICON_COLLAPSED",
    "EXPANDER_ICON_EXPANDED",
    "get_validation_palette",
    "apply_validation_colors",
    "apply_toplevel_theme",
    "style_text_widget",
    "style_listbox_widget",
    "style_canvas_widget",
]
STATUS_LABEL_STYLE = "Status.TLabel"
STATUS_STRONG_LABEL_STYLE = "StatusStrong.TLabel"
SUBMISSION_ERROR_LABEL_STYLE = "SubmissionError.TLabel"
SLIDER_VALUE_LABEL_STYLE = "SliderValue.TLabel"
DARK_ENTRY_STYLE = "Dark.TEntry"
DARK_COMBOBOX_STYLE = "Dark.TCombobox"
DARK_SPINBOX_STYLE = "Dark.TSpinbox"
DARK_CHECKBUTTON_STYLE = "Dark.TCheckbutton"
DARK_LABEL_STYLE = "Dark.TLabel"
DARK_SCALE_STYLE = "Dark.Horizontal.TScale"
DARK_BUTTON_STYLE = "Dark.TButton"
