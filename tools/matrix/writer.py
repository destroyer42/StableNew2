"""Write ``features.json`` and ``timings.json`` into the private catalogue folder.

M0 records no runs, so no cell carries a check state and no timing.  Entries a later package already wrote are kept as
they are (a probe refresh never erases a run's record).  A cell is ``validated`` only when its ledger rows are all
USABLE; a check state is never turned into "validated".
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tools.matrix.probe import CHECK_STATES, CellResult

DEFAULT_OUT = Path("docs/private/model-catalogue/data")
FEATURES_FILE = "features.json"
TIMINGS_FILE = "timings.json"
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


def build_features(
    results: Sequence[CellResult], plan: dict[str, Any], previous: dict[str, Any]
) -> dict[str, Any]:
    old = {c["cell"]: c for c in previous.get("cells", []) if isinstance(c, dict) and "cell" in c}
    cells = []
    for r in results:
        state = old.get(r.cell, {}).get("check_state")
        if state not in CHECK_STATES:
            state = None  # anything else (including "validated") is dropped
        cells.append(
            {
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
        )
    return {
        "schema": FEATURES_SCHEMA,
        "version": 1,
        "plan_digest": plan["digest"],
        "main_sha": plan["main_sha"],
        "cells": cells,
    }


def build_timings(plan: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
    runs = previous.get("runs", {})
    return {
        "schema": TIMINGS_SCHEMA,
        "version": 1,
        "plan_digest": plan["digest"],
        "runs": runs if isinstance(runs, dict) else {},
    }


def write_catalogue(
    results: Sequence[CellResult], plan: dict[str, Any], out_dir: Path
) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    features_path = out_dir / FEATURES_FILE
    timings_path = out_dir / TIMINGS_FILE
    features = build_features(results, plan, _read(features_path))
    timings = build_timings(plan, _read(timings_path))
    for path, document in ((features_path, features), (timings_path, timings)):
        path.write_text(
            json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
    return features_path, timings_path
