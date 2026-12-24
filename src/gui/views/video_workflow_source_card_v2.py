"""The Source card of the Video Workflow tab (VIDEO-UX, VUX-3).

``docs/work_packages/VIDEO-UX_video_workflow_redesign.md`` section 4.4.  One card owns the picture a job starts from:
every way in (Change…, Latest output, a Make Video hand-over from Review, History or the Pipeline preview, a clip
hand-over, Continue a clip, Re-run with tweaks, a Storyboard and the saved form) writes it, and its badge says what
the one Queue will send, from the same precedence Queue follows (:func:`source_badge` over ``queue_route``).

The card shows the picture, where it came from and the size the engine runs it at; **Show crop** shows the prepared
(cover-cropped) copy the job builder freezes, the one the readiness details compute.  The **One image | Several
images** switch (D2) replaces the old "Multiple images" strip: the image list lives under it.  Start & end image shows
both pictures with Swap; Continue a clip shows the clip, its frame scrubber and the note that the result joins the
clip's Storyboard.

Presentation only: the pure helpers read a path header and a workflow's declared source preparation, nothing else;
the widgets attach to ``tab`` under the attribute names the tab always used.
"""

from __future__ import annotations

import base64
import tkinter as tk
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tkinter import ttk
from typing import Any, Final

from src.generation_profiles.characters import (
    Character,
    CharacterShelf,
    hidden_in_sfw,
    start_picture,
)
from src.generation_profiles.store import ProfileStoreError
from src.gui.tooltip import attach_tooltip
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import pooled_spawn
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.views.video_workflow_batch_panel_v2 import WorkflowBatchPanel, thumbnail_pngs
from src.gui.views.video_workflow_continue_v2 import ContinueClipPanel
from src.gui.views.video_workflow_run_summary_v2 import (
    ROUTE_BATCH,
    ROUTE_CONTINUE,
    ROUTE_SEQUENCE,
)
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.video.workflow_source_preparation import discarded_fraction, resolve_declared_target
from src.video.workflow_tasks import TASK_ANIMATE, TASK_BATCH, TASK_BETWEEN, TASK_FOLLOW_CLIP
from src.video.workflow_warnings import image_size

#: The Make options where the Several images switch applies (4.3): Prompt-only (and its saved "batch" id) and
#: Follow a driving video, where the batch service gives every image the same driver.
SEVERAL_IMAGES_TASKS: Final[frozenset[str]] = frozenset(
    {TASK_ANIMATE, TASK_BATCH, TASK_FOLLOW_CLIP}
)
ONE_IMAGE_LABEL: Final = "One image"
SEVERAL_IMAGES_LABEL: Final = "Several images"
SHOW_CROP_LABEL: Final = "Show crop"
HIDE_CROP_LABEL: Final = "Hide crop"
LEAVE_CONTINUE_TITLE: Final = "Leave Continue a clip?"
LEAVE_CONTINUE_QUESTION: Final = "Start a prompt-only clip from this picture instead?"
#: The Source card's picture and the end picture: a thumbnail beside two rows, so the card stays compact (4.4).
THUMB_EDGE: Final = 52
#: Below this share cut away the size line says "no crop" (rounding of a declared size, not a visible cut).
_NO_CROP_FRACTION: Final = 0.005


@dataclass(frozen=True)
class SourceBadge:
    """What Queue will send, in words; ``ok`` is False while Queue would refuse or send nothing."""

    text: str
    ok: bool

    @property
    def line(self) -> str:
        return f"{'✔' if self.ok else '⚠'} {self.text}"


