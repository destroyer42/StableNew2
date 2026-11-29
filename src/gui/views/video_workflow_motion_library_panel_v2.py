"""Tk rendering of the Motion Library browser (PR-VID-MOTION-LIB-353; regrouped for its own tab in VUX-4).

Presentation only.  Every rule -- filtering, staleness, content visibility, what Use in Video verifies -- lives in
``MotionLibrarySession``.  Hashing, FFprobe and frame decoding run on workers owned by the existing
``ThreadRegistry``; their results come back through ``TkUiDispatcher`` and are dropped when stale or after
the panel is destroyed.  Playback reuses the shared ``MediaInspector`` (its decoder and content-visibility
policy).  The panel builds no job, calls no backend and never queues anything: Use in Video only asks its host to
fill the Video Workflow tab's driving-video field.

Layout (VIDEO-UX 4.12): a toolbar to get clips in, a search box, one row of tag chips and **More filters**; a
thumbnail grid; and a slim detail pane with Name, Tags and Notes, Use in Video and Cut a shorter clip, with the other
fields, the checks and the file actions under **Details and checks** and the Blender conversions under their own fold.
"""

from __future__ import annotations

import base64
import tkinter as tk
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any

from PIL import Image, ImageTk

from src.gui.theme_v2 import style_text_widget
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.media_inspector_contract import ViewerNavigator
from src.gui.view_contracts.motion_library_contract import (
    LibraryDetail,
    LibraryView,
    MotionLibraryPorts,
    MotionLibrarySession,
    visibility_subject,
)
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.widgets.disclosure_section_v2 import DisclosureSection
from src.gui.widgets.flow_row_v2 import FlowRow
from src.gui.widgets.media_inspector import MediaInspector
from src.gui.widgets.motion_clip_grid_v2 import ClipGrid, ClipTile
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.utils.os_shell import open_file, reveal_in_file_manager
from src.utils.thread_registry import get_thread_registry
from src.video.motion_library.handoff import HandoffPlan
from src.video.motion_library.harvest_service import HarvestSourceRef
from src.video.motion_library.models import (
    CADENCES,
    CAMERA_MOVEMENTS,
    FRAMINGS,
    INTENSITIES,
    LOCATOR_LINKED,
    LOCATOR_MANAGED,
    LOOP_SUITABILITIES,
    REVIEW_STATUSES,
    SOURCE_CATEGORIES,
    SOURCE_CATEGORY_LABELS,
    SUBJECT_KINDS,
    UNKNOWN,
    VIEWPOINTS,
    VISUAL_QUALITIES,
    MotionAsset,
)
from src.video.motion_library.search import SearchQuery

_VIDEO_FILETYPES = [("Video files", "*.mp4 *.webm *.mov *.mkv"), ("All files", "*.*")]
_ANY = "Any"
_ALL_TAGS = ""
_MAX_CHIPS = 8
_THUMB_EDGE = (124, 70)
#: At or above this width the detail pane sits beside the grid; below it, under the grid.
_WIDE_PANEL_PX = 760
_MAX_CACHED_THUMBS = 400
_FILTER_DEBOUNCE_MS = 150
_INTRO = (
    "Keep motion-reference videos you own or have the right to use. Importing, searching and previewing "
    "never queue a job. Use in Video switches to the Video Workflow tab and fills its driving video; "
    "Preview and Queue there still decide what is submitted."
)
_READY = "✔ Ready to use as a driving video. Use in Video checks it against the engine."

# (key, label, choices) for More filters; choices are raw model values.
_FILTER_CHOICES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("source", "Source", SOURCE_CATEGORIES),
    ("subject_kind", "Subject", SUBJECT_KINDS),
    ("framing", "Framing", FRAMINGS),
    ("viewpoint", "Viewpoint", VIEWPOINTS),
    ("camera_movement", "Camera", CAMERA_MOVEMENTS),
    ("motion_intensity", "Intensity", INTENSITIES),
    ("loop", "Loop", ("loopable", "one_shot")),
    ("review", "Review", REVIEW_STATUSES),
    ("visual_quality", "Visual quality", VISUAL_QUALITIES),
    ("cadence", "Harvest cadence", CADENCES),
)
_TRISTATE = ("Not judged", "Yes", "No")
# (field, label, kind, choices) for the annotation editor; kind: entry | combo | text | check | tristate.
_EDIT_FIELDS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("display_name", "Name", "entry", ()),
    ("motion_label", "Motion label", "entry", ()),
    ("tags", "Motion tags", "entry", ()),
    ("source_category", "Source", "combo", SOURCE_CATEGORIES),
    ("source_reference", "Source reference", "entry", ()),
    ("source_url", "Source URL (text only)", "entry", ()),
    ("subject_kind", "Subject", "combo", SUBJECT_KINDS),
    ("subject_count", "Subject count", "entry", ()),
    ("framing", "Framing", "combo", FRAMINGS),
    ("camera_movement", "Camera movement", "combo", CAMERA_MOVEMENTS),
    ("viewpoint", "Viewpoint", "combo", VIEWPOINTS),
    ("motion_intensity", "Intensity", "combo", INTENSITIES),
    ("motion_direction", "Direction", "entry", ()),
    ("start_pose", "Start pose", "entry", ()),
    ("end_pose", "End pose", "entry", ()),
    ("loop_suitability", "Loop", "combo", LOOP_SUITABILITIES),
    ("review_status", "Review", "combo", REVIEW_STATUSES),
    # Three separate opinions.  None of them is evidence that the motion transfers to another subject.
    ("visual_quality", "Visual quality", "combo", VISUAL_QUALITIES),
    ("motion_achieved", "Requested motion achieved", "tristate", _TRISTATE),
    ("good_for_motion", "Good for motion driving (my opinion)", "check", ()),
    ("known_defects", "Known defects", "text", ()),
    ("reuse_conditions", "Reuse conditions", "text", ()),
    ("quality_notes", "Quality notes", "text", ()),
    ("provenance_notes", "Provenance notes", "text", ()),
    ("usage_terms", "Usage terms", "text", ()),
)
#: The three fields the slim detail pane shows (4.12 "Describe"); the other 22 sit under Details and checks.
_DESCRIBE_FIELDS: dict[str, str] = {
    "display_name": "Name",
    "tags": "Tags",
    "quality_notes": "Notes",
}

