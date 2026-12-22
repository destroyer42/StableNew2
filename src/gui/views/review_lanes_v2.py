"""REVIEW-LANES on the Review tab (design 6.1, 6.2): the lane filter, the lane view, Lane ▾ and the reasons after Discard.

* **Lane filter** above the images: every lane with its count from the lane index (``review_lanes``, a projection of
  the evidence), and Finished. Choosing a lane opens the lane view; "All lanes" closes it.
* **Lane view**: the lane's items with Show in Review, Move to ▾ and Mark done, plus the desk-only buttons: Open in
  Reprocess (Rework items on the desk), Open in Storyboard (``StoryboardSubmissionService.create_from_clip``, then
  done) and Harvest Motion… (the existing window; a saved window makes the item done).
* **Lane ▾** beside Retain keeps the image into a chosen lane; plain Retain goes to the default lane.
* **Hold in ▾** beside Hold puts an image that stays undecided into a chosen lane; plain Hold uses Later.
* **Why?** after Discard: the Delete reasons as chips, plus Other with a note; it can be dismissed.

Every decision is a disposition row through the one writer (``save_disposition``). Nothing here queues anything and
no file is rewritten. Blocking reads and writes run on the tab's worker; results come back on the Tk thread.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tkinter import ttk
from typing import Any

from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.edit_work_runner import EditWorkRunner
from src.gui.view_contracts.review_workspace_contract import NOT_DECIDED, ReviewItem
from src.gui.widgets.flow_row_v2 import FlowRow
from src.review.review_desk_lanes import (
    HARVEST_LANE,
    MAX_LISTED,
    STORYBOARD_LANE,
    DeskLaneItem,
    DeskLanes,
    LanesSeen,
    action_label,
    keep_metadata,
    listed_lanes,
    offered_lanes,
    offered_reasons,
    read_desk_lanes,
    read_desk_lanes_if_changed,
    save_lane_move,
)
from src.review.review_evidence import DISPOSITION_HOLD, REVIEW_LANE
from src.review.review_lanes import STARTED
from src.review.review_lists import (
    ALBUM_ACTION,
    CLIP,
    DELETE,
    DONE_LANE,
    IMAGE,
    INBOX_LANE,
    REWORK_LANE,
    ReviewLists,
    default_lists,
    load_review_lists,
)

ALL_LANES = "All lanes"
OTHER_REASON = "other"
_REFRESH_DELAY_MS = 1500
_STATE_TEXT = {STARTED: "started", "waiting": "waiting", "done": "done"}


@dataclass(frozen=True)
class LanePorts:
    """What the lane tools need from the Review tab (all read on the Tk thread)."""

    records_path: Callable[[], Path | None]
    writer: Callable[[], Any]
    batch_of_job: Callable[[], Any]
    load_images: Callable[[list[Path], str], int]
    say: Callable[[str], None]
    main_window: Callable[[], Any]
    repository: Callable[[], Any]
    storyboards: Callable[[], Any]


@dataclass(frozen=True)
class LaneChoice:
    lane: str
    action: str = ""
    album: str = ""


def storyboards_of(app_controller: Any) -> Any:
    """The Storyboard service of the Video Workflow controller (as the Storyboard tab reaches it)."""

    getter = getattr(app_controller, "get_video_workflow_controller", None)
    if not callable(getter):
        raise RuntimeError("the video workflow controller is not available")
    return getter().storyboards


class ReasonRow(ttk.Frame):
    """ "Why?" after Discard: optional chips for the discarded image(s); Save adds them, × dismisses."""

    def __init__(
        self, master: tk.Misc, *, on_save: Callable[[list[str], list[str], str], None]
    ) -> None:
        super().__init__(master, style="Panel.TFrame")
        self._on_save = on_save
        self.targets: list[str] = []
        self.vars: dict[str, tk.BooleanVar] = {}
        self.note_var = tk.StringVar()
        self.title_var = tk.StringVar()
        ttk.Label(self, textvariable=self.title_var, style="Dark.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.chips = FlowRow(self, style="Panel.TFrame", gap=4)
        self.chips.grid(row=1, column=0, sticky="ew")
        self.columnconfigure(0, weight=1)
        self.note_entry = ttk.Entry(self, textvariable=self.note_var, width=48)
        actions = ttk.Frame(self, style="Panel.TFrame")
        actions.grid(row=3, column=0, sticky="w", pady=(4, 0))
        self.save_button = ttk.Button(
            actions, text="Save reasons", style="Dark.TButton", command=self.save
        )
        self.save_button.pack(side="left")
        attach_tooltip(
            self.save_button,
            "Adds the reasons to the discard (Learning reads them). The file stays in the archive; nothing else "
            "changes.",
        )
        self.dismiss_button = ttk.Button(
            actions, text="×", style="Dark.TButton", width=3, command=self.dismiss
        )
        self.dismiss_button.pack(side="left", padx=(4, 0))

    def show(self, keys: Sequence[str], title: str, lists: ReviewLists, media: str) -> None:
        self.targets = list(keys)
        self.title_var.set(f"{title} discarded. Why? (optional)")
        self.chips.destroy()
        self.chips = FlowRow(self, style="Panel.TFrame", gap=4)
        self.chips.grid(row=1, column=0, sticky="ew")
        self.vars = {}
        self.note_var.set("")
        self.note_entry.grid_remove()
        for reason in offered_reasons(lists, verdict=DELETE, media=media):
            var = tk.BooleanVar(value=False)
            self.vars[reason.id] = var
            self.chips.add(
                ttk.Checkbutton(
                    self.chips,
                    text=reason.label,
                    variable=var,
                    command=self._sync_note,
                    style="Toolbutton",
                )
            )
        self.grid()

    def _sync_note(self) -> None:
        other = self.vars.get(OTHER_REASON)
        if other is not None and other.get():
            self.note_entry.grid(row=2, column=0, sticky="w", pady=(4, 0))
        else:
            self.note_entry.grid_remove()

    def chosen(self) -> list[str]:
        return [reason for reason, var in self.vars.items() if var.get()]

    def save(self) -> None:
        reasons = self.chosen()
        if not reasons:
            self.dismiss()
            return
        note = self.note_var.get() if OTHER_REASON in reasons else ""
        targets = self.targets
        self.dismiss()
        self._on_save(targets, reasons, note)

    def dismiss(self) -> None:
        self.targets = []
        self.grid_remove()

    @property
    def shown(self) -> bool:
        return bool(self.winfo_manager())


class ReviewLaneTools:
    """The lane controls of one Review tab; composed by ``ReviewTabFrame`` (which stays the decision owner)."""

    def __init__(
        self,
        frame: tk.Misc,
        *,
        header: ttk.Frame,
        row: int,
        runner: EditWorkRunner,
        ports: LanePorts,
    ) -> None:
        self._frame = frame
        self._runner = runner
        self._ports = ports
        self.lists: ReviewLists = default_lists()
        self.lanes = DeskLanes(available=False)
        self._choices: list[str] = [""]
        self._refresh_id: str | None = None
        self._reads = 0
        self._seen: LanesSeen | None = None  # what the lanes now shown were read from (Tk thread)
        self._shown = False
        self.lane_var = tk.StringVar(value=ALL_LANES)
        self.lane_status_var = tk.StringVar(value="")
        self.reason_row: ReasonRow | None = None
        self._build_bar(header, row)
        self._build_panel(header, row + 1)

    # -- layout ------------------------------------------------------------------------------------------------------

    def _build_bar(self, header: ttk.Frame, row: int) -> None:
        bar = ttk.Frame(header, style="Panel.TFrame")
        bar.grid(row=row, column=0, columnspan=7, sticky="ew", pady=(6, 0))
        ttk.Label(bar, text="Lane", style="Dark.TLabel").pack(side="left", padx=(0, 4))
        self.lane_box = ttk.Combobox(
            bar,
            textvariable=self.lane_var,
            values=[ALL_LANES],
            state="readonly",
            style="Dark.TCombobox",
            width=22,
        )
        self.lane_box.pack(side="left")
        self.lane_box.bind("<<ComboboxSelected>>", lambda _e: self._on_lane_chosen())
        attach_tooltip(
            self.lane_box,
            "Where kept work waits: each lane with how many items are not finished, from your decisions here "
            "and on the phone. Choose one to list its items and the actions for them.",
        )
        self.lists_button = ttk.Button(
            bar, text="Lists…", style="Dark.TButton", command=self.open_lists_window
        )
        self.lists_button.pack(side="left", padx=(6, 0))
        attach_tooltip(
            self.lists_button, "Edit the Delete and Keep reasons, the lanes and the albums."
        )
        ttk.Label(bar, textvariable=self.lane_status_var, style="Dark.TLabel").pack(
            side="left", padx=(10, 0)
        )

    def _build_panel(self, header: ttk.Frame, row: int) -> None:
        panel = ttk.LabelFrame(header, text="Lane", style="Dark.TLabelframe", padding=6)
        panel.grid(row=row, column=0, columnspan=7, sticky="ew", pady=(6, 0))
        panel.columnconfigure(0, weight=1)
        self.panel = panel
        self.items_tree = ttk.Treeview(
            panel,
            columns=("name", "state", "action", "reasons", "since"),
            show="headings",
            selectmode="extended",
            height=6,
        )
        for column, heading, width in (
            ("name", "Item", 260),
            ("state", "State", 80),
            ("action", "Action", 110),
            ("reasons", "Reasons", 160),
            ("since", "Since", 150),
        ):
            self.items_tree.heading(column, text=heading)
            self.items_tree.column(column, width=width, stretch=column == "name")
        self.items_tree.grid(row=0, column=0, sticky="ew")
        self.items_tree.bind("<<TreeviewSelect>>", lambda _e: self._sync_buttons())
        scroll = ttk.Scrollbar(panel, orient="vertical", command=self.items_tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.items_tree.configure(yscrollcommand=scroll.set)
        actions = FlowRow(panel, style="Panel.TFrame", gap=6)
        actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.actions = actions
        self.show_button = ttk.Button(
            actions, text="Show in Review", style="Dark.TButton", command=self.show_in_review
        )
        self.reprocess_button = ttk.Button(
            actions, text="Open in Reprocess", style="Dark.TButton", command=self.open_in_reprocess
        )
        self.storyboard_button = ttk.Button(
            actions,
            text="Open in Storyboard",
            style="Dark.TButton",
            command=self.open_in_storyboard,
        )
        self.harvest_button = ttk.Button(
            actions, text="Harvest Motion…", style="Dark.TButton", command=self.harvest_motion
        )
        self.move_button = ttk.Menubutton(actions, text="Move to ▾", style="Dark.TButton")
        self.move_menu = tk.Menu(self.move_button, tearoff=False, postcommand=self._fill_move_menu)
        self.move_button.configure(menu=self.move_menu)
        self.done_button = ttk.Button(
            actions, text="Mark done", style="Dark.TButton", command=self.mark_done
        )
        self.refresh_button = ttk.Button(
            actions, text="Refresh", style="Dark.TButton", command=self.refresh
        )
        for widget, tip in (
            (self.show_button, "Opens the selected images (or every listed image) in Review."),
            (
                self.reprocess_button,
                "Opens the image in Review for desk work: Edit mask (inpaint), Extend canvas or Reprocess. "
                "It counts as started once a job from it is queued.",
            ),
            (
                self.storyboard_button,
                "Makes a storyboard from the clip's job and shows it in the Storyboard tab; the item is then "
                "done. Nothing is queued.",
            ),
            (
                self.harvest_button,
                "Opens the clip in Harvest Motion. A saved motion window makes the item done.",
            ),
            (self.move_button, "Keeps the selected items in another lane (a new decision each)."),
            (self.done_button, "Moves the selected items to Finished."),
        ):
            actions.add(widget)
            attach_tooltip(widget, tip)
        actions.add(self.refresh_button)
        panel.grid_remove()

    def build_lane_button(
        self, parent: tk.Misc, on_choose: Callable[[LaneChoice], object]
    ) -> ttk.Menubutton:
        """Lane ▾ beside Retain: the image lanes, with each lane's actions or albums as a submenu."""

        button = ttk.Menubutton(parent, text="Lane ▾", style="Dark.TButton")
        menu = tk.Menu(button, tearoff=False)
        menu.configure(postcommand=lambda: self.fill_lane_menu(menu, IMAGE, on_choose))
        button.configure(menu=menu)  # filled when it is opened, from the lists as they are then
        attach_tooltip(
            button,
            "Retain into a lane: where the image goes next (Rework, Make clip, Rate, Gallery …). Plain Retain "
            "uses the default lane.",
        )
        self.lane_button, self.lane_menu = button, menu
        return button

    def build_hold_controls(
        self, parent: tk.Misc, on_hold: Callable[..., object]
    ) -> tuple[ttk.Button, ttk.Menubutton]:
        """Hold (in Later) and Hold in ▾ (the same image lanes as Lane ▾), for an image that stays undecided."""

        button = ttk.Button(parent, text="Hold (H)", style="Dark.TButton", command=on_hold)
        chooser = ttk.Menubutton(parent, text="Hold in ▾", style="Dark.TButton")
        menu = tk.Menu(chooser, tearoff=False)
        menu.configure(
            postcommand=lambda: self.fill_lane_menu(
                menu, IMAGE, lambda choice: on_hold(lane=choice)
            )
        )
        chooser.configure(menu=menu)
        attach_tooltip(
            chooser, "Hold the image undecided in the lane you choose. It still needs a decision."
        )
        self.hold_menu = menu
        return button, chooser

    def lane_metadata(
        self,
        disposition: str,
        item: ReviewItem | None,
        lane: LaneChoice | None,
        held: Mapping[str, Any] | None,
    ) -> dict[str, Any] | None:
        """The lane a decision's row names, or ``None`` to leave it to the default.

        Plain Hold uses Later (the default lane when the lists do not offer it). Plain Retain of a held image keeps
        the lane it waits in, as the phone's Keep does.
        """

        if disposition == "retain" and lane is None and held is not None:
            return {REVIEW_LANE: dict(held)}
        if disposition == DISPOSITION_HOLD and lane is None:
            offered = {found.id for found in offered_lanes(self.lists, IMAGE)}
            lane = LaneChoice(INBOX_LANE if INBOX_LANE in offered else "")
        if lane is None or item is None:
            return None
        return keep_metadata(
            self.lists, item.path, lane_id=lane.lane, action=lane.action, album_id=lane.album
        )

    def lane_label(self, lane_id: str) -> str:
        found = next((lane for lane in self.lists.lanes if lane.id == lane_id), None)
        return found.label if found is not None else lane_id

    def build_reason_row(
        self, parent: tk.Misc, on_save: Callable[[list[str], list[str], str], None]
    ) -> ReasonRow:
        row = ReasonRow(parent, on_save=on_save)
        self.reason_row = row
        return row

    # -- menus -------------------------------------------------------------------------------------------------------

    def fill_lane_menu(
        self, menu: tk.Menu, media: str, on_choose: Callable[[LaneChoice], object]
    ) -> None:
        menu.delete(0, tk.END)
        for child in list(
            menu.winfo_children()
        ):  # the last fill's submenus (Tk menus are a scarce resource)
            child.destroy()
        lists = self.lists
        default = lists.default_lane_for(media)
        for lane in offered_lanes(lists, media):
            label = f"{lane.label} (default)" if lane.id == default else lane.label
            actions = [action for action in lane.actions if action != ALBUM_ACTION]
            if lane.id == REWORK_LANE and actions:
                sub = tk.Menu(menu, tearoff=False)
                for action in actions:
                    sub.add_command(
                        label=action_label(action),
                        command=partial(on_choose, LaneChoice(lane.id, action)),
                    )
                menu.add_cascade(label=label, menu=sub)
            elif ALBUM_ACTION in lane.actions and lists.albums:
                sub = tk.Menu(menu, tearoff=False)
                sub.add_command(
                    label="No album (run album only)",
                    command=partial(on_choose, LaneChoice(lane.id)),
                )
                for album in lists.albums:
                    sub.add_command(
                        label=album.label,
                        command=partial(on_choose, LaneChoice(lane.id, ALBUM_ACTION, album.id)),
                    )
                menu.add_cascade(label=label, menu=sub)
            else:
                single = actions[0] if len(actions) == 1 else ""
                menu.add_command(
                    label=label,
                    command=partial(on_choose, LaneChoice(lane.id, single)),
                )

    def _fill_move_menu(self) -> None:
        items = self.selected_items()
        media = {item.entry.media for item in items} or {IMAGE}
        chosen = media.pop() if len(media) == 1 else IMAGE
        self.fill_lane_menu(self.move_menu, chosen, self.move_selected)

    # -- reading -----------------------------------------------------------------------------------------------------

    def refresh_soon(self) -> None:
        """Re-read the lanes once decisions settle (debounced; a decision's write runs on the worker)."""

        if self._refresh_id is not None:
            try:
                self._frame.after_cancel(self._refresh_id)
            except tk.TclError:
                pass
        try:
            self._refresh_id = self._frame.after(_REFRESH_DELAY_MS, self._refresh_due)
        except tk.TclError:
            self._refresh_id = None

    def _refresh_due(self) -> None:
        self._refresh_id = None
        self.refresh()

    def cancel(self) -> None:
        if self._refresh_id is not None:
            try:
                self._frame.after_cancel(self._refresh_id)
            except tk.TclError:
                pass
            self._refresh_id = None

    def refresh(self) -> None:
        """Read the lists and the lanes on the worker, then show them."""

        records = self._ports.records_path()
        self._reads += 1
        seen = self._seen

        def work() -> tuple[ReviewLists, DeskLanes | None, LanesSeen | None]:
            # ``None`` lanes: the evidence and the lane index are as they were, so nothing is read or shown again.
            lists = load_review_lists()
            if records is None:
                return (
                    lists,
                    DeskLanes(available=False, error="Learning evidence is not connected."),
                    None,
                )
            lanes, taken = read_desk_lanes_if_changed(records, seen)
            return lists, lanes, taken

        def failed(error: Exception) -> None:
            self.lane_status_var.set(f"Lanes could not be read: {error}")

        def read(result: tuple[ReviewLists, DeskLanes | None, LanesSeen | None]) -> None:
            lists, lanes, taken = result
            self._seen = taken
            self.show(lists, self.lanes if lanes is None else lanes)

        self._runner.submit(
            "review:lanes",
            work,
            on_result=read,
            on_error=failed,
            name="review-lanes-read",
            purpose="Read the review lists and the lane index",
        )

    def show(self, lists: ReviewLists, lanes: DeskLanes) -> None:
        if self._shown and lists == self.lists and lanes == self.lanes:
            return  # nothing changed: the filter and the lane view are not rebuilt (the lane tree can be 500 rows)
        self._shown = True
        self.lists, self.lanes = lists, lanes
        chosen = self.current_lane()
        self._choices = [""]
        values = [ALL_LANES]
        for lane in listed_lanes(lists):
            self._choices.append(lane.id)
            values.append(f"{lane.label} ({lanes.count(lane.id)})")
        self._choices.append(DONE_LANE)
        values.append(f"Finished ({len(lanes.finished)})")
        self.lane_box.configure(values=values)
        index = self._choices.index(chosen) if chosen in self._choices else 0
        self.lane_var.set(values[index])
        self.lane_status_var.set(lanes.error if not lanes.available else "")
        self._show_panel()

    def current_lane(self) -> str:
        values = list(self.lane_box.cget("values") or ())
        text = self.lane_var.get()
        if text in values:
            index = values.index(text)
            if index < len(self._choices):
                return self._choices[index]
        return ""

    def choose_lane(self, lane_id: str) -> None:
        values = list(self.lane_box.cget("values") or ())
        if lane_id in self._choices and self._choices.index(lane_id) < len(values):
            self.lane_var.set(values[self._choices.index(lane_id)])
            self._on_lane_chosen()

    def _on_lane_chosen(self) -> None:
        self._show_panel()

    def _show_panel(self) -> None:
        lane_id = self.current_lane()
        if not lane_id:
            self.panel.grid_remove()
            return
        lane = self.lists.lane(lane_id)
        label = (
            "Finished (last 7 days)" if lane_id == DONE_LANE else (lane.label if lane else lane_id)
        )
        items = self.lanes.items(lane_id)
        shown = items[:MAX_LISTED]
        more = f", newest {len(shown)} listed" if len(shown) < len(items) else ""
        self.panel.configure(text=f"{label}: {len(items)} item(s){more}")
        tree = self.items_tree
        selected = set(tree.selection())
        tree.delete(*tree.get_children())
        for item in shown:
            entry = item.entry
            tree.insert(
                "",
                "end",
                iid=entry.digest,
                values=(
                    item.name,
                    _STATE_TEXT.get(item.state, item.state)
                    + (f" · {NOT_DECIDED}" if item.entry.held else ""),
                    action_label(entry.action) if entry.action else "",
                    ", ".join(self._reason_label(reason) for reason in entry.reasons),
                    entry.since[:19].replace("T", " "),
                ),
            )
        kept = [iid for iid in selected if tree.exists(iid)]
        if kept:
            tree.selection_set(kept)
        self.actions.set_shown(self.reprocess_button, lane_id == REWORK_LANE)
        self.actions.set_shown(self.storyboard_button, lane_id == STORYBOARD_LANE)
        self.actions.set_shown(self.harvest_button, lane_id == HARVEST_LANE)
        self.panel.grid()
        self._sync_buttons()

    def _reason_label(self, reason: str) -> str:
        found = self.lists.reason(reason)
        return found.label if found is not None else reason

    def selected_items(self) -> list[DeskLaneItem]:
        chosen = set(self.items_tree.selection())
        return [
            item for item in self.lanes.items(self.current_lane()) if item.entry.digest in chosen
        ]

    def _sync_buttons(self) -> None:
        items = self.selected_items()
        single = items[0] if len(items) == 1 else None
        clip = single is not None and single.entry.media == CLIP
        for button, enabled in (
            (self.reprocess_button, single is not None and single.entry.media == IMAGE),
            (self.storyboard_button, clip),
            (self.harvest_button, clip),
            (self.done_button, bool(items) and self.current_lane() != DONE_LANE),
            (self.show_button, bool(self.lanes.items(self.current_lane()))),
        ):
            button.configure(state="normal" if enabled else "disabled")
        self.move_button.configure(state="normal" if items else "disabled")

    # -- actions -----------------------------------------------------------------------------------------------------

    def open_lists_window(self) -> None:
        from src.gui.views.review_lists_window_v2 import open_review_lists_window

        open_review_lists_window(
            self._frame,
            records_path=self._ports.records_path,
            on_saved=lambda _lists: self.refresh(),
        )

    def show_in_review(self) -> int:
        items = self.selected_items() or list(self.lanes.items(self.current_lane()))
        paths = [item.path for item in items if item.entry.media == IMAGE]
        if not paths:
            self._ports.say("This lane has no images to open in Review.")
            return 0
        return self._ports.load_images(paths, "Opened {count} image(s) from the lane.")

    def open_in_reprocess(self) -> int:
        items = self.selected_items()
        if len(items) != 1 or items[0].entry.media != IMAGE:
            return 0
        return self._ports.load_images(
            [items[0].path],
            "Opened for desk work: use Edit mask (inpaint), Extend canvas or Reprocess below.",
        )

    def move_selected(self, choice: LaneChoice) -> int:
        return self._write(self.selected_items(), choice, "Moved {count} item(s).")

    def mark_done(self) -> int:
        return self._write(self.selected_items(), LaneChoice(DONE_LANE), "Marked {count} done.")

    def _write(self, items: Sequence[DeskLaneItem], choice: LaneChoice, said: str) -> int:
        writer = self._ports.writer()
        if not items:
            return 0
        if writer is None:
            self._ports.say("Learning evidence is not connected, so the lane cannot change.")
            return 0
        lists, batch_of_job, records = (
            self.lists,
            self._ports.batch_of_job(),
            self._ports.records_path(),
        )
        repository = self._ports.repository()
        chosen = list(items)

        def work() -> tuple[int, ReviewLists, DeskLanes]:
            for item in chosen:
                save_lane_move(
                    writer,
                    item,
                    lists,
                    lane_id=choice.lane,
                    action=choice.action,
                    album_id=choice.album,
                    batch_of_job=batch_of_job,
                    repository=repository,
                )
            lanes = read_desk_lanes(records) if records is not None else DeskLanes(available=False)
            return len(chosen), lists, lanes

        def done(result: tuple[int, ReviewLists, DeskLanes]) -> None:
            count, new_lists, lanes = result
            self.show(new_lists, lanes)
            self._ports.say(said.replace("{count}", str(count)))

        self._runner.submit(
            f"review:lane-move:{self._reads}",
            work,
            on_result=done,
            on_error=lambda error: self._ports.say(f"The lane was not changed: {error}"),
            name="review-lane-move",
            purpose="Record lane moves as Review decisions",
        )
        return len(chosen)

    def open_in_storyboard(self) -> bool:
        items = self.selected_items()
        if len(items) != 1 or items[0].entry.media != CLIP:
            return False
        item = items[0]
        writer, repository = self._ports.writer(), self._ports.repository()
        try:
            service = self._ports.storyboards()
        except (AttributeError, RuntimeError) as error:
            self._ports.say(f"Open in Storyboard is not available: {error}")
            return False
        if writer is None:
            self._ports.say("Learning evidence is not connected, so the lane cannot change.")
            return False
        lists, records = self.lists, self._ports.records_path()

        def work() -> tuple[str, DeskLanes]:
            from src.video.storyboard_import import resolve_published_clip

            known = resolve_published_clip(item.path, repository=repository)
            if known.job_id is None:
                raise RuntimeError(
                    known.detail or "no finished StableNew job is recorded for this clip"
                )
            tree = service.create_from_clip(known.job_id, f"Storyboard {known.job_id[:8]}")
            save_lane_move(writer, item, lists, lane_id=DONE_LANE, repository=repository)
            lanes = read_desk_lanes(records) if records is not None else DeskLanes(available=False)
            return str(tree.storyboard_id), lanes

        def done(result: tuple[str, DeskLanes]) -> None:
            storyboard_id, lanes = result
            self.show(self.lists, lanes)
            self._ports.say(f"{item.name} is in the Storyboard tab; the lane item is done.")
            from src.gui.controllers.video_workspace_handoff import route_storyboard_to_tab

            main_window = self._ports.main_window()
            if main_window is not None:
                try:
                    route_storyboard_to_tab(main_window=main_window, storyboard_id=storyboard_id)
                except RuntimeError as error:
                    self._ports.say(f"The storyboard was made but could not be shown: {error}")

        self._runner.submit(
            "review:lane-storyboard",
            work,
            on_result=done,
            on_error=lambda error: self._ports.say(f"Open in Storyboard failed: {error}"),
            name="review-lane-storyboard",
            purpose="Make a storyboard from a Storyboard lane clip",
        )
        return True

    def harvest_motion(self) -> bool:
        items = self.selected_items()
        if len(items) != 1 or items[0].entry.media != CLIP:
            return False
        item = items[0]
        main_window = self._ports.main_window()
        if main_window is None:
            self._ports.say("Harvest Motion is not available: the main window is missing.")
            return False
        from src.gui.controllers.video_workspace_handoff import route_video_to_motion_harvest
        from src.video.motion_library.harvest_service import HarvestSourceRef

        def saved(_record: Any) -> None:
            self._write([item], LaneChoice(DONE_LANE), "Harvested; the lane item is done.")

        try:
            route_video_to_motion_harvest(
                main_window=main_window,
                source=HarvestSourceRef(
                    path=str(item.path),
                    label=item.name,
                    surface="review_lane",
                    subject={"name": item.name},
                ),
                on_saved=saved,
            )
        except (RuntimeError, OSError, ValueError) as error:
            self._ports.say(f"Harvest Motion failed: {error}")
            return False
        return True


__all__ = [
    "ALL_LANES",
    "LaneChoice",
    "LanePorts",
    "ReasonRow",
    "ReviewLaneTools",
    "storyboards_of",
]
