"""The blind phone sitting of the IDENT-SCREEN stage I (reads the finished run and the CL-S1 baselines; no GPU).

One sitting of up to 60 items: the new pictures (3 arms x 12) plus the CL-S1 A3 (InstantID) and A4 (Klein in Forge) pictures
rated again, so the owner rates every method in one go and under the same blinding. The format, the questions, the metadata
stripping and the item ids are the CL-S1 sitting's (``char_lib_cls1.sittings``); only the task id, the choice of rows and the
reading of the answers are this module's. Which arm an item is stays in ``<task>.key.json`` on this PC.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tools.qualification.char_lib_cls1 import retry as cls1_retry
from tools.qualification.char_lib_cls1 import sittings as cls1_sittings
from tools.qualification.ident_screen import plan as plan_mod

TASK_ID = "ident-screen"
SittingRefused = cls1_sittings.SittingRefused
register = cls1_sittings.register
item_id = cls1_sittings.item_id


def _completed(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if row.get("status") == "completed" and row.get("path") and Path(row["path"]).is_file()
    ]


def new_rows(plan: Mapping[str, Any], workdir: Path) -> list[dict[str, Any]]:
    """The completed pictures of the stage I arms (their results and retries)."""

    rows: list[dict[str, Any]] = []
    for arm in plan_mod.arms_of(plan):
        rows += _completed(cls1_retry.merged_rows(workdir, arm))
    return rows


def baseline_rows(plan: Mapping[str, Any], screen_dir: Path) -> list[dict[str, Any]]:
    """The completed CL-S1 pictures of the re-rated baselines (A3, A4), read from the screen's run folder."""

    rows: list[dict[str, Any]] = []
    for arm in plan["sitting"]["rerated_baselines"]:
        rows += _completed(cls1_retry.merged_rows(screen_dir, arm))
    return rows


def build_sitting(
    plan: Mapping[str, Any],
    workdir: Path,
    screen_dir: Path,
    out_dir: Path,
    *,
    references: Mapping[str, Path],
) -> dict[str, Any]:
    """Build the one sitting under ``out_dir`` and return ``{task_id, spec, items}``.

    Refuses a run with no new picture, a total over the plan's limit, and a folder that already exists (answers are never
    rebuilt over).
    """

    limit = int(plan["sitting"]["max_items_per_sitting"])
    fresh = new_rows(plan, workdir)
    if not fresh:
        raise SittingRefused("the run has no completed picture to rate")
    rows = fresh + baseline_rows(plan, screen_dir)
    if len(rows) > limit:
        raise SittingRefused(f"{len(rows)} pictures are more than the sitting's {limit}")
    items = sorted(((item_id(row["job_id"]), row) for row in rows), key=lambda pair: pair[0])
    return cls1_sittings._write_sitting(
        plan, out_dir, TASK_ID, "Identity screen", items, references
    )


def answered(out_dir: Path) -> tuple[list[tuple[dict[str, Any], dict[str, str]]], list[str]]:
    """``(item key, values)`` of every answered item, and the sitting ids still without an answer file."""

    key_file = out_dir / f"{TASK_ID}.key.json"
    if not key_file.is_file():
        return [], [TASK_ID]
    key = json.loads(key_file.read_text(encoding="utf-8"))["key"]
    answers = out_dir / TASK_ID / "answers" / f"{TASK_ID}.json"
    if not answers.is_file():
        return [], [TASK_ID]
    doc = json.loads(answers.read_text(encoding="utf-8"))
    return [(key[a["item_id"]], dict(a["values"])) for a in doc.get("answers", [])], []
