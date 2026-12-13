"""LEARNED-FIX-1: the pictures a Learning test can start from, looked up by model rather than through recent groups.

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
from .store import _ITEMS_WITH_STATE, _OLDEST_FIRST, _WANTED, Store, _outcome

#: As many pictures as the largest picker shows.
LIMIT_MAX = 30

# As ``src/utils/checkpoint_identity.py`` (the gateway runs without ``src``); a test holds the two together.
_EXTENSIONS = (".safetensors", ".sft", ".ckpt", ".pt", ".pth", ".gguf")

_CANDIDATES = """
SELECT item.library_id, item.sha256, item.created_at, item.stage_group_id,
    json_extract(item.display, '$.model') AS model, outbox.record, outbox.status, outbox.acknowledgement
FROM item LEFT JOIN outbox ON outbox.record_id = item.latest_record_id
WHERE item.ready_at IS NOT NULL AND item.purged_at IS NULL AND item.kind = 'image'
    AND EXISTS (SELECT 1 FROM item_media WHERE item_media.library_id = item.library_id
        AND item_media.sha256 = item.sha256 AND item_media.variant = 'thumb_320')
"""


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
        for row in db.execute(_CANDIDATES + _OLDEST_FIRST):
            key = (row["library_id"], row["sha256"])
            unit = row["stage_group_id"] or key
            units.setdefault(unit, []).append(key)
            verdict = _verdict(row)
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
    return stage_groups.group_items(items, rows)


def phone_test_picture_routes(
    store: Store, session: Callable[[Request], Awaitable[Any]]
) -> list[Route]:
    """``/api/test-pictures?model=&limit=`` (no ``model``: recent ones) and ``/api/test-pictures/models``."""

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

    return [
        Route("/api/test-pictures", listed, methods=["GET"]),
        Route("/api/test-pictures/models", offered, methods=["GET"]),
    ]


__all__ = ["LIMIT_MAX", "model_key", "models", "phone_test_picture_routes", "pictures"]
