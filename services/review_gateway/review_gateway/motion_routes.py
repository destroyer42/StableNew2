"""The movement preview routes of both listeners (PHONE-MOTION PM-2). ``phone_app`` and ``sync_app`` only add these lists.

The phone reads with the enrolled session that may also read the ``motions`` section (the ``queue`` grant, S1); the
PC uploads behind the sync secret like every other sync route (S2). The phone's address is not under ``/api/`` because
a video or picture element cannot send that tree's custom header (as for ``/rating-media/``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from .errors import GatewayError
from .media import is_digest
from .motion_store import MotionStore
from .store import Device

_WRITE_BUFFER = 256 * 1024
#: A refused upload's body is still read (a client reads the reply only after sending), but only this far.
_DRAIN_LIMIT = 4 * 1024 * 1024

Session = Callable[[Request], Awaitable[Device]]


async def _drain(stream: AsyncIterator[bytes]) -> None:
    read = 0
    async for chunk in stream:
        read += len(chunk)
        if read > _DRAIN_LIMIT:
            return


def phone_motion_routes(motions: MotionStore, session: Session) -> list[Route]:
    async def media(request: Request) -> Response:
        device = await session(request)
        if "queue" not in device.scopes:
            raise GatewayError(403, "not_granted")
        digest = request.path_params["sha256"]
        if not is_digest(digest):
            raise GatewayError(404, "not_found")
        path, content_type = await run_in_threadpool(motions.media_file, digest)
        # The address names the bytes, so they never change; the file answers range requests for the player.
        return FileResponse(
            path, media_type=content_type, headers={"Cache-Control": "private, max-age=86400"}
        )

    return [Route("/motion-media/{sha256}", media, methods=["GET"])]


def sync_motion_routes(motions: MotionStore) -> list[Route]:
    async def media(request: Request) -> Response:
        digest = request.path_params["digest"]
        if not is_digest(digest):
            raise GatewayError(404, "not_found")
        if request.method == "HEAD":
            return Response(status_code=200 if motions.media.size(digest) is not None else 404)
        stream = request.stream()
        created = False
        try:
            try:
                declared = int(request.headers.get("content-length", ""))
            except ValueError:
                raise GatewayError(411, "length_required") from None
            try:
                writer = await run_in_threadpool(motions.upload, digest, declared)
            except GatewayError:
                await _drain(stream)
                raise
            if writer is None:
                await _drain(stream)
            else:
                try:
                    buffer = bytearray()
                    async for chunk in stream:
                        buffer += chunk
                        if len(buffer) >= _WRITE_BUFFER:
                            await run_in_threadpool(writer.write, bytes(buffer))
                            buffer.clear()
                    await run_in_threadpool(writer.write, bytes(buffer))
                    await run_in_threadpool(writer.commit)
                    created = True
                finally:
                    writer.discard()
        except ClientDisconnect:
            return Response(status_code=400)
        return JSONResponse({"status": "stored"}, status_code=201 if created else 200)

    return [Route("/sync/v1/motion/{digest}", media, methods=["PUT", "HEAD"])]
