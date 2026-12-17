"""STORY-MIX-2 (PC): prompt-driven or motion-driven for each row of the Storyboard tab's Continue panel.

Real Tk widgets over the real submission service, registry and Storyboard store of the STORY-MIX-1 tests; the
repository, the job service and the driving window's preparation are fakes. No FFmpeg, GPU or network.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from tkinter import font as tkfont
from typing import Any

import pytest

from src.controller.video_workflow_controller import VideoWorkflowController
from src.gui.app_state_v2 import AppStateV2
from src.gui.view_contracts.storyboard_motion_contract import (
    KIND_MOTION,
    KIND_PROMPT,
    NO_CLIP,
    DrivingClip,
    length_label,
    motion_take,
)
from src.gui.views import storyboard_motion_rows_v2
from src.gui.views.storyboard_tab_frame_v2 import StoryboardTabFrameV2
from src.services.ui_state_store import UIStateStore
from src.video import workflow_registry
from src.video.motion_library.importer import import_video
from src.video.motion_library.snapshot import build_snapshot
from src.video.storyboard_motion import MotionTake, default_length_on_cut, lengths_on_cut
from src.video.storyboard_tree import StoryboardTree
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_CONTINUE_ID,
    WAN_ANIMATE2_CONTINUE_VERSION,
)
from tests.controller.test_story_mix_1_motion_takes import (  # noqa: F401 (the fixtures)
    clip_tree,
    service,
)
from tests.gui_v2.storyboard_tab_helpers import fake_controller
from tests.helpers.motion_library_353 import FakeInspector, new_store, write_clip
from tests.helpers.storyboard_380 import REG
from tests.video.test_vux9b_driven_segments import driver_file

pytestmark = pytest.mark.gui


@pytest.fixture
def app(service: Any) -> Any:  # noqa: F811
    # what reconciliation also reads of the repository; a queued take has no History entry yet
    service.fake_repository.get_job_entries = lambda _job_ids: {}
    return fake_controller(service)


@pytest.fixture
def tab(tk_root: Any, app: Any, clip_tree: StoryboardTree, tmp_path: Path) -> Any:  # noqa: F811
    frame = StoryboardTabFrameV2(
        tk_root,
        app_controller=app,
        app_state=AppStateV2(),
        ui_state_store=UIStateStore(tmp_path / "ui_state.json"),
    )
    frame.pack()
    frame.open_storyboard(clip_tree.storyboard_id)
    assert frame.target is not None, frame.status_var.get()
    yield frame
    frame.destroy()


@pytest.fixture
def walk(tmp_path: Path) -> Path:
    return driver_file(tmp_path / "library" / "walk.mp4")


def _rows(tab: Any, *prompts: str) -> list[Any]:
    tab.set_rows(list(prompts))
    return list(tab.rows_widget.rows)


def _motion(tab: Any, row: Any, clip: Path | None) -> None:
    """Switch ``row`` to Motion-driven and choose ``clip`` as the File button does."""

    row.motion.kind_var.set(KIND_MOTION)
    if clip is not None:
        tab.ask_open_file = lambda **_options: str(clip)
        row.motion.file_button.invoke()


def _settle(window: Any) -> None:
    deadline = time.monotonic() + 0.2
    while time.monotonic() < deadline:
        window.update()
        time.sleep(0.01)


def _warned(tab: Any) -> bool:
    return bool(tab.experimental_check.grid_info()) and bool(tab.experimental_var.get())


def _jobs(service: Any) -> list[Any]:  # noqa: F811
    return service.fake_job_service.njrs


# ---------------------------------------------------------------- prompt-driven stays as it was


def test_a_row_is_prompt_driven_until_told_otherwise(tab: Any) -> None:
    (row,) = _rows(tab, "she turns")
    assert row.motion.kind_var.get() == KIND_PROMPT
    assert not row.motion.panel.grid_info() and not _warned(tab)
    assert row.grid_lines == 2  # the fields and the recipe bar, as before

    request = tab._build_request()

    assert [(r.prompt, r.seed, r.motion) for r in request.rows] == [("she turns", "random", None)]
    assert request.experimental_opt_in is False


def _overflow(tab: Any, row: Any) -> list[str]:
    """The row's controls that reach past the Continue panel's right edge."""

    canvas = tab.continue_scroll._canvas
    edge = canvas.winfo_rootx() + canvas.winfo_width()
    motion = row.motion
    widgets = (
        row.remove_button,
        motion.kind_box,
        motion.library_button,
        motion.file_button,
        motion.length_box,
        motion.advanced_button,
        *motion.control_entries.values(),
    )
    return [
        str(widget)
        for widget in widgets
        if widget.winfo_ismapped() and widget.winfo_rootx() + widget.winfo_width() > edge
    ]


@pytest.fixture(params=[0, 180], ids=["own-text", "wide-text"])
def text_width(request: Any, tab: Any) -> Any:
    """The machine's own text, then text half as wide again as Windows draws it (20 digits reach 180 pixels)."""

    names = ("TkDefaultFont", "TkTextFont", "TkHeadingFont")
    fonts = [tkfont.nametofont(name, root=tab) for name in names]
    sizes = [font.cget("size") for font in fonts]
    for font in fonts:
        for size in range(8, 25):
            if font.measure("0" * 20) >= request.param:
                break
            font.configure(size=size)
    yield request.param
    for font, size in zip(fonts, sizes, strict=True):
        font.configure(size=size)