def source_badge(
    route: str,
    *,
    task_id: str,
    source_path: str,
    source_found: bool,
    image_count: int = 0,
    end_path: str = "",
    end_found: bool = False,
    clip_open: bool = False,
    clip_takes_storyboard: bool = True,
    continue_frame: int | None = None,
) -> SourceBadge:
    """The badge for the route the one Queue takes (``queue_route``: continue > sequence > image list > image)."""

    if route == ROUTE_CONTINUE:
        if not clip_open or not source_path:
            return SourceBadge(
                "No clip yet: choose Continue this clip in Recent outputs or Job History.", False
            )
        if not clip_takes_storyboard:
            return SourceBadge(
                "This clip cannot be continued: use Continue as prompt-only motion.", False
            )
        if continue_frame is None:
            return SourceBadge("The last frame of this clip will run", True)
        return SourceBadge(f"Frame {continue_frame + 1} of this clip will run", True)
    if route == ROUTE_BATCH:
        if image_count <= 0:
            return SourceBadge("No images yet: add some, each one makes its own clip.", False)
        if image_count == 1:
            return SourceBadge("This 1 image will run, one clip", True)
        return SourceBadge(f"These {image_count} images will run, one clip each", True)
    if not source_path:
        return SourceBadge("No image yet: choose the picture to start from.", False)
    if not source_found:
        return SourceBadge("This picture was not found: choose another.", False)
    if task_id == TASK_BETWEEN:
        if not end_path:
            return SourceBadge("No end image yet: choose the picture to end on.", False)
        if not end_found:
            return SourceBadge("The end image was not found: choose another.", False)
        return SourceBadge("Start and end will run", True)
    if route == ROUTE_SEQUENCE:
        return SourceBadge("This image will run as shot 1", True)
    return SourceBadge("This image will run", True)


def run_target_size(policy: Any, size: tuple[int, int] | None) -> tuple[int, int] | None:
    """The size a clip from a source of ``size`` is made at, or ``None`` when it cannot be told."""

    if size is None or not isinstance(policy, Mapping) or not policy:
        return size
    try:
        target = resolve_declared_target(policy, *size)[1]
    except (KeyError, TypeError, ValueError):
        return None
    return int(target["width"]), int(target["height"])


def run_size_line(policy: Any, size: tuple[int, int] | None) -> str:
    """ "Runs as 624×832, no crop" for a source of ``size`` under a workflow's declared source preparation."""

    if size is None:
        return ""
    if not isinstance(policy, Mapping) or not policy:
        return "Runs as it is: this engine does not resize the picture."
    try:
        target = resolve_declared_target(policy, *size)[1]
    except (KeyError, TypeError, ValueError):
        return ""
    width, height = int(target["width"]), int(target["height"])
    cut = discarded_fraction(size, (width, height))
    crop = "no crop" if cut < _NO_CROP_FRACTION else f"crops {cut:.0%}"
    return f"Runs as {width}×{height}, {crop}"


def source_detail_line(path: str, size: tuple[int, int] | None, origin: str) -> str:
    """ "portrait_017.png · 832×1216 · from Review": the name, the size and where it came from."""

    if not path:
        return ""
    parts = [Path(path).name or path]
    if size is not None:
        parts.append(f"{size[0]}×{size[1]}")
    if origin:
        parts.append(origin)
    return " · ".join(parts)


def picture_size(path: str) -> tuple[int, int] | None:
    """The picture's displayed size from its header (EXIF rotation applied), or ``None``."""

    return image_size(path) if path else None


# ---------------------------------------------------------------- the thumbnail


