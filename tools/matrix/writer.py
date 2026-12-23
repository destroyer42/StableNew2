"""Write ``matrix_features.json`` and ``matrix_timings.json`` into the private catalogue folder.

M0 records no runs, so no cell carries a check state and no timing.  Entries a later package already wrote are kept as
they are (a probe refresh never erases a run's record).  A cell is ``validated`` only when its ledger rows are all
USABLE, or when the owner's verdict and the judged run meet the same bar (M7, ``sittings.owner_states``); the owner's FAIL
always takes it away.  A check state is never turned into "validated".
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from tools.matrix.probe import CHECK_STATES, CellResult

DEFAULT_OUT = Path("docs/private/model-catalogue/data")
FEATURES_FILE = "matrix_features.json"
TIMINGS_FILE = "matrix_timings.json"
FEATURES_SCHEMA = "matrix.features"
TIMINGS_SCHEMA = "matrix.timings"


def _read(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class ForeignFileError(RuntimeError):
    """An existing file in the output folder is not a matrix file; nothing is written."""


_SCHEMAS = {FEATURES_FILE: FEATURES_SCHEMA, TIMINGS_FILE: TIMINGS_SCHEMA}


def check_not_foreign(path: Path) -> None:
    """Refuse to overwrite an existing file whose ``schema`` is not the matrix one (e.g. the catalogue's own data)."""

    if not path.exists():
        return
    expected = _SCHEMAS[path.name]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    found = data.get("schema") if isinstance(data, dict) else None
    if found != expected:
        raise ForeignFileError(
            f"{path} exists and is not a matrix file (schema {found!r}, expected {expected!r}); nothing written"
        )


def _newest_owner(old: Any, new: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The verdict that counts, of the one in the file and this run folder's: newest date, on one date FAIL, else new."""

    known = [v for v in (old, new) if isinstance(v, Mapping) and v.get("date")]
    if not known:
        return None
    ranked = [(str(v["date"]), v.get("verdict") == "FAIL", i) for i, v in enumerate(known)]
    return dict(known[max(ranked)[2]])


def build_features(
    results: Sequence[CellResult],
    plan: dict[str, Any],
    previous: dict[str, Any],
    runs: Mapping[str, Mapping[str, Any]] | None = None,
    owner: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """``runs`` (M3): the latest run record per cell id.  ``ran_pass``/``ran_fail`` become ``check_state``; a failed
    job leaves it as it was and shows in ``last_run``.  Without ``runs`` the output is exactly the M0 one.
    ``owner`` (M7): the owner's verdict per cell id, shown as ``owner_verdict``."""

    old = {c["cell"]: c for c in previous.get("cells", []) if isinstance(c, dict) and "cell" in c}
    cells = []
    for r in results:
        state = old.get(r.cell, {}).get("check_state")
        if state not in CHECK_STATES:
            state = None  # anything else (including "validated") is dropped
        last = (runs or {}).get(r.cell)
        if last is not None and last.get("state") in CHECK_STATES:
            state = last["state"]
        entry = {
            "cell": r.cell,
            "family": r.family,
            "feature": r.feature,
            "probe": r.outcome,
            "reason": r.reason,
            "workflow_id": r.workflow_id,
            "check_state": state,
            "validated": r.validated,
            "ledger_ids": list(r.ledger_ids),
            "ledger_status": dict(r.ledger_status),
        }
        if last is not None:
            entry["last_run"] = {
                k: last.get(k)
                for k in ("tier", "state", "error", "batch_id", "digest", "duration_ms")
            }
        verdict = _newest_owner(old.get(r.cell, {}).get("owner_verdict"), (owner or {}).get(r.cell))
        if verdict is not None:
            if verdict.get("validated") and state != "ran_pass":
                verdict.update(validated=False, why="the cell's last run did not pass its checks")
            entry["owner_verdict"] = verdict
            entry["validated"] = verdict.get("verdict") != "FAIL" and (
                r.validated or verdict.get("validated") is True
            )
        cells.append(entry)
    return {
        "schema": FEATURES_SCHEMA,
        "version": 1,
        "plan_digest": plan["digest"],
        "main_sha": plan["main_sha"],
        "cells": cells,
    }


TIMING_KEYS = (
    "tier",
    "state",
    "duration_ms",
    "peaks",
    "image_performance",
    "video_stage_timings",
    "batch_id",
    "digest",
)


def build_timings(
    plan: dict[str, Any],
    previous: dict[str, Any],
    new_runs: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Existing entries are kept; a cell run again replaces only its own entry."""

    runs = previous.get("runs", {})
    runs = dict(runs) if isinstance(runs, dict) else {}
    for cell, record in (new_runs or {}).items():
        runs[cell] = {k: record.get(k) for k in TIMING_KEYS}
    return {
        "schema": TIMINGS_SCHEMA,
        "version": 1,
        "plan_digest": plan["digest"],
        "runs": runs if isinstance(runs, dict) else {},
    }


def write_catalogue(
    results: Sequence[CellResult],
    plan: dict[str, Any],
    out_dir: Path,
    runs: Mapping[str, Mapping[str, Any]] | None = None,
    owner: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    features_path = out_dir / FEATURES_FILE
    timings_path = out_dir / TIMINGS_FILE
    check_not_foreign(features_path)  # both checked before either is written
    check_not_foreign(timings_path)
    features = build_features(results, plan, _read(features_path), runs, owner)
    timings = build_timings(plan, _read(timings_path), runs)
    out_dir.mkdir(parents=True, exist_ok=True)
    for path, document in ((features_path, features), (timings_path, timings)):
        path.write_text(
            json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
    return features_path, timings_path