# The detail fields, shared with the Harvest Motion workspace so both describe a clip the same way.
EDIT_FIELDS = _EDIT_FIELDS
TRISTATE = _TRISTATE
DESCRIBE_FIELDS = tuple(_DESCRIBE_FIELDS)


def _label_for(value: str) -> str:
    return SOURCE_CATEGORY_LABELS.get(value) or value.replace("_", " ").capitalize()


@dataclass(frozen=True)
class ImportOptions:
    """What the import dialog asks once per import (4.12: these left the toolbar)."""

    copy_into_library: bool = False
    source_category: str = "other"
    tags: str = ""

    @property
    def mode(self) -> str:
        return LOCATOR_MANAGED if self.copy_into_library else LOCATOR_LINKED

    def annotations(self) -> dict[str, Any]:
        return {"source_category": self.source_category, "tags": self.tags}


ImportOptionsAsker = Callable[[tk.Misc, str], ImportOptions | None]


def summary_line(asset: MotionAsset) -> str:
    """``2.0 s · 30 fps · 1080×1920`` from what the catalog recorded; unknown facts are left out."""

    parts: list[str] = []
    if asset.duration_seconds:
        parts.append(f"{asset.duration_seconds:.1f} s")
    if asset.fps:
        parts.append(f"{asset.fps:g} fps")
    if asset.width and asset.height:
        parts.append(f"{asset.width}×{asset.height}")
    return " · ".join(parts) or "Length and size not reported"


def subject_line(asset: MotionAsset) -> str:
    """``one person, full body, front`` from the operator's own annotations; nothing for unknown values."""

    parts: list[str] = []
    count = asset.subject_count
    kind = asset.subject_kind if asset.subject_kind != UNKNOWN else ""
    if count == 1 and kind in {"", "human"}:
        parts.append("one person")
    elif count:
        parts.append(f"{count} {'people' if kind in {'', 'human'} else 'subjects'}")
    elif kind:
        parts.append(_label_for(kind).lower())
    for value in (asset.framing, asset.viewpoint):
        if value and value != UNKNOWN:
            parts.append(_label_for(value).lower())
    return ", ".join(parts)


