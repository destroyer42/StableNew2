"""VARY-HELPERS: "which helper" and "helper strength" as the one thing a Try variants group differs in (PC).

The variable names are the phone's: ``helper_1`` (which helper takes the first slot) and ``helper_N_strength`` (that
slot's two strengths, written ``high/low``).  Unlike a declared control, the listed values are ALL the clips.  Each
clip's choice is turned into the form's own ``helper_loras`` slots and decided by ``resolve_helper_loras``, the one
validator.  A clip's value is the plain words for its varied slot: ``None`` or ``Name 0.9/0.6``.

Pure; no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from src.video.wan_helper_loras import (
    HALVES,
    HELPER_LORAS_KEY,
    MAX_HELPER_SLOTS,
    helper_by_id,
    resolve_helper_loras,
)

#: A form may say which of the two rows each slot is in (``[slot or None, slot or None]``); else they fill in order.
HELPER_ROWS_KEY: Final = "helper_rows"
NO_HELPER: Final = "none"
NONE_WORDS: Final = "None"
MIN_HELPER_VALUES: Final = 2
MAX_HELPER_VALUES: Final = 4
WHICH_HELPER: Final = "helper_1"
_STRENGTH_SUFFIX: Final = "_strength"
_MASK: Final = "<variable under test>"

HELPER_VARIABLES: Final[dict[str, str]] = {
    WHICH_HELPER: "Which helper",
    **{
        f"helper_{n}{_STRENGTH_SUFFIX}": "Helper strength" if n == 1 else "Second helper strength"
        for n in range(1, MAX_HELPER_SLOTS + 1)
    },
}


def slot_index(variable: str) -> int:
    return int(variable.removesuffix(_STRENGTH_SUFFIX).rsplit("_", 1)[1]) - 1


def is_strength(variable: str) -> bool:
    return variable.endswith(_STRENGTH_SUFFIX)


def variable_words(variable: str) -> str:
    """The plain name of a variable, for a helper one; any other name as it is."""

    return HELPER_VARIABLES.get(variable, variable)


def slot_words(slot: Mapping[str, Any] | None) -> str:
    """``None`` or ``Name 0.9/0.6`` for one frozen slot."""

    if not slot:
        return NONE_WORDS
    helper = helper_by_id(slot.get("helper"))
    name = helper.label if helper else str(slot.get("helper"))
    return f"{name} {'/'.join(f'{float(slot[half]):g}' for half in HALVES)}"


def form_rows(form: Mapping[str, Any]) -> list[dict[str, Any] | None]:
    rows = form.get(HELPER_ROWS_KEY)
    if rows is None:
        rows = form.get(HELPER_LORAS_KEY) or []
    padded = [dict(row) if row else None for row in rows]
    return (padded + [None] * MAX_HELPER_SLOTS)[:MAX_HELPER_SLOTS]


def rows_words(rows: Sequence[Mapping[str, Any] | None]) -> str:
    """The form's own helpers in plain words (strengths left blank run at the helper's default)."""

    parts = []
    for row in rows:
        if not row:
            continue
        helper = helper_by_id(row.get("helper"))
        strengths = "/".join(str(row.get(half) or "default") for half in HALVES)
        parts.append(f"{helper.label if helper else row.get('helper')} {strengths}")
    return ", ".join(parts) or NONE_WORDS


def _with_rows(form: Mapping[str, Any], rows: Sequence[Any]) -> dict[str, Any]:
    out = {key: value for key, value in form.items() if key != HELPER_ROWS_KEY}
    out[HELPER_LORAS_KEY] = [row for row in rows if row] or None
    return out


def arm(
    spec: Any, form: Mapping[str, Any], variable: str, raw: str
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """``(words, the clip's form, its other frozen slots)`` for one value; ``ValueError`` says why not."""

    rows = form_rows(form)
    index = slot_index(variable)
    text = str(raw).strip()
    chosen: dict[str, Any] | None
    if is_strength(variable):
        row = rows[index]
        if not row:
            raise ValueError("Choose a helper first.")
        parts = text.split("/") if text.count("/") == len(HALVES) - 1 else [text] * len(HALVES)
        chosen = {"helper": row["helper"], **dict(zip(HALVES, parts, strict=True))}
    else:  # which helper: at its own catalog default strengths
        chosen = None if text == NO_HELPER else {"helper": text}
    rows[index] = chosen
    arm_form = _with_rows(form, rows)
    record = resolve_helper_loras(spec, arm_form[HELPER_LORAS_KEY]) or []
    wanted = chosen["helper"] if chosen else None
    mine = next((slot for slot in record if slot["helper"] == wanted), None)
    return slot_words(mine), arm_form, [slot for slot in record if slot is not mine]


def mask(node: Any, variable: str, words: str, hits: list[Any]) -> Any:
    """Copy ``node`` with exactly this clip's varied slot (or its strengths) taken out of every helper list.

    ``None`` has nothing to take out: its list must already equal what the other clips keep."""

    name = words.rsplit(" ", 1)[0]
    if isinstance(node, list):
        return [mask(item, variable, words, hits) for item in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key != HELPER_LORAS_KEY or not isinstance(value, list):
            out[key] = mask(value, variable, words, hits)
            continue
        kept = []
        for slot in value:
            helper = helper_by_id(slot.get("helper"))
            if words == NONE_WORDS or helper is None or helper.label != name:
                kept.append(slot)
                continue
            hits.append(slot_words(slot))
            if is_strength(variable):
                kept.append({**slot, **dict.fromkeys((*HALVES, "files"), _MASK)})
        if kept:
            out[key] = kept
    return out


__all__ = [
    "HELPER_ROWS_KEY",
    "HELPER_VARIABLES",
    "MAX_HELPER_VALUES",
    "MIN_HELPER_VALUES",
    "NONE_WORDS",
    "NO_HELPER",
    "WHICH_HELPER",
    "arm",
    "form_rows",
    "is_strength",
    "mask",
    "rows_words",
    "slot_index",
    "slot_words",
    "variable_words",
]
