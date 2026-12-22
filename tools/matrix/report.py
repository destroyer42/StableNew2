"""MATRIX-M3 report: regenerate ``matrix_features.json`` and ``matrix_timings.json`` from one run folder.

Reads only the run folder (``plan.json``, ``probe_results.json``, ``results.jsonl``).  Check states are ``ran_pass`` and
``ran_fail`` only; ``validated`` stays what the ledger says (M7), never a check result.
"""

from __future__ import annotations

import json
from pathlib import Path

from tools.matrix.probe import CellResult
from tools.matrix.readback import RESULTS_FILE, latest_results, load_results
from tools.matrix.writer import write_catalogue


def cell_results(run_dir: Path) -> list[CellResult]:
    raw = json.loads((run_dir / "probe_results.json").read_text(encoding="utf-8"))
    return [CellResult(**{**item, "ledger_ids": tuple(item.get("ledger_ids", ()))}) for item in raw]


def regenerate(run_dir: Path, out_dir: Path) -> tuple[Path, Path, int]:
    """Write both catalogue files; returns their paths and how many cells carry a run."""

    plan = json.loads((run_dir / "plan.json").read_text(encoding="utf-8"))
    runs: dict[str, dict] = {}
    for (cell, _tier), record in latest_results(load_results(run_dir / RESULTS_FILE)).items():
        runs[cell] = dict(record)  # a later tier of the same cell replaces the earlier one
    features, timings = write_catalogue(cell_results(run_dir), plan, out_dir, runs)
    return features, timings, len(runs)
