"""One driver for tests that work the Video Workflow tab (AUDIT-28A).

Tests used to reach into ``VideoWorkflowTabFrameV2`` through its private names (``tab._on_submit``,
``tab._run_summary`` ...).  When logic moves out of the tab, every such test would break.  A test now says
``drive(tab).submit()`` and only this file knows which private name sits behind it, so a later move changes
one line here.

Prefer the tab's public methods (``select_task``, ``select_view``, ``visible_card_ids``,
``get_video_workflow_state``, ``set_source_image_path`` ...) directly; the driver is for what the tab offers
no public way to do or to read.  ``tests/system/test_video_tab_private_reach_ceiling.py`` stops tests from
reaching ``tab._`` outside this file. ``drive_part(panel)`` does the same for the panels of the tab.  Nothing here starts Comfy, a model, a GPU or a network call.
"""

from __future__ import annotations

from typing import Any


class _Read:
    """A private attribute of the tab, offered under a plain name (readable and settable)."""

    def __init__(self, private: str) -> None:
        self._private = private

    def __get__(self, driver: Any, owner: type | None = None) -> Any:
        if driver is None:
            return self
        return getattr(driver.tab, self._private)

    def __set__(self, driver: Any, value: Any) -> None:
        setattr(driver.tab, self._private, value)


class _Call:
    """A private method, offered under a plain name (a test may replace it)."""

    def __init__(self, private: str) -> None:
        self._private = private

    def __get__(self, driver: Any, owner: type | None = None) -> Any:
        if driver is None:
            return self
        return getattr(driver.tab, self._private)

    def __set__(self, driver: Any, value: Any) -> None:
        setattr(driver.tab, self._private, value)


class _LayoutParts:
    """Read-only names for the frames and scroll areas of the tab's layout (layout and scroll tests)."""

    _PARTS = frozenset(
        {
            "body_frame",
            "controls_frame",
            "discovered_tab_frame",
            "staged_action_frame",
            "staged_derive_frame",
            "staged_review_frame",
            "staged_notes_text",
            "media_scroll",
            "body_scroll",
            "workspace_scroll",
        }
    )

    def __init__(self, tab: Any) -> None:
        object.__setattr__(self, "_tab", tab)

    def __getattr__(self, name: str) -> Any:
        if name not in self._PARTS:
            raise AttributeError(name)
        return getattr(self._tab, "_" + name)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("layout parts are read-only")


