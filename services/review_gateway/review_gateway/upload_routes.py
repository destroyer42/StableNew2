"""PHONE-UPLOAD: the routes of ``upload_store`` on both listeners. ``phone_app`` and ``sync_app`` only add these lists.

The phone needs the ``review`` and ``queue`` grants, checked for every request, and its routes are under ``/api/``, so
the custom header is required. No phone route returns a file. The PC reads one behind the sync secret (S2).
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable, Iterator
from typing import BinaryIO

from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from .errors import GatewayError
from .share import Share
from .store import Device
from .upload_store import PIECE_BYTES, UploadConflict, UploadStore, is_upload_id
from .web import read_json, refusal

#: Pieces (of 1 MiB, held in memory) being received at once, and from one phone. A phone sends one at a time; the
#: second place is for a try after a connection that broke.
PIECES_AT_ONCE = 4
PIECES_PER_DEVICE = 2
PIECE_SECONDS = 60.0
_START_BODY = 2048

Session = Callable[[Request], Awaitable[Device]]
Handler = Callable[[Request], Awaitable[Response]]


def _upload_id(request: Request) -> str:
    value = request.path_params["upload_id"]
    if not is_upload_id(value):
        raise GatewayError(404, "not_found")
    return value


async def _drain(request: Request) -> None:
    """Read a refused piece without keeping it (a phone reads the reply only after sending), but no more than one."""

    read = 0
    async for chunk in request.stream():
        read += len(chunk)
        if read > PIECE_BYTES:
            return


def phone_upload_routes(uploads: UploadStore, session: Session) -> list[Route]:
    receiving = Share(PIECES_PER_DEVICE, PIECES_AT_ONCE)

    def answered(handler: Handler) -> Handler:
        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except UploadConflict as conflict:
                body = {"error": conflict.code, "received": conflict.received}
                return JSONResponse(body, status_code=conflict.status)

        return route

    async def start(request: Request) -> Response:
        device = await session(request)
        body = await read_json(request, limit=_START_BODY)
        return JSONResponse(await run_in_threadpool(uploads.start, device.device_id, body))

    async def state(request: Request) -> Response:
        device, upload_id = await session(request), _upload_id(request)
        return JSONResponse(await run_in_threadpool(uploads.state, device.device_id, upload_id))

    async def receive(request: Request) -> Response:
        device, upload_id = await session(request), _upload_id(request)
        asked = request.path_params["offset"]
        if not (asked.isascii() and asked.isdigit() and len(asked) <= 9):
            raise GatewayError(404, "not_found")
        offset = int(asked)
        length = request.headers.get("content-length", "")
        if not (length.isascii() and length.isdigit()):
            raise GatewayError(411, "length_required")
        if len(length) > 9 or int(length) > PIECE_BYTES:
            raise GatewayError(413, "too_large")
        size = int(length)
        if size == 0:
            raise GatewayError(422, "invalid_request")
        try:
            await run_in_threadpool(
                uploads.require_piece, device.device_id, upload_id, offset, size
            )
            if not receiving.enter(device.device_id):
                raise GatewayError(503, "busy")
        except GatewayError:
            await _drain(request)
            raise
        try:
            piece = bytearray()
            async for chunk in request.stream():
                piece += chunk
                if len(piece) > size:
                    raise GatewayError(413, "too_large")
            if len(piece) != size:
                raise GatewayError(422, "size_mismatch")
            view = await run_in_threadpool(
                uploads.write_piece, device.device_id, upload_id, offset, piece
            )
        finally:
            receiving.leave(device.device_id)
        return JSONResponse(view)

    async def piece(request: Request) -> Response:
        try:
            async with asyncio.timeout(PIECE_SECONDS):
                return await receive(request)
        except TimeoutError:
            return refusal(408, "too_slow")
        except ClientDisconnect:
            return Response(status_code=400)

    async def finish(request: Request) -> Response:
        device, upload_id = await session(request), _upload_id(request)
        return JSONResponse(await run_in_threadpool(uploads.finish, device.device_id, upload_id))

    async def cancel(request: Request) -> Response:
        device, upload_id = await session(request), _upload_id(request)
        return JSONResponse(await run_in_threadpool(uploads.cancel, device.device_id, upload_id))

    one = "/api/uploads/{upload_id}"
    return [
        Route("/api/uploads", answered(start), methods=["POST"]),
        Route(one, answered(state), methods=["GET"]),
        Route(one, answered(cancel), methods=["DELETE"]),
        Route(f"{one}/finish", answered(finish), methods=["POST"]),
        Route(f"{one}/{{offset}}", answered(piece), methods=["PUT"]),
    ]


def _pieces(stream: BinaryIO) -> Iterator[bytes]:
    with stream:
        while chunk := stream.read(PIECE_BYTES):
            yield chunk


def sync_upload_routes(uploads: UploadStore) -> list[Route]:
    async def upload(request: Request) -> Response:
        path = await run_in_threadpool(uploads.for_pc, _upload_id(request))
        # Opened before the answer starts: a cancel in between is a plain 404, not a broken answer.
        try:
            stream = await run_in_threadpool(path.open, "rb")
        except FileNotFoundError:
            raise GatewayError(404, "not_found") from None
        size = os.fstat(stream.fileno()).st_size
        return StreamingResponse(
            _pieces(stream),
            media_type="application/octet-stream",
            headers={"Cache-Control": "no-store", "Content-Length": str(size)},
        )

    return [Route("/sync/v1/uploads/{upload_id}", upload, methods=["GET"])]
