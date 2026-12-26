"""PHONE-UX-22: the phone's lists, counted and paged in the database.

A **unit** is what a list counts once: one item, or (``grouped``) the members of one stage group that has at least two
of them in the list (``stage_groups``). ``_units`` folds item rows into units with the same rules the item dicts
follow (``store._item_state``, ``stage_groups.to_review``), so a count and the list behind it agree.

Pages are keyset pages: a cursor holds the sort key of the last entry sent, so an entry that leaves the list (it was
decided) does not shift the next page. One that moves ahead of the cursor, because something newer arrived in its
group, is seen at the next load from the start.

Called by ``store.Store`` inside its own connection. Reads only; nothing here decides anything.
"""

from __future__ import annotations

import base64
import binascii
import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from .errors import GatewayError
from .lane_policy import NOT_DELETED
from .rework_ends import ENDED

#: The most entries one page holds.
PAGE_MAX = 500
#: PHONE-FAST: actions that make one replacement of an image (the PC's ``REWORK_ACTIONS``). Once one is queued the
#: original counts as reviewed until the owner compares the two.
REWORK_ACTIONS = (
    "fix_face",
    "fix_hands",
    "fix_both",
    "fix_eyes",
    "another_model",
    "aspect_ratio",
)
#: An item's review section.
SOURCE = "COALESCE(item.source, 'other')"
#: Items with a queued rework: a confirm (or a one-step ``queue``, RG-160) the PC has not refused and the phone has
#: not cancelled, unless all its jobs failed or were cancelled (``rework_ends``). Derived from the outbox, so an
#: older PC counts.
REWORKED = (
    "SELECT DISTINCT library_id, sha256 FROM outbox WHERE kind = 'action_request'"
    " AND status NOT IN ('refused', 'superseded')"
    " AND json_extract(record, '$.action_request.params.step') IN ('confirm', 'queue')"
    " AND json_extract(record, '$.action_request.action') IN"
    f" ({', '.join(repr(action) for action in REWORK_ACTIONS)})"
    f" AND NOT {ENDED}"
)

_ITEM_KEY = "library_id || char(1) || sha256"
#: Text that sorts as ``(created_at, library_id, sha256)`` does: ``created_at`` has a fixed width.
_ORDER_KEY = "created_at || char(1) || library_id || char(1) || sha256"
_HELD = "verdict IS 'hold' AND state <> 'refused'"
_OPEN = "state IN ('undecided', 'refused')"
#: A row's state, from ``_scoped``'s ``sent`` and ``decided`` (``store._item_state``).
_STATE = (
    "CASE WHEN sent AND decided IN ('undecided', 'refused') THEN 'rework' ELSE decided END AS state"
)


def _scoped(scope: str) -> str:
    """``WITH reworked, scoped``: the ready items that match ``scope``, each with what its decision record says."""

    return f"""
WITH reworked AS ({REWORKED}),
scoped AS (
    SELECT item.library_id, item.sha256, item.run_id, item.batch_id, item.batch, item.created_at, item.ready_at,
        item.kind, item.stage_group_id, CAST(json_extract(item.stage_group, '$.order') AS INTEGER) AS stage_order,
        {SOURCE} AS source,
        CASE WHEN outbox.record_id IS NULL THEN 'undecided' WHEN outbox.status = 'duplicate' THEN 'applied'
             ELSE outbox.status END AS decided,
        json_extract(outbox.record, '$.decision.verdict') AS verdict,
        json_extract(outbox.record, '$.decision.favorite') AS favorite,
        reworked.library_id IS NOT NULL AS sent
    FROM item
    LEFT JOIN outbox ON outbox.record_id = item.latest_record_id
    LEFT JOIN reworked ON reworked.library_id = item.library_id AND reworked.sha256 = item.sha256
    WHERE item.ready_at IS NOT NULL AND item.purged_at IS NULL AND {scope}
        AND {NOT_DELETED}
)"""


