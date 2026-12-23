"""StableNew's request guard: Forge answers only its own page and StableNew.

Part of the StableNew-owned companion extension (``config/managed_forge_runtime.json`` pins it by content). It runs
only inside the Forge process and wraps every route Forge serves. A request is answered only when

* its ``Host`` is ``127.0.0.1`` or ``localhost`` with Forge's own port,
* its ``Origin``, when it sends one, is Forge's own address, and
* its ``Sec-Fetch-Site``, when it sends one, is not ``cross-site``.

Everything else gets a 403 carrying ``X-StableNew-Request-Guard``, which is how StableNew checks that the guard is
active. StableNew's own Python client sends neither ``Origin`` nor ``Sec-Fetch-Site``. Forge's extension management
actions are switched off as well: the managed runtime's extensions are installed by StableNew's bootstrap only.

It fails closed: when the port is unknown or the guard cannot be added, Forge refuses every request.
"""

from __future__ import annotations

from typing import Any

from modules import script_callbacks
from modules.shared_cmd_options import cmd_opts

GUARD_VERSION = "1"
GUARD_HEADER = "X-StableNew-Request-Guard"


async def _refuse(scope: Any, receive: Any, send: Any, reason: str) -> None:
    if scope["type"] == "websocket":
        await receive()
        await send({"type": "websocket.close", "code": 1008})
        return
    body = f"Refused by the StableNew request guard: {reason}.".encode()
    headers = [
        (b"content-type", b"text/plain; charset=utf-8"),
        (b"content-length", str(len(body)).encode("ascii")),
        (GUARD_HEADER.lower().encode("ascii"), GUARD_VERSION.encode("ascii")),
    ]
    await send({"type": "http.response.start", "status": 403, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def refusal_reason(headers: Any, port: int | None) -> str | None:
    """Why these raw ASGI headers are refused, or ``None`` when the request may pass."""

    if not port:
        return "Forge's own port is unknown"

    def values(name: bytes) -> list[str]:
        return [v.decode("latin-1").strip().lower() for k, v in headers if k.lower() == name]

    own = {f"127.0.0.1:{int(port)}", f"localhost:{int(port)}"}
    hosts = values(b"host")
    if len(hosts) != 1 or hosts[0] not in own:
        return "the Host is not this Forge"
    if any(origin not in {f"http://{host}" for host in own} for origin in values(b"origin")):
        return "the Origin is not this Forge"
    if "cross-site" in values(b"sec-fetch-site"):
        return "the request comes from another site"
    return None


class StableNewRequestGuard:
    """ASGI middleware; ``port`` is the one Forge listens on."""

    def __init__(self, app: Any, port: int | None) -> None:
        self.app = app
        self.port = port

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        try:
            reason = refusal_reason(scope["headers"], self.port)
        except Exception:  # noqa: BLE001 - a request that cannot be checked is refused
            reason = "the request could not be checked"
        if reason is not None:
            await _refuse(scope, receive, send, reason)
            return
        await self.app(scope, receive, send)


async def _refuse_everything(scope: Any, receive: Any, send: Any) -> None:
    if scope["type"] != "lifespan":
        await _refuse(scope, receive, send, "the guard could not start")


def install_guard(demo: Any, app: Any) -> None:
    """Make the guard the outermost layer; the app has served requests by now, so its stack is built anew."""

    try:
        from starlette.middleware import Middleware

        cmd_opts.disable_extension_access = True
        port = getattr(demo, "server_port", None) or cmd_opts.port
        app.user_middleware.insert(0, Middleware(StableNewRequestGuard, port=port))
        app.middleware_stack = app.build_middleware_stack()
    except Exception as exc:  # noqa: BLE001 - never leave Forge answering without the guard
        app.middleware_stack = _refuse_everything
        print(
            f"[StableNew] The request guard could not start; Forge refuses every request: {exc!r}"
        )


# Set at load as well, so it does not wait for the callback.
cmd_opts.disable_extension_access = True
script_callbacks.on_app_started(install_guard)
