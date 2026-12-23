"""MATRIX-M3 report: regenerate ``matrix_features.json`` and ``matrix_timings.json`` from one run folder.

Reads only the run folder (``plan.json``, ``probe_results.json``, ``results.jsonl``, ``verdicts.jsonl``).  Check states are
``ran_pass`` and ``ran_fail`` only; ``validated`` comes from the ledger or from the owner's verdict at the usable bar (M7).
"""

from __future__ import annotations

from pathlib import Path

from tools.matrix import jsonl
from tools.matrix.probe import CellResult
from tools.matrix.sittings import owner_states, runs_by_cell
from tools.matrix.writer import write_catalogue


def cell_results(run_dir: Path) -> list[CellResult]:
    raw = jsonl.read_json(run_dir / "probe_results.json", list)
    return [CellResult(**{**item, "ledger_ids": tuple(item.get("ledger_ids", ()))}) for item in raw]


def regenerate(run_dir: Path, out_dir: Path) -> tuple[Path, Path, int]:
    """Write both catalogue files; returns their paths and how many cells carry a run."""

    plan = jsonl.read_json(run_dir / "plan.json", dict)
    runs = runs_by_cell(run_dir)
    features, timings = write_catalogue(
        cell_results(run_dir), plan, out_dir, runs, owner_states(run_dir)
    )
    return features, timings, len(runs)