@pytest.mark.usefixtures("text_width")
@pytest.mark.parametrize(("width", "height"), [(900, 520), (1100, 600)])
def test_a_motion_row_with_advanced_open_is_not_clipped_in_a_narrow_window(
    tab: Any, tmp_path: Path, width: int, height: int
) -> None:
    window = tab.winfo_toplevel()
    before = window.geometry()
    tab.pack_configure(fill="both", expand=True)
    window.geometry(f"{width}x{height}")
    window.deiconify()
    (row,) = _rows(tab, "she walks")
    clip = driver_file(tmp_path / "library" / "a_rather_long_driving_clip_file_name_to_shorten.mp4")
    try:
        _settle(window)
        assert _overflow(tab, row) == []
        _motion(tab, row, clip)
        row.motion.advanced_button.invoke()
        _settle(window)

        assert row.motion.file_button.winfo_ismapped()
        assert row.motion.control_entries["reference_image_strength"].winfo_ismapped()
        assert _overflow(tab, row) == []
    finally:
        window.withdraw()
        window.geometry(before)


# ---------------------------------------------------------------- what a motion-driven row shows


def test_a_motion_row_offers_only_lengths_that_end_on_the_cut_and_keeps_advanced_closed(
    tab: Any,
) -> None:
    (row,) = _rows(tab, "she walks")
    row.motion.kind_var.set(KIND_MOTION)
    spec = REG.get(WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION)
    lengths = lengths_on_cut(spec, int(tab.tree.root.fps))

    assert row.motion.panel.grid_info() and row.motion.clip_label.cget("text") == NO_CLIP
    assert list(row.motion.length_box.cget("values")) == [length_label(n) for n in lengths]
    assert default_length_on_cut(spec, 16) == 49
    assert row.motion.length_var.get() == length_label(49) == "49 frames (2.0 s)"
    assert row.motion.start_var.get() == "0"
    assert not row.motion.advanced.grid_info()
    assert [v.get() for v in row.motion.control_vars.values()] == ["1.0", "0.0", "1.0", "1.0"]
    row.motion.advanced_button.invoke()
    assert row.motion.advanced.grid_info()

    row.motion.length_box.current(0)
    row.motion.length_box.event_generate("<<ComboboxSelected>>")
    tab.update()
    tab.motion_rows.refresh()  # a reloaded Storyboard keeps the chosen length

    assert row.motion.frames == lengths[0]


