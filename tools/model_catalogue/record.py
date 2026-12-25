"""``python -m tools.model_catalogue.record --source <private catalogue folder> --file <result.json>``

The one step a finished test takes: check the result file and add its rows to ``data/qual_facts.json``. Running it
again with the same file changes nothing. A row that is already there with other values is refused unless ``--replace``
is given. Prints counts only (never figures or names). Nothing is written when any row is wrong.

The result file (every list may be left out, one row at least)::

    {"source": "reports/<folder>/report.md",
     "times":    [{"domain": "image", "model": "<catalogue id>", "workflow": "<what ran, size, steps>",
                   "role": "warm", "host_class": "64 GB", "dates": ["2026-01-31"], "n": 8, "median_s": 7.2,
                   "min_s": 6.3, "max_s": 9.0, "peak_vram_mib_median": 9000, "settings": "...", "caveat": "..."}],
     "ratings":  [{"domain": "video", "model": "...", "measure": "<the question>", "result": "better 4 of 4",
                   "score": null, "n": 4, "dates": ["2026-01-31"], "settings": "..."}],
     "features": [{"domain": "image", "model": "...", "feature": "lora", "verdict": "validated",
                   "evidence": "<one sentence>", "dates": ["2026-01-31"]}]}

``source`` may also stand in a row. ``role`` is warm, cold, mixed or unknown. ``host_class`` is the RAM class of this PC
(``32 GB``, ``48 GB``, ``64 GB``) or starts with ``Mac``; write a Mac's RAM as ``64-GB``. ``verdict`` is validated,
refused, failed or not_shown. A test without a recorded time gets no time row: leave it out, never estimate.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

STORE = "qual_facts.json"
DOMAINS = ("image", "video", "gateway")
ROLES = ("warm", "cold", "mixed", "unknown")
VERDICTS = ("validated", "refused", "failed", "not_shown")
PC_HOSTS = ("32 GB", "48 GB", "64 GB")

#: Kind in the result file -> list in the store.
KINDS = {"times": "facts", "ratings": "ratings", "features": "features"}
_REQUIRED = {
    "times": ("domain", "model", "workflow", "role", "host_class", "dates", "n", "median_s"),
    "ratings": ("domain", "model", "measure", "result", "dates"),
    "features": ("domain", "model", "feature", "verdict", "evidence", "dates"),
}
_OPTIONAL = {
    "times": ("min_s", "max_s", "peak_vram_mib_median", "ram_free_min_gib", "settings", "caveat"),
    "ratings": ("score", "n", "settings", "caveat"),
    "features": ("settings", "caveat"),
}
#: The fields that say "this is the same result".
_IDENTITY = {
    "times": ("domain", "model", "workflow", "role", "host_class", "dates", "source"),
    "ratings": ("domain", "model", "measure", "source"),
    "features": ("domain", "model", "feature", "source"),
}
_NUMBERS = ("median_s", "min_s", "max_s", "peak_vram_mib_median", "ram_free_min_gib", "score")
_CHOICES = {"domain": DOMAINS, "role": ROLES, "verdict": VERDICTS}


class RecordError(ValueError):
    """The result cannot be recorded; nothing was written."""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_date(value: Any) -> bool:
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _value_problem(name: str, value: Any) -> str:
    if name in _CHOICES:
        return (
            "" if value in _CHOICES[name] else f"{name} must be one of {', '.join(_CHOICES[name])}"
        )
    if name == "dates":
        if not isinstance(value, list) or not all(_is_date(x) for x in value):
            return "dates must be a list of dates like 2026-01-31"
        return "" if value == sorted(value) else "dates must run from old to new"
    if name == "n":
        whole = isinstance(value, int) and not isinstance(value, bool) and value >= 1
        return "" if whole else "n must be a whole number of 1 or more"
    if name in _NUMBERS:
        if name == "score":
            return "" if _is_number(value) else "score must be a number"
        return "" if _is_number(value) and value > 0 else f"{name} must be a number above 0"
    return "" if isinstance(value, str) else f"{name} must be text"


def _row_problems(kind: str, row: Mapping[str, Any]) -> list[str]:
    allowed = {*_REQUIRED[kind], *_OPTIONAL[kind], "source"}
    out = [f"unknown field {name!r}" for name in sorted(set(row) - allowed)]
    for name in (*_REQUIRED[kind], "source"):
        if row.get(name) in (None, "", []):
            out.append(f"{name} is missing")
    for name in sorted(set(row) & allowed):
        if row[name] not in (None, "", []):
            problem = _value_problem(name, row[name])
            if problem:
                out.append(problem)
    if kind == "times" and not out:
        host = str(row["host_class"])
        if host not in PC_HOSTS and not host.startswith("Mac"):
            out.append("host_class must be 32 GB, 48 GB, 64 GB, or start with Mac")
        if not row.get("min_s", 0) <= row["median_s"] <= row.get("max_s", math.inf):
            out.append("median_s must lie between min_s and max_s")
    return out


def check_result(doc: Any) -> dict[str, list[dict[str, Any]]]:
    """The rows per kind, each with its source filled in. Raises ``RecordError`` naming every wrong row."""

    if not isinstance(doc, dict):
        raise RecordError("The result file is not a JSON object.")
    problems = [f"unknown entry {name!r}" for name in sorted(set(doc) - {*KINDS, "source"})]
    rows: dict[str, list[dict[str, Any]]] = {}
    for kind in KINDS:
        given = doc.get(kind, [])
        if not isinstance(given, list):
            problems.append(f"{kind} is not a list")
            continue
        rows[kind] = []
        for index, row in enumerate(given):
            if not isinstance(row, dict):
                problems.append(f"{kind}[{index}] is not an object")
                continue
            full = {k: v for k, v in row.items() if v is not None and v != ""}
            full.setdefault("source", doc.get("source") or "")
            problems.extend(f"{kind}[{index}]: {text}" for text in _row_problems(kind, full))
            rows[kind].append(full)
    if not problems and not any(rows.values()):
        problems.append("the file holds no rows")
    if problems:
        raise RecordError("\n".join(problems))
    return rows


def _identity(kind: str, row: Mapping[str, Any]) -> str:
    return json.dumps([row.get(name) for name in _IDENTITY[kind]], ensure_ascii=False)


def merge_rows(
    store: dict[str, Any], rows: Mapping[str, Sequence[dict[str, Any]]], *, replace: bool = False
) -> dict[str, dict[str, int]]:
    """Add ``rows`` to ``store`` in place. Returns ``{kind: {added, same, replaced}}``."""

    counts = {kind: {"added": 0, "same": 0, "replaced": 0} for kind in KINDS}
    clashes: list[str] = []
    for kind, key in KINDS.items():
        target = store.setdefault(key, [])
        if not isinstance(target, list):
            raise RecordError(f"{key} in the store is not a list.")
        known = {_identity(kind, row): i for i, row in enumerate(target) if isinstance(row, dict)}
        seen: set[str] = set()
        for index, row in enumerate(rows.get(kind, ())):
            ident = _identity(kind, row)
            if ident in seen:
                clashes.append(f"{kind}[{index}] stands in the file twice")
                continue
            seen.add(ident)
            at = known.get(ident)
            if at is None:
                target.append(row)
                counts[kind]["added"] += 1
            elif target[at] == row:
                counts[kind]["same"] += 1
            elif replace:
                target[at] = row
                counts[kind]["replaced"] += 1
            else:
                clashes.append(f"{kind}[{index}] is already recorded with other values (--replace)")
    if clashes:
        raise RecordError("\n".join(clashes))
    return counts


def _load(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecordError(f"{what} cannot be read ({type(exc).__name__}).") from exc


def record(source: Path, file: Path, *, replace: bool = False) -> dict[str, dict[str, int]]:
    """Check ``file`` and add it to the store of the catalogue folder ``source``."""

    data = source / "data"
    if not data.is_dir():
        raise RecordError("The catalogue folder has no data folder.")
    path = data / STORE
    store = _load(path, "The store") if path.exists() else {"facts": []}
    if not isinstance(store, dict):
        raise RecordError("The store is not a JSON object.")
    counts = merge_rows(store, check_result(_load(file, "The result file")), replace=replace)
    if any(c["added"] or c["replaced"] for c in counts.values()):
        fresh = path.with_name(path.name + ".tmp")
        text = json.dumps(store, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
        fresh.write_text(text, encoding="utf-8", newline="\n")
        os.replace(fresh, path)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.model_catalogue.record")
    parser.add_argument("--source", type=Path, required=True, help="the private catalogue folder")
    parser.add_argument("--file", type=Path, required=True, help="the result file")
    parser.add_argument("--replace", action="store_true", help="correct rows already recorded")
    args = parser.parse_args(argv)
    try:
        counts = record(args.source, args.file, replace=args.replace)
    except RecordError as exc:
        print(f"Not recorded, nothing written:\n{exc}")
        return 1
    for kind, c in counts.items():
        print(f"{kind}: {c['added']} added, {c['same']} already there, {c['replaced']} replaced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
