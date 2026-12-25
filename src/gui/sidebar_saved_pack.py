# Subsystem: GUI
# Role: Keeps the Pipeline card's PromptPack list current when a pack is saved in Prompt (UXM-04).

"""A pack saved in Prompt joins the Pipeline card's list, which Generate reads, without a folder scan.

Only the saved file is read, on the screen thread; the card's selection stays.
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import Any


def follow_saved_packs(panel: Any, app_state: Any) -> None:
    """Have ``panel`` take in each pack that ``app_state`` reports as saved."""

    app_state.subscribe("pack_saved", lambda: add_saved_pack(panel, app_state.saved_pack_path))


def add_saved_pack(panel: Any, pack_path: Path) -> None:
    """Add or update one saved pack. A file a folder scan would not list changes nothing."""

    adapter = panel.prompt_pack_adapter
    summary = adapter.load_summary(pack_path) if adapter else None
    if summary is None:
        return
    key = os.path.normcase(str(summary.path))
    listed, others = None, []
    for known in panel._prompt_summaries:
        if os.path.normcase(str(known.path)) == key:
            listed = known
        else:
            others.append(known)
    if listed is not None:  # keep its spelling: the selection and saved lists go by name
        summary = replace(summary, name=listed.name, path=listed.path)
    if panel._filter_visible_prompt_summaries([summary]):
        others.append(summary)
    elif listed is not None:
        panel._hidden_prompt_pack_count += 1
    panel._prompt_summaries = sorted(others, key=lambda item: item.name.lower())
    panel._preview_cache.pop(summary.path, None)
    panel._manual_pack_names = None  # as Refresh: an older name list would leave the new pack out
    panel._populate_packs_for_selected_list(rescan=False)
