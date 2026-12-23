"""StableNew's request guard: ComfyUI answers local requests only (COMFY-REQUEST-GUARD).

This file adds no node.  ComfyUI loads it with the other files in ``custom_nodes``, after it has built its web
application and before it opens its port, so the guard is in place for the first request.  It is the outermost layer:
every route, the websocket and unknown paths pass it first.

A request is answered only when its ``Host`` is ``127.0.0.1``, ``localhost`` or ``[::1]``, with any port or none.
Everything else gets a 403 carrying ``X-StableNew-Request-Guard``, which is how StableNew checks that the guard is
active (``src/video/comfy_request_guard_check.py``).  If this file cannot add the guard it raises: ComfyUI logs that and
goes on without it, and StableNew then warns.

Licence: StableNew's own code, not derived from another project.
"""

from __future__ import annotations

import re

from aiohttp import web
from server import PromptServer

GUARD_VERSION = "1"
GUARD_HEADER = "X-StableNew-Request-Guard"
_LOCAL_HOST = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?", re.IGNORECASE)

NODE_CLASS_MAPPINGS: dict[str, type] = {}


def is_local(hosts: list[str]) -> bool:
    """Whether the request's ``Host`` headers are exactly one, naming this computer."""

    return len(hosts) == 1 and _LOCAL_HOST.fullmatch(hosts[0].strip()) is not None


@web.middleware
async def request_guard(request, handler):
    if not is_local(request.headers.getall("Host", [])):
        return web.Response(
            status=403,
            text="Refused by the StableNew request guard: ComfyUI answers local requests only.",
            headers={GUARD_HEADER: GUARD_VERSION, "Cache-Control": "no-store"},
        )
    return await handler(request)


PromptServer.instance.app.middlewares.insert(0, request_guard)
