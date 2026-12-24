"""What the PromptPack tab does when the ControlNet editor changes the current slot."""

from __future__ import annotations

from typing import Any


def store_units(tab: Any) -> None:
    """Keep the editor's ordered units in the current slot."""

    if tab._suppress_editor_change:
        return
    index = tab.workspace_state.get_current_slot_index()
    tab.workspace_state.set_slot_controlnet_units(index, tab.controlnet_picker.get_declaration())
    tab._mark_pack_modified()
    tab._refresh_metadata()


def remove_legacy_openpose(tab: Any) -> None:
    """The operator removed the slot's old OpenPose value; its units are not touched."""

    index = tab.workspace_state.get_current_slot_index()
    tab.workspace_state.set_slot_openpose(index, None)
    tab._mark_pack_modified()
    tab._refresh_metadata()
