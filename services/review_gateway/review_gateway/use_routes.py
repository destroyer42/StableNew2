"""CONTROL-USE-COUNT: a phone sends how often each control was used; the PC takes the totals with its sync.

``/api/control-use`` needs the same enrolled ``review`` session as the review routes (S1). A name that is not written
in the app's own code is dropped here, so nothing else is stored.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .contract import SCHEMA_VERSION
from .control_names import Vocabulary, vocabulary
from .errors import GatewayError
from .timing_routes import Session
from .use_store import MOST, UseStore
from .web import read_json

BODY_LIMIT = 64 * 1024
MAXIMUM_ROWS = 600
_KEY = re.compile(r"[A-Za-z0-9_-]{16,128}")
_DAY = re.compile(r"20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])")


def _rows(body: dict[str, Any], names: Vocabulary) -> list[tuple[str, str, int]]:
    """The rows to store. A batch of the wrong shape is refused whole; a name the code does not have is left out."""

    key, counts = body.get("idempotency_key"), body.get("counts")
    if (
        body.keys() != {"idempotency_key", "counts"}
        or not isinstance(key, str)
        or not _KEY.fullmatch(key)
        or not isinstance(counts, list)
        or len(counts) > MAXIMUM_ROWS
    ):
        raise GatewayError(422, "invalid_control_use")
    rows = []
    for one in counts:
        if not (
            isinstance(one, dict)
            and one.keys() == {"day", "name", "count"}
            and isinstance(one["day"], str)
            and _DAY.fullmatch(one["day"])
            and type(one["count"]) is int
            and 0 < one["count"] <= MOST
        ):
            raise GatewayError(422, "invalid_control_use")
        name = names.fixed(one["name"])
        if name is not None:
            rows.append((one["day"], name, one["count"]))
    return rows


def phone_use_routes(uses: UseStore, static_root: Path, session: Session) -> list[Route]:
    names = vocabulary(static_root)

    async def send(request: Request) -> Response:
        await session(request)
        body = await read_json(request, limit=BODY_LIMIT)
        rows = _rows(body, names)
        state = await run_in_threadpool(uses.add, body["idempotency_key"], rows)
        return JSONResponse({"state": state})

    return [Route("/api/control-use", send, methods=["POST"])]


def sync_use_routes(
    uses: UseStore, payload: Callable[[Request, str], Awaitable[dict]]
) -> list[Route]:
    async def exchange(request: Request) -> Response:
        found: dict[str, Any] = {"batch": "", "counts": []}
        if request.method == "POST":
            body = await payload(request, "control_use_taken")
            await run_in_threadpool(uses.taken, body["batch"])
        else:
            found = await run_in_threadpool(uses.take)
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "type": "control_use_batch", **found}
        )

    return [Route("/sync/v1/control-use", exchange, methods=["GET", "POST"])]