class VideoTabDriver:
    """Wraps one ``VideoWorkflowTabFrameV2``; ``driver.tab`` is the tab itself for public use."""

    def __init__(self, tab: Any) -> None:
        self.tab = tab

    # ---- what a user does
    submit = _Call("_on_submit")
    queue = _Call("_on_queue")
    preview_plan = _Call("_on_preview_plan")
    browse_source = _Call("_on_browse_source")
    runtime_chip_clicked = _Call("_on_runtime_chip")
    batch_queued = _Call("_on_batch_queued")
    select_frame_count = _Call("_select_frame_count")
    refresh_composed = _Call("_refresh_composed")

    def set_text(self, widget: Any, value: str) -> None:
        self.tab._set_text_value(widget, value)

    def select_workflow(self) -> None:
        """Apply the workflow now named in the workflow box (what picking it in the list does)."""
        self.tab._on_workflow_selected(None)

    # ---- refreshes and hooks the tab runs on its own
    refresh_summary = _Call("_refresh_workspace_summary")
    refresh_queue_gate = _Call("_refresh_queue_gate")
    readiness_rendered = _Call("_on_readiness_rendered")
    invalidate_experiment_preview = _Call("_invalidate_experiment_preview")
    apply_workflow_capabilities = _Call("_apply_workflow_capabilities")
    apply_library_handoff = _Call("_apply_library_handoff")
    restore_form_for_storyboard = _Call("_restore_form_for_storyboard")
    alignment_media_allowed = _Call("_alignment_media_allowed")
    apply_suggestions = _Call("_apply_suggestions")
    continue_rows = _Call("_continue_rows")
    continue_to_picture = _Call("_continue_to_picture")
    fail = _Call("_fail")
    manage_recipes = _Call("_manage_recipes")
    on_browse_pose_video = _Call("_on_browse_pose_video")
    on_continue_queued = _Call("_on_continue_queued")
    on_readiness_chip = _Call("_on_readiness_chip")
    open_conditioning_preview = _Call("_open_conditioning_preview")
    open_motion_conversion = _Call("_open_motion_conversion")
    read_alignment_inputs = _Call("_read_alignment_inputs")
    readiness_media_allowed = _Call("_readiness_media_allowed")

    # ---- more of the tab (AUDIT-28C)
    action_bar = _Call("_action_bar")
    apply_frame_count_choices = _Call("_apply_frame_count_choices")
    camera_rows = _Call("_camera_rows")
    motion_batch_dialog = _Call("_motion_batch_dialog")
    motion_library_ports = _Call("_motion_library_ports")
    on_browse_end_anchor = _Call("_on_browse_end_anchor")
    on_duration_entered = _Call("_on_duration_entered")
    on_experiment_queued = _Call("_on_experiment_queued")
    on_preset_chosen = _Call("_on_preset_chosen")
    on_tab_shown = _Call("_on_tab_shown")
    on_workflow_id_changed = _Call("_on_workflow_id_changed")
    open_motion_batch = _Call("_open_motion_batch")
    refresh_conditioning_status = _Call("_refresh_conditioning_status")
    refresh_motion_library = _Call("_refresh_motion_library")
    refresh_run_summary = _Call("_refresh_run_summary")
    refresh_suggested_line = _Call("_refresh_suggested_line")
    setting_tooltips = _Call("_setting_tooltips")

    # ---- reads
    queue_route = _Call("_queue_route")
    queue_block_reason = _Call("_queue_block_reason")
    current_lineage = _Call("_current_lineage")
    read_batch_form = _Call("_read_batch_form")
    read_plan_form = _Call("_read_plan_form")
    experiment_controller = _Call("_experiment_controller")

    def card(self, card_id: str) -> Any:
        return self.tab._cards.cards[card_id]

    def sequence_rows(self) -> list[Any]:
        """The shot rows of the sequence panel (the live list, so rows added later show up on the next call)."""
        return self.tab.sequence_panel._rows

    def workflow_record(self) -> dict[str, Any]:
        """The catalog record of the workflow now shown in the workflow box (empty if none)."""
        return self.tab._workflow_map.get(self.tab.workflow_var.get().strip(), {})

    # ---- parts and state of the tab
    run_summary = _Read("_run_summary")
    batch_session = _Read("_batch_session")
    plan_preview_session = _Read("_plan_preview_session")
    experiment_session = _Read("_experiment_session")
    cards = _Read("_cards")
    pins = _Read("_pins")
    row_widgets = _Read("_row_widgets")
    driver_host = _Read("_driver_host")
    continue_host = _Read("_continue_host")
    header_frame = _Read("_header_frame")
    advanced_frame = _Read("_advanced_frame")
    create_view = _Read("_create_view")
    workflow_map = _Read("_workflow_map")
    workflow_label_to_id = _Read("_workflow_label_to_id")
    source_bundle = _Read("_source_bundle")
    source_crop_photo = _Read("_source_crop_photo")
    library_binding = _Read("_library_binding")
    library_bound_path = _Read("_library_bound_path")
    end_aside = _Read("_end_aside")
    conditioning_preview_window = _Read("_conditioning_preview_window")
    frame_count_labels = _Read("_frame_count_labels")
    motion_conversion_dialog = _Read("_motion_conversion_dialog")
    preset_id = _Read("_preset_id")
    readiness_opened = _Read("_readiness_opened")
    recent_controller = _Read("_recent_controller")
    requested_seconds = _Read("_requested_seconds")
    rerun = _Read("_rerun")
    rerun_host = _Read("_rerun_host")
    task = _Read("_task")
    confirm = _Read("_confirm")  # a test replaces it to answer the tab's questions

    def layout_parts(self) -> _LayoutParts:
        """Read-only view of the frames and scroll areas that make up the tab's layout."""
        return _LayoutParts(self.tab)


class VideoPartDriver:
    """Wraps one panel of the tab (sequence, batch, experiment, motion prep, readiness, ...)."""

    def __init__(self, part: Any) -> None:
        self.tab = part  # the wrapped panel, under the name the descriptors read

    accept_media = _Call("_accept_media")
    candidate_widgets = _Call("_candidate_widgets")
    capture_storyboard = _Call("_capture_storyboard")
    changed = _Call("_changed")
    duplicate_row = _Call("_duplicate_row")
    fill_defaults = _Call("_fill_defaults")
    layout_frames = _Call("_layout_frames")
    move_row = _Call("_move_row")
    on_cancel = _Call("_on_cancel")
    on_clear = _Call("_on_clear")
    on_exclude_blocked = _Call("_on_exclude_blocked")
    on_prepare = _Call("_on_prepare")
    on_preview = _Call("_on_preview")
    on_progress = _Call("_on_progress")
    on_queue = _Call("_on_queue")
    on_review_clicked = _Call("_on_review_clicked")
    on_scale = _Call("_on_scale")
    on_select_folder = _Call("_on_select_folder")
    on_selection = _Call("_on_selection")
    preview_storyboard = _Call("_preview_storyboard")
    read_form = _Call("_read_form")
    relevant = _Call("_relevant")
    remove_row = _Call("_remove_row")
    review_job_id = _Call("_review_job_id")
    rows = _Call("_rows")
    runner = _Call("_runner")
    runs = _Call("_runs")
    save_storyboard = _Call("_save_storyboard")
    select_length = _Call("_select_length")
    session = _Call("_session")
    thumb_labels = _Call("_thumb_labels")
    thumb_runner = _Call("_thumb_runner")
    use_selected_workflow = _Call("_use_selected_workflow")
    vars = _Call("_vars")


drive = VideoTabDriver
drive_part = VideoPartDriver

__all__ = ["VideoPartDriver", "VideoTabDriver", "drive", "drive_part"]
