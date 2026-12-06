"""The first, minimal analysis pass: ``speed.csv`` into a per-checkpoint speed table, and a model-free metrics stub.

The full analysis (Plackett-Luce fit, bootstrap, variety, refusal and first-try rates, the report) is a later package
(IMG-BAKEOFF-A). This one only reads what the run already wrote and adds no model, no network and no GPU:

* ``speed_summary.csv``: per checkpoint, the warm and cold median seconds per image, from rows measured at a PCIe link of x16
  (design section 8: a row at a narrower link is marked and kept out of the table).
* ``metrics.csv``: per finished picture, its size, bytes, mean and spread of luminance and the flat-card flag. Variety (image
  embeddings) is not computed here.
"""

from __future__ import annotations

import csv
import json
import statistics
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from tools.qualification.img_bakeoff import state as state_mod
from tools.qualification.img_bakeoff.run import SPEED_COLUMNS, looks_like_flat_card

SUMMARY_COLUMNS = (
    "checkpoint",
    "n_warm",
    "warm_median_s",
    "n_cold",
    "cold_median_s",
    "n_excluded_not_x16",
    "n_not_completed",
)
METRIC_COLUMNS = (
    "checkpoint",
    "prompt",
    "seed_index",
    "status",
    "width",
    "height",
    "bytes",
    "luma_mean",
    "luma_std",
    "flat_card_candidate",
)


def read_speed(run_dir: Path) -> list[dict[str, str]]:
    path = Path(run_dir) / "speed.csv"
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _seconds(row: dict[str, str]) -> float | None:
    try:
        return float(row["wall_seconds"])
    except (KeyError, TypeError, ValueError):
        return None


def speed_summary(rows: Iterable[dict[str, str]]) -> list[dict[str, Any]]:
    """Per checkpoint: medians of the x16 rows of finished pictures, warm and cold apart, and what was left out."""

    by_checkpoint: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        by_checkpoint.setdefault(row["checkpoint"], []).append(row)
    table = []
    for checkpoint in sorted(by_checkpoint):
        mine = by_checkpoint[checkpoint]
        finished = [
            r
            for r in mine
            if r["status"] in (state_mod.DONE, state_mod.BLOCKED) and _seconds(r) is not None
        ]
        usable = [r for r in finished if r.get("x16") != "no"]
        warm = [_seconds(r) for r in usable if r["cold"] == "warm"]
        cold = [_seconds(r) for r in usable if r["cold"] == "cold"]
        table.append(
            {
                "checkpoint": checkpoint,
                "n_warm": len(warm),
                "warm_median_s": round(statistics.median(warm), 1) if warm else "",
                "n_cold": len(cold),
                "cold_median_s": round(statistics.median(cold), 1) if cold else "",
                "n_excluded_not_x16": len(finished) - len(usable),
                "n_not_completed": len(mine) - len(finished),
            }
        )
    return table


def picture_metrics(path: Path) -> dict[str, Any]:
    import numpy as np
    from PIL import Image

    with Image.open(path) as image:
        width, height = image.size
        luma = np.asarray(image.convert("L"), dtype=float)
    return {
        "width": width,
        "height": height,
        "bytes": Path(path).stat().st_size,
        "luma_mean": round(float(luma.mean()), 2),
        "luma_std": round(float(luma.std()), 2),
        "flat_card_candidate": "yes" if looks_like_flat_card(path) else "no",
    }


def metrics_rows(run_dir: Path) -> list[dict[str, Any]]:
    """One row per picture the state log names (done or blocked); a picture that cannot be read is reported, not skipped."""

    rows = []
    latest = state_mod.StateFile(Path(run_dir) / "state.jsonl").latest()
    for line in sorted(
        latest.values(),
        key=lambda r: (r.get("checkpoint", ""), r.get("prompt", ""), r.get("seed_index", 0)),
    ):
        if line["status"] not in state_mod.HAS_PICTURE or line.get("chunk") == "C0":
            continue
        picture = Path(str(line.get("output", "")))
        picture = picture if picture.is_absolute() else Path(run_dir) / picture
        base = {k: line.get(k, "") for k in ("checkpoint", "prompt", "seed_index", "status")}
        try:
            rows.append({**base, **picture_metrics(picture)})
        except (OSError, ValueError) as exc:
            rows.append({**base, "flat_card_candidate": f"unreadable ({type(exc).__name__})"})
    return rows


def _write_csv(path: Path, columns: Sequence[str], rows: Iterable[dict[str, Any]]) -> None:
    import io

    from src.utils.atomic_io import atomic_write_text

    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    atomic_write_text(path, buffer.getvalue())


def analyze(run_dir: Path) -> dict[str, Any]:
    """Write ``speed_summary.csv`` and ``metrics.csv`` into the run folder; returns counts for the console."""

    run_dir = Path(run_dir)
    summary = speed_summary(read_speed(run_dir))
    metrics = metrics_rows(run_dir)
    _write_csv(run_dir / "speed_summary.csv", SUMMARY_COLUMNS, summary)
    _write_csv(run_dir / "metrics.csv", METRIC_COLUMNS, metrics)
    return {
        "checkpoints": len(summary),
        "pictures": len(metrics),
        "speed_columns": list(SPEED_COLUMNS),
    }


def summary_text(run_dir: Path) -> str:
    plan = (
        json.loads((Path(run_dir) / "plan.json").read_text(encoding="utf-8"))
        if (Path(run_dir) / "plan.json").is_file()
        else {}
    )
    lines = [
        f"run {str(plan.get('digest', ''))[:12]}: speed table (x16 rows of finished pictures only)"
    ]
    for row in speed_summary(read_speed(run_dir)):
        lines.append(
            f"  {row['checkpoint']:<20} warm {row['warm_median_s'] or '-':>6} s (n {row['n_warm']})  "
            f"cold {row['cold_median_s'] or '-':>6} s (n {row['n_cold']})  not x16 {row['n_excluded_not_x16']}  "
            f"not completed {row['n_not_completed']}"
        )
    return "\n".join(lines)
