"""LEARNED-FIX-1: the pictures a Learning test can start from, looked up by model rather than through recent groups.
PHONE-PICK-ALL: and the pictures and clips a picker starts from, newest first from every group, a page at a time.

A picture is offered while the phone can show it (ready, not purged, with a thumbnail) and it has no Delete in force.
Kept ones come first and then the newest; without a model the newest come first. The shape is that of a grouped run
(``store.run_items``), so the phone picks a stage as it does there. Reads only; nothing is read at import.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import stage_groups
from .errors import GatewayError
from .lane_policy import NOT_DELETED
from .listing import _after, _cursor
from .store import _ITEMS_WITH_STATE, _OLDEST_FIRST, _WANTED, Store, _outcome

#: As many pictures as the largest picker shows.
LIMIT_MAX = 30
#: The most rows one page of ``start_pictures`` looks at; a page cut short by it still says where to go on.
SCAN_MAX = 500
_KINDS = {"image": "('image')", "image,video": "('image', 'video')"}

# As ``src/utils/checkpoint_identity.py`` (the gateway runs without ``src``); a test holds the two together.
_EXTENSIONS = (".safetensors", ".sft", ".ckpt", ".pt", ".pth", ".gguf")

_SHOWABLE = f"""
SELECT item.library_id, item.sha256, item.created_at, item.stage_group_id,
    json_extract(item.display, '$.model') AS model, outbox.record, outbox.status, outbox.acknowledgement
FROM item LEFT JOIN outbox ON outbox.record_id = item.latest_record_id
WHERE item.ready_at IS NOT NULL AND item.purged_at IS NULL AND {NOT_DELETED}
    AND EXISTS (SELECT 1 FROM item_media WHERE item_media.library_id = item.library_id
        AND item_media.sha256 = item.sha256 AND item_media.variant = 'thumb_320')