class WorkflowMotionLibraryPanel(ttk.LabelFrame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        ports: MotionLibraryPorts,
        mode_provider: Callable[[], str] = lambda: "nsfw",
        selected_workflow: Callable[[], tuple[str, str]] = lambda: ("", ""),
        on_handoff: Callable[[HandoffPlan], None] | None = None,
        on_convert: Callable[[], None] | None = None,
        on_batch_convert: Callable[[], None] | None = None,
        on_preview_conditioning: Callable[[Any], None] | None = None,
        on_harvest: Callable[[HarvestSourceRef], None] | None = None,
        on_from_history: Callable[[], None] | None = None,
        ask_import_options: ImportOptionsAsker | None = None,
        decode: Any = None,
        runner: BackgroundWorkRunner | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            master, text="Motion Library", style="Dark.TLabelframe", padding=8, **kwargs
        )
        self._closed = False
        self._on_convert = on_convert
        self._on_batch_convert = on_batch_convert
        self._on_preview_conditioning = on_preview_conditioning
        self._on_harvest = on_harvest
        self._on_from_history = on_from_history
        self._ask_import_options: ImportOptionsAsker = ask_import_options or prompt_import_options
        self._runner = runner
        self._media_decode = decode
        self._photos: list[tk.PhotoImage] = []
        self._thumb_cache: dict[str, ImageTk.PhotoImage] = {}
        self._chip_tags: tuple[str, ...] = ()
        self._wide: bool | None = None
        self._previewed = ""
        self._editing = ""
        self._filter_job: str | None = None
        self.status_var = tk.StringVar(self, value="")
        self.search_var = tk.StringVar(self)
        self.tag_var = tk.StringVar(self, value=_ALL_TAGS)
        self.readiness_var = tk.StringVar(self, value="")
        self.filter_vars: dict[str, tk.StringVar] = {
            k: tk.StringVar(self, value=_ANY) for k, _l, _c in _FILTER_CHOICES
        }
        self.min_frames_var = tk.StringVar(self)
        self.max_frames_var = tk.StringVar(self)
        self.min_seconds_var = tk.StringVar(self)
        self.max_seconds_var = tk.StringVar(self)
        self.reviewed_only_var = tk.BooleanVar(self, value=False)
        self.harvested_only_var = tk.BooleanVar(self, value=False)
        self.achieved_only_var = tk.BooleanVar(self, value=False)
        self.edit_vars: dict[str, tk.StringVar | tk.BooleanVar] = {}
        self.edit_texts: dict[str, tk.Text] = {}
        self.chip_buttons: dict[str, ttk.Radiobutton] = {}
        self.columnconfigure(0, weight=1)

        self._build_header()
        self._build_filters()
        self._build_body()

        self.session = MotionLibrarySession(
            ports=ports,
            runner=self._work_runner(),
            mode_provider=mode_provider,
            selected_workflow=selected_workflow,
            on_change=self._render,
            on_handoff=on_handoff,
        )
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.bind("<Configure>", self._on_resize, add="+")
        self._place_detail(wide=False)
        self._render()

    # ------------------------------------------------------------------ build

    def _button(self, parent: tk.Misc, text: str, command: Callable[[], None]) -> ttk.Button:
        return ttk.Button(parent, text=text, style="Dark.TButton", command=command)

    def _build_header(self) -> None:
        intro = ttk.Label(self, text=_INTRO, style="Muted.TLabel", justify="left")
        intro.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        bind_wraplength(intro)
        bar = FlowRow(self, style="Panel.TFrame")
        bar.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        # Get clips in (4.12).  Choosing the folder and Refresh stay at the end of the same row.
        self.import_file_button = self._button(bar, "Import video...", self._on_import_file)
        self.harvest_source_button = self._button(
            bar, "Cut a clip from a video...", self._on_cut_from_file
        )
        self.import_folder_button = self._button(bar, "Import a folder...", self._on_import_folder)
        self.history_button = self._button(bar, "From History...", self._on_history)
        search = ttk.Frame(bar, style="Panel.TFrame")
        ttk.Label(search, text="Search", style="Dark.TLabel").grid(row=0, column=0, padx=(0, 4))
        self.search_entry = ttk.Entry(
            search, textvariable=self.search_var, width=22, style="Dark.TEntry"
        )
        self.search_entry.grid(row=0, column=1)
        self.choose_button = self._button(bar, "Library folder...", self._on_choose_root)
        self.refresh_button = self._button(bar, "Refresh", self.request_refresh)
        for widget in (
            self.import_file_button,
            self.harvest_source_button,
            self.import_folder_button,
            self.history_button,
            search,
            self.choose_button,
            self.refresh_button,
        ):
            bar.add(widget)
        self.chip_row = FlowRow(self, style="Panel.TFrame")
        self.chip_row.grid(row=2, column=0, sticky="ew", pady=(0, 4))
        self.chip_row.add(ttk.Label(self.chip_row, text="Filter:", style="Dark.TLabel"))
        self._add_chip(_ALL_TAGS, "All")

    def _add_chip(self, tag: str, text: str) -> None:
        chip = ttk.Radiobutton(
            self.chip_row,
            text=text,
            value=tag,
            variable=self.tag_var,
            style="Dark.TRadiobutton",
        )
        self.chip_buttons[tag] = chip
        self.chip_row.add(chip)

    def _sync_chips(self, known: tuple[str, ...]) -> None:
        """One row of the most-used tags; the chip in use stays even when no clip shows it any more."""

        chosen = self.tag_var.get()
        wanted = tuple(known[:_MAX_CHIPS])
        if chosen and chosen not in wanted:
            wanted = (*wanted, chosen)
        if wanted == self._chip_tags:
            return
        for tag in self._chip_tags:
            chip = self.chip_buttons.pop(tag, None)
            if chip is not None:
                chip.destroy()
        self._chip_tags = wanted
        for tag in wanted:
            self._add_chip(tag, tag)
        # Place the new chips with the clips they describe, not after the row's coalescing timer (on a slow host
        # the timer had not fired when the clips were already shown).  Measure them first.
        self.chip_row.update_idletasks()
        self.chip_row.reflow()

    def _build_filters(self) -> None:
        self.filters = DisclosureSection(self, title="More filters")
        self.filters.grid(row=3, column=0, sticky="ew", pady=(0, 6))
        body = self.filters.body
        body.columnconfigure(0, weight=1)
        self.filter_combos: dict[str, ttk.Combobox] = {}
        choice_row = FlowRow(body, style="Panel.TFrame")
        choice_row.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        for key, label, choices in _FILTER_CHOICES:
            cell = ttk.Frame(choice_row, style="Panel.TFrame")
            ttk.Label(cell, text=label, style="Dark.TLabel", width=10).grid(
                row=0, column=0, sticky="w"
            )
            combo = ttk.Combobox(
                cell, state="readonly", width=16, textvariable=self.filter_vars[key],
                values=[_ANY, *[_label_for(c) for c in choices]],
            )  # fmt: skip
            combo.grid(row=0, column=1, sticky="w")
            self.filter_combos[key] = combo
            choice_row.add(cell)
        ranges = FlowRow(body, style="Panel.TFrame")
        ranges.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        for label, var in (
            ("Min s", self.min_seconds_var),
            ("Max s", self.max_seconds_var),
            ("Min frames", self.min_frames_var),
            ("Max frames", self.max_frames_var),
        ):
            pair = ttk.Frame(ranges, style="Panel.TFrame")
            ttk.Label(pair, text=label, style="Dark.TLabel").grid(row=0, column=0, padx=(0, 4))
            ttk.Entry(pair, textvariable=var, width=7, style="Dark.TEntry").grid(row=0, column=1)
            ranges.add(pair)
        checks: tuple[tuple[str, tk.BooleanVar], ...] = (
            ("Marked good for motion driving only", self.reviewed_only_var),
            ("Harvested clips only", self.harvested_only_var),
            ("Marked as achieving the requested motion only", self.achieved_only_var),
        )
        for row, (text, check_var) in enumerate(checks, start=2):
            ttk.Checkbutton(body, text=text, variable=check_var, style="Dark.TCheckbutton").grid(
                row=row, column=0, sticky="w"
            )
        self.status_label = ttk.Label(
            self, textvariable=self.status_var, style="Muted.TLabel", justify="left"
        )
        self.status_label.grid(row=4, column=0, sticky="ew", pady=(0, 6))
        bind_wraplength(self.status_label)
        watched = [
            self.search_var,
            self.tag_var,
            self.min_frames_var,
            self.max_frames_var,
            self.min_seconds_var,
            self.max_seconds_var,
            self.reviewed_only_var,
            self.harvested_only_var,
            self.achieved_only_var,
        ]
        for variable in (*watched, *self.filter_vars.values()):
            variable.trace_add("write", lambda *_a: self._schedule_filter())

    def _build_body(self) -> None:
        self.body = ttk.Frame(self, style="Panel.TFrame")
        self.body.grid(row=5, column=0, sticky="nsew")
        self.rowconfigure(5, weight=1)
        self.clip_grid = ClipGrid(
            self.body,
            on_select=self._on_grid_select,
            on_activate=lambda _asset_id: self._on_use(),
            empty_text="No clips to show. Import a video, or change the filters.",
        )
        self.detail = ttk.Frame(self.body, style="Panel.TFrame")
        self.detail.columnconfigure(0, weight=1)
        self._build_detail(self.detail)

    def _place_detail(self, *, wide: bool) -> None:
        """Beside the grid when the panel is wide, under it when narrow; nothing is rebuilt."""

        if wide == self._wide:
            return
        self._wide = wide
        self.clip_grid.grid_forget()
        self.detail.grid_forget()
        for index in range(2):
            self.body.columnconfigure(index, weight=0, minsize=0)
            self.body.rowconfigure(index, weight=0)
        if wide:
            self.body.columnconfigure(0, weight=3)
            self.body.columnconfigure(1, weight=2, minsize=300)
            self.body.rowconfigure(0, weight=1)
            self.clip_grid.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
            self.detail.grid(row=0, column=1, sticky="nsew")
        else:
            self.body.columnconfigure(0, weight=1)
            self.clip_grid.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
            self.detail.grid(row=1, column=0, sticky="nsew")

    def _build_detail(self, detail: ttk.Frame) -> None:
        self.title_label = ttk.Label(detail, text="", style="Dark.TLabel", justify="left")
        self.title_label.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        bind_wraplength(self.title_label)
        self.preview = MediaInspector(
            detail, decode=self._media_decode_arg(), edge=256, scale=1, allow_original=False
        )
        self.preview.grid(row=1, column=0, sticky="w", pady=(0, 6))
        self.preview.set_viewer_host(
            navigator=ViewerNavigator(position=self._viewer_position, select=self._viewer_select)
        )
        self.summary_label = ttk.Label(detail, text="", style="Muted.TLabel", justify="left")
        self.summary_label.grid(row=2, column=0, sticky="ew")
        bind_wraplength(self.summary_label)
        describe = ttk.Frame(detail, style="Panel.TFrame")
        describe.grid(row=3, column=0, sticky="ew", pady=(4, 4))
        describe.columnconfigure(1, weight=1)
        for row, (key, label) in enumerate(_DESCRIBE_FIELDS.items()):
            self._build_field(describe, row, key, label, self._kind_of(key), ())
        self.readiness_label = ttk.Label(
            detail, textvariable=self.readiness_var, style="Dark.TLabel", justify="left"
        )
        self.readiness_label.grid(row=4, column=0, sticky="ew", pady=(0, 4))
        bind_wraplength(self.readiness_label)
        actions = FlowRow(detail, style="Panel.TFrame")
        actions.grid(row=5, column=0, sticky="ew", pady=(0, 6))
        self.use_button = self._button(actions, "Use in Video", self._on_use)
        self.harvest_button = self._button(
            actions, "Cut a shorter clip...", self._on_harvest_motion
        )
        self.save_button = self._button(actions, "Save details", self._on_save)
        for button in (self.use_button, self.harvest_button, self.save_button):
            button.configure(state="disabled")
            actions.add(button)
        self._build_details_section(detail)
        self.animation_section = DisclosureSection(
            detail, title="Create from an animation file (Blender)..."
        )
        self.animation_section.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        convert_row = FlowRow(self.animation_section.body, style="Panel.TFrame")
        convert_row.grid(row=0, column=0, sticky="ew")
        self.animation_section.body.columnconfigure(0, weight=1)
        self.convert_button = self._button(
            convert_row, "Convert Motion...", self._on_convert_motion
        )
        self.batch_button = self._button(
            convert_row, "Batch Convert Motion...", self._on_batch_convert_motion
        )
        convert_row.add(self.convert_button)
        convert_row.add(self.batch_button)

    def _build_details_section(self, detail: ttk.Frame) -> None:
        self.details_section = DisclosureSection(detail, title="Details and checks")
        self.details_section.grid(row=6, column=0, sticky="ew")
        body = self.details_section.body
        body.columnconfigure(0, weight=1)
        self.frames_frame = ttk.Frame(body, style="Panel.TFrame")
        self.frames_frame.grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.detail_text = tk.Text(
            body, height=9, width=30, wrap="word", state="disabled", takefocus=True
        )
        style_text_widget(self.detail_text, elevated=True)
        self.detail_text.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        tools = FlowRow(body, style="Panel.TFrame")
        tools.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.condition_button = self._button(
            tools, "Preview Conditioning (experimental)...", self._on_preview_condition
        )
        self.relink_button = self._button(tools, "Relink file...", self._on_relink)
        self.open_button = self._button(tools, "Open", self._on_open)
        self.reveal_button = self._button(tools, "Reveal", self._on_reveal)
        for button in (
            self.condition_button,
            self.relink_button,
            self.open_button,
            self.reveal_button,
        ):
            button.configure(state="disabled")
            tools.add(button)
        fields = ttk.Frame(body, style="Panel.TFrame")
        fields.grid(row=3, column=0, sticky="ew")
        fields.columnconfigure(1, weight=1)
        row = 0
        for key, label, kind, choices in _EDIT_FIELDS:
            if key in _DESCRIBE_FIELDS:
                continue
            self._build_field(fields, row, key, label, kind, choices)
            row += 1

    @staticmethod
    def _kind_of(key: str) -> str:
        return next(kind for k, _label, kind, _choices in _EDIT_FIELDS if k == key)

    def _build_field(
        self, body: tk.Misc, row: int, key: str, label: str, kind: str, choices: tuple[str, ...]
    ) -> None:
        ttk.Label(body, text=label, style="Dark.TLabel").grid(
            row=row, column=0, sticky="nw", padx=(0, 6), pady=(0, 4)
        )
        if kind == "check":
            var: tk.StringVar | tk.BooleanVar = tk.BooleanVar(self, value=False)
            ttk.Checkbutton(body, variable=var, style="Dark.TCheckbutton").grid(
                row=row, column=1, sticky="w"
            )
        elif kind in {"combo", "tristate"}:
            var = tk.StringVar(self)
            ttk.Combobox(
                body, state="readonly", textvariable=var, values=list(choices), width=22
            ).grid(row=row, column=1, sticky="w", pady=(0, 4))
        elif kind == "text":
            var = tk.StringVar(self)
            text = tk.Text(body, height=2 if key in _DESCRIBE_FIELDS else 3, width=28, wrap="word")
            style_text_widget(text, elevated=True)
            text.grid(row=row, column=1, sticky="ew", pady=(0, 4))
            self.edit_texts[key] = text
        else:
            var = tk.StringVar(self)
            ttk.Entry(body, textvariable=var, width=24, style="Dark.TEntry").grid(
                row=row, column=1, sticky="ew", pady=(0, 4)
            )
        self.edit_vars[key] = var

    def _media_decode_arg(self) -> Any:
        return getattr(self, "_media_decode", None)

    # ------------------------------------------------------------------ background work

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            dispatcher = tk_dispatcher_for(self)
            self._runner = BackgroundWorkRunner(
                spawn=lambda name, target: get_thread_registry().spawn(
                    target=target,
                    name=name,
                    daemon=False,
                    purpose="Read or verify Motion Library files without blocking Tk",
                ),
                dispatch=lambda fn: dispatcher.invoke(lambda: self._deliver(fn)),
            )
        return self._runner

    def _deliver(self, finish: Callable[[], None]) -> None:
        if self._closed:
            return
        try:
            if self.winfo_exists():
                finish()
        except tk.TclError:
            pass  # the widget tree is going away

    # ------------------------------------------------------------------ public

    def request_refresh(self) -> None:
        if not self._closed:
            self.session.refresh()

    def on_content_visibility_mode_changed(self, mode: str | None = None) -> None:
        if not self._closed:
            self._previewed = ""  # re-evaluate the preview under the new policy
            self._render()

    def focus_asset(self, asset_id: str) -> None:
        """Refresh, then select a clip that was just added elsewhere (for example by Convert Motion)."""

        if not self._closed:
            self.session.refresh_and_select(asset_id)

    def say(self, text: str) -> None:
        """Show a line from the tab (for example a From History result) in the panel's status line."""

        if not self._closed:
            self.status_var.set(text)

    # ------------------------------------------------------------------ filters

    def _schedule_filter(self) -> None:
        if self._closed:
            return
        if self._filter_job is not None:
            try:
                self.after_cancel(self._filter_job)
            except tk.TclError:
                pass
        self._filter_job = self.after(_FILTER_DEBOUNCE_MS, self._apply_filter)

    def _filter_value(self, key: str, choices: tuple[str, ...]) -> str:
        shown = self.filter_vars[key].get()
        for choice in choices:
            if _label_for(choice) == shown:
                return choice
        return ""

    @staticmethod
    def _number(text: str, cast: Callable[[str], Any]) -> Any:
        try:
            value = cast(text.strip())
        except (TypeError, ValueError):
            return None
        return value if value >= 0 else None

    def build_query(self) -> SearchQuery:
        picks: dict[str, Any] = {
            key: self._filter_value(key, choices) for key, _label, choices in _FILTER_CHOICES
        }
        source = picks.pop("source")
        tag = self.tag_var.get().strip()
        return SearchQuery(
            text=self.search_var.get(),
            tags=(tag,) if tag else (),
            source_categories=(source,) if source else (),
            min_seconds=self._number(self.min_seconds_var.get(), float),
            max_seconds=self._number(self.max_seconds_var.get(), float),
            min_frames=self._number(self.min_frames_var.get(), int),
            max_frames=self._number(self.max_frames_var.get(), int),
            good_for_motion_only=bool(self.reviewed_only_var.get()),
            harvested_only=bool(self.harvested_only_var.get()),
            motion_achieved_only=bool(self.achieved_only_var.get()),
            **picks,
        )

    def _apply_filter(self) -> None:
        self._filter_job = None
        if not self._closed:
            self.session.set_query(self.build_query())

    # ------------------------------------------------------------------ rendering

    def _thumb(self, path: str) -> ImageTk.PhotoImage | None:
        return self._thumb_cache.get(path) if path else None

    def _load_thumbnails(self, paths: tuple[str, ...]) -> None:
        """Decode thumbnails on a worker (STARTUP-STALL: on Tk this froze the window); Tk only shows them."""
        missing = tuple(dict.fromkeys(p for p in paths if p and p not in self._thumb_cache))
        if not missing:
            return

        def work() -> WorkOutcome:
            decoded: dict[str, Image.Image] = {}
            for path in missing:
                try:
                    with Image.open(path) as image:
                        image.thumbnail(_THUMB_EDGE)
                        decoded[path] = image.copy()
                except (OSError, ValueError):
                    continue  # this tile stays without a picture
            return WorkOutcome(value=decoded)

        self._work_runner().start("MotionLibraryThumbnails", work, self._show_thumbnails)

    def _show_thumbnails(self, outcome: WorkOutcome) -> None:
        decoded = outcome.value or {}
        if len(self._thumb_cache) + len(decoded) > _MAX_CACHED_THUMBS:
            self._thumb_cache.clear()
        for path, image in decoded.items():
            self._thumb_cache[path] = ImageTk.PhotoImage(image)
        for row in self.session.view().rows:  # the tiles shown now, not the ones that asked
            photo = self._thumb(row.thumbnail_path)
            if photo is not None:
                self.clip_grid.set_image(row.asset_id, photo)

    def _render(self) -> None:
        if self._closed:
            return
        try:
            view = self.session.view()
            self.status_var.set(view.status)
            self._render_buttons(view)
            self._sync_chips(view.known_tags)
            self._render_rows(view)
            self._render_detail(view)
        except tk.TclError:
            pass

    def _render_buttons(self, view: LibraryView) -> None:
        can = "normal" if view.can_import else "disabled"
        for button in (
            self.import_file_button,
            self.import_folder_button,
            self.convert_button,
            self.batch_button,
        ):
            button.configure(state=can)
        # Cutting a clip needs a library to keep it in; From History needs a host that lists finished clips.
        self.harvest_source_button.configure(
            state=can if self._on_harvest is not None else "disabled"
        )
        self.history_button.configure(
            state=can if self._on_from_history is not None else "disabled"
        )
        self.refresh_button.configure(state="disabled" if view.busy else "normal")
        self.choose_button.configure(state="disabled" if view.busy else "normal")

    def _render_rows(self, view: LibraryView) -> None:
        before = self.clip_grid.ids()
        self.clip_grid.set_rows(
            [ClipTile(row.asset_id, row.name, row.length_text) for row in view.rows]
        )
        if self.clip_grid.ids() != before:
            for row in view.rows:
                photo = self._thumb(row.thumbnail_path)
                if photo is not None:
                    self.clip_grid.set_image(row.asset_id, photo)
            self._load_thumbnails(tuple(row.thumbnail_path for row in view.rows))
        if view.selected_id and self.clip_grid.selection() != view.selected_id:
            self.clip_grid.select(view.selected_id, notify=False)
        extra = (
            f" ({view.hidden_by_visibility} hidden by the content filter)"
            if view.hidden_by_visibility
            else ""
        )
        if view.configured:
            self.status_var.set(f"{view.status}  Showing {len(view.rows)} of {view.total}.{extra}")
        if view.issues:
            self.status_var.set(self.status_var.get() + "\n" + "\n".join(view.issues[:3]))

    def _render_detail(self, view: LibraryView) -> None:
        detail = view.detail
        for child in self.frames_frame.winfo_children():
            child.destroy()
        self._photos.clear()
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        if detail is None:
            self.preview.stop()
            self._previewed = ""
            self.title_label.configure(text="Select a clip to preview it.")
            self.summary_label.configure(text="")
            self.readiness_var.set("")
            self.detail_text.insert("1.0", "Select a clip to preview it.")
            self.detail_text.configure(state="disabled")
            for button in (
                self.use_button,
                self.harvest_button,
                self.condition_button,
                self.relink_button,
                self.open_button,
                self.reveal_button,
                self.save_button,
            ):
                button.configure(state="disabled")
            self._editing = ""
            return
        if detail.media_path != self._previewed:
            self._previewed = detail.media_path
            if detail.media_path:
                self.preview.set_media(
                    detail.media_path, "video", subject=visibility_subject(detail.asset)
                )
            else:
                self.preview.stop()
        for index, frame in enumerate(detail.frames):
            cell = ttk.Frame(self.frames_frame, style="Panel.TFrame")
            cell.grid(row=0, column=index, padx=(0, 6))
            photo = tk.PhotoImage(data=base64.b64encode(frame.png_bytes).decode("ascii"))
            self._photos.append(photo)
            ttk.Label(cell, image=photo).grid(row=0, column=0)
            ttk.Label(cell, text=frame.caption, style="Muted.TLabel").grid(row=1, column=0)
        self.title_label.configure(text=detail.title)
        who = subject_line(detail.asset)
        self.summary_label.configure(text=summary_line(detail.asset) + (f"\n{who}" if who else ""))
        self.readiness_var.set(self._readiness_text(detail))
        lines: list[str] = []
        if detail.file_state in {"missing", "changed", "unreadable"}:
            lines.append(f"!! {detail.file_message}")
        if detail.preview_loading:
            lines.append("Reading the clip...")
        lines.extend(detail.fact_lines)
        lines.append("")
        lines.extend(detail.provenance_lines)
        if detail.origin_lines:
            lines.append("")
            lines.extend(detail.origin_lines)
        lines.extend(f"Preview: {issue}" for issue in detail.preview_issues)
        self.detail_text.insert("1.0", "\n".join(lines))
        self.detail_text.configure(state="disabled")
        self.use_button.configure(state="normal" if detail.can_use else "disabled")
        self.condition_button.configure(
            state="normal" if detail.can_use and self._on_preview_conditioning else "disabled"
        )
        self.relink_button.configure(state="normal" if detail.can_relink else "disabled")
        self.harvest_button.configure(
            state="normal" if detail.can_harvest and self._on_harvest else "disabled"
        )
        playable = "normal" if detail.media_path else "disabled"
        self.open_button.configure(state=playable)
        self.reveal_button.configure(state=playable)
        self.save_button.configure(state="normal")
        if detail.asset.asset_id != self._editing:
            self._editing = detail.asset.asset_id
            self._load_editor(detail.asset)

    @staticmethod
    def _readiness_text(detail: LibraryDetail) -> str:
        if detail.can_use:
            return _READY
        if detail.file_state in {"missing", "changed", "unreadable"}:
            return f"!! {detail.file_message}"
        if detail.preview_loading:
            return "Checking the clip..."
        return detail.file_message or "This clip cannot be used yet."

    # ------------------------------------------------------------------ editor

    def _load_editor(self, asset: MotionAsset) -> None:
        data = asset.to_dict()
        for key, var in self.edit_vars.items():
            value = data.get(key)
            if isinstance(var, tk.BooleanVar):
                var.set(bool(value))
            elif key == "motion_achieved":
                var.set(
                    _TRISTATE[1]
                    if value is True
                    else _TRISTATE[2]
                    if value is False
                    else _TRISTATE[0]
                )
            elif key == "tags":
                var.set(", ".join(asset.tags))
            else:
                var.set("" if value is None else str(value))
        for key, text in self.edit_texts.items():
            text.delete("1.0", "end")
            text.insert("1.0", str(data.get(key) or ""))

    def _collect_edits(self) -> dict[str, Any]:
        changes: dict[str, Any] = {}
        for key, var in self.edit_vars.items():
            if key in self.edit_texts:
                changes[key] = self.edit_texts[key].get("1.0", "end").strip()
            elif isinstance(var, tk.BooleanVar):
                changes[key] = bool(var.get())
            elif key == "motion_achieved":
                changes[key] = {"Yes": True, "No": False}.get(str(var.get()))
            elif key == "subject_count":
                text = str(var.get()).strip()
                changes[key] = int(text) if text.isdigit() else None
            else:
                changes[key] = str(var.get())
        return changes

    def _on_save(self) -> None:
        if self._editing:
            self.session.annotate(self._editing, self._collect_edits())

    # ------------------------------------------------------------------ actions

    def _on_choose_root(self) -> None:
        view = self.session.view()
        folder = filedialog.askdirectory(
            title="Choose the Motion Library folder (outside the repository)",
            initialdir=view.root or view.suggested_root or None,
            mustexist=False,
        )
        if folder:
            self.session.configure_root(folder)

    def _on_import_file(self) -> None:
        path = filedialog.askopenfilename(title="Import a motion video", filetypes=_VIDEO_FILETYPES)
        if not path:
            return
        options = self._ask_import_options(self, f"Import {Path(path).name}")
        if options is not None:
            self.session.import_file(path, options.mode, options.annotations())

    def _on_import_folder(self) -> None:
        folder = filedialog.askdirectory(
            title="Import the videos in a folder (sub-folders are not entered)"
        )
        if not folder:
            return
        options = self._ask_import_options(self, f"Import the videos in {Path(folder).name}")
        if options is not None:
            self.session.import_folder(folder, options.mode, options.annotations())

    def _on_cut_from_file(self) -> None:
        """Open the Harvest Motion workspace on any video file (4.12 "Cut a clip from a video...")."""

        if self._on_harvest is None:
            return
        path = filedialog.askopenfilename(
            title="Choose a video to cut a motion clip from", filetypes=_VIDEO_FILETYPES
        )
        if path:
            name = Path(path).name
            self._on_harvest(
                HarvestSourceRef(
                    path=path, label=name, surface="motion_library", subject={"name": name}
                )
            )

    def _on_history(self) -> None:
        if self._on_from_history is not None:
            self._on_from_history()

    def _on_convert_motion(self) -> None:
        if self._on_convert is not None:
            self._on_convert()

    def _on_batch_convert_motion(self) -> None:
        if self._on_batch_convert is not None:
            self._on_batch_convert()

    def _on_resize(self, event: Any) -> None:
        if event.widget is not self or self._closed:
            return
        self._place_detail(wide=event.width >= _WIDE_PANEL_PX)

    def _viewer_position(self) -> tuple[int, int]:
        ids = self.clip_grid.ids()
        current = self.clip_grid.selection()
        return (ids.index(current) if current in ids else -1), len(ids)

    def _viewer_select(self, index: int) -> None:
        self.clip_grid.select(self.clip_grid.ids()[index])  # its select callback shows the clip

    def _on_grid_select(self, asset_id: str) -> None:
        if asset_id and asset_id != self.session.selected_id:
            self.session.select(asset_id)

    def _on_use(self) -> None:
        chosen = self.clip_grid.selection()
        if chosen and chosen != self.session.selected_id:
            self.session.select(chosen)
        self.session.use_as_driving()

    def _on_preview_condition(self) -> None:
        """Hand the verified, selected clip to the owner of the preview window; nothing is queued or changed."""

        detail = self.session.view().detail
        if detail is not None and detail.can_use and self._on_preview_conditioning is not None:
            self._on_preview_conditioning(detail)

    def _on_harvest_motion(self) -> None:
        """Open the Harvest Motion workspace on the verified, selected clip; nothing is queued or changed."""

        detail = self.session.view().detail
        if detail is None or not detail.can_harvest or self._on_harvest is None:
            return
        self._on_harvest(
            HarvestSourceRef(
                path=detail.media_path,
                label=detail.title,
                asset_id=detail.asset.asset_id,
                surface="motion_library",
                subject=visibility_subject(detail.asset),
            )
        )

    def _on_relink(self) -> None:
        detail = self.session.view().detail
        if detail is None:
            return
        path = filedialog.askopenfilename(
            title="Choose the file that has the same bytes as the original clip",
            filetypes=_VIDEO_FILETYPES,
        )
        if path:
            self.session.relink(detail.asset.asset_id, path)

    def _on_open(self) -> None:
        detail = self.session.view().detail
        if detail is not None and detail.media_path:
            result = open_file(detail.media_path)
            if not result.ok:
                self.status_var.set(result.message)

    def _on_reveal(self) -> None:
        detail = self.session.view().detail
        if detail is not None and detail.media_path:
            result = reveal_in_file_manager(detail.media_path)
            if not result.ok:
                self.status_var.set(result.message)

    def _on_destroy(self, event: Any = None) -> None:
        if event is None or event.widget is self:
            self._closed = True
            if self._filter_job is not None:
                try:
                    self.after_cancel(self._filter_job)
                except tk.TclError:
                    pass
            self.session.close()