def _units(
    scope: str,
    *,
    grouped: bool,
    covers: bool = False,
    newest: bool = False,
    members: str = "1",
) -> str:
    """``WITH ... units`` over the ready items that match ``scope``: one row per unit, with what its latest-stage
    member says about it, its state, whether it is still to review and how its decision counts.

    ``covers`` adds ``cover_run`` and ``cover_key`` (where the unit is among a run's covers) and ``newest`` adds
    ``group_latest`` (the newest activity of its batch or run). Each costs a sort, so only the list that needs it asks.
    ``members`` limits the rows folded."""

    unit = (
        "CASE WHEN stage_group_id IS NOT NULL AND COUNT(*) OVER (PARTITION BY stage_group_id) > 1"
        f" THEN 'g' || char(1) || stage_group_id ELSE {_ITEM_KEY} END"
        if grouped
        else _ITEM_KEY
    )
    cover_first = (
        "ROW_NUMBER() OVER (PARTITION BY unit ORDER BY run_id DESC, created_at, library_id, sha256)"
        if covers
        else "0"
    )
    group_latest = (
        "MAX(created_at) OVER (PARTITION BY COALESCE(batch_id, run_id))" if newest else "''"
    )
    return f"""{_scoped(scope)},
member AS (
    SELECT library_id, sha256, run_id, batch_id, batch, source, created_at, ready_at, stage_order, verdict, favorite,
        {_STATE},
        {unit} AS unit,
        {group_latest} AS group_latest
    FROM scoped WHERE {members}
),
ranked AS (
    SELECT *, {_HELD} AS held,
        ROW_NUMBER() OVER (PARTITION BY unit ORDER BY stage_order DESC, library_id DESC, sha256 DESC) AS from_end,
        ROW_NUMBER() OVER (
            PARTITION BY unit ORDER BY ({_HELD}) DESC, stage_order, library_id, sha256) AS held_first,
        {cover_first} AS cover_first
    FROM member
),
folded AS (
    SELECT unit, COUNT(*) AS members, MAX(created_at) AS latest, MAX(ready_at) AS ready,
        MAX(CASE WHEN cover_first = 1 THEN run_id END) AS cover_run,
        MAX(CASE WHEN cover_first = 1 THEN {_ORDER_KEY} END) AS cover_key,
        MIN({_ORDER_KEY}) AS first_key,
        MAX(held) AS held,
        MAX(CASE WHEN held_first = 1 THEN state END) AS first_state,
        MIN(CASE state WHEN 'undecided' THEN 0 WHEN 'refused' THEN 1 WHEN 'pending' THEN 2 WHEN 'rework' THEN 3
                 ELSE 4 END) AS rank,
        SUM({_OPEN}) AS open,
        SUM(verdict IS NOT NULL AND state <> 'refused') AS standing,
        SUM(verdict IS 'keep' AND state <> 'refused') AS kept,
        MAX(CASE WHEN verdict IS 'keep' AND state <> 'refused' THEN favorite ELSE 0 END) AS kept_favorite,
        MAX(CASE WHEN from_end = 1 THEN library_id END) AS library_id,
        MAX(CASE WHEN from_end = 1 THEN sha256 END) AS sha256,
        MAX(CASE WHEN from_end = 1 THEN run_id END) AS run_id,
        MAX(CASE WHEN from_end = 1 THEN batch_id END) AS batch_id,
        MAX(CASE WHEN from_end = 1 THEN batch END) AS batch,
        MAX(CASE WHEN from_end = 1 THEN source END) AS source,
        MAX(CASE WHEN from_end = 1 THEN group_latest END) AS group_latest,
        MAX(CASE WHEN from_end = 1 THEN {_ORDER_KEY} END) AS last_key,
        MAX(CASE WHEN from_end = 1 THEN verdict END) AS verdict,
        MAX(CASE WHEN from_end = 1 THEN favorite END) AS favorite
    FROM ranked GROUP BY unit
),
units AS (
    SELECT unit, library_id, sha256, batch_id, batch, source, latest, ready, cover_run, cover_key, first_key, last_key,
        group_latest, COALESCE(batch_id, run_id) AS grouping,
        CASE WHEN batch_id IS NULL THEN run_id ELSE 'batch:' || batch_id END AS grp,
        CASE WHEN held THEN first_state ELSE
            CASE rank WHEN 0 THEN 'undecided' WHEN 1 THEN 'refused' WHEN 2 THEN 'pending' WHEN 3 THEN 'rework'
                      ELSE 'applied' END END AS state,
        NOT held AND open > 0 AS todo,
        CASE WHEN held THEN 'hold' WHEN standing < members THEN NULL WHEN members = 1 THEN verdict
             WHEN kept > 0 THEN 'keep' ELSE 'delete' END AS outcome,
        CASE WHEN held OR standing < members THEN 0 WHEN members = 1 THEN COALESCE(favorite, 0)
             ELSE COALESCE(kept_favorite, 0) END AS starred
    FROM folded
)"""


