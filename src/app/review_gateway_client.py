"""Outbound HTTPS client for the review gateway's LAN sync port (RG-120).

The PC opens every connection (RG-100 invariant 1); nothing here binds or listens. The gateway's TLS certificate is
pinned by its SHA-256 fingerprint: the handshake completes, the fingerprint is compared, and only then is the sync
secret sent. No redirects are followed, every call has a bounded timeout and a bounded response size, and error
messages never contain the secret, a path or response text.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import socket
import ssl
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from threading import Lock
from typing import Any, BinaryIO, Protocol
from urllib.parse import urlencode

from src.app.review_gateway_protocol import (
    LIBRARY_ID,
    MAX_PAGE_BYTES,
    MAX_PAGE_RECORDS,
    SCHEMA_VERSION,
    SECTION_NAME,
    SHA256,
    ProtocolError,
    encode_json,
    item_sources,
    item_withdrawal,
    parse_json,
)
from src.app.review_gateway_store import GatewaySettings

#: The sync routes (RG-110's binding, adopted by RG-120 in the shared session notes); one table so an amendment is
#: one edit.
ROUTES = {
    "health": "/sync/v1/health",
    "media": "/sync/v1/media/{sha256}",
    "items": "/sync/v1/items",
    "outbox": "/sync/v1/outbox",
    "acknowledgements": "/sync/v1/acknowledgements",
    "pairing_offers": "/sync/v1/pairing-offers",
    "device_revocations": "/sync/v1/device-revocations",
    "device_grants": "/sync/v1/device-grants",
    "push": "/sync/v1/push",
    "control_use": "/sync/v1/control-use",
    "immich_receipts": "/sync/v1/immich-receipts",
    "deploy_requests": "/sync/v1/deploy-requests",
    "deploy_status": "/sync/v1/deploy-status",
    "pc_status": "/sync/v1/pc-status",
    "rating_tasks": "/sync/v1/rating-tasks",
    "rating_media": "/sync/v1/rating-media/{sha256}",
    "rating_submissions": "/sync/v1/rating-submissions",
    "rating_history": "/sync/v1/rating-history",
    "rating_outlook": "/sync/v1/rating-outlook",
    "rating_acknowledgements": "/sync/v1/rating-acknowledgements",
    "withdrawals": "/sync/v1/withdrawals",
    "rework_ends": "/sync/v1/rework-ends",
    "item_sources": "/sync/v1/item-sources",
    "choice_catalog": "/sync/v1/choice-catalog",
    "catalog_section": "/sync/v1/catalog-sections/{name}",
    "open_timings": "/sync/v1/open-timings",
    "motion_media": "/sync/v1/motion/{sha256}",
    "upload": "/sync/v1/uploads/{upload_id}",
}
#: The gateway's refusal codes for a deploy request (DEPLOY-2) that the operator tool explains.
DEPLOY_REFUSALS = frozenset({"remote_deploy_disabled", "deploy_pending"})
CONNECT_TIMEOUT = 5.0
IO_TIMEOUT = 15.0
UPLOAD_TIMEOUT = 120.0
_SMALL_RESPONSE = 64 * 1024
#: A phone's file is read in blocks of this size.
DOWNLOAD_BLOCK = 1024 * 1024
#: Where a phone image's bytes came from (PHONE-FAST gate).
OPEN_SOURCES = ("network", "cache", "prefetch", "unknown")
#: Twice what the gateway keeps: a reply that never ends is not followed forever.
_MAXIMUM_OPEN_TIMINGS = 200_000


class GatewayError(Exception):
    """A sanitized gateway failure; ``str(error)`` is a stable code safe for the status line."""


class GatewayUnavailable(GatewayError):
    pass


class GatewayUnauthorized(GatewayError):
    pass


class GatewayPinMismatch(GatewayError):
    pass


class GatewayConflict(GatewayError):
    pass


class GatewayRejected(GatewayError):
    """The gateway refused a body (422): for example a file that changed between hashing and upload."""


class SinkFailed(Exception):
    """A download could not be written on this PC."""


ITEM_STATES = frozenset({"ready", "incomplete", "purged"})


def _open_timing(row: object) -> bool:
    if not isinstance(row, dict) or set(row) != {"at", "ms", "source", "bytes"}:
        return False
    at, ms, size = row["at"], row["ms"], row["bytes"]
    if not (type(ms) is int and ms >= 0 and row["source"] in OPEN_SOURCES):
        return False
    if not (size is None or (type(size) is int and size >= 0)) or not isinstance(at, str):
        return False
    try:
        return datetime.fromisoformat(at).tzinfo is not None
    except ValueError:
        return False


@dataclass(frozen=True)
class Response:
    status: int
    data: bytes


class Transport(Protocol):
    def request(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str],
        body: bytes | BinaryIO | None,
        timeout: float,
        limit: int,
    ) -> Response: ...

    def download(
        self,
        path: str,
        sink: BinaryIO,
        *,
        headers: Mapping[str, str],
        timeout: float,
        limit: int,
        cancelled: Callable[[], bool],
    ) -> int: ...


def check_pin(der: bytes | None, fingerprint: str) -> None:
    """Refuse a peer whose certificate is not the pinned one (constant-time comparison)."""

    actual = hashlib.sha256(der).hexdigest() if der else ""
    if not actual or not hmac.compare_digest(actual, fingerprint):
        raise GatewayPinMismatch("certificate_mismatch")


class PinnedHttpsTransport:
    """``http.client`` over TLS 1.2+ with the certificate pinned; headers are sent only after the pin matches."""

    def __init__(self, settings: GatewaySettings) -> None:
        self._host = settings.host
        self._port = settings.port
        self._fingerprint = settings.fingerprint
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        # The pin replaces CA validation and the hostname check (a LAN gateway with an install-time certificate).
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        self._context = context
        #: PHONE-LATENCY: the connections open now, so a stop can cut a held outbox read short (``abort``).
        self._open: set[http.client.HTTPSConnection] = set()
        self._open_lock = Lock()
        self._aborted = False

    def abort(self) -> None:
        """Any thread: end every request in flight now, and refuse any later one (``GatewayUnavailable``)."""

        with self._open_lock:
            self._aborted = True
            connections = list(self._open)
        for connection in connections:
            sock = connection.sock
            if sock is None:
                continue
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # already closed

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str],
        body: bytes | BinaryIO | None,
        timeout: float,
        limit: int,
    ) -> Response:
        with self._answer(method, path, headers, body, timeout) as response:
            data = response.read(limit + 1) if method != "HEAD" else b""
            if len(data) > limit:
                raise GatewayError("response_too_large")
            return Response(response.status, data)

    def download(
        self,
        path: str,
        sink: BinaryIO,
        *,
        headers: Mapping[str, str],
        timeout: float,
        limit: int,
        cancelled: Callable[[], bool],
    ) -> int:
        """GET ``path`` into ``sink``, one block in memory at a time; returns the status. Only a 200 is written.
        A failing ``sink`` raises ``SinkFailed``: a full disk is not the gateway's fault."""

        with self._answer("GET", path, headers, None, timeout) as response:
            if response.status != 200:
                return response.status
            held = 0
            while block := response.read(DOWNLOAD_BLOCK):
                if cancelled():
                    raise GatewayUnavailable("cancelled")
                held += len(block)
                if held > limit:
                    raise GatewayError("response_too_large")
                try:
                    sink.write(block)
                except OSError as error:
                    raise SinkFailed from error
            return 200

    @contextmanager
    def _answer(
        self,
        method: str,
        path: str,
        headers: Mapping[str, str],
        body: bytes | BinaryIO | None,
        timeout: float,
    ) -> Iterator[http.client.HTTPResponse]:
        """The reply to one request on its own pinned connection."""

        connection = http.client.HTTPSConnection(
            self._host, self._port, timeout=CONNECT_TIMEOUT, context=self._context
        )
        with self._open_lock:
            if self._aborted:
                raise GatewayUnavailable("gateway_unreachable")
            self._open.add(connection)
        try:
            connection.connect()
            sock = connection.sock
            if not isinstance(sock, ssl.SSLSocket):
                raise GatewayPinMismatch("certificate_mismatch")
            check_pin(sock.getpeercert(binary_form=True), self._fingerprint)
            with self._open_lock:
                if self._aborted:  # cut while connecting: ``abort`` found no socket to shut yet
                    raise GatewayUnavailable("gateway_unreachable")
            sock.settimeout(timeout)
            connection.request(method, path, body=body, headers=dict(headers))
            yield connection.getresponse()
        except (OSError, http.client.HTTPException) as error:
            raise GatewayUnavailable("gateway_unreachable") from error
        finally:
            with self._open_lock:
                self._open.discard(connection)
            connection.close()


