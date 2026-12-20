"""VUX-4 (D3): the Motion Library has its own Motion-group tab.

Real Tk widgets, a real temporary library and a scripted inspector; no GPU, Comfy process, model or network.  The
tab must bind a clip exactly as today's Use as Driving Video does, keep every saved tab id where it was, and leave
the Video Workflow tab without the inline library.
"""

from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.gui.view_contracts import task_navigation_contract as nav
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.view_contracts.workspace_mode_contract import (
    SIMPLE_TAB_IDS,
    WORKSPACE_ADVANCED,
    WORKSPACE_SIMPLE,
)
from src.gui.views.motion_library_tab_v2 import (
    TAB_ID,
    MotionLibraryTabFrameV2,
    add_outcome_text,
)
from src.gui.views.video_workflow_motion_library_panel_v2 import (
    ImportOptions,
    WorkflowMotionLibraryPanel,
    subject_line,
    summary_line,
)
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.video.motion_library.handoff import plan_driving_handoff
from src.video.motion_library.importer import ImportOutcome, import_video
from src.video.motion_library.models import AssetLocator, MotionAsset
from src.video.recent_video_outputs import RecentVideoOutput
from tests.helpers.motion_library_353 import (
    DRIVING_WORKFLOW,
    STILL_WORKFLOW,
    FakeInspector,
    make_ports,
    new_store,
    write_clip,
)
from tests.helpers.video_tab_driver import drive

pytestmark = pytest.mark.gui

WORKFLOWS = {"driving_wf": DRIVING_WORKFLOW, "still_wf": STILL_WORKFLOW}
_BEFORE_VUX4 = (
    "prompt", "pipeline", "learning", "review", "photo_optimize", "movie_clips", "character_training", "svd",
    "video_workflow", "storyboard", "generate",
)  # fmt: skip


class ManualRunner(BackgroundWorkRunner):
    def __init__(self) -> None:
        self.queue: list[Any] = []
        super().__init__(
            spawn=lambda name, target: self.queue.append(target), dispatch=lambda fn: fn()
        )

    def run_all(self) -> None:
        while self.queue:
            self.queue.pop(0)()


