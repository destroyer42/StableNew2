"""One driver for tests that work the Video Workflow tab (AUDIT-28A).

Tests used to reach into ``VideoWorkflowTabFrameV2`` through its private names (``tab._on_submit``,
``tab._run_summary`` ...).  When logic moves out of the tab, every such test would break.  A test now says
``drive(tab).submit()`` and only this file knows which private name sits behind it, so a later move changes
one line here.

Prefer the tab's public methods (``select_task``, ``select_view``, ``visible_card_ids``,
``get_video_workflow_state``, ``set_source_image_path`` ...) directly; the driver is for what the tab offers
no public way to do or to read.  ``tests/system/test_video_tab_private_reach_ceiling.py`` stops tests from
reaching ``tab._`` outside this file.  Nothing here starts Comfy, a model, a GPU or a network call.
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
    """A private method of the tab, offered under a plain name."""

    def __init__(self, private: str) -> None:
        self._private = private

    def __get__(self, driver: Any, owner: type | None = None) -> Any:
        if driver is None:
            return self
        return getattr(driver.tab, self._private)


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

    # ---- reads
    queue_route = _Call("_queue_route")
    queue_block_reason = _Call("_queue_block_reason")
    current_lineage = _Call("_current_lineage")
    read_batch_form = _Call("_read_batch_form")
    read_plan_form = _Call("_read_plan_form")
    experiment_controller = _Call("_experiment_controller")

    def card(self, card_id: str) -> Any:
        return self.tab._cards.cards[card_id]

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
    confirm = _Read("_confirm")  # a test replaces it to answer the tab's questions


drive = VideoTabDriver

__all__ = ["VideoTabDriver", "drive"]
