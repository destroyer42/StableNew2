"""The cull: drop what fails, then the weakest, then balance again. Scores never cross angle buckets."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from tools.qualification.ident_score.score import BUCKETS, FLAG_MULTIPLE, FLAG_NO_FACE
from tools.qualification.lora_dataset.plan import (
    FRAMING_SHARE,
    ITEM_KEYS,
    VALUE_CAP,
    YAW_FLOOR,
    PlanRefused,
    cell_quotas,
)

SCHEMA = "stablenew.lora_dataset.cull/1"
MIN_FACE_PX = 300
SIZE_CHECKED = ("close_up", "waist_up")
LOWEST_SHARE = 0.15
FRAMING_TOLERANCE = 0.05


def check_thresholds(thresholds: Mapping[str, float] | float | None) -> dict[str, float]:
    """One number per bucket, given by the caller. There is no built-in threshold."""
    if isinstance(thresholds, (int, float)):
        return dict.fromkeys(BUCKETS, float(thresholds))
    missing = [bucket for bucket in BUCKETS if not thresholds or bucket not in thresholds]
    if thresholds is None or missing:
        raise PlanRefused(f"a threshold is needed for every bucket; missing {missing}")
    return {bucket: float(thresholds[bucket]) for bucket in BUCKETS}


def _first_failure(
    item: Mapping[str, Any], record: Mapping[str, Any], thresholds: Mapping[str, float]
) -> str | None:
    if FLAG_NO_FACE in record["flags"]:
        return "no_face"
    if FLAG_MULTIPLE in record["flags"]:
        return "second_face"
    if record["bucket"] not in BUCKETS:
        return "no_head_angle"
    if record["score"] < thresholds[record["bucket"]]:
        return "under_threshold"
    if item["framing"] in SIZE_CHECKED:
        if record["box"]["h"] < MIN_FACE_PX:
            return "small_face"
    return None


def _shares(chosen: Sequence[Mapping[str, Any]], key: str) -> dict[str, float]:
    counts = Counter(row[key] for row in chosen)
    return {name: round(n / len(chosen), 4) for name, n in sorted(counts.items())}


def balance_problems(chosen: Sequence[Mapping[str, Any]], count: int) -> list[str]:
    """What stops the kept set matching the planned mix. Empty means balanced."""
    if not chosen:
        return ["nothing was kept"]
    problems = []
    if len(chosen) < count:
        problems.append(f"{len(chosen)} of {count} pictures")
    buckets = _shares(chosen, "bucket")
    for bucket, floor in YAW_FLOOR.items():
        if buckets.get(bucket, 0.0) < floor:
            problems.append(f"{bucket} is under {floor:.0%}")
    framings = _shares(chosen, "framing")
    for framing, share in FRAMING_SHARE.items():
        if abs(framings.get(framing, 0.0) - share) > FRAMING_TOLERANCE + 1e-9:
            problems.append(f"{framing} is not near {share:.0%}")
    for key in ITEM_KEYS.values():
        over = [name for name, share in _shares(chosen, key).items() if share > VALUE_CAP]
        if over:
            problems.append(f"{key} over {VALUE_CAP:.0%}: {', '.join(over)}")
    return problems


def cull(
    plan: Mapping[str, Any],
    records: Mapping[str, Mapping[str, Any]],
    thresholds: Mapping[str, float] | float | None,
) -> dict[str, Any]:
    """``records`` maps a plan id to its score record; an id with none counts as never generated.

    Order: no or second face, under the bucket threshold, small face box, then the lowest 15% of each
    bucket, then the best survivors are picked per (framing, measured angle) within the 25% value cap.
    """
    limits = check_thresholds(thresholds)
    dropped: dict[str, str] = {}
    survivors: list[dict[str, Any]] = []
    for item in plan["items"]:
        record = records.get(item["id"])
        if record is None:
            dropped[item["id"]] = "not_generated"
            continue
        reason = _first_failure(item, record, limits)
        if reason:
            dropped[item["id"]] = reason
        else:
            row = {**item, "bucket": record["bucket"], "score": record["score"]}
            survivors.append(row)
    for bucket in BUCKETS:
        ranked = sorted(
            (row for row in survivors if row["bucket"] == bucket),
            key=lambda row: (row["score"], row["id"]),
        )
        for row in ranked[: int(len(ranked) * LOWEST_SHARE)]:
            dropped[row["id"]] = "lowest_15_percent"
    queues = {
        cell: sorted(
            (
                row
                for row in survivors
                if (row["framing"], row["bucket"]) == cell and row["id"] not in dropped
            ),
            key=lambda row: (-row["score"], row["id"]),
        )
        for cell in cell_quotas(plan["count"])
    }
    quotas = cell_quotas(plan["count"])
    cap = int(plan["count"] * VALUE_CAP)
    used: Counter[tuple[str, str]] = Counter()
    chosen: list[dict[str, Any]] = []
    taken: Counter[tuple[str, str]] = Counter()
    progressed = True
    while progressed:
        # One picture per cell per round, so no cell uses up a shared outfit or setting first.
        progressed = False
        for cell, quota in quotas.items():
            while taken[cell] < quota and queues[cell]:
                row = queues[cell].pop(0)
                values = [(key, row[key]) for key in ITEM_KEYS.values()]
                if any(used[value] >= cap for value in values):
                    dropped[row["id"]] = "value_over_25_percent"
                    continue
                used.update(values)
                chosen.append(row)
                taken[cell] += 1
                progressed = True
                break
    kept_ids = {row["id"] for row in chosen}
    for row in survivors:
        if row["id"] not in kept_ids:
            dropped.setdefault(row["id"], "surplus")
    chosen.sort(key=lambda row: row["id"])
    return {
        "schema": SCHEMA,
        "thresholds": limits,
        "kept": [{key: row[key] for key in ("id", "framing", "bucket", "score")} for row in chosen],
        "dropped": dict(sorted(dropped.items())),
        "shortfall": {
            f"{framing}/{bucket}": quota - taken[(framing, bucket)]
            for (framing, bucket), quota in quotas.items()
            if quota > taken[(framing, bucket)]
        },
        "balance_problems": balance_problems(chosen, plan["count"]),
    }
