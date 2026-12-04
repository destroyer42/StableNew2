"""ADETAILER-STUDY (ADS-2): what the verdicts of a fix-strength study say, as counts and the design's decision rule.

Counts only. No score is invented from the two answers, nothing is written, and no preset is made (that is ADS-3): the
"acceptable" mark applies design section 6.2's fractions, and is only reported once a cell has the minimum sources.

Rules ported from the ADS-1 pilot (``tools/qualification/adetailer_study/analysis.py``, 2026-12-02):

* ``verdict``: made it worse or a changed person is destructive; fixed is good; otherwise too weak when the picture is
  the same, and ``changed_not_fixed`` when it changed slightly without being fixed (neither good nor destructive);
* ``acceptable``: at most 1 in 8 destructive and at least 5 in 8 good;
* ``best_strength``: the weakest acceptable strength whose good count is within one picture of the best acceptable one;
* a source with no mask, or whose arms did not all get the same masks, is reported and left out of the counts;
* 6 sources per cell are needed to report and 8 to propose a preset (design 5.3).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.learning.experiment_execution import thaw_snapshot
from src.learning.fix_strength import (
    EVIDENCE_KEY,
    FIXED_ANSWERS,
    MIN_TO_PROPOSE,
    MIN_TO_REPORT,
    RECORD_KIND,
    ROLE_GRID,
    ROLE_SECOND,
    SAME_ANSWERS,
    SEVERITIES,
    STUDY_TYPE,
    frozen_cell,
)

GOOD, TOO_WEAK, DESTRUCTIVE, UNCLEAR = "good", "too_weak", "destructive", "changed_not_fixed"
BUCKETS = (GOOD, TOO_WEAK, DESTRUCTIVE, UNCLEAR)
NO_MASK, MASK_DIFFERS = "no_mask", "mask_differs"
_NEXT_TEST = (
    "Rate the remaining pictures, add sources until each severity has at least "
    f"{MIN_TO_PROPOSE}, or widen the values around the best strength."
)


def verdict(fixed: str, same: str) -> str:
    """Design section 2. A picture that changed slightly without being fixed is none of the three: counted apart."""

    if fixed == "worse" or same == "no":
        return DESTRUCTIVE
    if fixed == "fixed":
        return GOOD
    return TOO_WEAK if same == "yes" else UNCLEAR


def _empty() -> dict[str, int]:
    return {**dict.fromkeys(("n", *BUCKETS), 0), "unrated": 0, "unchanged": 0}


def acceptable(counts: Mapping[str, int]) -> bool:
    """At most 1 in 8 destructive and at least 5 in 8 good."""

    n = counts["n"]
    return n > 0 and counts[DESTRUCTIVE] * 8 <= n and counts[GOOD] * 8 >= 5 * n


def best_strength(cells: Mapping[Any, Mapping[str, int]]) -> tuple[Any, bool]:
    """``(value, acceptable)``: the weakest acceptable strength within a picture of the best acceptable one; failing
    that the one with the most good pictures (then fewest destructive, then weakest); ``None`` when none was good."""

    passing = {v: c for v, c in cells.items() if acceptable(c)}
    if passing:
        top = max(c[GOOD] for c in passing.values())
        return min(v for v, c in passing.items() if c[GOOD] >= top - 1), True
    useful = [v for v, c in cells.items() if c[GOOD]]
    if not useful:
        return None, False
    return min(useful, key=lambda v: (-cells[v][GOOD], cells[v][DESTRUCTIVE], v)), False


# ------------------------------------------------------------------------------------------------ answers


def _answer(value: Any) -> dict[str, str] | None:
    if (
        isinstance(value, Mapping)
        and value.get("fixed") in FIXED_ANSWERS
        and value.get("same") in SAME_ANSWERS
    ):
        return {"fixed": str(value["fixed"]), "same": str(value["same"])}
    return None


def answers_from_details(details: Mapping[str, Any] | None) -> dict[str, dict[str, str]]:
    """``{image path: answers}`` from rating details (``LearningRecordWriter.get_rating_details_for_experiment``)."""

    found: dict[str, dict[str, str]] = {}
    for path, detail in (details or {}).items():
        answer = _answer(detail.get("fix_strength")) if isinstance(detail, Mapping) else None
        if answer is not None:
            found[str(path)] = answer
    return found


def answers_from_rows(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, str]]:
    """``{image path: answers}`` from ``learning_fix_strength_rating`` rows; the latest row of a picture wins."""

    found: dict[str, dict[str, str]] = {}
    for row in rows:
        meta = row.get("metadata") if isinstance(row, Mapping) else None
        if not isinstance(meta, Mapping) or meta.get("record_kind") != RECORD_KIND:
            continue
        facts = meta.get("fix_strength")
        answer = _answer((facts or {}).get("answers")) if isinstance(facts, Mapping) else None
        if answer is not None and isinstance(meta.get("image_path"), str):
            found[meta["image_path"]] = answer
    return found


def read_rows(records_path: str | Path, experiment_id: str) -> list[dict[str, Any]]:
    """The fix-strength rows of one experiment in append order (read-only; unreadable lines are skipped)."""

    path = Path(records_path)
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    needle = json.dumps(experiment_id)
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if RECORD_KIND not in line or needle not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            meta = row.get("metadata") if isinstance(row, dict) else None
            if (
                isinstance(meta, dict)
                and meta.get("record_kind") == RECORD_KIND
                and meta.get("experiment_id") == experiment_id
            ):
                rows.append(row)
    return rows


# ------------------------------------------------------------------------------------------------ the report


def _variants(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [item for item in payload.get("plan") or [] if isinstance(item, Mapping)]


def _evidence(variant: Mapping[str, Any]) -> Mapping[str, Any]:
    meta = variant.get("execution_metadata")
    found = meta.get(EVIDENCE_KEY) if isinstance(meta, Mapping) else None
    return found if isinstance(found, Mapping) else {}


def excluded_sources(
    variants: Sequence[Mapping[str, Any]], sources: Mapping[str, str]
) -> dict[str, str]:
    """Sources with no detection, or whose arms did not get identical masks (design 5.1). ``sources`` maps a cell's
    label to its source id."""

    seen: dict[str, set[Any]] = {}
    for variant in variants:
        evidence = _evidence(variant)
        source_id = sources.get(str(variant.get("param_value")))
        if (
            source_id is None
            or variant.get("status") != "completed"
            or "mask_count" not in evidence
        ):
            continue
        seen.setdefault(source_id, set()).add(
            (evidence.get("mask_count"), json.dumps(evidence.get("mask_signature")))
        )
    found = {}
    for source_id, signatures in seen.items():
        if any(count == 0 for count, _signature in signatures):
            found[source_id] = NO_MASK
        elif len(signatures) > 1:
            found[source_id] = MASK_DIFFERS
    return found


def build_report(
    payload: Mapping[str, Any], answers: Mapping[str, Mapping[str, str]]
) -> dict[str, Any]:
    """Every count of one saved study. Aggregates only: no prompt, path or source id leaves this function."""

    current = payload.get("current_experiment") or {}
    snapshot = thaw_snapshot(str(current.get("execution_snapshot_json") or "")) if current else {}
    block = snapshot.get(STUDY_TYPE)
    if not block:
        raise ValueError("The saved experiment has no frozen fix-strength study.")
    variants = _variants(payload)
    label_source = {cell["label"]: cell["source_id"] for cell in block["cells"]}
    dropped = excluded_sources(variants, label_source)
    severity = {s["source_id"]: s["severity"] for s in block["sources"]}
    size = {s["source_id"]: s["size_class"] or "unknown" for s in block["sources"]}

    cells: dict[str, dict[Any, dict[str, int]]] = {
        name: {value: _empty() for value in block["values"]} for name in SEVERITIES
    }
    by_size: dict[str, dict[str, dict[Any, dict[str, int]]]] = {name: {} for name in SEVERITIES}
    judged: dict[tuple[str, str, Any], str] = {}
    hashes: dict[tuple[str, str, Any], str | None] = {}
    waiting = rateable_cells = unrated_cells = 0
    for variant in variants:
        label = str(variant.get("param_value"))
        cell = frozen_cell(block, label)
        source_id = cell["source_id"]
        if source_id in dropped:
            continue
        evidence = _evidence(variant)
        status = variant.get("status")
        if cell["role"] == ROLE_GRID and cell["value"] in cells[severity[source_id]]:
            counts = cells[severity[source_id]][cell["value"]]
            sized = (
                by_size[severity[source_id]]
                .setdefault(size[source_id], {})
                .setdefault(cell["value"], _empty())
            )
        else:
            counts = sized = _empty()
        is_rateable = bool(
            status == "completed"
            and evidence.get("mask_count")
            and evidence.get("output_pixel_sha256")
            and evidence.get("output_path")
        )
        refs = [str(ref) for ref in variant.get("image_refs") or []]
        if status != "completed":
            waiting += 1
            continue
        if not is_rateable:
            counts["unchanged"] += 1
            sized["unchanged"] += 1
            continue
        rateable_cells += 1
        answer = next((answers[ref] for ref in refs if ref in answers), None)
        if answer is None and evidence.get("output_path") in answers:
            answer = answers[str(evidence["output_path"])]
        if answer is None:
            counts["unrated"] += 1
            unrated_cells += 1
            sized["unrated"] += 1
            continue
        bucket = verdict(answer["fixed"], answer["same"])
        for target in (counts, sized):
            target["n"] += 1
            target[bucket] += 1
        judged[(source_id, cell["role"], cell["value"])] = bucket
        hashes[(source_id, cell["role"], cell["value"])] = evidence.get("output_pixel_sha256")

    per_severity: dict[str, dict[str, Any]] = {}
    for name in SEVERITIES:
        members = [sid for sid, sev in severity.items() if sev == name and sid not in dropped]
        smallest = min((c["n"] for c in cells[name].values()), default=0)
        best, ok = best_strength(cells[name])
        per_severity[name] = {
            "sources": len(members),
            "judged_sources": len(
                {sid for (sid, role, _v) in judged if sid in members and role == ROLE_GRID}
            ),
            "smallest_cell_n": smallest,
            "reportable": smallest >= MIN_TO_REPORT,
            "proposable": smallest >= MIN_TO_PROPOSE,
            "best": best if smallest >= MIN_TO_REPORT else None,
            "best_acceptable": bool(ok and smallest >= MIN_TO_REPORT),
        }

    seed = {"compared": 0, "changed": 0, "same_pixels": 0}
    for (source_id, role, value), bucket in judged.items():
        if role != ROLE_SECOND:
            continue
        first = judged.get((source_id, ROLE_GRID, value))
        if first is None:
            continue
        seed["compared"] += 1
        seed["changed"] += first != bucket
        seed["same_pixels"] += (
            hashes[(source_id, ROLE_GRID, value)] == hashes[(source_id, role, value)]
        )

    return {
        "region": block["region"],
        "varied": block["varied"],
        "values": list(block["values"]),
        "cells": {name: {str(v): c for v, c in cells[name].items()} for name in SEVERITIES},
        "by_size": {
            name: {
                part: {str(v): c for v, c in values.items()}
                for part, values in by_size[name].items()
            }
            for name in SEVERITIES
        },
        "severity": per_severity,
        "excluded": {
            "no_mask_sources": sum(reason == NO_MASK for reason in dropped.values()),
            "mask_differs_sources": sum(reason == MASK_DIFFERS for reason in dropped.values()),
        },
        "seed_check": seed,
        "waiting_cells": waiting,
        "rateable_cells": rateable_cells,
        "unrated": unrated_cells,
        "warnings": list(block.get("warnings") or []),
    }


def suggest_second_seed_values(report: Mapping[str, Any]) -> dict[str, Any]:
    """The strength that won each severity: what a second-seed round should run at (the ADS-1 lesson). A severity
    with no reportable winner is left out, never guessed."""

    return {
        name: info["best"]
        for name, info in report["severity"].items()
        if info["best"] is not None and info["best_acceptable"]
    }


def report_text(report: Mapping[str, Any]) -> str:
    """The report as short Markdown tables (counts only)."""

    columns = ["n", *BUCKETS, "unrated", "unchanged"]
    lines = [f"# Fix strength: {report['region']}, {report['varied']}", ""]
    for name in SEVERITIES:
        info = report["severity"][name]
        lines += [
            f"## {name.capitalize()} ({info['sources']} sources)",
            "",
            "| value | " + " | ".join(columns) + " |",
            "|" + "---|" * (len(columns) + 1),
        ]
        lines += [
            f"| {value} | " + " | ".join(str(counts[c]) for c in columns) + " |"
            for value, counts in report["cells"][name].items()
        ]
        lines.append("")
        if info["best"] is not None:
            lines.append(
                f"Weakest acceptable within one picture of the best: {info['best']}"
                f"{'' if info['best_acceptable'] else ' (not acceptable by the rule)'}."
            )
        else:
            lines.append(
                f"Fewer than {MIN_TO_REPORT} sources in a cell; counts are shown, no strength is named."
            )
        lines.append("")
    lines.append(f"Seed check: `{report['seed_check']}`; excluded: `{report['excluded']}`.")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------------ outcome


def derive(
    payload: Mapping[str, Any], raw_ratings: Mapping[str, Any] | None
) -> tuple[str, str, int, str, str]:
    """``(outcome code, detail, ratings still needed, next test, claim)`` for ``experiment_outcome``.

    Generation has already finished when this runs. The two raw answers of every fixed picture are the ratings.
    """

    try:
        report = build_report(payload, answers_from_details(raw_ratings))
    except (ValueError, KeyError, TypeError):
        return (
            "needs_execution_review",
            "The frozen fix-strength study could not be read.",
            0,
            "",
            "fix_strength_counts",
        )
    claim = "fix_strength_counts"
    if not report["rateable_cells"]:
        return (
            "inconclusive",
            "No pass produced a fixed picture to judge (no mask was found or no pass changed its source).",
            0,
            "Choose sources with a visible face or hands and a mask size the detector can find.",
            claim,
        )
    if report["unrated"]:
        return (
            "awaiting_ratings",
            f"{report['unrated']} fixed picture(s) still have no verdict.",
            int(report["unrated"]),
            "",
            claim,
        )
    winners = {
        name: info["best"] for name, info in report["severity"].items() if info["best_acceptable"]
    }
    if winners:
        text = "; ".join(f"{name}: {value}" for name, value in sorted(winners.items()))
        return (
            "supported",
            f"By the counts, the weakest acceptable {report['varied']} is {text}. This is a count, not a preset.",
            0,
            "",
            claim,
        )
    return (
        "inconclusive",
        "Every picture is judged; no strength was acceptable in a severity that has enough sources to report.",
        0,
        _NEXT_TEST,
        claim,
    )


def conclusion(
    plan: Sequence[Any], ratings: Mapping[str, Any], drafts: Mapping[str, Any]
) -> dict[str, Any]:
    """The conclusion dictionary the generic builder's callers read: this study reports counts, never a winner."""

    answers = answers_from_details(ratings)
    rows = []
    for variant in plan:
        refs = [str(ref) for ref in getattr(variant, "image_refs", []) or []]
        judged = [verdict(**answers[ref]) for ref in refs if ref in answers]
        rows.append(
            {
                "value": getattr(variant, "param_value", None),
                "sample_count": len(refs),
                "saved_count": len(judged),
                "controlled": (getattr(variant, "execution_metadata", {}) or {}).get(
                    "controlled_evidence_valid"
                )
                is True,
                "average_overall": None,
                "rating_stddev": None,
                "rating_distribution": {},
                "average_subscores": {},
                "verdicts": {bucket: judged.count(bucket) for bucket in BUCKETS},
            }
        )
    return {
        "study_type": STUDY_TYPE,
        "comparison_claim": "fix_strength_counts",
        "causal_one_variable": False,
        "values": rows,
        "best_value": None,
        "sufficient_evidence": False,
        "message": "This study reports counts per strength; it names no winner and no preset.",
    }


__all__ = [
    "BUCKETS",
    "DESTRUCTIVE",
    "GOOD",
    "TOO_WEAK",
    "UNCLEAR",
    "acceptable",
    "answers_from_details",
    "answers_from_rows",
    "best_strength",
    "build_report",
    "conclusion",
    "derive",
    "excluded_sources",
    "read_rows",
    "report_text",
    "suggest_second_seed_values",
    "verdict",
]