def _run_units(scope: str, *, grouped: bool) -> str:
    """``WITH ... listed``: what a run card needs of each unit. Only stage members are folded (``_units``); every
    other row is its own unit and is read as it is, so the items are not sorted one by one only to be counted."""

    alone = f"""
    SELECT CASE WHEN batch_id IS NULL THEN run_id ELSE 'batch:' || batch_id END AS grp, library_id, sha256, batch,
        created_at AS latest, run_id AS cover_run, {_ORDER_KEY} AS cover_key,
        CASE WHEN {_HELD} OR {_OPEN} OR state IN ('pending', 'rework') THEN state ELSE 'applied' END AS state,
        CASE WHEN {_HELD} THEN 'hold' WHEN state <> 'refused' THEN verdict END AS outcome,
        CASE WHEN verdict IS NULL OR {_HELD} OR state = 'refused' THEN 0 ELSE COALESCE(favorite, 0) END AS starred
    FROM (SELECT *, {_STATE} FROM scoped WHERE {"stage_group_id IS NULL" if grouped else "1"})"""
    if not grouped:
        return f"{_scoped(scope)},\nlisted AS ({alone}\n)"
    # A group with one member folds to what that member says, so no row has to be counted to know its unit.
    return f"""{_units(scope, grouped=True, covers=True, members="stage_group_id IS NOT NULL")},
listed AS (
    SELECT grp, library_id, sha256, batch, latest, cover_run, cover_key, state, outcome, starred FROM units
    UNION ALL{alone}
)"""


# --- cursors ----------------------------------------------------------------------------------------------------


def _cursor(*parts: str) -> str:
    text = json.dumps(parts, separators=(",", ":"))
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def _after(cursor: str | None, parts: int) -> list[str] | None:
    """The sort key in ``cursor``. A cursor of another list, or a changed one, is refused."""

    if cursor is None:
        return None
    try:
        value = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (ValueError, binascii.Error):
        value = None
    if not (
        isinstance(value, list)
        and len(value) == parts
        and all(isinstance(part, str) for part in value)
    ):
        raise GatewayError(422, "invalid_request")
    return value


# --- the three lists --------------------------------------------------------------------------------------------