class SourceThumbnail(ttk.Label):
    """A small picture of one file, decoded on a ``ThreadRegistry`` worker and drawn on the Tk thread.

    It draws only while ``shown_var`` (the tab's Show media) is on and ``allowed(path)`` (Show media and the
    application content policy) agrees; otherwise it says why nothing is drawn.  A newer path supersedes a decode
    still running."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        shown_var: tk.BooleanVar,
        allowed: Callable[[str], bool],
        placeholder: str,
        runner: BackgroundWorkRunner | None = None,
    ) -> None:
        super().__init__(master, text=placeholder, style="Muted.TLabel", anchor="center", width=10)
        self.shown_var = shown_var
        self._allowed = allowed
        self._placeholder = placeholder
        self._runner = runner
        self._token = 0
        self._key: tuple[str, bool] | None = None
        self._photo: tk.PhotoImage | None = None
        self._closed = False
        self.path = ""
        self.bind("<Destroy>", self._on_destroy, add="+")

    @property
    def shown(self) -> bool:
        """Whether a picture is drawn now."""

        return self._photo is not None

    def set_path(self, path: str) -> None:
        self.path = str(path or "")
        self.refresh()

    def refresh(self) -> None:
        """Draw ``path`` again under the current Show media and content rule (a no-op when neither changed)."""

        allowed = bool(self.path) and bool(self.shown_var.get()) and self._allowed(self.path)
        key = (self.path, allowed)
        if key == self._key:
            return
        self._key = key
        self._token += 1
        token = self._token
        self._draw(None)
        if not self.path:
            self.configure(text=self._placeholder)
            return
        if not allowed:
            self.configure(text="Media hidden")
            return
        self.configure(text="…")
        path = self.path
        self._work_runner().start(
            f"VideoSource-Thumb-{id(self)}",
            lambda: WorkOutcome(value=thumbnail_pngs([path], edge=THUMB_EDGE)),
            lambda outcome: self._finish(token, outcome),
        )

    def _finish(self, token: int, outcome: WorkOutcome) -> None:
        if self._closed or token != self._token:
            return
        try:
            if not self.winfo_exists():
                return
            pngs = outcome.value if isinstance(outcome.value, tuple) else ()
            photo = photo_from_png(pngs[0] if pngs else None, master=self)
            self._draw(photo)
            if photo is None:
                self.configure(text="Cannot show")
        except tk.TclError:
            pass  # the card is going away

    def _draw(self, photo: tk.PhotoImage | None) -> None:
        self._photo = photo  # a PhotoImage with no Python reference is garbage collected
        if photo is None:
            self.configure(image="")
        else:
            self.configure(image=photo, text="")

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            dispatcher = tk_dispatcher_for(self)
            self._runner = BackgroundWorkRunner(
                spawn=pooled_spawn(
                    "Decode the Video Workflow source thumbnail without blocking Tk"
                ),
                dispatch=dispatcher.invoke,
            )
        return self._runner

    def _on_destroy(self, event: Any = None) -> None:
        if event is None or event.widget is self:
            self._closed = True


# ---------------------------------------------------------------- the card


def fill_character_menu(tab: Any, menu: tk.Menu, shelf: CharacterShelf | None = None) -> None:
    """The characters with a start picture; the ones SFW mode hides are left out."""

    menu.delete(0, "end")
    shelf = shelf or CharacterShelf()

    def use(character: Character) -> None:
        path = shelf.start_picture_path(character)
        if path is None:
            tab.status_var.set(f"{character.name}'s start picture is missing or has changed.")
            return
        tab._write_source(str(path), origin=f"{character.name}'s start picture")

    try:
        found = shelf.list_latest()
    except (ProfileStoreError, OSError):
        found = []
    offered = False
    for character in found:
        if start_picture(character) and not hidden_in_sfw(character, tab._content_mode()):
            menu.add_command(label=character.name, command=partial(use, character))
            offered = True
    if not offered:
        menu.add_command(label="No character has a reference picture yet", state="disabled")


def build_source_card(tab: Any, card: tk.Misc) -> None:
    """The one Source card: badge, picture, size, Show crop, the ways in, the switch, the list, Continue and the end
    image.  Every widget lands on ``tab`` under the attribute it always had (``source_image_entry``,
    ``use_latest_output_button``, ``batch_panel``, ``continue_panel``, ``end_image_frame``, ``source_preview``)."""

    card.columnconfigure(0, weight=1)
    top = ttk.Frame(card, style="Panel.TFrame")
    top.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 4))
    top.columnconfigure(0, weight=1)
    tab.source_badge_label = ttk.Label(
        top, textvariable=tab.source_badge_var, style="Dark.TLabel", justify="left"
    )
    tab.source_badge_label.grid(row=0, column=0, sticky="ew")
    bind_wraplength(tab.source_badge_label)
    # D2: One image | Several images, on the badge's row.  Several images lists pictures that each make a clip.
    switch = ttk.Frame(top, style="Panel.TFrame")
    switch.grid(row=0, column=1, sticky="e", padx=(8, 0))
    tab.source_mode_switch = switch
    tab.one_image_radio = ttk.Radiobutton(
        switch,
        text=ONE_IMAGE_LABEL,
        value=False,
        variable=tab.several_images_var,
        command=tab._on_source_mode_chosen,
        style="Dark.TRadiobutton",
    )
    tab.one_image_radio.pack(side="left")
    tab.several_images_radio = ttk.Radiobutton(
        switch,
        text=SEVERAL_IMAGES_LABEL,
        value=True,
        variable=tab.several_images_var,
        command=tab._on_source_mode_chosen,
        style="Dark.TRadiobutton",
    )
    tab.several_images_radio.pack(side="left", padx=(12, 0))

    one = ttk.Frame(card, style="Panel.TFrame")
    one.grid(row=1, column=0, columnspan=4, sticky="ew")
    one.columnconfigure(1, weight=1)
    tab.source_one_frame = one
    # The exact picture that runs, as a thumbnail that obeys Show media and the content policy.
    tab.source_preview = SourceThumbnail(
        one, shown_var=tab.show_media_var, allowed=tab._thumbnail_allowed, placeholder="No picture"
    )
    tab.source_preview.grid(row=0, column=0, rowspan=2, sticky="nw", padx=(0, 10))
    # Row 0: name · size · where it came from · the size it runs at, and Show crop.
    facts = ttk.Frame(one, style="Panel.TFrame")
    facts.grid(row=0, column=1, sticky="ew")
    facts.columnconfigure(1, weight=1)
    detail = ttk.Label(facts, textvariable=tab.source_detail_var, style="Dark.TLabel")
    detail.grid(row=0, column=0, sticky="w")
    tab.source_size_label = ttk.Label(facts, textvariable=tab.source_size_var, style="Muted.TLabel")
    tab.source_size_label.grid(row=0, column=1, sticky="w", padx=(10, 0))
    tab.show_crop_button = ttk.Button(
        facts, text=SHOW_CROP_LABEL, style="Dark.TButton", command=tab._toggle_show_crop
    )
    tab.show_crop_button.grid(row=0, column=2, sticky="e", padx=(6, 0))
    attach_tooltip(
        tab.show_crop_button,
        "Show the prepared copy the engine is given: the picture cut and scaled to the size it runs at.",
    )
    # Row 1: the ways in.  The file field takes a typed or pasted path (read-only while continuing a clip).
    ways = ttk.Frame(one, style="Panel.TFrame")
    ways.grid(row=1, column=1, sticky="ew", pady=(2, 0))
    ways.columnconfigure(4, weight=1)
    tab.change_source_button = ttk.Button(
        ways, text="Change…", style="Dark.TButton", command=tab._on_browse_source
    )
    tab.change_source_button.grid(row=0, column=0, sticky="w")
    tab.use_latest_output_button = ttk.Button(
        ways, text="Latest output", style="Dark.TButton", command=tab._on_use_latest_output
    )
    tab.use_latest_output_button.grid(row=0, column=1, sticky="w", padx=(6, 0))
    tab.use_latest_output_tooltip = attach_tooltip(
        tab.use_latest_output_button,
        "Load the newest compatible image output into this workflow tab. This prepares the source input only; it does not queue the workflow yet.",
    )
    tab.source_history_button = ttk.Button(
        ways, text="From History…", style="Dark.TButton", command=tab._on_source_from_history
    )
    tab.source_history_button.grid(row=0, column=2, sticky="w", padx=(6, 0))
    attach_tooltip(
        tab.source_history_button,
        "Open Job History: Make Video on a finished job sends its picture here. Nothing is queued.",
    )
    # REFPACK-MOTION-LIB: a character's start picture (the first of its reference pictures).
    tab.source_character_button = ttk.Menubutton(ways, text="Character…")
    tab.source_character_menu = tk.Menu(tab.source_character_button, tearoff=False)
    tab.source_character_menu.configure(
        postcommand=lambda: fill_character_menu(tab, tab.source_character_menu)
    )
    tab.source_character_button.configure(menu=tab.source_character_menu)
    tab.source_character_button.grid(row=0, column=3, sticky="w", padx=(6, 0))
    attach_tooltip(
        tab.source_character_button,
        "Start from a character's start picture. It is the first of the character's reference pictures; change it under "
        "Character Training, Edit. Nothing is queued.",
    )
    tab.source_image_entry = ttk.Entry(
        ways, textvariable=tab.source_image_var, style="Dark.TEntry", width=18
    )
    tab.source_image_entry.grid(row=0, column=4, sticky="ew", padx=(8, 0))
    attach_tooltip(
        tab.source_image_entry, "The picture's file. Type or paste a path to use another one."
    )
    # VID-FRAME: a crop above the engine's limit shows its warning here, beside the picture it is about.
    tab.source_crop_warning_label = ttk.Label(
        one, textvariable=tab.source_crop_warning_var, style="Muted.TLabel", justify="left"
    )
    tab.source_crop_warning_label.grid(row=2, column=1, sticky="ew", pady=(2, 0))
    bind_wraplength(tab.source_crop_warning_label)
    tab.source_crop_warning_label.grid_remove()
    # VIDEO-TRAPS: while Continue is active the clip's chosen frame is the source; say so beside the entry.
    tab.source_hint_label = ttk.Label(
        one,
        text="Continue a clip uses the clip's chosen frame. Change… or Latest output asks before leaving Continue.",
        style="Muted.TLabel",
        justify="left",
    )
    tab.source_hint_label.grid(row=3, column=1, sticky="ew", pady=(2, 0))
    bind_wraplength(tab.source_hint_label)
    tab.source_hint_label.grid_remove()

    # Show crop: the prepared copy the readiness details computed for this picture and engine.
    crop = ttk.Frame(one, style="Panel.TFrame")
    crop.grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
    crop.grid_remove()
    tab.source_crop_frame = crop
    tab.source_crop_image = ttk.Label(crop, style="Dark.TLabel")
    tab.source_crop_image.grid(row=0, column=0, sticky="w")
    tab.source_crop_caption_var = tk.StringVar(master=crop, value="")
    ttk.Label(
        crop, textvariable=tab.source_crop_caption_var, style="Muted.TLabel", justify="left"
    ).grid(row=1, column=0, sticky="w", pady=(2, 0))
    tab._source_crop_photo = None

    build_end_image_row(tab, card, row=2)

    # PR-VID-BATCH-200: the image list; the one Queue queues it.
    tab.batch_panel = WorkflowBatchPanel(
        card,
        details_parent=card,
        session=tab._batch_session,
        read_form=tab._read_batch_form,
        action_parent=tab._action_bar,
        show_actions=False,
        on_queued=tab._on_batch_queued,
        on_mode_change=tab._on_batch_mode_change,
        on_status=tab.status_var.set,
        on_refresh=tab._refresh_queue_gate,
        media_allowed=tab._thumbnail_allowed,
    )
    tab.batch_panel.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(6, 0))
    tab.batch_panel.grid_remove()
    tab.batch_panel.place_details(row=5, column=0, columnspan=4, sticky="ew", pady=(6, 0))
    build_continue_rows(tab, card, row=6)


def build_continue_rows(tab: Any, parent: tk.Misc, *, row: int) -> None:
    """V1-6: the clip, the frame to continue from and the fallbacks, for the "Continue a clip" task only."""

    panel = ContinueClipPanel(
        parent,
        on_frame=tab._on_continue_frame,
        on_prompt_only=tab._continue_as_prompt_only,
        on_end_picture=tab._continue_to_picture,
    )
    panel.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(6, 0))
    panel.grid_remove()
    tab.continue_panel = panel


def build_end_image_row(tab: Any, parent: tk.Misc, *, row: int) -> None:
    """V1 end frame (Start & end image only): start → end with a preview of the end picture, Swap and Change end…."""

    frame = ttk.Frame(parent, style="Panel.TFrame")
    frame.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(6, 0))
    frame.columnconfigure(2, weight=1)
    frame.grid_remove()
    tab.end_image_frame = frame
    ttk.Label(frame, text="→", style="Dark.TLabel").grid(row=0, column=0, rowspan=2, padx=(0, 8))
    tab.end_preview = SourceThumbnail(
        frame,
        shown_var=tab.show_media_var,
        allowed=tab._thumbnail_allowed,
        placeholder="No end picture",
    )
    tab.end_preview.grid(row=0, column=1, rowspan=2, sticky="nw", padx=(0, 10))
    entry_row = ttk.Frame(frame, style="Panel.TFrame")
    entry_row.grid(row=0, column=2, sticky="new")
    entry_row.columnconfigure(1, weight=1)
    label = ttk.Label(entry_row, text="End image", style="Dark.TLabel")
    label.grid(row=0, column=0, sticky="w", padx=(0, 6))
    entry = ttk.Entry(entry_row, textvariable=tab.end_anchor_var, style="Dark.TEntry", width=30)
    entry.grid(row=0, column=1, sticky="ew")
    tab.end_image_entry = entry
    tab._attach_setting_help("end_anchor", "video.workflow.end_anchor", label, entry)
    buttons = ttk.Frame(frame, style="Panel.TFrame")
    buttons.grid(row=1, column=2, sticky="nw", pady=(6, 0))
    tab.change_end_button = ttk.Button(
        buttons, text="Change end…", style="Dark.TButton", command=tab._on_browse_end_anchor
    )
    tab.change_end_button.pack(side="left")
    tab.swap_images_button = ttk.Button(
        buttons, text="Swap", style="Dark.TButton", command=tab._swap_start_and_end
    )
    tab.swap_images_button.pack(side="left", padx=(6, 0))
    attach_tooltip(tab.swap_images_button, "Make the end picture the start and the start the end.")
    tab.end_detail_var = tk.StringVar(master=frame, value="")
    end_detail = ttk.Label(
        frame, textvariable=tab.end_detail_var, style="Muted.TLabel", justify="left"
    )
    end_detail.grid(row=2, column=1, columnspan=2, sticky="ew", pady=(2, 0))
    bind_wraplength(end_detail)


def photo_from_png(png: bytes | None, *, master: tk.Misc | None = None) -> tk.PhotoImage | None:
    if not png:
        return None
    try:
        return tk.PhotoImage(master=master, data=base64.b64encode(png).decode("ascii"))
    except tk.TclError:
        return None


__all__ = [
    "HIDE_CROP_LABEL",
    "LEAVE_CONTINUE_QUESTION",
    "LEAVE_CONTINUE_TITLE",
    "ONE_IMAGE_LABEL",
    "SEVERAL_IMAGES_LABEL",
    "SEVERAL_IMAGES_TASKS",
    "SHOW_CROP_LABEL",
    "THUMB_EDGE",
    "SourceBadge",
    "SourceThumbnail",
    "build_continue_rows",
    "build_end_image_row",
    "build_source_card",
    "picture_size",
    "photo_from_png",
    "run_size_line",
    "run_target_size",
    "source_badge",
    "source_detail_line",
]
