"""The cull: drop what fails, then the weakest, then balance again. Scores never cross angle buckets.

A bucket with no cut (side views) is never rejected or ranked on its score and is marked unsorted.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.characters.dataset.faces import (
    BUCKETS,
    FLAG_MULTIPLE,
    FLAG_NO_FACE,
    NO_CUT_BUCKETS,
    PICTURE_SUFFIXES,
)
from src.characters.dataset.plan import (
    FRAMING_SHARE,
    ITEM_KEYS,
    VALUE_CAP,
    YAW_FLOOR,
    PlanRefused,
    cell_quotas,
    file_sha256,
    framing_shares,
    keep_count,
)

# Takes the reference paths and the picture paths; returns an ident_score report for the pictures.
Scorer = Callable[[list[str], list[Path]], Mapping[str, Any]]

SCHEMA = "stablenew.lora_dataset.cull/1"
MIN_FACE_PX = 300
SIZE_CHECKED = ("close_up", "waist_up")
LOWEST_SHARE = 0.15
FRAMING_TOLERANCE = 0.05


def check_thresholds(
    thresholds: Mapping[str, float | None] | float | None,
) -> dict[str, float | None]:
    """One cut or ``None`` (no cut) per bucket, given by the caller. There is no built-in number.

    A single number covers the buckets that may have a cut; side views never have one.
    """
    if isinstance(thresholds, (int, float)):
        thresholds = {b: float(thresholds) for b in BUCKETS if b not in NO_CUT_BUCKETS}
    given = dict(thresholds or {})
    missing = [b for b in BUCKETS if b not in given and b not in NO_CUT_BUCKETS]
    if thresholds is None or missing:
        raise PlanRefused(f"a threshold is needed for every bucket; missing {missing}")
    scored = [b for b in NO_CUT_BUCKETS if given.get(b) is not None]
    if scored:
        raise PlanRefused(f"{scored} views have no score cut: leave them out or give none")
    cuts = {b: given.get(b) for b in BUCKETS}
    return {b: None if cut is None else float(cut) for b, cut in cuts.items()}


def _first_failure(
    item: Mapping[str, Any], record: Mapping[str, Any], thresholds: Mapping[str, float | None]
) -> str | None:
    if FLAG_NO_FACE in record["flags"]:
        return "no_face"
    if FLAG_MULTIPLE in record["flags"]:
        return "second_face"
    if record["bucket"] not in BUCKETS:
        return "no_head_angle"
    limit = thresholds[record["bucket"]]
    if limit is not None and record["score"] < limit:
        return "under_threshold"
    if item["framing"] in SIZE_CHECKED:
        if record["box"]["h"] < MIN_FACE_PX:
            return "small_face"
    return None


def _shares(chosen: Sequence[Mapping[str, Any]], key: str) -> dict[str, float]:
    counts = Counter(row[key] for row in chosen)
    return {name: round(n / len(chosen), 4) for name, n in sorted(counts.items())}


def framing_problems(chosen: Sequence[Mapping[str, Any]], shares: Mapping[str, float]) -> list[str]:
    """The framings whose share is more than 5 points from the planned one."""
    framings = _shares(chosen, "framing")
    return [
        f"{framing} is not near {share:.0%}"
        for framing, share in shares.items()
        if abs(framings.get(framing, 0.0) - share) > FRAMING_TOLERANCE + 1e-9
    ]


def balance_problems(
    chosen: Sequence[Mapping[str, Any]],
    count: int,
    shares: Mapping[str, float] = FRAMING_SHARE,
) -> list[str]:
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
    problems.extend(framing_problems(chosen, shares))
    for key in ITEM_KEYS.values():
        over = [name for name, share in _shares(chosen, key).items() if share > VALUE_CAP]
        if over:
            problems.append(f"{key} over {VALUE_CAP:.0%}: {', '.join(over)}")
    return problems


def cull(
    plan: Mapping[str, Any],
    records: Mapping[str, Mapping[str, Any]],
    thresholds: Mapping[str, float | None] | float | None,
) -> dict[str, Any]:
    """``records`` maps a plan id to its score record; an id with none counts as never generated.

    Order: no or second face, under the bucket threshold, small face box, then the lowest 15% of each
    bucket, then the best survivors are picked per (framing, measured angle) within the 25% value cap.
    A bucket with no cut skips both score steps and is picked in id order; ``unsorted`` lists all of its
    survivors, the surplus ones too.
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
        if limits[bucket] is None:
            continue
        ranked = sorted(
            (row for row in survivors if row["bucket"] == bucket),
            key=lambda row: (row["score"], row["id"]),
        )
        for row in ranked[: int(len(ranked) * LOWEST_SHARE)]:
            dropped[row["id"]] = "lowest_15_percent"
    keep, shares = keep_count(plan), framing_shares(plan)
    quotas = cell_quotas(keep, shares)
    queues = {
        cell: sorted(
            (
                row
                for row in survivors
                if (row["framing"], row["bucket"]) == cell and row["id"] not in dropped
            ),
            key=lambda row: (0.0 if limits[row["bucket"]] is None else -row["score"], row["id"]),
        )
        for cell in quotas
    }
    cap = int(keep * VALUE_CAP)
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
        "kept": [
            {key: row[key] for key in ("id", "framing", "bucket", "score")}
            | ({"unsorted": True} if limits[row["bucket"]] is None else {})
            for row in chosen
        ],
        "unsorted": sorted(row["id"] for row in survivors if limits[row["bucket"]] is None),
        "dropped": dict(sorted(dropped.items())),
        "shortfall": {
            f"{framing}/{bucket}": quota - taken[(framing, bucket)]
            for (framing, bucket), quota in quotas.items()
            if quota > taken[(framing, bucket)]
        },
        "balance_problems": balance_problems(chosen, keep, shares),
    }


def find_pictures(plan: Mapping[str, Any], folder: Path) -> dict[str, Path]:
    """``<id>`` plus a picture suffix, for every plan id that has one."""
    ids = {item["id"] for item in plan["items"]}
    found: dict[str, Path] = {}
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() in PICTURE_SUFFIXES and path.stem in ids:
            if path.stem in found:
                raise PlanRefused(f"two pictures for {path.stem}")
            found[path.stem] = path
    return found


def cull_folder(
    plan: Mapping[str, Any],
    folder: Path,
    thresholds: Mapping[str, float | None] | float | None,
    score: Scorer,
) -> dict[str, Any]:
    """Score the folder's pictures with the caller's ``score`` and cull them."""
    for reference in plan["references"]:
        if file_sha256(Path(reference["path"])) != reference["sha256"]:
            raise PlanRefused(f"reference changed since the plan: {reference['path']}")
    pictures = find_pictures(plan, folder)
    report = score([reference["path"] for reference in plan["references"]], list(pictures.values()))
    records = dict(zip(pictures, report["items"], strict=True))
    result = cull(plan, records, thresholds)
    result["picture_sha256"] = {key: file_sha256(path) for key, path in pictures.items()}
    result["buckets"] = report["buckets"]
    return result
