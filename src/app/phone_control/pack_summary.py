"""What a pack run's summary says of the words and variations it changed, and how many jobs it makes (``run_pack``)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from src.app.phone_control.pack_variations import MAX_ROW_VARIATIONS, RowVariations
from src.app.phone_control.sections_packs import Pack, plain
from src.pipeline.job_models_v2 import NormalizedJobRecord


def _terms(text: str) -> list[str]:
    return [term.strip() for term in text.split(",") if term.strip()]


def _brief(terms: list[str]) -> str:
    text = ", ".join(terms)
    return text if len(text) <= 200 else text[:199].rstrip() + "…"


def word_changes(number: int, part: str, old: str, new: str, cut: bool) -> list[dict[str, str]]:
    """Which words a row gains and loses for this run (design 5.5's short diff line)."""

    before, after = Counter(_terms(old)), Counter(_terms(new))
    added, removed = list((after - before).elements()), list((before - after).elements())
    label = f"Row {number} {'prompt' if part == 'positive' else 'negative'}"
    key = f"row_{number}" if part == "positive" else f"row_{number}_negative"
    found = []
    if added:
        found.append({"key": key, "label": label, "from": "", "to": _brief(added)})
    if removed:
        found.append(
            {"key": f"{key}_removed", "label": label, "from": _brief(removed), "to": "removed"}
        )
    if not found:
        found.append({"key": key, "label": label, "from": "same words", "to": "reordered"})
    if cut:
        found[0]["note"] = "clamped"
    return found


def job_count(counted: str, records: Sequence[NormalizedJobRecord], runs: int) -> str:
    """ "2 rows × 6 variations × 1 batch run = 12 jobs", from the jobs as compiled."""

    per_row = Counter(record.prompt_pack_row_index for record in records)
    each = [number // runs for _row, number in sorted(per_row.items())]
    if len(set(each)) == 1:
        middle = f" × {each[0]} variation{'s' if each[0] != 1 else ''}"
    else:
        middle = f", ({' + '.join(map(str, each))}) variations"
    batch = f"{runs} batch run{'s' if runs != 1 else ''}"
    jobs = f"{len(records)} job{'s' if len(records) != 1 else ''}"
    return f"{counted}{middle} × {batch} = {jobs}"


def slot_changes(
    pack: Pack, rows: Sequence[int], variations: Mapping[int, RowVariations]
) -> list[dict[str, str]]:
    """Every slot's values for this run, as the summary's change lines: a new slot has no ``from``, a slot left as the
    pack has it has ``from`` equal to ``to``."""

    if not variations:
        return []
    own = {name: tuple(str(value) for value in values) for name, values in pack.slots}
    found: dict[tuple[str, tuple[str, ...]], list[int]] = {}
    for row in rows:
        slots = variations[row].slots if row in variations else tuple(own.items())
        for slot in slots:
            found.setdefault(slot, []).append(row)
    changes: list[dict[str, str]] = []
    for index, ((name, values), used) in enumerate(found.items()):
        label = f"[[{plain(name)}]]"
        if len(used) != len(rows):
            label += " row " + ", ".join(map(str, used))
        before = own.get(name)
        for part, text in enumerate(_chunks(values)):
            change = {"key": f"row_slot_{index}_{part}", "label": label[:60], "to": text}
            if before is None:
                change["from"] = ""
            elif before == values:
                change["from"] = text
            else:
                change["from"] = _brief([plain(value) for value in before])
            changes.append(change)
    return changes


def _chunks(values: Sequence[str]) -> list[str]:
    """Every value, in texts of at most 200 characters (one change line each): none is cut away."""

    found: list[str] = []
    for value in map(plain, values):
        if found and len(found[-1]) + len(value) + 2 <= 200:
            found[-1] += f", {value}"
        else:
            found.append(value[:200])
    return found


def run_only(variations: Mapping[int, RowVariations]) -> dict[str, Any]:
    """What the job's ``phone_control`` record says of the variations: run-only, and which rows' slots changed."""

    if not variations:
        return {}
    rows = [{"row": row, "slots": list(found.changed)} for row, found in sorted(variations.items())]
    return {"variations": {"run_only": True, "max_per_row": MAX_ROW_VARIATIONS, "rows": rows}}


__all__ = ["job_count", "run_only", "slot_changes", "word_changes"]