def section_counts(
    db: sqlite3.Connection, seen: dict[str, str], *, grouped: bool
) -> dict[str, dict[str, int]]:
    """By section: how many units it holds, how many are left to review (``pictures``: of those, the ones the
    pictures stream lists) and how many arrived since ``seen``.

    Its own query, without ``_units``' windows: a count needs no unit's place or held member, and only a stage
    group needs folding. Index ``item_ready_kind`` holds every item column it reads."""

    # A group with one member counts as that member does, so no row has to be counted to know its unit.
    alone = "stage_group_id IS NULL" if grouped else "1"
    units = (
        "SELECT source, ready_at AS ready, NOT held AND open AS todo, kind = 'image' AS picture"
        f" FROM member WHERE {alone}"
    )
    if grouped:
        # The section of a group is its latest stage's; ``order`` is 1 to 4.
        units += """
    UNION ALL
    SELECT substr(MAX(stage_order || library_id || char(1) || sha256 || char(2) || source),
            instr(MAX(stage_order || library_id || char(1) || sha256 || char(2) || source), char(2)) + 1),
        MAX(ready_at), NOT MAX(held) AND MAX(open), MAX(kind = 'image')
    FROM member WHERE stage_group_id IS NOT NULL GROUP BY stage_group_id"""
    rows = db.execute(
        f"""{_scoped("1")},
stated AS (SELECT library_id, sha256, kind, stage_group_id, stage_order, source, ready_at, verdict, {_STATE} FROM scoped),
member AS (SELECT *, {_HELD} AS held, {_OPEN} AS open FROM stated),
units AS (
    {units}
)
SELECT units.source AS id, COUNT(*) AS total, SUM(todo) AS unreviewed,
    SUM(todo AND picture) AS pictures,
    SUM(CASE WHEN COALESCE(seen.value, '') = '' THEN todo ELSE units.ready > seen.value END) AS new
FROM units LEFT JOIN json_each(:seen) AS seen ON seen.key = units.source GROUP BY units.source""",
        {"seen": json.dumps(seen)},
    ).fetchall()
    names = ("total", "unreviewed", "new", "pictures")
    return {row["id"]: {name: row[name] for name in names} for row in rows}


_RUN_COUNTS = ("total", "undecided", "keep", "delete", "favorite")
_RUN_STATES = ("pending", "applied", "refused", "rework")


def runs(
    db: sqlite3.Connection,
    source: str | None,
    *,
    grouped: bool,
    after: str | None = None,
    limit: int | None = None,
) -> tuple[list[dict[str, Any]], str | None, dict[str, int]]:
    """``(run cards, next cursor, totals over the whole list)``, newest activity first, then by key.

    Without ``limit`` every run is returned."""

    key = _after(after, 2)
    scope = f"{SOURCE} = :source" if source else "1"
    rows = db.execute(
        _run_units(scope, grouped=grouped)
        + """,
runs AS (
    SELECT grp, COUNT(*) AS total, SUM(state = 'undecided') AS undecided, SUM(outcome IS 'keep') AS "keep",
        SUM(outcome IS 'delete') AS "delete", SUM(starred) AS favorite, SUM(state = 'pending') AS pending,
        SUM(state = 'applied') AS applied, SUM(state = 'refused') AS refused, SUM(state = 'rework') AS rework,
        SUM(outcome IS 'hold') AS held, MAX(latest) AS latest
    FROM listed GROUP BY grp
),
totals AS (
    SELECT COUNT(*) AS all_runs, COALESCE(SUM(undecided), 0) AS all_undecided,
        COALESCE(SUM(refused), 0) AS all_refused
    FROM runs
),
page AS (
    SELECT * FROM runs WHERE :latest IS NULL OR (latest, grp) < (:latest, :grp)
    ORDER BY latest DESC, grp DESC LIMIT :limit
),
covers AS (
    SELECT grp, library_id, sha256, batch,
        ROW_NUMBER() OVER (PARTITION BY grp ORDER BY cover_run DESC, cover_key) AS n
    FROM listed WHERE grp IN (SELECT grp FROM page)
)
SELECT totals.*, page.*, covers.library_id, covers.sha256, covers.batch, covers.n
FROM totals LEFT JOIN page LEFT JOIN covers ON covers.grp = page.grp AND covers.n <= 4
ORDER BY page.latest DESC, page.grp DESC, covers.n""",
        {
            "source": source,
            "latest": key[0] if key else None,
            "grp": key[1] if key else None,
            "limit": -1 if limit is None else limit + 1,
        },
    ).fetchall()
    totals = {
        "runs": rows[0]["all_runs"],
        "undecided": rows[0]["all_undecided"],
        "refused": rows[0]["all_refused"],
    }
    listed: dict[str, dict[str, Any]] = {}
    sort_keys: list[tuple[str, str]] = []
    for row in rows:
        group = row["grp"]
        if group is None:
            continue  # the totals of an empty page
        run = listed.get(group)
        if run is None:
            batch = json.loads(row["batch"]) if row["batch"] else None
            run = listed[group] = {
                "run_id": group,
                "kind": "batch" if batch else "run",
                "name": batch["name"] if batch else None,
                **{name: row[name] for name in _RUN_COUNTS + _RUN_STATES},
                "covers": [],
            }
            if row["held"]:
                run["held"] = row["held"]  # LANE-FREE: listed only when there are some
            sort_keys.append((row["latest"], group))
        run["covers"].append({"library_id": row["library_id"], "sha256": row["sha256"]})
    found = list(listed.values())
    if limit is None or len(found) <= limit:
        return found, None, totals
    return found[:limit], _cursor(*sort_keys[limit - 1]), totals