def prompt_import_options(parent: tk.Misc, title: str) -> ImportOptions | None:
    """Ask how to keep the clips being imported; ``None`` when cancelled (4.12: Copy, Import as and Tags)."""

    dialog = tk.Toplevel(parent)
    dialog.title(title)
    dialog.transient(parent.winfo_toplevel())
    categories = [c for c in SOURCE_CATEGORIES if c != "stablenew_generated"]
    category_var = tk.StringVar(dialog, value=_label_for(categories[-1]))
    tags_var = tk.StringVar(dialog)
    copy_var = tk.BooleanVar(dialog, value=False)
    result: list[ImportOptions] = []
    body = ttk.Frame(dialog, padding=10)
    body.grid(row=0, column=0, sticky="nsew")
    body.columnconfigure(1, weight=1)
    ttk.Label(body, text="Import as").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=(0, 6))
    ttk.Combobox(
        body, state="readonly", width=22, textvariable=category_var,
        values=[_label_for(c) for c in categories],
    ).grid(row=0, column=1, sticky="w", pady=(0, 6))  # fmt: skip
    ttk.Label(body, text="Tags").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=(0, 6))
    ttk.Entry(body, textvariable=tags_var, width=30).grid(row=1, column=1, sticky="ew", pady=(0, 6))
    ttk.Checkbutton(
        body, text="Copy into the library folder (otherwise the file stays where it is)", variable=copy_var
    ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 6))  # fmt: skip

    def accept() -> None:
        shown = category_var.get()
        category = next((c for c in categories if _label_for(c) == shown), "other")
        result.append(
            ImportOptions(
                copy_into_library=bool(copy_var.get()),
                source_category=category,
                tags=tags_var.get(),
            )
        )
        dialog.destroy()

    buttons = ttk.Frame(body)
    buttons.grid(row=3, column=0, columnspan=2, sticky="e")
    ttk.Button(buttons, text="Import", command=accept).grid(row=0, column=0, padx=(0, 6))
    ttk.Button(buttons, text="Cancel", command=dialog.destroy).grid(row=0, column=1)
    dialog.bind("<Escape>", lambda _e: dialog.destroy())
    dialog.bind("<Return>", lambda _e: accept())
    dialog.grab_set()
    dialog.wait_window()
    return result[0] if result else None


