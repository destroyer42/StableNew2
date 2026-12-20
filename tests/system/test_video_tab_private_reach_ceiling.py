"""AUDIT-28A: the number of private reaches into the Video Workflow tab from tests may not grow.

A "reach" is a private name on the tab or one of its panels (``tab._name``, ``panel._name`` ...)
in a test file that imports ``VideoWorkflowTabFrameV2``,
``video_workflow_tab_frame_v2`` or ``make_video_313``.  Tests go through ``tests/helpers/video_tab_driver.py``
(``drive(tab).submit()``), the one place that names the tab's privates, so the later move of logic out of
the tab changes one helper instead of dozens of tests.
"""

from __future__ import annotations

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
DRIVER = TESTS / "helpers" / "video_tab_driver.py"

# This ceiling may only go down.  Migrate more files to the driver and lower it; never raise it.
MAX_PRIVATE_REACHES = 0

_IMPORTS = ("VideoWorkflowTabFrameV2", "video_workflow_tab_frame_v2", "make_video_313")
# The tab under the names tests give it, and its panels (``sequence_panel``, ``batch_panel`` ...).
_REACH = re.compile(
    r"\b((?:tab|panel|frame|video|video_tab|workflow_tab|[a-z]\w*_panel)\._[A-Za-z]\w*)"
)

# Widgets that share those names in the same files but are not the Video Workflow tab: not counted.
# Keyed by test file; add an entry only for another widget, never for the video tab or one of its panels.
_NOT_THE_VIDEO_TAB: dict[str, frozenset[str]] = {
    "gui_v2/test_action_explainer_panels_v2.py": frozenset(
        {
            "tab._rework_tooltip",
            "tab._staged_review_buttons",
        }
    ),
    "gui_v2/test_focused_operator_workspace_110.py": frozenset(
        {
            "panel._body",
            "panel._bundle_button",
            "panel._deferred_refresh_id",
            "panel._level_combo",
            "panel._on_preview_checkbox_changed",
            "panel._on_return_key",
            "panel._preview_label_min_width",
            "panel._refresh_job",
            "panel._refresh_severity",
            "panel._set_expanded",
            "panel._severity_label",
            "panel._show_preview_var",
            "tab._body_scroll",
            "tab._on_image_select",
            "tab._selected_image_path",
            "tab._set_selected_images",
            "tab._show_image",
            "tab._workspace_scroll",
        }
    ),
    "gui_v2/test_pr_vid_seq_331a_sequence_ui.py": frozenset(
        {
            "panel._action_bar",
            "panel._pick_sequence_ledger",
            "video._progress",
        }
    ),
    "gui_v2/test_pr_vid_ux_313_make_video.py": frozenset(
        {
            "panel._entries",
            "panel._history_action_state",
            "panel._on_send_to_svd",
            "panel._on_send_to_video_workflow",
            "panel._selected_job_id",
        }
    ),
    "gui_v2/test_v1_rerun_with_tweaks_ui.py": frozenset(
        {
            "panel._on_rerun_with_tweaks",
        }
    ),
    "gui_v2/test_video_experiment_review_window_211.py": frozenset(
        {
            "panel._entries",
            "panel._history_menu",
            "panel._on_review_video_experiment",
            "panel._selected_job_id",
            "panel._update_action_buttons",
        }
    ),
    "gui_v2/test_vux4_motion_library_tab.py": frozenset(
        {
            "panel._ask_import_options",
            "panel._on_batch_convert",
            "panel._on_convert",
            "panel._on_harvest",
        }
    ),
}


def _reaches() -> dict[str, int]:
    found: dict[str, int] = {}
    for path in sorted(TESTS.rglob("*.py")):
        if path == DRIVER or path == Path(__file__).resolve():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if not any(name in text for name in _IMPORTS):
            continue
        relative = path.relative_to(TESTS).as_posix()
        other = _NOT_THE_VIDEO_TAB.get(relative, frozenset())
        count = sum(reach not in other for reach in _REACH.findall(text))
        if count:
            found[relative] = count
    return found


def test_private_reaches_into_the_video_tab_do_not_grow():
    found = _reaches()
    total = sum(found.values())
    worst = sorted(found.items(), key=lambda item: -item[1])[:5]
    assert total <= MAX_PRIVATE_REACHES, (
        f"{total} private reaches (tab._...) into the Video Workflow tab, ceiling "
        f"{MAX_PRIVATE_REACHES}; use tests/helpers/video_tab_driver.py. Most: {worst}"
    )
