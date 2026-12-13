"""PHONE-UX-20: ``GET /api/events``, the live update stream of the phone listener. ``phone_app`` adds this list.

Server-sent events behind the same enrolled ``review`` session as the review routes (S1). The phone reads them with
``fetch``, not ``EventSource``, which cannot send the header every API call needs. The frames are ``hello`` (every
topic's number), ``changed`` (the topics changed since, with theirs), ``bye`` (connect again) and a comment as the
heartbeat. A stream costs one waiting task on the event loop, and is bounded in number (``events``), in time
(``LIFE``) and in pace (``GAP``). It ends at once when the phone hangs up, is revoked, or the service stops.
"""

from __future__ import annotations

import asyncio
import json

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from .errors import GatewayError
from .store import Store
from .timing_routes import Session

#: Seconds: between signs of life, the whole life of a stream, and the least time between two ``changed`` frames.
HEARTBEAT = 20.0
LIFE = 300.0
GAP = 0.5
_HEADERS = {
    "Cache-Control": "no-store, no-transform",
    "X-Accel-Buffering": "no",  # asks a proxy in front not to hold the stream back
}
_BEAT = b": beat\n\n"


def _frame(event: str, counters: dict[str, int]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(counters, separators=(',', ':'))}\n\n".encode()


class _Stream(Response):
    """One phone's stream. It holds a place taken with ``Events.enter`` and always gives it back."""

    media_type = "text/event-stream"

    def __init__(self, store: Store, device_id: str) -> None:
        super().__init__(headers=_HEADERS)
        del self.headers["content-length"]
        self.store = store
        self.device_id = device_id

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        pump = asyncio.create_task(self._pump(send))
        gone = asyncio.create_task(_hung_up(receive))
        try:
            # A phone that stops reading holds ``send``; the time bound ends that too.
            await asyncio.wait(
                (pump, gone), timeout=LIFE + HEARTBEAT, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            pump.cancel()
            gone.cancel()
            try:
                results = await asyncio.gather(pump, gone, return_exceptions=True)
            finally:
                self.store.events.leave(self.device_id)
        failed = results[0]
        if isinstance(failed, Exception) and not isinstance(failed, OSError):
            raise failed

    async def _pump(self, send: Send) -> None:
        async def put(body: bytes, more: bool = True) -> None:
            await send({"type": "http.response.body", "body": body, "more_body": more})

        events, loop = self.store.events, asyncio.get_running_loop()
        end = loop.time() + LIFE
        await send({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
        seen, counters = events.counters()
        await put(_frame("hello", counters))
        while (left := end - loop.time()) > 0:
            # Taken before the look, so a change between the look and the wait is not missed.
            generation = events.changed.generation
            latest, changed = events.since(seen)
            if not changed:
                await events.changed.wait(generation, min(HEARTBEAT, left))
                latest, changed = events.since(seen)
            if events.changed.closed:
                break
            # Read again for every frame: a revoked phone is told nothing more (S11).
            if not await run_in_threadpool(self.store.enrolled, self.device_id):
                break
            await put(_frame("changed", changed) if changed else _BEAT)
            seen = latest
            if changed:
                await asyncio.sleep(GAP)
        await put(_frame("bye", {}), more=False)


async def _hung_up(receive: Receive) -> None:
    while (await receive())["type"] != "http.disconnect":
        pass


def phone_event_routes(store: Store, session: Session) -> list[Route]:
    async def stream(request: Request) -> Response:
        device = await session(request)
        if request.method == "HEAD":
            return Response(media_type=_Stream.media_type)
        if not store.events.enter(device.device_id):
            raise GatewayError(429, "too_many_streams")
        return _Stream(store, device.device_id)

    return [Route("/api/events", stream, methods=["GET"])]
