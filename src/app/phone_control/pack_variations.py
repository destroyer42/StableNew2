"""PHONE-PACK-VARIATIONS: variations the owner adds to a pack run from the phone, for that run only.

A variation is a Matrix slot: ``[[name]]`` in a row's words and the values it takes, one job a combination. The phone
sends the whole value list of each slot it changed in a row (``row_slots``). That row's Matrix for the run is the pack's
own enabled slots with those changes laid over them, in the stored shape, so ``plan_matrix_expansion`` stays the only
owner of the rules. A row without a change gets none and compiles as before. The pack file is never written.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections_packs import Pack, row_words
from src.gui_v2.ai_slot_proposal import slot_name_problem
from src.gui_v2.ai_slot_variety import value_problem
from src.pipeline.resolution_layer import MATRIX_TOKEN_RE
from src.utils.prompt_pack_utils import normalize_matrix_slot_name

#: The most jobs one row's variations may make (one batch run of them). ``MAX_PHONE_JOBS`` still bounds the run.
MAX_ROW_VARIATIONS = 64
#: Slots a run may add to a row beside the pack's own.
MAX_NEW_SLOTS = 4
MAX_CHANGED_SLOTS = 200
#: A new slot's name: what the compiler's ``[[name]]`` marker can carry.
_NAME = re.compile(r"[A-Za-z0-9_\- ]{1,64}")


@dataclass(frozen=True)
class RowVariations:
    """One row's Matrix for this run. ``slots`` is every slot it expands, ``changed`` the names the run set."""

    row: int
    matrix: Mapping[str, Any]
    slots: tuple[tuple[str, tuple[str, ...]], ...]
    changed: tuple[str, ...]

    @property
    def count(self) -> int:
        return math.prod(len(values) for _name, values in self.slots)


def markers(*texts: str) -> tuple[str, ...]:
    """The slot names ``[[name]]`` marks in ``texts``, each once, in order, in the compiler's normalized spelling."""

    found = (normalize_matrix_slot_name(m) for text in texts for m in MATRIX_TOKEN_RE.findall(text))
    return tuple(dict.fromkeys(name for name in found if name))


def row_text(
    pack: Pack, row: int, edits: Mapping[int, tuple[str | None, str | None, bool]]
) -> tuple[str, str]:
    """The ``(positive, negative)`` words row ``row`` (from 1) runs with."""

    authored = row_words(pack.rows[row - 1])
    edited = edits.get(row)
    if edited is None:
        return authored
    return (
        authored[0] if edited[0] is None else edited[0],
        authored[1] if edited[1] is None else edited[1],
    )


def _sent(raw: Any, rows: Sequence[int]) -> dict[int, dict[str, tuple[str, ...]]]:
    """``{row: {slot name: values}}`` from ``[{row, name, values}]``."""

    if not isinstance(raw, list) or len(raw) > MAX_CHANGED_SLOTS:
        raise ActionRefused("setting_invalid")
    found: dict[int, dict[str, tuple[str, ...]]] = {}
    for item in raw:
        if not isinstance(item, Mapping) or set(item) != {"row", "name", "values"}:
            raise ActionRefused("setting_invalid")
        row, name, values = item["row"], item["name"], item["values"]
        if type(row) is not int or row not in rows or not isinstance(name, str) or not name:
            raise ActionRefused("setting_invalid")
        if (
            not isinstance(values, list)
            or not values
            or not all(isinstance(value, str) for value in values)
            or len(set(values)) != len(values)
        ):
            raise ActionRefused("setting_invalid")
        if len(values) > MAX_ROW_VARIATIONS:
            raise ActionRefused("size_unsupported")
        if name in found.setdefault(row, {}):
            raise ActionRefused("setting_invalid")
        found[row][name] = tuple(values)
    return found


def _laid_over(
    pack: Pack, changes: Mapping[str, tuple[str, ...]], words: tuple[str, str]
) -> tuple[list[tuple[str, tuple[Any, ...]]], tuple[str, ...]]:
    """The pack's slots with ``changes`` over them, and the names that differ. A new slot's marker must be in the
    row's words, and every value the pack does not already hold must pass the desktop's value check."""

    slots: dict[str, tuple[Any, ...]] = dict(pack.slots)
    taken = {normalize_matrix_slot_name(name) for name in slots}
    marked = set(markers(*words))
    changed: list[str] = []
    added = 0
    for name, values in changes.items():
        own = slots.get(name)
        if own is None:
            spelled = normalize_matrix_slot_name(name)
            added += 1
            if (
                added > MAX_NEW_SLOTS
                or not _NAME.fullmatch(name)
                or slot_name_problem(name)
                or spelled in taken
                or spelled not in marked
            ):
                raise ActionRefused("setting_invalid")
            taken.add(spelled)
        kept = {str(value): value for value in own or ()}
        if any(value not in kept and value_problem(value) for value in values):
            raise ActionRefused("setting_invalid")
        if own is None or tuple(str(value) for value in own) != values:
            slots[name] = tuple(kept.get(value, value) for value in values)
            changed.append(name)
    return list(slots.items()), tuple(changed)


def row_variations(
    raw: Any,
    rows: Sequence[int],
    pack: Pack,
    edits: Mapping[int, tuple[str | None, str | None, bool]],
) -> dict[int, RowVariations]:
    """The rows whose slots the run changes; refuses one that would make more than ``MAX_ROW_VARIATIONS`` jobs."""

    if raw is None:
        return {}
    stored = pack.matrix if isinstance(pack.matrix, Mapping) else {}
    found: dict[int, RowVariations] = {}
    for row, changes in sorted(_sent(raw, rows).items()):
        slots, changed = _laid_over(pack, changes, row_text(pack, row, edits))
        if not changed:
            continue
        count = math.prod(len(values) for _name, values in slots)
        if count > MAX_ROW_VARIATIONS:
            raise ActionRefused("size_unsupported")
        matrix: dict[str, Any] = {
            "enabled": True,
            "slots": [{"name": name, "values": list(values)} for name, values in slots],
            # Stored, or the planner would stop at its own default of 8.
            "limit": count,
        }
        for key in ("mode", "sample_seed"):
            if key in stored:
                matrix[key] = stored[key]
        shown = tuple((name, tuple(str(value) for value in values)) for name, values in slots)
        found[row] = RowVariations(row, matrix, shown, changed)
    return found


__all__ = [
    "MAX_NEW_SLOTS",
    "MAX_ROW_VARIATIONS",
    "RowVariations",
    "markers",
    "row_text",
    "row_variations",
]