"""
_CANDIDATES = _SHOWABLE + " AND item.kind = 'image'"
_NEWEST_FIRST = " ORDER BY item.created_at DESC, item.library_id DESC, item.sha256 DESC"


def _last_group(text: str) -> tuple[str, str] | None:
    """``(before, inner)`` of a final balanced ``[...]``, or ``None``."""

    if not text.endswith("]"):
        return None
    depth = 0
    for index in range(len(text) - 1, -1, -1):
        depth += {"]": 1, "[": -1}.get(text[index], 0)
        if depth == 0:
            return text[:index].rstrip(), text[index + 1 : -1].strip()
    return None


def _names_a_file(inner: str) -> bool:
    if "/" in inner or "\\" in inner:
        return True
    while (split := _last_group(inner)) is not None and split[0]:
        inner = split[0]
    return inner.lower().endswith(_EXTENSIONS)


def model_key(name: Any) -> str:
    """A checkpoint as the PC compares it: without folders, hash suffix or weights extension, in lower case."""

    text = str(name or "").strip()
    while (split := _last_group(text)) is not None:
        before, inner = split
        if _names_a_file(inner):
            text = inner
        elif before:
            text = before
        else:
            break
    base = re.split(r"[\\/]", text)[-1].strip().lower()
    for extension in _EXTENSIONS:
        if base.endswith(extension):
            return base[: -len(extension)]
    return base


def _verdict(row: Any) -> str:
    """The verdict in force on a row, ``""`` without one or when the PC refused it."""

    state, decision, _reason = _outcome(row)
    return decision["verdict"] if decision and state != "refused" else ""


def models(store: Store) -> list[str]:
    """The key of every model that has a picture to start a test from."""

    with store.snapshot() as db:
        rows = db.execute(_CANDIDATES).fetchall()
    return sorted({model_key(row["model"]) for row in rows if _verdict(row) != "delete"} - {""})


def pictures(store: Store, model: str | None, limit: int = LIMIT_MAX) -> list[dict[str, Any]]:
    """Up to ``limit`` entries with a picture of ``model`` (``None``: any model), in the order to offer them."""

    wanted = None if model is None else model_key(model)
    with store.snapshot() as db:
        units: dict[Any, list[tuple[str, str]]] = {}
        ranks: dict[Any, tuple[bool, str]] = {}
        deleted: set[tuple[str, str]] = set()
        for row in db.execute(_CANDIDATES + _OLDEST_FIRST):
            key = (row["library_id"], row["sha256"])
            unit = row["stage_group_id"] or key
            units.setdefault(unit, []).append(key)
            verdict = _verdict(row)
            if verdict == "delete":
                deleted.add(key)
            if verdict == "delete" or (wanted is not None and model_key(row["model"]) != wanted):
                continue
            kept, newest = ranks.get(unit, (False, ""))
            kept = kept or (wanted is not None and verdict == "keep")
            ranks[unit] = (kept, max(newest, row["created_at"]))
        chosen = sorted(ranks, key=lambda unit: ranks[unit], reverse=True)[:limit]
        place = {key: index for index, unit in enumerate(chosen) for key in units[unit]}
        rows = db.execute(
            _ITEMS_WITH_STATE + f" AND {_WANTED}" + _OLDEST_FIRST,
            {"keys": json.dumps(list(place))},
        ).fetchall()
        rows.sort(key=lambda row: place[(row["library_id"], row["sha256"])])
        items = store._items(db, rows)
    for item in items:
        # A result beside its original is offered as a pair: not when the original is another model's.
        original = item.get("compare")
        if (
            wanted is not None
            and original
            and model_key(original["display"].get("model")) != wanted
        ):
            del item["compare"]
    return [_live_face(entry, deleted) for entry in stage_groups.group_items(items, rows)]


def _live_face(entry: dict[str, Any], deleted: set[tuple[str, str]]) -> dict[str, Any]:
    """``entry`` with the best version not deleted as its face, the members (and their order) untouched."""

    group = entry["group"]
    if not group or group["kind"] != stage_groups.STAGE:
        return entry
    live = [m for m in group["members"] if (m["library_id"], m["sha256"]) not in deleted]
    if not live or live[-1] is group["members"][-1]:
        return entry
    return {**live[-1], "group": group}


def _age(row: Any) -> tuple[str, str, str]:
    return row["created_at"], row["library_id"], row["sha256"]


def start_pictures(
    store: Store, kinds: str, after: str | None = None, limit: int = LIMIT_MAX
) -> dict[str, Any]:
    """Up to ``limit`` entries of ``kinds`` (``image`` or ``image,video``) from every group, newest first: ``items``
    and ``next``, the cursor of the older ones (``None`` at the end). Nothing with a Delete in force is in them."""

    query = _SHOWABLE + f" AND item.kind IN {_KINDS[kinds]}"
    older, mark = "", _after(after, 3)
    if mark is not None:
        older = " AND (item.created_at, item.library_id, item.sha256) < (?, ?, ?)"
    units: list[list[tuple[str, str]]] = []
    following = None
    with store.snapshot() as db:
        last: tuple[str, str, str] | None = None
        for seen, row in enumerate(db.execute(query + older + _NEWEST_FIRST, mark or [])):
            if last is not None and (len(units) == limit or seen == SCAN_MAX):
                following = _cursor(*last)
                break
            last = _age(row)
            if _verdict(row) == "delete":
                continue
            members = [row]
            if row["stage_group_id"]:
                members = [
                    member
                    for member in db.execute(
                        query + " AND item.stage_group_id = ?", (row["stage_group_id"],)
                    )
                    if _verdict(member) != "delete"
                ]
                # A group is offered once, where its newest member is, whichever page that is on.
                if _age(max(members, key=_age)) != _age(row):
                    continue
            units.append([(member["library_id"], member["sha256"]) for member in members])
        place = {key: index for index, unit in enumerate(units) for key in unit}
        rows = db.execute(
            _ITEMS_WITH_STATE + f" AND {_WANTED}" + _OLDEST_FIRST,
            {"keys": json.dumps(list(place))},
        ).fetchall()
        rows.sort(key=lambda row: place[(row["library_id"], row["sha256"])])
        items = store._items(db, rows)
    return {"items": stage_groups.group_items(items, rows), "next": following}


def picture_with(store: Store, sha256: str) -> dict[str, Any]:
    """REFPACK-MOTION-LIB: the newest reviewed picture that is exactly this file, as ``start_pictures`` answers."""

    query = _SHOWABLE + f" AND item.kind IN {_KINDS['image']} AND item.sha256 = ?"
    with store.snapshot() as db:
        found = [
            row for row in db.execute(query + _NEWEST_FIRST, (sha256,)) if _verdict(row) != "delete"
        ][:1]
        keys = json.dumps([(row["library_id"], row["sha256"]) for row in found])
        rows = db.execute(
            _ITEMS_WITH_STATE + f" AND {_WANTED}" + _OLDEST_FIRST, {"keys": keys}
        ).fetchall()
        items = store._items(db, rows)
    return {"items": stage_groups.group_items(items, rows), "next": None}


def phone_test_picture_routes(
    store: Store, session: Callable[[Request], Awaitable[Any]]
) -> list[Route]:
    """``/api/test-pictures?model=&limit=`` (no ``model``: recent ones), ``/api/test-pictures/models`` and
    ``/api/start-pictures?kinds=&after=``."""

    async def listed(request: Request) -> Response:
        await session(request)
        limit = request.query_params.get("limit", str(LIMIT_MAX))
        if not (limit.isascii() and limit.isdigit() and 1 <= int(limit) <= LIMIT_MAX):
            raise GatewayError(422, "invalid_request")
        model = request.query_params.get("model")
        found = await run_in_threadpool(pictures, store, model, int(limit))
        return JSONResponse({"items": found})

    async def offered(request: Request) -> Response:
        await session(request)
        return JSONResponse({"models": await run_in_threadpool(models, store)})

    async def starts(request: Request) -> Response:
        await session(request)
        kinds = request.query_params.get("kinds", "")
        if kinds not in _KINDS:
            raise GatewayError(422, "invalid_request")
        digest = request.query_params.get("sha256")
        if digest is not None:
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise GatewayError(422, "invalid_request")
            return JSONResponse(await run_in_threadpool(picture_with, store, digest))
        after = request.query_params.get("after")
        return JSONResponse(await run_in_threadpool(start_pictures, store, kinds, after))

    return [
        Route("/api/start-pictures", starts, methods=["GET"]),
        Route("/api/test-pictures", listed, methods=["GET"]),
        Route("/api/test-pictures/models", offered, methods=["GET"]),
    ]


__all__ = [
    "LIMIT_MAX",
    "SCAN_MAX",
    "model_key",
    "models",
    "phone_test_picture_routes",
    "picture_with",
    "pictures",
    "start_pictures",
]