def _pump_until(root: tk.Misc, predicate, timeout: float = 10.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        root.update()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _populated(tmp_path: Path, names=("walk forward", "dance")):
    store = new_store(tmp_path)
    inspector = FakeInspector()
    ids = {}
    for index, name in enumerate(names):
        clip = write_clip(tmp_path / "in" / f"{name}.mp4", f"payload {index}".encode())
        ids[name] = import_video(
            store, clip, annotations={"tags": name}, inspect=inspector
        ).asset_id
    return store, inspector, ids


class _TabController:
    """A prompt-only engine (the default) and a driving engine, so the Video tab starts in another mode."""

    def build_video_workflow_defaults(self) -> dict[str, object]:
        return {"workflow_id": "still_wf"}

    def get_video_workflow_specs(self) -> list[dict[str, Any]]:
        return [
            {**STILL_WORKFLOW, "backend_id": "comfy"},
            {
                **DRIVING_WORKFLOW,
                "backend_id": "comfy",
                "form_visibility": {"pose_video": True},
            },
        ]

    def get_video_workflow_controller(self):
        return None


def _video_tab(root: tk.Misc) -> VideoWorkflowTabFrameV2:
    return VideoWorkflowTabFrameV2(
        root, app_controller=_TabController(), app_state=SimpleNamespace()
    )


# ------------------------------------------------------------------ navigation and persisted ids


def test_the_library_is_a_motion_group_tab_and_no_saved_tab_id_moves() -> None:
    motion = nav.get_group("motion")
    assert motion is not None
    assert motion.tab_ids[:2] == ("video_workflow", TAB_ID)
    assert (
        nav.get_destination(TAB_ID).label == "Library"
    )  # under the Motion group button; the tab title is longer
    # Appended: every historic notebook index still names the tab it always did.
    assert nav.LEGACY_TAB_ORDER[: len(_BEFORE_VUX4)] == _BEFORE_VUX4
    assert nav.LEGACY_TAB_ORDER[len(_BEFORE_VUX4)] == TAB_ID  # then RECIPES-3 appended Recipes
    for index, tab_id in enumerate(_BEFORE_VUX4):
        assert nav.legacy_tab_id_for_index(index) == tab_id
    # The library was reachable in Simple (inside Video Workflow), so its tab is too.
    assert TAB_ID in SIMPLE_TAB_IDS
    available = set(nav.LEGACY_TAB_ORDER)
    for mode in (WORKSPACE_ADVANCED, WORKSPACE_SIMPLE):
        assert (
            nav.resolve_startup_tab_id({"selected_tab_id": TAB_ID}, available, mode=mode) == TAB_ID
        )
        assert (
            nav.resolve_startup_tab_id({"selected_tab_id": "video_workflow"}, available, mode=mode)
            == "video_workflow"
        )


def test_the_video_tab_no_longer_holds_the_inline_library(tk_root) -> None:
    tab = _video_tab(tk_root)
    try:
        assert not hasattr(tab, "motion_library_button")
        assert not hasattr(tab, "_toggle_motion_library")
        assert tab.motion_library_panel is None
        stack: list[tk.Misc] = [tab]
        while stack:
            widget = stack.pop()
            assert not isinstance(widget, WorkflowMotionLibraryPanel), widget
            stack.extend(widget.winfo_children())
    finally:
        tab.destroy()


# ------------------------------------------------------------------ Use in Video


@pytest.fixture
def library_env(tk_root, tmp_path, monkeypatch):
    from src.gui.view_contracts import edit_work_runner

    monkeypatch.setattr(edit_work_runner, "coordinator_factory", edit_work_runner._tk_coordinator)
    tk_root.deiconify()
    store, inspector, ids = _populated(tmp_path)
    video = _video_tab(tk_root)
    drive(video).motion_library_ports = lambda: make_ports(store, inspector, WORKFLOWS)  # type: ignore[method-assign]
    shown: list[str] = []
    tab = MotionLibraryTabFrameV2(
        tk_root,
        video_tab=video,
        select_tab=lambda tab_id: shown.append(tab_id) or True,
        app_state=SimpleNamespace(content_visibility_mode="nsfw"),
        ask_import_options=lambda _parent, _title: ImportOptions(),
    )
    tab.pack(fill="both", expand=True)
    yield SimpleNamespace(
        tab=tab, video=video, store=store, ids=ids, shown=shown, root=tk_root, inspector=inspector
    )
    tab.destroy()
    video.destroy()


def test_the_tab_registers_its_panel_with_the_video_tab_and_reads_the_library_when_shown(
    library_env,
) -> None:
    env = library_env
    assert env.video.motion_library_panel is env.tab.panel
    assert _pump_until(env.root, lambda: len(env.tab.panel.clip_grid.ids()) == 2)
    # A clip added elsewhere (Convert Motion, a harvest, Recent outputs) still refreshes the same panel.
    drive(env.video).refresh_motion_library()
    assert _pump_until(env.root, lambda: len(env.tab.panel.clip_grid.ids()) == 2)


def test_use_in_video_binds_the_asset_exactly_like_use_as_driving_video_and_shows_the_video_tab(
    library_env, tk_root
) -> None:
    env = library_env
    panel = env.tab.panel
    assert env.video.current_task() != "follow_clip"  # the Video tab is in another mode
    assert env.video.driving_workflow_identity() == ("driving_wf", "1.0.0")
    assert _pump_until(env.root, lambda: len(panel.clip_grid.ids()) == 2)
    asset_id = env.ids["dance"]
    panel.clip_grid.select(asset_id)
    assert _pump_until(env.root, lambda: str(panel.use_button.cget("state")) == "normal")
    assert str(panel.use_button.cget("text")) == "Use in Video"

    panel.use_button.invoke()

    assert _pump_until(env.root, lambda: env.shown == ["video_workflow"])
    assert env.video.current_task() == "follow_clip"
    via_tab = env.video.get_video_workflow_state(for_submission=True)

    # The same plan through today's Video tab handoff gives the same driving clip and library binding.
    reference = _video_tab(tk_root)
    try:
        plan = plan_driving_handoff(env.store, asset_id, {**DRIVING_WORKFLOW})
        reference._apply_library_handoff(plan)
        direct = reference.get_video_workflow_state(for_submission=True)
    finally:
        reference.destroy()
    clip = str(env.store.asset_path(env.store.require(asset_id)))
    assert env.video.pose_video_var.get() == clip
    for key in ("pose_video_path", "motion_library_asset", "workflow_id"):
        assert via_tab.get(key) == direct.get(key), key
    assert via_tab["motion_library_asset"]["asset_id"] == asset_id


def test_a_refused_clip_changes_nothing_and_stays_on_the_library(library_env) -> None:
    env = library_env
    plan = plan_driving_handoff(env.store, env.ids["dance"], {**STILL_WORKFLOW})
    assert not plan.ok
    before = env.video.pose_video_var.get()
    env.tab.use_in_video(plan)
    assert env.shown == [] and env.video.pose_video_var.get() == before


def test_cut_and_convert_open_the_video_tabs_existing_windows(library_env, monkeypatch) -> None:
    env = library_env
    panel = env.tab.panel
    opened: list[Any] = []
    monkeypatch.setattr(env.video, "open_motion_harvest", lambda ref, **_k: opened.append(ref))
    monkeypatch.setattr(env.video, "_open_motion_conversion", lambda: opened.append("convert"))
    monkeypatch.setattr(env.video, "_open_motion_batch", lambda: opened.append("batch"))
    # The panel was built with the tab's bound methods, so rebuild the callbacks the way the tab does.
    panel._on_harvest = env.video.open_motion_harvest
    panel._on_convert = drive(env.video).open_motion_conversion
    panel._on_batch_convert = drive(env.video).open_motion_batch
    assert _pump_until(env.root, lambda: len(panel.clip_grid.ids()) == 2)
    clip = env.store.asset_path(env.store.require(env.ids["walk forward"]))
    from src.gui.views import video_workflow_motion_library_panel_v2 as panel_module

    monkeypatch.setattr(panel_module.filedialog, "askopenfilename", lambda **_k: str(clip))
    panel.harvest_source_button.invoke()
    panel.convert_button.invoke()
    panel.batch_button.invoke()
    assert opened[0].path == str(clip) and opened[0].surface == "motion_library"
    assert opened[1:] == ["convert", "batch"]


# ------------------------------------------------------------------ From History


class _FakeHost:
    """The Video Workflow tab's library calls, without the tab."""

    def __init__(self, store, inspector, outputs) -> None:
        self.store, self.inspector, self.outputs = store, inspector, outputs
        self.added: list[tuple[str, dict[str, Any]]] = []
        self.harvests: list[Any] = []
        self.motion_library_panel = None
        self.app_state = SimpleNamespace(content_visibility_mode="nsfw")

    def _motion_library_ports(self):
        return make_ports(self.store, self.inspector, WORKFLOWS)

    def driving_workflow_identity(self) -> tuple[str, str]:
        return ("driving_wf", "1.0.0")

    def _apply_library_handoff(self, plan) -> None:  # pragma: no cover - not used here
        raise AssertionError

    def _open_motion_conversion(self) -> None: ...

    def _open_motion_batch(self) -> None: ...

    def _open_conditioning_preview(self, detail) -> None: ...

    def open_motion_harvest(self, ref, **_kwargs) -> None:
        self.harvests.append(ref)

    def _list_recent_outputs(self):
        return list(self.outputs)

    def _add_output_to_library(self, output, details):
        self.added.append((output.job_id, dict(details)))
        return ImportOutcome(path=output.video_path, status="imported", asset_id="mlib_new")


def test_from_history_lists_on_a_worker_and_adds_with_the_recent_outputs_details(
    tk_root, tmp_path
) -> None:
    store, inspector, _ids = _populated(tmp_path)
    clip = write_clip(tmp_path / "output" / "gen.mp4", b"generated")
    output = RecentVideoOutput(job_id="job-gen", video_path=str(clip), completed_at=None)
    host = _FakeHost(store, inspector, [output])
    runner = ManualRunner()
    asked: list[str] = []

    def ask(_parent, label):
        asked.append(label)
        return {"motion_label": "turn", "mode": "linked"}

    tab = MotionLibraryTabFrameV2(
        tk_root, video_tab=host, select_tab=lambda _t: True, ask_details=ask, runner=runner
    )
    try:
        assert host.motion_library_panel is tab.panel
        tab.open_from_history()
        picker = tab.history_picker
        assert picker is not None and picker.tree.get_children() == ()  # nothing read on Tk
        assert str(picker.add_button.cget("state")) == "disabled"
        runner.run_all()
        assert len(picker.tree.get_children()) == 1
        picker.select_index(0)
        picker.add_button.invoke()
        assert asked == ["gen"] and host.added == []  # the add runs on a worker
        runner.run_all()
        assert host.added == [("job-gen", {"motion_label": "turn", "mode": "linked"})]
        assert picker.status_var.get() == "Added gen.mp4 to the Motion Library."

        picker.cut_button.invoke()
        assert host.harvests[0].path == str(clip) and host.harvests[0].job_id == "job-gen"
    finally:
        tab.destroy()
    assert host.motion_library_panel is None


def test_add_outcome_words_match_recent_outputs() -> None:
    assert add_outcome_text("a.mp4", WorkOutcome(error="boom")) == (
        "Could not add to the Motion Library: boom"
    )
    failed = ImportOutcome(path="a.mp4", status="failed", reason="unreadable")
    assert add_outcome_text("a.mp4", WorkOutcome(value=failed)) == "Not added: unreadable"
    duplicate = ImportOutcome(path="a.mp4", status="duplicate", reason="")
    assert (
        add_outcome_text("a.mp4", WorkOutcome(value=duplicate)) == "Already in the Motion Library."
    )


# ------------------------------------------------------------------ the regrouped panel


def test_chips_filter_by_one_tag_and_import_options_come_from_the_import_dialog(
    library_env, monkeypatch
) -> None:
    env = library_env
    panel = env.tab.panel
    assert _pump_until(env.root, lambda: len(panel.clip_grid.ids()) == 2)
    assert set(panel.chip_buttons) == {
        "",
        "dance",
        "walk-forward",
    }  # tags as the catalog stores them
    panel.tag_var.set("dance")
    assert _pump_until(env.root, lambda: panel.clip_grid.ids() == (env.ids["dance"],))
    assert panel.build_query().tags == ("dance",)
    panel.tag_var.set("")
    assert _pump_until(env.root, lambda: len(panel.clip_grid.ids()) == 2)
    assert not panel.filters.is_expanded() and "More filters" in panel.filters.header_text()

    asked: list[str] = []
    imported: list[tuple[str, str, dict[str, Any]]] = []
    panel._ask_import_options = lambda _p, title: (
        asked.append(title)
        or ImportOptions(copy_into_library=True, source_category="other", tags="x")
    )
    monkeypatch.setattr(
        panel.session,
        "import_file",
        lambda path, mode, notes: imported.append((path, mode, dict(notes))),
    )
    from src.gui.views import video_workflow_motion_library_panel_v2 as panel_module

    monkeypatch.setattr(panel_module.filedialog, "askopenfilename", lambda **_k: "C:/clips/new.mp4")
    panel.import_file_button.invoke()
    assert asked == ["Import new.mp4"]
    assert imported == [("C:/clips/new.mp4", "managed", {"source_category": "other", "tags": "x"})]

    panel._ask_import_options = lambda _p, _t: None  # cancelled: nothing is imported
    panel.import_file_button.invoke()
    assert len(imported) == 1


def test_the_detail_pane_is_slim_and_the_rest_sits_under_details_and_checks(library_env) -> None:
    env = library_env
    panel = env.tab.panel
    assert _pump_until(env.root, lambda: len(panel.clip_grid.ids()) == 2)
    panel.clip_grid.select(env.ids["walk forward"])
    assert _pump_until(env.root, lambda: panel.edit_vars["display_name"].get() == "walk forward")
    assert panel.title_label.cget("text") == "walk forward"
    assert panel.readiness_var.get().startswith("\u2714")
    assert not panel.details_section.is_expanded() and not panel.animation_section.is_expanded()

    def inside(widget: tk.Misc, section: tk.Misc) -> bool:
        node: Any = widget
        while node is not None:
            if node is section:
                return True
            node = getattr(node, "master", None)
        return False

    for button in (panel.use_button, panel.harvest_button, panel.save_button):
        assert not inside(button, panel.details_section)
    for button in (
        panel.relink_button,
        panel.open_button,
        panel.reveal_button,
        panel.condition_button,
    ):
        assert inside(button, panel.details_section)
    assert inside(panel.detail_text, panel.details_section)
    for button in (panel.convert_button, panel.batch_button):
        assert inside(button, panel.animation_section)
    assert str(panel.harvest_button.cget("text")) == "Cut a shorter clip..."


def test_summary_and_subject_lines_say_only_what_the_catalog_recorded() -> None:
    asset = MotionAsset(
        asset_id="a",
        display_name="walk",
        sha256="0" * 64,
        locator=AssetLocator(mode="linked", path="C:/x.mp4"),
        duration_seconds=2.0,
        fps=30.0,
        width=1080,
        height=1920,
        subject_kind="human",
        subject_count=1,
        framing="full_body",
    )
    assert summary_line(asset) == "2.0 s \u00b7 30 fps \u00b7 1080\u00d71920"
    assert subject_line(asset) == "one person, full body"


def test_the_grid_moves_with_the_arrow_keys_and_a_redraw_never_takes_focus(library_env) -> None:
    env = library_env
    panel = env.tab.panel
    grid = panel.clip_grid
    assert _pump_until(env.root, lambda: len(grid.ids()) == 2)
    first, second = grid.ids()
    grid.select(first)
    assert _pump_until(env.root, lambda: panel.session.selected_id == first)
    grid.focus_force()
    env.root.update()
    grid.event_generate("<Right>")
    assert _pump_until(env.root, lambda: panel.session.selected_id == second)
    assert grid.selection() == second

    panel.search_entry.focus_force()
    env.root.update()
    panel.focus_asset(first)  # for example a clip just converted: the panel selects it itself
    assert _pump_until(env.root, lambda: grid.selection() == first)
    assert env.root.focus_get() is panel.search_entry
