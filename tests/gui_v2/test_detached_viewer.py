"""DETACH-VIEWER: one detached media window that stays open, follows the selection and can navigate and rate."""

from __future__ import annotations

import time
from pathlib import Path
from tkinter import messagebox, ttk
from types import SimpleNamespace

import pytest
from PIL import Image

from src.gui.view_contracts.media_inspector_contract import MediaInspectorState, ViewerNavigator
from src.gui.widgets.media_inspector import MediaInspector
from tests.gui_v2.test_learning_rating_flow_590 import _show, flow  # noqa: F401
from tests.gui_v2.test_qualification_review_820 import view  # noqa: F401

pytestmark = pytest.mark.gui


def pump_until(root, ready, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while True:
        root.update()
        if ready():
            return
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached while pumping Tk")
        time.sleep(0.01)


def _png(path: Path, color: int = 0, size: tuple[int, int] = (64, 48)) -> str:
    Image.new("RGB", size, (color % 256, 40, 90)).save(path)
    return str(path)


def _walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _walk(child)


def viewer_button(window, text: str):
    for widget in _walk(window):
        if isinstance(widget, ttk.Button) and str(widget.cget("text")) == text:
            return widget
    raise AssertionError(f"no button {text!r} in the detached viewer")


def shown(inspector, path: str):
    return inspector.current_path() == path and inspector._photo_image is not None


@pytest.fixture(autouse=True)
def _no_native_dialogs(monkeypatch):
    """A real message box would block the run; fail and say which one asked."""

    for name in ("showinfo", "showwarning", "showerror"):

        def blocked(title="", message="", _name=name, **_kwargs):
            raise AssertionError(f"unexpected {_name}: {title!r}: {message!r}")

        monkeypatch.setattr(messagebox, name, blocked)


@pytest.fixture
def images(tmp_path: Path) -> list[str]:
    return [_png(tmp_path / f"shot-{index}.png", index * 60) for index in range(3)]


class ListHost:
    """A host list in miniature: it owns the selection and shows it through the inspector."""

    def __init__(self, root, paths: list[str]) -> None:
        self.paths, self.index, self.rated = paths, 0, []
        self.inspector = MediaInspector(root)
        self.inspector.pack(fill="both", expand=True)
        self.rate_button = ttk.Button(
            root, text="Keep", command=lambda: self.rated.append(self.paths[self.index])
        )
        self.inspector.set_viewer_host(
            navigator=ViewerNavigator(
                position=lambda: (self.index, len(self.paths)), select=self.select
            ),
            rating_controls=lambda strip: strip.mirror(self.rate_button),
        )

    def select(self, index: int) -> None:
        self.index = index
        self.inspector.set_media(self.paths[index])


@pytest.fixture
def host(tk_root, images):
    tk_root.geometry("700x500")
    tk_root.deiconify()
    host = ListHost(tk_root, images)
    host.select(0)
    pump_until(tk_root, lambda: shown(host.inspector, images[0]))
    yield host
    host.inspector.destroy()


def test_a_new_selection_loads_into_the_same_window_with_the_same_geometry_and_zoom(
    tk_root, host, images
):
    inspector = host.inspector
    inspector.detach()
    window = inspector.viewer_window
    window.geometry("520x430+60+70")
    pump_until(tk_root, lambda: window.winfo_width() == 520 and shown(inspector, images[0]))
    geometry = window.geometry()
    inspector.actual_size()

    host.select(1)
    pump_until(tk_root, lambda: shown(inspector, images[1]))

    assert inspector.viewer_window is window and window.winfo_exists()
    assert window.geometry() == geometry
    assert inspector.model.zoom == 1.0
    assert inspector._canvas.winfo_toplevel() is window


def test_a_cleared_selection_keeps_the_window_open_and_the_next_one_fills_it(tk_root, host, images):
    inspector = host.inspector
    inspector.detach()
    window = inspector.viewer_window
    inspector.clear()
    tk_root.update()
    assert window.winfo_exists() and inspector.viewer_window is window
    host.select(2)
    pump_until(tk_root, lambda: shown(inspector, images[2]))
    assert inspector.viewer_window is window


def test_detached_model_keeps_zoom_across_selection_but_docked_does_not():
    state = MediaInspectorState()
    state.select("a.png")
    state.zoom = 1.0
    state.move(True)
    state.select("b.png")
    assert state.zoom == 1.0
    state.move(False)
    state.select("c.png")
    assert state.zoom is None


def test_navigator_is_disabled_at_the_ends():
    chosen: list[int] = []
    cursor = [0]
    navigator = ViewerNavigator(position=lambda: (cursor[0], 3), select=chosen.append)
    assert not navigator.can_prev() and navigator.can_next()
    navigator.prev()
    assert chosen == []
    cursor[0] = 2
    assert navigator.can_prev() and not navigator.can_next()
    navigator.next()
    assert chosen == []
    cursor[0] = -1  # nothing selected yet
    assert not navigator.can_prev() and navigator.can_next()
    navigator.next()
    assert chosen == [0]
    assert ViewerNavigator(position=lambda: (-1, 0), select=chosen.append).can_next() is False


def test_buttons_and_arrow_keys_move_the_host_selection(tk_root, host, images):
    inspector = host.inspector
    inspector.detach()
    window = inspector.viewer_window
    viewer = inspector.viewer
    pump_until(tk_root, lambda: shown(inspector, images[0]))
    assert viewer.prev_button.instate(["disabled"])
    assert not viewer.next_button.instate(["disabled"])

    viewer.next_button.invoke()
    assert host.index == 1
    pump_until(tk_root, lambda: shown(inspector, images[1]))

    window.focus_force()
    tk_root.update()
    window.event_generate("<Right>")
    pump_until(tk_root, lambda: host.index == 2 and shown(inspector, images[2]))
    assert viewer.next_button.instate(["disabled"])
    window.event_generate("<Right>")
    tk_root.update()
    assert host.index == 2
    window.event_generate("<Left>")
    pump_until(tk_root, lambda: host.index == 1 and shown(inspector, images[1]))
    assert viewer.position_var.get() == "2 / 3"
    assert inspector.viewer_window is window


def test_hover_arrows_appear_at_the_image_edges_and_a_click_changes_the_image(
    tk_root, host, images
):
    inspector = host.inspector
    host.select(1)
    inspector.detach()
    pump_until(tk_root, lambda: shown(inspector, images[1]))
    canvas = inspector._canvas
    pump_until(tk_root, lambda: canvas.winfo_width() > 300)
    width, height = canvas.winfo_width(), canvas.winfo_height()

    canvas.event_generate("<Motion>", x=width // 2, y=height // 2)
    tk_root.update()
    assert not canvas.find_withtag("viewer-nav")
    canvas.event_generate("<Motion>", x=width - 10, y=height // 2)
    pump_until(tk_root, lambda: canvas.find_withtag("viewer-nav"))

    # A drag that starts on an edge pans; it never changes the image.
    canvas.event_generate("<ButtonPress-1>", x=width - 10, y=height // 2)
    canvas.event_generate("<B1-Motion>", x=width - 90, y=height // 2, state=0x100)
    canvas.event_generate("<ButtonRelease-1>", x=width - 90, y=height // 2)
    tk_root.update()
    assert host.index == 1

    canvas.event_generate("<ButtonPress-1>", x=width - 10, y=height // 2)
    canvas.event_generate("<ButtonRelease-1>", x=width - 10, y=height // 2)
    pump_until(tk_root, lambda: host.index == 2 and shown(inspector, images[2]))

    # At the end there is no right arrow, and clicking there does nothing.
    canvas.event_generate("<Motion>", x=width - 10, y=height // 2)
    tk_root.update()
    assert not canvas.find_withtag("viewer-nav")
    canvas.event_generate("<Motion>", x=10, y=height // 2)
    pump_until(tk_root, lambda: canvas.find_withtag("viewer-nav"))
    canvas.event_generate("<ButtonPress-1>", x=10, y=height // 2)
    canvas.event_generate("<ButtonRelease-1>", x=10, y=height // 2)
    pump_until(tk_root, lambda: host.index == 1)
    canvas.event_generate("<Leave>")
    tk_root.update()
    assert not canvas.find_withtag("viewer-nav")


def test_rating_controls_mirror_the_host_button_and_its_state(tk_root, host, images):
    inspector = host.inspector
    inspector.detach()
    window = inspector.viewer_window
    mirrored = viewer_button(window, "Keep")
    mirrored.invoke()
    assert host.rated == [images[0]]
    host.rate_button.configure(state="disabled")
    pump_until(tk_root, lambda: mirrored.instate(["disabled"]))
    mirrored.invoke()
    assert host.rated == [images[0]]
    host.rate_button.configure(state="normal")
    pump_until(tk_root, lambda: not mirrored.instate(["disabled"]))


@pytest.mark.parametrize("how", ["close_button", "escape", "return_to_dock", "toolbar"])
def test_only_the_operator_closes_the_window_and_nothing_keeps_running(tk_root, host, how):
    inspector = host.inspector
    inspector.detach()
    window, viewer = inspector.viewer_window, inspector.viewer
    if how == "close_button":
        tk_root.tk.call(window.protocol("WM_DELETE_WINDOW"))
    elif how == "escape":
        window.focus_force()
        tk_root.update()
        window.event_generate("<Escape>")
        pump_until(tk_root, lambda: inspector.viewer_window is None)
    elif how == "return_to_dock":
        viewer_button(window, "Return to dock").invoke()
    else:
        inspector.detach_button.invoke()
    tk_root.update()
    assert inspector.viewer_window is None and inspector.viewer is None
    assert not window.winfo_exists()
    assert viewer.closed


def test_destroying_the_host_closes_the_window_cleanly(tk_root, images):
    host = ListHost(tk_root, images)
    host.inspector._mapped(SimpleNamespace(widget=host.inspector))
    host.select(0)
    host.inspector.detach()
    window, viewer = host.inspector.viewer_window, host.inspector.viewer
    errors: list[tuple] = []
    tk_root.report_callback_exception = lambda *args: errors.append(args)
    host.inspector.destroy()
    for _ in range(40):
        tk_root.update()
        time.sleep(0.01)
    assert viewer.closed and not window.winfo_exists() and errors == []


def test_video_navigation_stops_the_old_clip_first(tk_root, monkeypatch):
    from src.video.review_preview import PreviewClip, PreviewResult

    stops: list = []

    def decode(path, cancel):
        stops.append(cancel)
        return PreviewResult(
            path=path, status="ok", clip=PreviewClip(path, 2, 2, 2, 2, 24, 1, 1, 1.0, bytes(12))
        )

    tk_root.geometry("700x500")
    tk_root.deiconify()
    inspector = MediaInspector(tk_root, decode=decode)
    inspector.pack(fill="both", expand=True)
    paths, cursor = ["one.mp4", "two.mp4"], [0]

    def select(index):
        cursor[0] = index
        inspector.set_media(paths[index])

    inspector.set_viewer_host(
        navigator=ViewerNavigator(position=lambda: (cursor[0], 2), select=select)
    )
    try:
        select(0)
        pump_until(tk_root, lambda: inspector._video is not None)
        inspector.detach()
        window = inspector.viewer_window
        pump_until(tk_root, lambda: inspector._video and inspector._video.session.clip is not None)
        old = inspector._video
        inspector.viewer.next_button.invoke()
        assert old.session.clip is None and not old.winfo_exists()
        pump_until(tk_root, lambda: inspector._video.session.clip is not None and cursor[0] == 1)
        assert inspector.viewer_window is window
        assert inspector._video.session.path == "two.mp4"
    finally:
        inspector.destroy()


# -- panels ----------------------------------------------------------------------------------------------------------


def test_discovered_outputs_viewer_navigates_and_rates_with_the_table_handler(tk_root, images):
    from src.gui.views.discovered_review_table import DiscoveredReviewTable
    from tests.gui_v2.test_discovered_review_inbox import _make_item

    rated: list[tuple[str, int]] = []
    tk_root.geometry("900x700")
    tk_root.deiconify()
    table = DiscoveredReviewTable(tk_root, on_rate_item=lambda *args: rated.append(args))
    table.pack(fill="both", expand=True)
    items = []
    for index, path in enumerate(images):
        item = _make_item(item_id=f"item-{index}")
        item.artifact_path = path
        items.append(item)
    try:
        table.load_items(items)
        inspector = table._preview_thumbnail
        pump_until(tk_root, lambda: shown(inspector, images[0]))
        inspector.detach()
        window = inspector.viewer_window
        viewer = inspector.viewer

        viewer.next_button.invoke()
        assert table.get_selected_item_id() == "item-1"
        pump_until(tk_root, lambda: shown(inspector, images[1]))
        viewer_button(window, "4★").invoke()
        assert rated == [("item-1", 4)]
        pump_until(tk_root, lambda: "★★★★" in viewer.status_text())

        # Selecting in the table itself reaches the same window.
        table._tree.selection_set("item-2")
        pump_until(tk_root, lambda: shown(inspector, images[2]))
        assert inspector.viewer_window is window
        pump_until(tk_root, lambda: viewer.next_button.instate(["disabled"]))
        pump_until(tk_root, lambda: "★" not in viewer.status_text())

        table.load_items([])
        tk_root.update()
        assert inspector.viewer_window is window and window.winfo_exists()
    finally:
        table.destroy()


def test_learning_rating_viewer_uses_the_panel_rating_path(flow, monkeypatch):  # noqa: F811
    _show(flow, 0)
    panel = flow.panel
    root = panel.winfo_toplevel()
    root.deiconify()
    root.geometry("1200x800")
    panel.pack(fill="both", expand=True)
    inspector = panel.image_thumbnail
    first, second = panel._image_full_paths[0], panel._image_full_paths[1]
    try:
        pump_until(root, lambda: inspector.current_path() == first and inspector.winfo_ismapped())
        inspector.detach()
        window, viewer = inspector.viewer_window, inspector.viewer
        assert window is not None

        viewer.next_button.invoke()
        assert panel._selected_image_ref() == second and inspector.current_path() == second
        viewer.prev_button.invoke()
        assert panel._selected_image_ref() == first

        saved: list[str] = []
        original = flow.controller.record_rating
        monkeypatch.setattr(
            flow.controller,
            "record_rating",
            lambda ref, *args: (saved.append(ref), original(ref, *args))[1],
        )
        five = [w for w in _walk(window) if isinstance(w, ttk.Radiobutton)][-1]
        pump_until(root, lambda: not five.instate(["disabled"]))
        five.invoke()
        assert panel.rating_var.get() == 5
        viewer_button(window, "Save & Next").invoke()
        assert saved == [first]
        assert panel._selected_image_ref() != first  # the panel's own advance
        assert inspector.viewer_window is window
        assert inspector.current_path() == panel._selected_image_ref()
    finally:
        inspector.dock()
        root.withdraw()


def test_review_viewer_navigates_and_decides_with_the_tab_handlers(tk_root, tmp_path):
    from src.gui.view_contracts.review_workspace_contract import ViewFilter
    from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
    from tests.gui_v2.test_review_lifecycle_621_gui import _attach_writer, _evidence_rows
    from tests.gui_v2.test_review_lifecycle_621_gui import _png as tagged_png

    tk_root.geometry("1400x900")
    tk_root.deiconify()
    tab = ReviewTabFrame(tk_root)
    tab.pack(fill="both", expand=True)
    paths = [
        tagged_png(tmp_path / f"review-{i}.png", i * 50, payload={"prompt": "a portrait"})
        for i in range(4)
    ]
    try:
        writer = _attach_writer(tab, tmp_path)
        saved: list[dict] = []

        def save_review_feedback(payload):
            saved.append(payload)
            return SimpleNamespace(run_id=f"run-{len(saved)}", metadata={})

        learning = SimpleNamespace(
            save_review_feedback=save_review_feedback,
            get_prior_review_summary=lambda _path: {"user_rating": saved[-1] and 5}
            if saved
            else None,
        )
        tab._resolve_learning_controller = lambda: learning
        tab._set_selected_images(paths)
        inspector = tab.preview
        pump_until(tk_root, lambda: inspector.current_path() == str(paths[0]))
        inspector.detach()
        window, viewer = inspector.viewer_window, inspector.viewer
        assert viewer.prev_button.instate(["disabled"])

        viewer.next_button.invoke()
        assert tab._selected_image_path == paths[1]
        assert tab.images_list.curselection() == (1,)
        pump_until(tk_root, lambda: shown(inspector, str(paths[1])))

        retain = viewer_button(window, "Retain (R)")
        pump_until(tk_root, lambda: not retain.instate(["disabled"]))
        retain.invoke()
        assert tab._session.filter_counts()[ViewFilter.RETAINED] == 1
        assert len(_evidence_rows(writer)) == 1
        advanced = tab._selected_image_path
        assert advanced != paths[1]  # the tab advances after a decision, as before
        assert inspector.viewer_window is window and inspector.current_path() == str(advanced)

        window.focus_force()
        tk_root.update()
        window.event_generate("<Key-d>")  # the tab's own shortcut works in the viewer
        pump_until(tk_root, lambda: tab._session.filter_counts()[ViewFilter.ARCHIVED] == 1)
        assert inspector.viewer_window is window and window.winfo_exists()

        # The rating value and Save rating are the tab's own control and handler.
        spin = [w for w in _walk(window) if isinstance(w, ttk.Spinbox)][0]
        spin.set("5")
        assert tab.rating_var.get() == 5
        pump_until(tk_root, lambda: tab._image_ready)
        rated = tab._selected_image_path
        before = len(saved)
        viewer_button(window, "Save rating").invoke()
        assert len(saved) == before + 1
        assert tab._selected_image_path == rated  # saving a rating does not advance, as before
        pump_until(tk_root, lambda: "Rating: 5" in viewer.status_text())
    finally:
        tab.destroy()


def test_history_keeps_one_window_when_the_selection_changes_from_image_to_video(tk_root, tmp_path):
    from src.gui.app_state_v2 import AppStateV2
    from src.gui.job_history_panel_v2 import JobHistoryPanelV2
    from tests.gui_v2.test_job_history_panel_v2 import _make_entry

    tk_root.geometry("1400x700")
    tk_root.deiconify()
    panel = JobHistoryPanelV2(tk_root, app_state=AppStateV2())
    panel.pack(fill="both", expand=True)
    panel.show_artifact_var.set(True)
    image = _png(tmp_path / "recorded.png")
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"not decodable; the viewer reports it")
    first, second = _make_entry("image-job"), _make_entry("video-job")
    first.result = {"artifact": {"artifact_type": "image", "primary_path": image}}
    second.result = {"artifact": {"artifact_type": "video", "primary_path": str(clip)}}
    try:
        panel._populate_history([first, second])
        rows = panel.history_tree.get_children()
        panel.history_tree.selection_set(rows[0])
        pump_until(tk_root, lambda: panel.artifact_thumbnail.current_path() == image)
        inspector = panel.artifact_thumbnail
        pump_until(tk_root, lambda: inspector.winfo_ismapped())
        inspector.detach()
        window = inspector.viewer_window

        inspector.viewer.next_button.invoke()
        pump_until(tk_root, lambda: inspector.current_path() == str(clip))
        assert panel.history_tree.selection() == (rows[1],)
        assert inspector.viewer_window is window and window.winfo_exists()
        pump_until(tk_root, lambda: inspector.model.renderable)

        inspector.viewer.prev_button.invoke()
        pump_until(tk_root, lambda: shown(inspector, image))
        assert inspector.viewer_window is window
    finally:
        panel.destroy()


def test_recent_video_outputs_viewer_navigates_the_outputs_list(tk_root, tmp_path, monkeypatch):
    from src.gui.view_contracts import edit_work_runner
    from src.gui.views.video_workflow_recent_outputs_panel_v2 import WorkflowRecentOutputsPanel
    from tests.gui_v2 import test_pr_vid_ux_314_recent_outputs_panel as recent

    monkeypatch.setattr(edit_work_runner, "coordinator_factory", edit_work_runner._tk_coordinator)
    outputs = [recent._output(tmp_path, "newest"), recent._output(tmp_path, "older")]
    tk_root.geometry("1400x500")
    tk_root.deiconify()
    panel = WorkflowRecentOutputsPanel(
        tk_root, list_outputs=lambda: outputs, decode=recent._decode_recorder([])
    )
    panel.pack(fill="both", expand=True)
    try:
        panel.request_refresh()
        inspector = panel.preview
        pump_until(tk_root, lambda: inspector.current_path() == outputs[0].video_path)
        inspector.detach()
        window = inspector.viewer_window
        inspector.viewer.next_button.invoke()
        pump_until(tk_root, lambda: inspector.current_path() == outputs[1].video_path)
        assert panel.tree.selection() == ("job-older",)
        assert inspector.viewer_window is window
        assert inspector.viewer.next_button.instate(["disabled"])
    finally:
        panel.destroy()


def test_qualification_viewer_rates_the_card_and_moves_between_pairs(view):  # noqa: F811
    window, root = view.window, view.root
    card = window.cards[0]
    inspector = card.media
    pump_until(root, lambda: inspector.winfo_ismapped() and inspector.current_path() is not None)
    inspector.detach()
    detached = inspector.viewer_window
    try:
        four = [w for w in _walk(detached) if isinstance(w, ttk.Radiobutton)][3]
        four.invoke()
        assert card.rating.get() == 4
        draft = view.controller.get_review_draft(card.sample.image_ref)
        assert draft["overall_rating"] == 4  # the card's own staging path

        first = card.sample.image_ref
        inspector.viewer.next_button.invoke()
        assert window.index == 1
        pump_until(root, lambda: inspector.current_path() == window.cards[0].sample.image_ref)
        assert inspector.current_path() != first and inspector.viewer_window is detached
        assert viewer_button(detached, "Save & Next Pair")
    finally:
        inspector.dock()


def test_staged_curation_viewer_decides_with_the_tab_handler(tmp_path):
    from unittest.mock import patch

    from src.gui.app_state_v2 import AppStateV2
    from src.gui.views.learning_tab_frame_v2 import LearningTabFrame
    from src.learning.discovered_review_models import (
        DiscoveredReviewExperiment,
        DiscoveredReviewItem,
    )
    from src.learning.discovered_review_store import DiscoveredReviewStore
    from src.services.ui_state_store import UIStateStore
    from tests.gui_v2 import test_learning_tab_state_persistence as state_tests
    from tests.gui_v2.tk_test_utils import get_shared_tk_root

    root = get_shared_tk_root()
    if root is None:
        pytest.skip("Tk display unavailable")
    paths = [_png(tmp_path / f"candidate-{i}.png", i * 90) for i in range(2)]
    module = "src.gui.views.learning_tab_frame_v2"
    with (
        patch(f"{module}.get_ui_state_store", return_value=UIStateStore(tmp_path / "ui.json")),
        patch(f"{module}.get_learning_experiments_root", return_value=tmp_path / "experiments"),
    ):
        tab = LearningTabFrame(
            root,
            app_state=AppStateV2(),
            pipeline_controller=state_tests._StubPipelineController(),
        )
        try:
            store = DiscoveredReviewStore(tmp_path / "discovered")
            tab.learning_controller._discovered_review_store = store
            items = [
                DiscoveredReviewItem(item_id=f"item-{i}", artifact_path=path, stage="txt2img")
                for i, path in enumerate(paths)
            ]
            store.save_group(
                DiscoveredReviewExperiment(
                    group_id="g", display_name="G", stage="txt2img", prompt_hash="h", items=items
                )
            )
            root.deiconify()
            root.geometry("1500x950")
            tab.pack(fill="both", expand=True)
            tab._mode_notebook.select(tab._staged_tab_frame)
            tab._on_staged_open_group("g")
            inspector = tab._staged_preview_thumbnail
            inspector._mapped(SimpleNamespace(widget=inspector))
            pump_until(root, lambda: inspector.current_path() == paths[0])
            inspector.detach()
            window = inspector.viewer_window

            inspector.viewer.next_button.invoke()
            assert tab._staged_candidate_tree.selection() == ("item-1",)
            pump_until(root, lambda: inspector.current_path() == paths[1])
            viewer_button(window, "Reject").invoke()
            events = store.load_selection_events("g")
            assert [(e.candidate_id, e.decision) for e in events] == [("item-1", "rejected_hard")]
            assert tab._staged_candidate_tree.selection() == ("item-1",)  # no auto-advance
            pump_until(root, lambda: "rejected hard" in inspector.viewer.status_text())
            assert inspector.viewer_window is window
        finally:
            tab.destroy()
            root.withdraw()