def test_the_values_of_a_motion_row_reach_its_block(tab: Any, walk: Path) -> None:
    (row,) = _rows(tab, "she walks")
    _motion(tab, row, walk)
    assert row.motion.clip_label.cget("text") == "walk.mp4"

    # COMFY-0482-PICKER: a new take follows the drive pin (1.6.0), so it continues with the 0.48.2 segment (1.2.0);
    # the take's own default, and so a saved take, stays 1.0.0.
    assert tab._build_request().rows[0].motion == dataclasses.replace(
        MotionTake.for_clip(walk, frame_count=49), workflow_version="1.2.0"
    )

    row.motion.start_var.set("1.5")
    row.motion.control_vars["pose_strength"].set("0.8")
    block = tab._build_request().rows[0].motion

    assert block.start == 1.5 and block.operator_controls["pose_strength"] == 0.8


@pytest.mark.parametrize(
    ("field", "text", "said"),
    [
        ("start", "soon", "Shot 1: a driving clip starts at 0 seconds or later."),
        ("start", "-1", "Shot 1: a driving clip starts at 0 seconds or later."),
        ("pose_end_percent", "all", "Shot 1: Pose end is a number."),
        ("pose_end_percent", "nan", "Shot 1: Pose end is a number."),
    ],
)
def test_text_that_is_not_a_number_is_refused_and_nothing_is_queued(
    tab: Any,
    service: Any,  # noqa: F811
    walk: Path,
    field: str,
    text: str,
    said: str,
) -> None:
    (row,) = _rows(tab, "she walks")
    _motion(tab, row, walk)
    (row.motion.start_var if field == "start" else row.motion.control_vars[field]).set(text)

    tab.queue()

    assert said in tab.status_var.get() and _jobs(service) == []


# ---------------------------------------------------------------- mixed rows and chains


@pytest.mark.parametrize("mode", ["parallel", "sequential"])
def test_rows_of_both_kinds_are_queued_and_recorded_as_chosen(
    tab: Any,
    service: Any,  # noqa: F811
    walk: Path,
    mode: str,
) -> None:
    tab.mode_var.set(mode)
    first, _second, third = _rows(tab, "she walks", "the room changes", "she walks on")
    _motion(tab, first, walk)
    _motion(tab, third, walk)
    third.motion.start_var.set("1")
    assert _warned(tab)

    request = tab._build_request()
    assert [None if r.motion is None else r.motion.start for r in request.rows] == [0.0, None, 1.0]
    tab.queue()

    assert len(_jobs(service)) == (3 if mode == "parallel" else 1), tab.status_var.get()
    takes = service.store.load(tab.tree.storyboard_id).takes
    assert [take.motion is not None for take in takes] == [True, False, True]
    cards = [
        tab.contract.motion_clip(take.take_id) for take in tab.tree.takes
    ]  # the tree shows which
    assert cards == ["walk.mp4", "", "walk.mp4"]
    statuses = [card.status_text for column in tab.contract.columns(True) for card in column.cards]
    assert sum(text.endswith(" · motion-driven · follows walk.mp4") for text in statuses) == 2


def test_a_motion_driven_take_is_named_when_it_is_continued_and_replayed(
    tab: Any,
    app: Any,
    service: Any,  # noqa: F811
    walk: Path,
) -> None:
    (row,) = _rows(tab, "she walks")
    _motion(tab, row, walk)
    tab.queue()
    take = service.store.load(tab.tree.storyboard_id).takes[0]

    assert tab.contract.motion_clip(take.take_id) == "walk.mp4"
    tab.target = (take.take_id, 3)
    assert tab._banner_text().endswith("that take is motion-driven, following walk.mp4")

    # A finished take is replayed: the notice says what it follows.
    tab.views[take.take_id] = replace(
        tab.views[take.take_id], can_replay=True, shown_job_id=take.attempts[0]
    )
    tab.replay_take(take.take_id)
    assert "It is motion-driven and follows walk.mp4." in tab.status_var.get()