class GatewayClient:
    """The sync API calls. Every payload is built and parsed by ``review_gateway_protocol``."""

    def __init__(self, transport: Transport, secret: str) -> None:
        self._transport = transport
        self._secret = secret
        #: Optional contract parts the gateway accepts, read by ``health`` (empty until then).
        self.features: frozenset[str] = frozenset()

    def _call(
        self,
        method: str,
        path: str,
        *,
        body: bytes | BinaryIO | None = None,
        content_type: str = "",
        length: int | None = None,
        timeout: float = IO_TIMEOUT,
        limit: int = _SMALL_RESPONSE,
    ) -> Response:
        headers = {"Authorization": f"Bearer {self._secret}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = content_type
            headers["Content-Length"] = str(
                len(body) if isinstance(body, bytes) else int(length or 0)
            )
        response = self._transport.request(
            method, path, headers=headers, body=body, timeout=timeout, limit=limit
        )
        if response.status in (401, 403):
            raise GatewayUnauthorized("gateway_refused_secret")
        return response

    @staticmethod
    def _require(response: Response, *accepted: int) -> Response:
        if response.status == 409:
            raise GatewayConflict("gateway_conflict")
        if response.status not in accepted:
            raise GatewayError(f"gateway_status_{response.status}")
        return response

    def _json(self, response: Response) -> Any:
        try:
            return parse_json(response.data, limit=MAX_PAGE_BYTES)
        except ProtocolError as error:
            raise GatewayError("invalid_gateway_response") from error

    def health(self) -> frozenset[str]:
        """Preflight each cycle: checks the secret and the contract version before any large upload.

        Returns (and keeps in ``features``) the optional contract parts the gateway lists, such as ``item_batch``;
        a gateway from before the list has none, so nothing optional is sent to it.
        """

        reply = self._json(self._require(self._call("GET", ROUTES["health"]), 200))
        if not isinstance(reply, dict) or reply.get("schema_version") != SCHEMA_VERSION:
            raise GatewayError("schema_mismatch")
        listed = reply.get("features", [])
        self.features = frozenset(
            name for name in (listed if isinstance(listed, list) else []) if isinstance(name, str)
        )
        return self.features

    # -- publish ---------------------------------------------------------------------------------------------------

    def post_manifest(self, manifest: Mapping[str, Any]) -> tuple[str, frozenset[str]]:
        """Declare an item; returns the gateway's state and the declared digests it still needs."""

        library_id = manifest["item"]["library_id"]
        if not isinstance(library_id, str) or not LIBRARY_ID.fullmatch(library_id):
            raise GatewayError("invalid_library_id")
        response = self._call(
            "POST",
            ROUTES["items"],
            body=encode_json(manifest),
            content_type="application/json",
        )
        if response.status == 422:
            raise GatewayRejected("gateway_rejected_manifest")
        reply = self._json(self._require(response, 200))
        declared = {variant["sha256"] for variant in manifest["media"].values()}
        if (
            not isinstance(reply, dict)
            or set(reply) - {"status", "missing"}
            or reply.get("status") not in ITEM_STATES
            or not isinstance(reply.get("missing", []), list)
        ):
            raise GatewayError("invalid_gateway_response")
        missing = reply.get("missing", [])
        if not all(isinstance(digest, str) and digest in declared for digest in missing):
            raise GatewayError("invalid_gateway_response")
        return str(reply["status"]), frozenset(missing)

    def upload_media(self, sha256: str, body: bytes | BinaryIO, size: int) -> None:
        if not SHA256.fullmatch(sha256):
            raise GatewayError("invalid_digest")
        response = self._call(
            "PUT",
            ROUTES["media"].format(sha256=sha256),
            body=body,
            content_type="application/octet-stream",
            length=size,
            timeout=UPLOAD_TIMEOUT,
        )
        if response.status == 422:
            raise GatewayRejected("gateway_rejected_media")
        self._require(response, 200, 201)

    def download_upload(
        self, upload_id: str, sink: BinaryIO, size: int, cancelled: Callable[[], bool]
    ) -> bool:
        """PHONE-UPLOAD: the bytes of a finished upload into ``sink``; ``False`` when the gateway has it no more."""

        status = self._transport.download(
            ROUTES["upload"].format(upload_id=upload_id),
            sink,
            headers={"Authorization": f"Bearer {self._secret}"},
            timeout=IO_TIMEOUT,
            limit=size,
            cancelled=cancelled,
        )
        if status in (401, 403):
            raise GatewayUnauthorized("gateway_refused_secret")
        if status not in (200, 404):
            raise GatewayError(f"gateway_status_{status}")
        return status == 200

    def withdraw_items(self, library_ids: Sequence[str]) -> bool:
        """PHONE-FAST: stop showing these items; ``False`` when the gateway did not accept the request."""

        response = self._post("withdrawals", item_withdrawal(library_ids))
        if response.status in (404, 422):
            return False
        self._require(response, 200, 201)
        return True

    def send_rework_ends(self, payload: Mapping[str, Any]) -> bool:
        """REWORK-FAILED-STUCK: these rework jobs failed or were cancelled; ``False`` when it was not accepted."""

        response = self._post("rework_ends", payload)
        if response.status in (404, 422):
            return False
        self._require(response, 200, 201)
        return True

    def send_choice_catalog(self, payload: Mapping[str, Any]) -> bool:
        """RG-160: what the phone may choose; ``False`` when the gateway did not accept it."""

        response = self._call(
            "PUT",
            ROUTES["choice_catalog"],
            body=encode_json(payload),
            content_type="application/json",
        )
        if response.status in (404, 413, 422):
            return False
        self._require(response, 200, 201)
        return True

    def send_catalog_section(self, name: str, payload: Mapping[str, Any]) -> bool:
        """PHONE-CONTROL: one catalog section; ``False`` when the gateway did not accept it."""

        if not SECTION_NAME.fullmatch(name):
            raise ValueError("invalid_section_name")
        response = self._call(
            "PUT",
            ROUTES["catalog_section"].format(name=name),
            body=encode_json(payload),
            content_type="application/json",
        )
        if response.status in (404, 413, 422):
            return False
        self._require(response, 200, 201)
        return True

    def label_items(
        self,
        items: Sequence[tuple[str, str]],
        stage_groups: Mapping[str, Mapping[str, Any]] | None = None,
        clip_groups: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> bool:
        """PHONE-FAST: name the sections of items published earlier; ``False`` when the gateway did not accept it.
        REVIEW-LANES: ``stage_groups`` (by library id) also names their stage groups, for an ``item_stage_group``
        gateway only. CLIP-REVIEW CR-3: ``clip_groups`` puts earlier clips into a group, for a ``clip_groups`` gateway
        only."""

        response = self._post("item_sources", item_sources(items, stage_groups, clip_groups))
        if response.status in (404, 422):
            return False
        self._require(response, 200, 201)
        return True

    # -- pull ------------------------------------------------------------------------------------------------------

    def outbox(self, cursor: str | None, limit: int = 100, *, wait: float | None = None) -> Any:
        """One outbox page. PHONE-LATENCY: ``wait`` (seconds, first page only) asks an ``outbox_wait`` gateway to hold
        the read until there is a record this PC has not read yet; the call's timeout grows by as much."""

        # PHONE-CORE PP-1: ask for each device's last-seen time; an older gateway ignores the question.
        query = {
            "limit": str(max(1, min(MAX_PAGE_RECORDS, limit))),
            "device_fields": "last_seen_at",
        }
        if cursor:
            query["cursor"] = cursor
        held = wait if wait and not cursor else 0.0
        if held:
            query["wait"] = f"{held:g}"
        response = self._call(
            "GET",
            f"{ROUTES['outbox']}?{urlencode(query)}",
            limit=MAX_PAGE_BYTES,
            timeout=IO_TIMEOUT + held,
        )
        return self._json(self._require(response, 200))

    def immich_receipts(self, cursor: str | None) -> Any | None:
        """RG-130 route; ``None`` while the gateway does not offer it yet."""

        path = ROUTES["immich_receipts"] + (f"?{urlencode({'cursor': cursor})}" if cursor else "")
        response = self._call("GET", path, limit=MAX_PAGE_BYTES)
        if response.status == 404:
            return None
        return self._json(self._require(response, 200))

    def _post(self, route: str, payload: Mapping[str, Any]) -> Response:
        return self._call(
            "POST", ROUTES[route], body=encode_json(payload), content_type="application/json"
        )

    def acknowledge(self, payload: Mapping[str, Any]) -> None:
        """Settled on 200; a 404 means the gateway withdrew the record, which is settled too.

        ``GatewayRejected`` when the gateway's contract refuses the body itself, which sending it again cannot cure.
        """

        response = self._post("acknowledgements", payload)
        if response.status in (413, 422):
            raise GatewayRejected("gateway_rejected_acknowledgement")
        if response.status != 404:
            self._require(response, 200, 201)

    def send_pairing_offer(self, payload: Mapping[str, Any]) -> bool:
        """``False`` when the gateway refused the offer (expired or conflicting): the code is dead."""

        response = self._post("pairing_offers", payload)
        if response.status in (409, 422):
            return False
        self._require(response, 200, 201)
        return True

    def send_revocation(self, payload: Mapping[str, Any]) -> None:
        self._require(self._post("device_revocations", payload), 200, 201)

    def send_device_grant(self, payload: Mapping[str, Any]) -> str | None:
        """PHONE-UPDATE-TOGGLE: the gateway's answer (``applied``, ``stale``, ``revoked``, ``unknown_device``), or
        ``None`` from a gateway without the route (404), which keeps the change waiting."""

        response = self._post("device_grants", payload)
        if response.status == 404:
            return None
        body = self._json(self._require(response, 200))
        answer = body.get("status") if isinstance(body, dict) else None
        if answer not in ("applied", "stale", "revoked", "unknown_device"):
            raise GatewayError("invalid_gateway_response")
        return str(answer)

    def push_state(self, allowed: bool | None = None) -> tuple[int, bool] | None:
        """PHONE-NOTIFY: how many phones get notifications and whether they are sent; with ``allowed``, sets that for
        all phones first. ``None`` from a gateway without the route, or an answer that is not one: it never stops the
        sync."""

        if allowed is None:
            response = self._call("GET", ROUTES["push"])
        else:
            response = self._post(
                "push",
                {"schema_version": SCHEMA_VERSION, "type": "push_switch", "allowed": allowed},
            )
        if response.status in (404, 405, 422):
            return None
        reply = self._json(self._require(response, 200))
        phones = reply.get("phones") if isinstance(reply, dict) else None
        if type(phones) is not int or phones < 0 or not isinstance(reply.get("allowed"), bool):
            return None
        return phones, reply["allowed"]

    def control_use(self) -> tuple[str, list[tuple[str, str, int]]] | None:
        """CONTROL-USE-COUNT: the phones' counts that wait, as ``(batch, [(day, name, count)])``. ``None`` when none
        wait, from a gateway without the route, or an answer that is not one."""

        response = self._call("GET", ROUTES["control_use"])
        if response.status in (404, 405):
            return None
        reply = self._json(self._require(response, 200))
        try:
            batch = reply["batch"]
            counts = [(one["day"], one["name"], one["count"]) for one in reply["counts"]]
        except (KeyError, TypeError):
            return None
        return (batch, counts) if isinstance(batch, str) and batch else None

    def control_use_taken(self, batch: str) -> None:
        payload = {"schema_version": SCHEMA_VERSION, "type": "control_use_taken", "batch": batch}
        self._require(self._post("control_use", payload), 200)

    # -- deploy (DEPLOY-2, operator tool only; the sync worker never calls these) ----------------------------------

    def request_deploy(self, payload: Mapping[str, Any]) -> str:
        """``accepted``, or why not: a code in ``DEPLOY_REFUSALS``, ``not_supported`` or ``invalid_request``."""

        response = self._post("deploy_requests", payload)
        if response.status == 404:
            return "not_supported"
        if response.status == 422:
            return "invalid_request"
        if response.status == 409:
            reply = self._json(response)
            code = reply.get("error") if isinstance(reply, dict) else None
            return code if code in DEPLOY_REFUSALS else "conflict"
        reply = self._json(self._require(response, 202))
        if not isinstance(reply, dict) or reply.get("status") != "accepted":
            raise GatewayError("invalid_gateway_response")
        return "accepted"

    def deploy_status(self) -> dict[str, Any] | None:
        """The gateway's ``deploy_status``; ``None`` while the gateway does not offer remote deploy."""

        response = self._call("GET", ROUTES["deploy_status"])
        if response.status == 404:
            return None
        reply = self._json(self._require(response, 200))
        if not isinstance(reply, dict) or reply.get("type") != "deploy_status":
            raise GatewayError("invalid_gateway_response")
        return reply

    def send_pc_status(self, payload: Mapping[str, Any]) -> bool:
        """LAUNCH-UPDATE-2 route; ``False`` while the gateway does not offer it (an older release) or refuses this
        status (422, a contract mismatch): the status is optional and must never stop decisions from syncing."""

        response = self._call(
            "PUT", ROUTES["pc_status"], body=encode_json(payload), content_type="application/json"
        )
        if response.status in (404, 422):
            return False
        self._require(response, 200, 201)
        return True

    # -- measurements (PHONE-FAST gate, tools/gate_report.py only; the sync worker never calls this) --------------

    def open_timings(self) -> list[dict[str, Any]] | None:
        """Every phone image open time the gateway holds, oldest first; ``None`` while it does not offer them."""

        rows: list[dict[str, Any]] = []
        cursor = 0
        while True:
            path = f"{ROUTES['open_timings']}?cursor={cursor}"
            response = self._call("GET", path, limit=MAX_PAGE_BYTES)
            if response.status == 404:
                return None
            reply = self._json(self._require(response, 200))
            if (
                not isinstance(reply, dict)
                or "next_cursor" not in reply
                or not isinstance(reply.get("rows"), list)
                or not all(_open_timing(row) for row in reply["rows"])
            ):
                raise GatewayError("invalid_gateway_response")
            rows.extend(reply["rows"])
            following = reply["next_cursor"]
            if following is None:
                return rows
            if (
                type(following) is not int
                or following <= cursor
                or len(rows) > _MAXIMUM_OPEN_TIMINGS
            ):
                raise GatewayError("invalid_gateway_response")
            cursor = following

    # -- movement previews (PHONE-MOTION PM-2) ------------------------------------------------------------------------

    def has_motion_media(self, sha256: str) -> bool:
        """Whether the gateway already stores this preview or poster (the upload route answers ``HEAD``)."""

        if not SHA256.fullmatch(sha256):
            raise GatewayError("invalid_digest")
        response = self._call("HEAD", ROUTES["motion_media"].format(sha256=sha256))
        if response.status == 404:
            return False
        self._require(response, 200)
        return True

    def upload_motion_media(self, sha256: str, body: BinaryIO, size: int) -> None:
        """Send one preview or poster the PC's latest ``motions`` section names.

        A refusal that concerns this file only (not named, too large, wrong bytes, the gateway's store full) raises
        ``GatewayRejected``, so one preview never stops the sync cycle.
        """

        if not SHA256.fullmatch(sha256):
            raise GatewayError("invalid_digest")
        response = self._call(
            "PUT",
            ROUTES["motion_media"].format(sha256=sha256),
            body=body,
            content_type="application/octet-stream",
            length=size,
            timeout=UPLOAD_TIMEOUT,
        )
        if response.status in (404, 409, 411, 413, 422, 507):
            raise GatewayRejected("gateway_rejected_motion_media")
        self._require(response, 200, 201)

    # -- rating (RG-170) -------------------------------------------------------------------------------------------

    def post_rating_task(self, manifest: Mapping[str, Any]) -> tuple[str, frozenset[str]]:
        """Declare a rating set; returns the gateway's state and the declared digests it still needs."""

        response = self._post("rating_tasks", manifest)
        if response.status == 422:
            raise GatewayRejected("gateway_rejected_rating_task")
        reply = self._json(self._require(response, 200))
        if (
            not isinstance(reply, dict)
            or reply.get("status") not in ITEM_STATES
            or not isinstance(reply.get("missing", []), list)
            or not all(
                isinstance(digest, str) and SHA256.fullmatch(digest)
                for digest in reply.get("missing", [])
            )
        ):
            raise GatewayError("invalid_gateway_response")
        return str(reply["status"]), frozenset(reply.get("missing", []))

    def upload_rating_media(self, sha256: str, body: BinaryIO, size: int) -> None:
        if not SHA256.fullmatch(sha256):
            raise GatewayError("invalid_digest")
        response = self._call(
            "PUT",
            ROUTES["rating_media"].format(sha256=sha256),
            body=body,
            content_type="application/octet-stream",
            length=size,
            timeout=UPLOAD_TIMEOUT,
        )
        if response.status == 422:
            raise GatewayRejected("gateway_rejected_media")
        self._require(response, 200, 201)

    def post_rating_outlook(self, outlook: Mapping[str, Any]) -> None:
        """Why the phone has nothing to rate. A gateway that refuses it keeps its own plain wording."""

        response = self._post(
            "rating_outlook",
            {"schema_version": SCHEMA_VERSION, "type": "rating_outlook", **outlook},
        )
        if response.status not in (404, 405, 422):
            self._require(response, 200)

    def post_rating_history(self, rows: Sequence[Mapping[str, Any]]) -> int | None:
        """Rows of the PC's list of sent sets. How many the gateway now holds; ``None`` when it does not take them."""

        response = self._post(
            "rating_history",
            {"schema_version": SCHEMA_VERSION, "type": "rating_history", "rows": list(rows)},
        )
        if response.status in (404, 405, 422):
            return None
        answer = self._json(self._require(response, 200))
        held = answer.get("held") if isinstance(answer, dict) else None
        return held if isinstance(held, int) else None

    def rating_submissions(self) -> tuple[list[Any], int | None]:
        """Submitted ratings waiting for this PC (each is checked again by the caller), and how many wait in all.

        The total is ``None`` when the gateway does not say (it is older): not known, never zero.
        """

        response = self._call("GET", ROUTES["rating_submissions"], limit=MAX_PAGE_BYTES)
        reply = self._json(self._require(response, 200))
        if (
            not isinstance(reply, dict)
            or reply.get("schema_version") != SCHEMA_VERSION
            or reply.get("type") != "rating_submission_page"
            or not isinstance(reply.get("submissions"), list)
        ):
            raise GatewayError("invalid_gateway_response")
        submissions: list[Any] = reply["submissions"]
        total = reply.get("pending_total")
        known = isinstance(total, int) and not isinstance(total, bool) and total >= len(submissions)
        return submissions, total if known else None

    def acknowledge_rating(self, payload: Mapping[str, Any]) -> None:
        """Settled on 200; a 404 means the gateway no longer holds the submission."""

        response = self._post("rating_acknowledgements", payload)
        if response.status != 404:
            self._require(response, 200, 201)