@dataclass(frozen=True)
class Page:
    """One page of a run's entries: each entry's latest-stage member in list order, and every member of them."""

    entries: list[tuple[str, str]]
    members: list[tuple[str, str]]
    next: str | None
    totals: dict[str, int]


def entry_page(
    db: sqlite3.Connection,
    scope: str,
    value: str,
    *,
    grouped: bool,
    stream: bool,
    after: str | None,
    limit: int,
) -> Page:
    """A page of a run (oldest first, an entry placed where its first member is) or of the review stream (only what
    is to review, the group with the newest activity first, oldest first within it)."""

    key = _after(after, 3 if stream else 1)
    if stream:
        listed = "SELECT * FROM units WHERE todo"
        beyond = (
            "group_latest < :k0 OR (group_latest = :k0 AND (grouping < :k1"
            " OR (grouping = :k1 AND last_key > :k2)))"
        )
        order = ("group_latest DESC", "grouping DESC", "last_key")
        columns = ("group_latest", "grouping", "last_key")
    else:
        listed = "SELECT * FROM units"
        beyond = "first_key > :k0"
        order = ("first_key",)
        columns = ("first_key",)
    after_clause = f" WHERE {beyond}" if key else ""
    rows = db.execute(
        _units(scope, grouped=grouped, newest=stream)
        + f""",
listed AS ({listed}),
totals AS (SELECT COUNT(*) AS all_entries, COALESCE(SUM(todo), 0) AS todo_entries FROM listed),
page AS (SELECT * FROM listed{after_clause} ORDER BY {", ".join(order)} LIMIT :limit)
SELECT totals.*, {", ".join(f"page.{name}" for name in columns)}, page.library_id, page.sha256,
    member.library_id AS member_library, member.sha256 AS member_sha
FROM totals LEFT JOIN page LEFT JOIN member ON member.unit = page.unit
ORDER BY {", ".join(f"page.{term}" for term in order)}""",
        {
            "scope": value,
            "limit": limit + 1,
            **{f"k{index}": part for index, part in enumerate(key or ())},
        },
    ).fetchall()
    totals = {"all": rows[0]["all_entries"], "todo": rows[0]["todo_entries"]}
    entries: dict[tuple[str, str], tuple[str, ...]] = {}
    members: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for row in rows:
        if row["library_id"] is None:
            continue  # the totals of an empty page
        entry = (row["library_id"], row["sha256"])
        entries[entry] = tuple(row[name] for name in columns)
        members.setdefault(entry, []).append((row["member_library"], row["member_sha"]))
    wanted = list(entries)[:limit]
    following = _cursor(*entries[wanted[-1]]) if len(entries) > limit else None
    return Page(wanted, [key for entry in wanted for key in members[entry]], following, totals)


__all__ = [
    "PAGE_MAX",
    "REWORKED",
    "REWORK_ACTIONS",
    "SOURCE",
    "Page",
    "entry_page",
    "runs",
    "section_counts",
]
