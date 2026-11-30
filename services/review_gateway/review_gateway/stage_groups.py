"""REVIEW-LANES stage groups on the gateway: one job's stage versions of one picture, shown as one entry.

The PC names each member's place in its group (the manifest's ``stage_group``: group key, order, count, role and stage
path); the gateway decides nothing of its own. Only a phone that asks with ``?groups=1`` gets grouped lists, so an
older phone keeps seeing separate items. In a grouped list:

* a stage group with at least two members on the gateway is **one entry**: the latest-stage member's item, with a
  ``group`` object listing every member in stage order (each with its own state and decision);
* an ungrouped result shown beside its original (``compare``: a phone rework or a desk job's input) is a two-member
  group of ``kind`` ``parent``;
* the review stream lists an entry while any member is still to review, and the run list counts an entry once.

A group decision arrives as one ordinary decision record per member, so nothing here touches the outbox. Pure: no I/O.

LANE-FREE: while a member is held in a lane (verdict ``hold``) its group waits there and is not to review.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

Key = tuple[str, str]
STAGE = "stage"
PARENT = "parent"
#: An entry's state from its members' states: the first that any member is in.
_UNIT_STATES = ("undecided", "refused", "pending", "rework", "applied")
TODO = ("undecided", "refused")


def member_of(row: sqlite3.Row) -> dict[str, Any] | None:
    """The stored ``stage_group`` of an item row (``None`` for an item published without one)."""

    text = row["stage_group"]
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def parent_group_id(item: Mapping[str, Any]) -> str:
    """The key of a result and its original: the first 16 hex of the SHA-256 of the result's identity."""

    return hashlib.sha256(f"{item['library_id']}:{item['sha256']}".encode()).hexdigest()[:16]


def _present_groups(rows: Iterable[sqlite3.Row]) -> dict[str, list[tuple[int, Key]]]:
    """Stage groups with at least two members among ``rows``: group key -> ``(order, item key)`` in stage order."""

    found: dict[str, list[tuple[int, Key]]] = {}
    for row in rows:
        member = member_of(row)
        if member is not None:
            found.setdefault(str(member["group"]), []).append(
                (int(member["order"]), (row["library_id"], row["sha256"]))
            )
    return {group: sorted(members) for group, members in found.items() if len(members) > 1}


def group_items(items: list[dict[str, Any]], rows: Sequence[sqlite3.Row]) -> list[dict[str, Any]]:
    """``items`` (one per row, in the same order) with each present stage group made one entry, placed where its
    first member was, and each result beside its original made a ``parent`` group. Every item gains its
    ``stage_group`` (``None`` when it has none)."""

    members = {(row["library_id"], row["sha256"]): member_of(row) for row in rows}
    groups = _present_groups(rows)
    by_key = {(item["library_id"], item["sha256"]): item for item in items}
    for key, item in by_key.items():
        item["stage_group"] = members.get(key)
    placed: set[str] = set()
    entries: list[dict[str, Any]] = []
    for item in items:
        member = item["stage_group"]
        group = str(member["group"]) if member else ""
        if group in groups:
            if group in placed:
                continue
            placed.add(group)
            listed = [by_key[key] for _order, key in groups[group]]
            entries.append(
                {
                    **listed[-1],
                    "group": {
                        "id": group,
                        "kind": STAGE,
                        "stage_path": member["stage_path"] if member else "",
                        "of": int(member["of"]) if member else len(listed),
                        "members": listed,
                    },
                }
            )
        elif item.get("compare"):
            original = {**item["compare"], "stage_group": None}
            entries.append(
                {
                    **item,
                    "group": {
                        "id": parent_group_id(item),
                        "kind": PARENT,
                        "stage_path": "",
                        "of": 2,
                        "members": [original, item],
                    },
                }
            )
        else:
            entries.append({**item, "group": None})
    return entries


def is_todo(entry: Mapping[str, Any]) -> bool:
    """An entry is still to review while any of its members is (a ``parent`` group: while the result is)."""

    group = entry.get("group")
    if group and group["kind"] == STAGE:
        return to_review(
            [(m["state"], m["decision"], m.get("reason_code")) for m in group["members"]]
        )
    return entry["state"] in TODO


Outcome = tuple[str, "Mapping[str, Any] | None", "str | None"]


def _held(outcomes: Sequence[Outcome]) -> bool:
    return any(d and d["verdict"] == "hold" and state != "refused" for state, d, _r in outcomes)


def to_review(outcomes: Sequence[Outcome]) -> bool:
    """Whether a unit with these members' ``(state, decision, reason)`` is still to review."""

    return not _held(outcomes) and any(state in TODO for state, _d, _r in outcomes)


def units(rows: Sequence[sqlite3.Row]) -> list[list[sqlite3.Row]]:
    """The run list's units: a present stage group's rows together (in stage order), every other row alone, in the
    order of each unit's first row."""

    groups = _present_groups(rows)
    order = {key: index for members in groups.values() for index, (_o, key) in enumerate(members)}
    found: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        member = member_of(row)
        group = str(member["group"]) if member else ""
        name = group if group in groups else f"item:{row['library_id']}:{row['sha256']}"
        found.setdefault(name, []).append(row)
    for name, listed in found.items():
        if not name.startswith("item:"):
            listed.sort(key=lambda row: order[(row["library_id"], row["sha256"])])
    return list(found.values())


def unit_outcome(
    rows: Sequence[sqlite3.Row],
    state_of: Callable[[sqlite3.Row], tuple[str, dict[str, Any] | None, str | None]],
) -> tuple[str, dict[str, Any] | None]:
    """``(state, decision)`` of one unit: the first state any member is in, and a decision when every member has
    one that stands: Keep (a favourite if any is) when any member is kept, else Delete. A unit with a held member is
    held, in that member's state."""

    outcomes = [state_of(row) for row in rows]
    if _held(outcomes):
        state = next(s for s, d, _r in outcomes if d and d["verdict"] == "hold" and s != "refused")
        return state, {"verdict": "hold", "favorite": False}
    states = {state for state, _decision, _reason in outcomes}
    state = next((name for name in _UNIT_STATES if name in states), outcomes[0][0])
    standing = [decision for found, decision, _r in outcomes if decision and found != "refused"]
    if len(standing) != len(outcomes):
        return state, None
    kept = [decision for decision in standing if decision["verdict"] == "keep"]
    if kept:
        return state, {"verdict": "keep", "favorite": any(d["favorite"] for d in kept)}
    return state, {"verdict": "delete", "favorite": False}


__all__ = [
    "PARENT",
    "STAGE",
    "to_review",
    "group_items",
    "is_todo",
    "member_of",
    "parent_group_id",
    "unit_outcome",
    "units",
]
