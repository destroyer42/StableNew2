"""PHONE-UX-21A: ``GET /api/start``, everything the home screen needs in one call.

It combines the routes that exist and holds no logic of its own: each part is the answer of that route's own handler,
asked with the request the phone would have sent, so a part has the same access rules, the same shape and the same
version as on its own route. A scope the caller lacks (``review``, ``queue``) leaves that part ``null``; a missing
session is refused as on any route.

What the caller holds goes in the query, and a part that has not changed is answered ``{"unchanged": true}``:

- ``sections_version``, ``runs_version``: the ``version`` of the paged answer held (as ``version`` on the route).
- ``catalog_version``: the ``version`` this call gave for the choice catalog.
- ``controls=<name>:<revision>,...``: the revisions held of the catalog sections; a section is ``unchanged`` when the
  revision is the one held, and is left out when the PC has not published it.
- ``source``, ``groups`` and the section names of ``/api/sections`` (when each was last opened) are passed on as they
  are; ``limit`` (default 30) is the size of the first page of runs.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlencode

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .errors import GatewayError
from .listing import PAGE_MAX
from .store import SOURCES

Handler = Callable[[Request], Awaitable[Response]]

RUNS_FIRST_PAGE = 30
#: The catalog sections the app reads when it opens, as the phone's feature folders ask for them.
CONTROL_SECTIONS = (
    "settings",
    "engines",
    "packs",
    "recipes",
    "learning",
    "learned",
    "queue",
    "motions",
    "follow_engine",
    "replay",
    "engine_info",
    "assist",
    "ai_looks",
    "pose_set",
    "refpack",
    "review_lists",
    "lanes",
)


def _asking(request: Request, query: dict[str, str], **path_params: str) -> Request:
    """``request`` as the phone would have sent it to one of the combined routes: same cookie, other question."""

    scope = {
        **request.scope,
        "query_string": urlencode(query).encode(),
        "path_params": path_params,
    }
    return Request(scope, request.receive)


async def _part(handler: Handler, request: Request) -> Any:
    """What the handler answers, ``None`` for a scope the caller lacks or for what is not there."""

    try:
        response = await handler(request)
    except GatewayError as error:
        if error.status in (403, 404):
            return None
        raise
    return json.loads(bytes(response.body))


def _held(request: Request) -> dict[str, str]:
    """``controls=name:revision,...`` as a dictionary; what is not of that form is held by no one."""

    held = {}
    for entry in request.query_params.get("controls", "").split(","):
        name, _, revision = entry.partition(":")
        if name and revision:
            held[name] = revision
    return held


def _digest(body: Any) -> str:
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def start_handler(
    *,
    whoami: Handler,
    sections: Handler,
    runs: Handler,
    status: Handler,
    catalog: Handler,
    catalog_section: Handler,
) -> Handler:
    """The ``/api/start`` handler, made of the handlers of the routes it combines."""

    async def start(request: Request) -> Response:
        asked = request.query_params
        who = await _part(
            whoami, request
        )  # the one part that is never left out: no session, no answer
        passed = {name: value for name, value in asked.items() if name in SOURCES}
        groups = {"groups": asked["groups"]} if "groups" in asked else {}
        page = {"limit": str(PAGE_MAX), "version": asked.get("sections_version", "")}
        sections_part = await _part(sections, _asking(request, {**passed, **groups, **page}))
        first = asked.get("limit", "")
        size = first if first.isascii() and first.isdigit() else str(RUNS_FIRST_PAGE)
        wanted = {"limit": size, "version": asked.get("runs_version", ""), **groups}
        if "source" in asked:
            wanted["source"] = asked["source"]
        runs_part = await _part(runs, _asking(request, wanted))
        status_part = await _part(status, _asking(request, {}))

        catalog_part = await _part(catalog, _asking(request, {}))
        if catalog_part is not None:
            version = _digest(catalog_part["catalog"])
            catalog_part = (
                {"unchanged": True, "version": version}
                if asked.get("catalog_version") == version
                else {**catalog_part, "version": version}
            )
        controls: dict[str, Any] | None = None
        if (
            catalog_part is not None
        ):  # the controls need the same grant as the catalog; the handler checks it again
            controls = {}
            held = _held(request)
            for name in CONTROL_SECTIONS:
                found = await _part(catalog_section, _asking(request, {}, name=name))
                if found is not None:
                    same = held.get(name) == found["revision"]
                    controls[name] = (
                        {"unchanged": True, "revision": found["revision"]} if same else found
                    )
        return JSONResponse(
            {
                "session": who,
                "sections": sections_part,
                "runs": runs_part,
                "status": status_part,
                "catalog": catalog_part,
                "controls": controls,
            }
        )

    return start
