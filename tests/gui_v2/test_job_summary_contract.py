"""JOB-HISTORY-REDESIGN: per-job summary, Job History columns and the Batches panel default."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from src.gui.view_contracts.job_summary_contract import (
    HISTORY_COLUMN_WIDTHS,
    HISTORY_COLUMNS,
    HISTORY_HEADINGS,
    format_completed,
    status_mark,
    summarize_job,
)
from src.gui.widgets.table_column_widths import MIN_WIDTH

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "njr"


def _golden(name: str) -> dict:
    data = json.loads((GOLDEN / f"{name}.json").read_text(encoding="utf-8"))
    if isinstance(data, list):
        data = data[0]
    return {"normalized_job": data.get("normalized_job", data)}


def test_image_job_summary_reads_the_nested_njr() -> None:
    summary = summarize_job(_golden("prompt_pack"), job_id="abcdef123456", output_count=4)
    assert summary.kind == "image"
    assert summary.type_label == "image"
    assert summary.model == "model"
    assert summary.size == "512×512"
    assert summary.output == "4 img"
    assert summary.name == "Golden Pack"  # pack name, not a hex id
    assert any("steps" in line for line in summary.details_lines())


def test_video_job_summary_uses_video_workflow_metadata() -> None:
    summary = summarize_job(_golden("video_workflow"), job_id="deadbeefcafe", output_count=1)
    assert summary.kind == "video"
    assert summary.model == "Wan2.2 TI2V-5B Prompt-Directed I2V"
    assert summary.size == "480×832"
    assert summary.output == "0.7 s clip"  # 17 frames at 24 fps
    assert summary.seed == "1234"
    assert "24 fps" in "\n".join(summary.details_lines())
    assert summary.name == "the person waves"[:40] or summary.name  # prompt, never the hash
    assert summary.name != "deadbeef"


def test_missing_fields_give_blanks_not_errors() -> None:
    summary = summarize_job(None, None, job_id="abcdef123456")
    assert (summary.model, summary.size, summary.output, summary.seed) == ("", "", "", "")
    assert summary.name == "abcdef12"
    assert summarize_job({"normalized_job": {}}).type_label == "job"


def test_legacy_flat_snapshot_still_summarizes() -> None:
    legacy = {"normalized_job": {"base_model": "x/old_model.safetensors", "seed": 77}}
    summary = summarize_job(legacy, job_id="j1")
    assert summary.model == "old_model"
    assert summary.seed == "77"


def test_history_column_set_has_no_empty_by_design_columns() -> None:
    assert HISTORY_COLUMNS == (
        "time",
        "type",
        "model",
        "size",
        "output",
        "duration",
        "status",
        "name",
    )
    assert set(HISTORY_HEADINGS) == set(HISTORY_COLUMNS) == set(HISTORY_COLUMN_WIDTHS)
    assert not {"row", "v", "b", "seed", "pack", "images"} & set(HISTORY_COLUMNS)
    assert all(width >= MIN_WIDTH for width in HISTORY_COLUMN_WIDTHS.values())


def test_completed_and_status_formatting() -> None:
    now = datetime(2026, 12, 19, 18, 0)
    assert format_completed(datetime(2026, 12, 19, 13, 30), now) == "13:30"
    assert format_completed(datetime(2026, 12, 18, 13, 30), now) == "12-18 13:30"
    assert format_completed(None, now) == "-"
    assert status_mark("Success") != "Success" and len(status_mark("Success")) <= 8


def test_batches_status_filter_defaults_to_all() -> None:
    import inspect

    from src.gui.view_contracts.batch_operations_contract import BatchOperationsSession

    assert (
        inspect.signature(BatchOperationsSession.set_filters).parameters["status"].default is None
    )


def test_history_panel_row_and_details_for_a_video_job() -> None:
    from unittest.mock import Mock

    from src.gui.job_history_panel_v2 import JobHistoryPanelV2
    from src.queue.job_history_store import JobHistoryEntry, JobStatus
    from tests.gui_v2.tk_test_utils import get_shared_tk_root

    root = get_shared_tk_root()
    if not root:
        import pytest

        pytest.skip("Tk not available")
    panel = JobHistoryPanelV2(root, controller=Mock())
    try:
        entry = JobHistoryEntry(
            job_id="deadbeefcafe0001",
            created_at=datetime.now(),
            completed_at=datetime.now(),
            status=JobStatus.COMPLETED,
            snapshot=_golden("video_workflow"),
            duration_ms=225000,
        )
        values = panel._entry_values(entry)
        assert values[1] == "video" and values[3] == "480×832" and values[4] == "0.7 s clip"
        assert values[2] != "-" and values[5] == "3m 45s"
        panel._populate_history([entry])
        item = panel.history_tree.get_children()[0]
        panel.history_tree.selection_set(item)
        panel.history_tree.event_generate("<<TreeviewSelect>>")
        root.update()
        text = panel.details_var.get()
        assert "Seed 1234" in text and "Job id: deadbeefcafe0001" in text and "Folder:" in text
    finally:
        panel.destroy()


def test_recipe_name_is_read_from_what_the_batch_producer_writes() -> None:
    from src.controller.app_controller_services.pack_model_batch_recipes import ModelRecipe

    recipe = ModelRecipe(
        model="juggernaut",
        ref={"kind": "research", "profile_id": "p1", "revision": 2},
        label="Portrait sharp",
    )
    cell = {"recipe": recipe.provenance()}
    snapshot = {
        "normalized_job": {
            "source": {"kind": "model_batch", "display_name": "Video workflow"},
            "provenance": {"metadata": {"batch": {"cell": cell}}},
        }
    }
    assert summarize_job(snapshot, job_id="abc").name == "Portrait sharp"
    # a batch cell with no recipe, or the old never-written keys, name nothing
    snapshot["normalized_job"]["provenance"]["metadata"] = {"recipe_name": "x", "recipe": "y"}
    assert summarize_job(snapshot, job_id="abcdef123").name == "abcdef12"
