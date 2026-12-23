"""PHONE-NOTIFY: the signed-in phone turns its own notifications on and off. ``phone_app`` adds this list.

``GET /api/push`` says whether this gateway can send, the public key to subscribe with and whether this phone is
subscribed. ``PUT /api/push/subscription`` takes what ``PushSubscription.toJSON()`` gives, and may be sent at every
start. ``DELETE`` forgets it. A phone names no other phone, and no answer repeats an endpoint or a key of a phone.

``/sync/v1/push`` is the PC's side: how many phones, and one switch for all of them.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .contract import SCHEMA_VERSION
from .errors import GatewayError
from .push_crypto import PushUnavailable, VapidKey
from .push_store import PushStore, checked
from .store import Store
from .timing_routes import Session
from .web import read_json

BODY_LIMIT = 4096
_LOG = logging.getLogger("review_gateway")


def phone_push_routes(subscriptions: PushStore, key: VapidKey, session: Session) -> list[Route]:
    async def public_key() -> str | None:
        try:
            return await run_in_threadpool(key.public)
        except (PushUnavailable, OSError) as error:
            _LOG.warning("push is unavailable (%s)", type(error).__name__)
            return None

    async def state(request: Request) -> Response:
        device = await session(request)
        public = await public_key()
        subscribed = public is not None and await run_in_threadpool(
            subscriptions.subscribed, device.device_id, public
        )
        return JSONResponse(
            {
                "available": public is not None,
                "public_key": public,
                "subscribed": subscribed,
                "allowed": await run_in_threadpool(subscriptions.allowed),
            }
        )

    async def change(request: Request) -> Response:
        device = await session(request)
        if request.method == "DELETE":
            await run_in_threadpool(subscriptions.remove, device.device_id)
            return JSONResponse({"state": "removed"})
        subscription = checked(await read_json(request, limit=BODY_LIMIT))
        public = await public_key()
        if public is None:
            raise GatewayError(503, "push_unavailable")
        stored = await run_in_threadpool(subscriptions.put, device.device_id, subscription, public)
        return JSONResponse({"state": stored})

    return [
        Route("/api/push", state, methods=["GET"]),
        Route("/api/push/subscription", change, methods=["PUT", "DELETE"]),
    ]


def sync_push_routes(
    subscriptions: PushStore,
    key: VapidKey,
    store: Store,
    payload: Callable[[Request, str], Awaitable[dict]],
) -> list[Route]:
    def phones() -> int:
        """The phones a push would go to: still paired, and subscribed with the key of today."""

        held = subscriptions.subscriptions()
        if not held:
            return 0
        try:
            public = key.public()
        except (PushUnavailable, OSError):
            return 0
        return sum(vapid == public and store.enrolled(one.device_id) for one, vapid in held)

    async def push(request: Request) -> Response:
        if request.method == "POST":
            body = await payload(request, "push_switch")
            await run_in_threadpool(subscriptions.set_allowed, body["allowed"])
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "type": "push_state",
                "phones": await run_in_threadpool(phones),
                "allowed": await run_in_threadpool(subscriptions.allowed),
            }
        )

    return [Route("/sync/v1/push", push, methods=["GET", "POST"])]