# ---------------------------------------------------------------- the opt-in


def test_the_warning_follows_what_the_rows_hold_now(tab: Any) -> None:
    first, second = _rows(tab, "one", "two")
    assert not _warned(tab)
    second.motion.kind_var.set(KIND_MOTION)
    assert _warned(tab)
    second.motion.kind_var.set(KIND_PROMPT)
    assert not _warned(tab)
    second.motion.kind_var.set(KIND_MOTION)
    tab.remove_row(second)
    assert not _warned(tab) and first.motion.kind_var.get() == KIND_PROMPT


def test_a_motion_row_follows_the_drive_default_to_the_v048_continuation(
    tab: Any, walk: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        workflow_registry.OWNER_PICKER_VERSIONS, "wan_animate2_drive_i2v_v1", "1.6.0"
    )
    (row,) = _rows(tab, "she walks")
    tab.motion_rows.refresh()  # the pin never moves while the app runs; here it just did
    _motion(tab, row, walk)

    block = tab._build_request().rows[0].motion

    assert (block.workflow_id, block.workflow_version) == (WAN_ANIMATE2_CONTINUE_ID, "1.2.0")
    assert f"{WAN_ANIMATE2_CONTINUE_ID} 1.2.0 instead." in tab.engine_var.get()


def test_the_engine_line_names_the_engine_a_motion_row_runs(tab: Any) -> None:
    (row,) = _rows(tab, "one")
    inherited = tab.engine_var.get()
    row.motion.kind_var.set(KIND_MOTION)
    said = f"Motion-driven rows use {WAN_ANIMATE2_CONTINUE_ID} 1.2.0"
    assert tab.engine_var.get() == f"{inherited}\n{said} instead."
    row.motion.kind_var.set(KIND_PROMPT)
    assert tab.engine_var.get() == inherited


# ---------------------------------------------------------------- preview and refusals


def test_the_preview_says_the_length_and_the_services_notes_and_queues_nothing(
    tab: Any,
    service: Any,  # noqa: F811
    walk: Path,
) -> None:
    (row,) = _rows(tab, "she walks")
    _motion(tab, row, walk)

    tab.preview()

    said = tab.status_var.get()
    assert " s) at 16 fps" in said, said
    assert "Shot 1 is made as 49 frames at 24 fps and joins the 16 fps clip as 33." in said
    assert said.endswith("Nothing was queued.") and _jobs(service) == []


def test_a_motion_row_without_a_clip_is_refused_in_the_services_words(
    tab: Any,
    service: Any,  # noqa: F811
) -> None:
    (row,) = _rows(tab, "she walks")
    row.motion.kind_var.set(KIND_MOTION)

    for action in (tab.preview, tab.queue):
        action()
        assert "Shot 1 follows a driving clip, and none was chosen." in tab.status_var.get()

    assert _jobs(service) == [] and not service.store.load(tab.tree.storyboard_id).takes


def test_a_clip_that_changed_after_it_was_chosen_is_refused_by_name(
    tab: Any,
    service: Any,  # noqa: F811
    walk: Path,
) -> None:
    (row,) = _rows(tab, "she walks")
    _motion(tab, row, walk)
    walk.write_bytes(b"another clip entirely")

    tab.queue()

    assert f"The driving clip changed since it was chosen: {walk}" in tab.status_var.get()
    assert _jobs(service) == []


# ---------------------------------------------------------------- reading a chosen file