def prompt_add_details(parent: tk.Misc, default_label: str) -> Mapping[str, Any] | None:
    """Ask for the operator-judged facts about a generated clip; ``None`` when cancelled."""

    dialog = tk.Toplevel(parent)
    dialog.title("Add to Motion Library")
    dialog.transient(parent.winfo_toplevel())
    label_var = tk.StringVar(dialog, value=default_label)
    achieved_var = tk.StringVar(dialog, value="Not judged")
    good_var = tk.BooleanVar(dialog, value=True)
    copy_var = tk.BooleanVar(dialog, value=False)
    result: dict[str, Any] = {}
    body = ttk.Frame(dialog, padding=10)
    body.grid(row=0, column=0, sticky="nsew")
    body.columnconfigure(1, weight=1)
    ttk.Label(body, text="Motion label").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=(0, 6))
    ttk.Entry(body, textvariable=label_var, width=36).grid(
        row=0, column=1, sticky="ew", pady=(0, 6)
    )
    ttk.Label(body, text="Requested motion achieved").grid(
        row=1, column=0, sticky="w", padx=(0, 6), pady=(0, 6)
    )
    ttk.Combobox(
        body,
        state="readonly",
        textvariable=achieved_var,
        values=["Not judged", "Yes", "No"],
        width=14,
    ).grid(row=1, column=1, sticky="w", pady=(0, 6))
    ttk.Checkbutton(body, text="Good for motion driving", variable=good_var).grid(
        row=2, column=0, columnspan=2, sticky="w"
    )
    ttk.Checkbutton(body, text="Copy the clip into the library folder", variable=copy_var).grid(
        row=3, column=0, columnspan=2, sticky="w", pady=(0, 6)
    )
    ttk.Label(body, text="Known artifacts").grid(row=4, column=0, sticky="nw", padx=(0, 6))
    artifacts = tk.Text(body, height=2, width=36, wrap="word")
    artifacts.grid(row=4, column=1, sticky="ew", pady=(0, 6))
    ttk.Label(body, text="Reuse conditions").grid(row=5, column=0, sticky="nw", padx=(0, 6))
    reuse = tk.Text(body, height=2, width=36, wrap="word")
    reuse.grid(row=5, column=1, sticky="ew", pady=(0, 6))

    def accept() -> None:
        judged = achieved_var.get()
        result.update(
            motion_label=label_var.get().strip(),
            motion_achieved=True if judged == "Yes" else False if judged == "No" else None,
            good_for_motion=bool(good_var.get()),
            mode=LOCATOR_MANAGED if copy_var.get() else LOCATOR_LINKED,
            known_artifacts=artifacts.get("1.0", "end").strip(),
            reuse_conditions=reuse.get("1.0", "end").strip(),
        )
        dialog.destroy()

    buttons = ttk.Frame(body)
    buttons.grid(row=6, column=0, columnspan=2, sticky="e")
    ttk.Button(buttons, text="Add", command=accept).grid(row=0, column=0, padx=(0, 6))
    ttk.Button(buttons, text="Cancel", command=dialog.destroy).grid(row=0, column=1)
    dialog.bind("<Escape>", lambda _e: dialog.destroy())
    dialog.grab_set()
    dialog.wait_window()
    return dict(result) if result else None


__all__ = [
    "DESCRIBE_FIELDS",
    "ImportOptions",
    "WorkflowMotionLibraryPanel",
    "prompt_add_details",
    "prompt_import_options",
    "subject_line",
    "summary_line",
]