class _HeldRunner:
    """The tab's runner, keeping each job until the test lets it finish."""

    def __init__(self) -> None:
        self.held: list[Callable[[], None]] = []

    def submit(
        self,
        _key: str,
        work: Callable[[], Any],
        *,
        on_result: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> int:
        def finish() -> None:
            try:
                on_result(work())
            except ValueError as exc:
                on_error(exc)

        self.held.append(finish)
        return len(self.held)


def test_a_file_is_read_off_the_window_thread_and_a_late_answer_is_dropped(
    tab: Any,
    service: Any,  # noqa: F811
    walk: Path,
    tmp_path: Path,
) -> None:
    (row,) = _rows(tab, "she walks")
    real, tab.runner = tab.runner, _HeldRunner()
    held = tab.runner
    _motion(tab, row, walk)

    assert row.motion.clip_label.cget("text") == "Checking walk.mp4…"
    assert tab._build_request() is None
    assert "still being checked" in tab.status_var.get()

    other = driver_file(tmp_path / "library" / "jump.mp4")
    tab.ask_open_file = lambda **_options: str(other)
    row.motion.file_button.invoke()
    held.held[1]()
    held.held[0]()  # the first file's answer arrives last
    tab.runner = real

    assert row.motion.clip == DrivingClip(str(other), MotionTake.for_clip(other).driver_sha256)
    assert row.motion.clip_label.cget("text") == "jump.mp4" and _jobs(service) == []


def test_a_file_that_cannot_be_read_is_said_and_not_kept(tab: Any, tmp_path: Path) -> None:
    (row,) = _rows(tab, "she walks")
    missing = tmp_path / "gone.mp4"
    _motion(tab, row, missing)

    assert row.motion.clip is None and row.motion.clip_label.cget("text") == NO_CLIP
    assert tab.status_var.get() == f"The driving clip is missing: {missing}"


def test_cancelling_the_file_browser_keeps_the_clip(tab: Any, walk: Path) -> None:
    (row,) = _rows(tab, "she walks")
    _motion(tab, row, walk)
    tab.ask_open_file = lambda **_options: ""
    row.motion.file_button.invoke()

    assert row.motion.clip is not None and row.motion.clip.path == str(walk)


# ---------------------------------------------------------------- the Motion Library


def test_a_library_clip_is_checked_against_the_engine_and_keeps_its_identity(
    tab: Any, app: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = new_store(tmp_path, "motion")
    clip = write_clip(tmp_path / "in" / "dance.mp4")
    asset_id = import_video(store, clip, inspect=FakeInspector()).asset_id
    library = VideoWorkflowController(app_controller=type("App", (), {"job_service": None})())
    library.motion_library = lambda: store  # type: ignore[method-assign]
    workflow = app.get_video_workflow_controller()
    workflow.motion_library_snapshot = lambda: build_snapshot(store)
    workflow.plan_motion_library_handoff = library.plan_motion_library_handoff
    opened: list[dict[str, Any]] = []

    class Picker:
        def __init__(self, _master: Any, **options: Any) -> None:
            opened.append(options)

        def winfo_exists(self) -> bool:
            return False

    monkeypatch.setattr(storyboard_motion_rows_v2, "DriverLibraryPicker", Picker)
    (row,) = _rows(tab, "she dances")
    row.motion.kind_var.set(KIND_MOTION)
    row.motion.library_button.invoke()
    options = opened[0]

    plan = options["ports"].plan_handoff(
        asset_id, *options["selected_workflow"](), threading.Event()
    )
    assert plan.ok, plan.refusal
    options["on_handoff"](plan)

    block = tab._build_request().rows[0].motion
    assert block.asset == {"asset_id": asset_id, "sha256": plan.sha256}
    assert block.driver_path == plan.path and block.driver_sha256 == plan.sha256


# ---------------------------------------------------------------- the rules alone


def test_a_motion_block_with_no_clip_is_still_a_motion_block() -> None:
    take, problems = motion_take(2, None, start="", frames=None, controls={})

    assert take.driver_path == "" and take.frame_count == 121 and take.start == 0.0
    assert not problems
