"""The phone web app and its API (S1, S6, S7). Bound to loopback; ``tailscale serve`` publishes it (D9).

There is deliberately no sync route here: the two listeners are two applications.
"""

from __future__ import annotations

import re
import time
from collections import deque
from datetime import timedelta
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import catalog_sections, paging
from .by_model import phone_test_picture_routes
from .deploy_inbox import deployed_commit
from .errors import GatewayError
from .event_routes import phone_event_routes
from .media import is_digest
from .motion_routes import phone_motion_routes
from .motion_store import MotionStore
from .push_crypto import VapidKey
from .push_routes import phone_push_routes
from .push_store import PushStore
from .rating_routes import phone_rating_routes
from .rating_store import RatingStore
from .start import start_handler
from .static_files import STATIC_DIR, load_static
from .store import SOURCES, Clock, Device, Store
from .timing_routes import phone_timing_routes
from .timing_store import TimingStore
from .upload_routes import phone_upload_routes
from .upload_store import UploadStore
from .use_routes import phone_use_routes
from .use_store import UseStore
from .wakeups import ANSWER_WAIT_MAX, wait_seconds
from .web import EXCEPTION_HANDLERS, read_json, refusal

COOKIE = "rg_session"
COOKIE_AGE_S = 365 * 24 * 3600
#: PHONE-UX-28: a phone in use gets its cookie again, for another COOKIE_AGE_S, once it is older than this.
COOKIE_RENEW_AGE = timedelta(days=30)
_RENEW = "review_gateway.renew_cookie"  # in a request's scope: the token whose cookie goes out with the answer
REQUIRED_HEADER = "x-review-gateway"
FAILED_PAIRINGS = 20
FAILED_PAIRING_WINDOW = timedelta(minutes=10)

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; media-src 'self'; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
    # rg-sw is the one Trusted Types policy: it lets the page name /sw.js to register it, and nothing else.
    "frame-ancestors 'none'; require-trusted-types-for 'script'; trusted-types rg-sw"
)
_SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

#: A file under ``/s/<version>/`` never changes: a changed file has a new version, and so a new address.
_IMMUTABLE = "public, max-age=31536000, immutable"
_VARIANTS = {
    "thumb": "thumb_320",
    "preview": "preview_1080",
    "video": "mobile_video",
    "original": "original",
}
_CACHE = {
    "original": "private, no-store",
    "thumb_320": "private, max-age=604800, immutable",
    "preview_1080": "private, max-age=604800, immutable",
}
_DECISION_FIELDS = {"library_id", "sha256", "verdict", "favorite", "tags", "idempotency_key"}
#: REVIEW-LANES and CLIP-REVIEW: optional members of a decision, passed on only when sent (the schema checks them).
_REVIEW_FIELDS = ("reasons", "note", "lane", "lists_revision", "pair", "clip_review")
_ACTION_FIELDS = {"library_id", "sha256", "action", "params", "idempotency_key"}
_UPDATE_FIELDS = {"action", "expected_sha", "idempotency_key"}
_CONTROL_FIELDS = {"control", "target", "params", "idempotency_key"}
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
#: A gateway timestamp, as the phone sends back when it last opened a section.
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T[0-9:.]{8,15}(Z|\+00:00)")


def _session_cookie(token: str) -> str:
    """The ``Set-Cookie`` value for a phone's token, at pairing and at each renewal."""

    response = Response()
    response.set_cookie(
        COOKIE,
        token,
        max_age=COOKIE_AGE_S,
        path="/",
        secure=True,
        httponly=True,
        # Lax, not Strict: opening the page from a link in another app (a notification, a chat) must
        # arrive paired. Forged requests stay blocked: every JSON API requires REQUIRED_HEADER, which a
        # cross-site form or link cannot send, and Lax never sends the cookie on cross-site POSTs.
        samesite="lax",
    )
    return response.headers["set-cookie"]


def _groups_asked(request: Request) -> bool:
    """REVIEW-LANES: ``?groups=1`` asks for stage groups as one entry; any other value is the ungrouped list."""

    return request.query_params.get("groups") == "1"


class _Guard:
    """Security headers on every response, and the custom header on every JSON API call."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            return

        async def guarded(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _SECURITY_HEADERS.items():
                    headers[name] = value
                headers.setdefault("Cache-Control", "no-store")
                if _RENEW in scope:
                    headers.append("Set-Cookie", _session_cookie(scope[_RENEW]))
            await send(message)

        names = {name for name, _value in scope["headers"]}
        if scope["path"].startswith("/api/") and REQUIRED_HEADER.encode() not in names:
            await refusal(403, "missing_header")(scope, receive, guarded)
            return
        await self.app(scope, receive, guarded)


def build_phone_app(
    store: Store,
    clock: Clock,
    ratings: RatingStore,
    timings: TimingStore,
    release_dir: Path | None = None,
    static_root: Path = STATIC_DIR,
    *,
    environment_label: str = "",
    motions: MotionStore | None = None,
    uploads: UploadStore | None = None,
    pushes: PushStore | None = None,
    push_key: VapidKey | None = None,
    uses: UseStore | None = None,
) -> Starlette:
    failures: deque = deque()
    site = load_static(static_root, environment_label=environment_label)
    commit = (deployed_commit(release_dir) if release_dir else None) or "dev"
    # PHONE-CORE 2.3: one line in front, so the worker's bytes change with every deploy and the browser sees it. The
    # version is hexadecimal and the commit is validated hexadecimal or "dev", so neither can end the string.
    prefix = f'const VERSION = "{site.version}", COMMIT = "{commit[:12]}";\n'
    worker = prefix.encode() + site.worker

    async def renew(request: Request, device: Device, token: str) -> None:
        """PHONE-UX-28: give a phone in use its cookie again before it runs out, with the same token.

        The token does not rotate: a phone that missed the one answer with a new token would be signed out, and
        revocation, read on every request, is what ends a token. Only an ordinary API answer carries the cookie: a
        picture is cached with its headers, and a held read can end after the phone has paired anew, when the old
        cookie would replace the new one.
        """

        before = clock() - COOKIE_RENEW_AGE
        if device.cookie_at >= before:
            return
        if not request.url.path.startswith("/api/") or "wait" in request.query_params:
            return
        if await run_in_threadpool(store.renew_cookie, device.device_id, before):
            request.scope[_RENEW] = token

    async def session(request: Request, *, review: bool = True) -> Device:
        token = request.cookies.get(COOKIE, "")
        device = await run_in_threadpool(store.authenticate, token) if token else None
        if device is None:
            raise GatewayError(401, "not_enrolled")
        await renew(request, device, token)
        if review and "review" not in device.scopes:
            raise GatewayError(403, "not_granted")
        return device

    async def page(request: Request) -> Response:
        return Response(site.index, media_type="text/html", headers={"Cache-Control": "no-cache"})

    async def service_worker(request: Request) -> Response:
        if not site.worker:
            raise GatewayError(404, "not_found")
        return Response(worker, media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    async def manifest(request: Request) -> Response:
        if not site.manifest:
            raise GatewayError(404, "not_found")
        return Response(
            site.manifest,
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    async def static_list(request: Request) -> Response:
        if request.path_params["version"] != site.version:
            raise GatewayError(404, "not_found")
        files = {name: file.sha256 for name, file in sorted(site.files.items())}
        listing = {"version": site.version, "files": files, "shell": site.shell_digests()}
        return JSONResponse(listing, headers={"Cache-Control": _IMMUTABLE})

    async def static_file(request: Request) -> Response:
        found = site.files.get(request.path_params["path"])
        if request.path_params["version"] != site.version or found is None:
            raise GatewayError(404, "not_found")
        return Response(
            found.body, media_type=found.media_type, headers={"Cache-Control": _IMMUTABLE}
        )

    async def pair(request: Request) -> Response:
        now = clock()
        while failures and now - failures[0] > FAILED_PAIRING_WINDOW:
            failures.popleft()
        if len(failures) >= FAILED_PAIRINGS:
            raise GatewayError(429, "too_many_attempts")
        body = await read_json(request)
        code, label = body.get("code"), body.get("label", "")
        if not (isinstance(code, str) and 0 < len(code) <= 64):
            raise GatewayError(400, "invalid_request")
        if not (isinstance(label, str) and len(label) <= 64):
            raise GatewayError(400, "invalid_request")
        enrolled = await run_in_threadpool(store.redeem, code, label.strip() or None)
        if enrolled is None:
            failures.append(now)
            raise GatewayError(403, "invalid_code")
        device, token = enrolled
        response = JSONResponse({"device_id": device.device_id, "scopes": list(device.scopes)})
        response.headers.append("Set-Cookie", _session_cookie(token))
        return response

    async def whoami(request: Request) -> Response:
        device = await session(request, review=False)
        return JSONResponse(
            {
                "device_id": device.device_id,
                "label": device.label,
                "scopes": list(device.scopes),
                "static_version": site.version,
                "commit": commit,
            }
        )

    async def runs(request: Request) -> Response:
        await session(request)
        source = request.query_params.get("source")
        if source is not None and source not in SOURCES:
            raise GatewayError(422, "invalid_request")
        grouped = _groups_asked(request)
        page = paging.asked(request)
        if page is None:
            listed = await run_in_threadpool(store.runs, source, groups=grouped)
            return JSONResponse({"runs": listed})
        body = await run_in_threadpool(
            store.runs_page, source, groups=grouped, after=page.after, limit=page.limit
        )
        return page.answer(body)

    async def sections(request: Request) -> Response:
        await session(request)
        seen = {
            name: value
            for name, value in request.query_params.items()
            if name in SOURCES and _STAMP.fullmatch(value)
        }
        grouped = _groups_asked(request)
        page = paging.asked(request)
        body = await run_in_threadpool(store.sections, seen, groups=grouped)
        if page is None:
            return JSONResponse(body)
        return page.answer(paging.section_page(body["sections"], SOURCES, page), now=body["now"])

    async def run(request: Request) -> Response:
        await session(request)
        run_id = request.path_params["run_id"]
        grouped = _groups_asked(request)
        page = paging.asked(request)
        head = {"run_id": run_id, "name": await run_in_threadpool(store.group_name, run_id)}
        if page is None:
            items = await run_in_threadpool(store.run_items, run_id, groups=grouped)
            return JSONResponse({**head, "items": items})
        body = await run_in_threadpool(
            store.run_items_page, run_id, groups=grouped, after=page.after, limit=page.limit
        )
        return page.answer({**head, **body})

    async def status(request: Request) -> Response:
        device = await session(request)
        return JSONResponse(await run_in_threadpool(store.phone_status, device.device_id))

    async def decisions(request: Request) -> Response:
        device = await session(request)
        body = await read_json(request)
        if body.get("kind") == "action_request" or {"action", "action_request"} & body.keys():
            raise GatewayError(403, "not_granted")  # D6: actions arrive with RG-140
        unknown = body.keys() - _DECISION_FIELDS - set(_REVIEW_FIELDS)
        if unknown or _DECISION_FIELDS - {"tags"} - body.keys():
            raise GatewayError(422, "invalid_record")
        record_id, state = await run_in_threadpool(
            store.decide,
            device.device_id,
            {"library_id": body["library_id"], "sha256": body["sha256"]},
            {
                "verdict": body["verdict"],
                "favorite": body["favorite"],
                "tags": body.get("tags", []),
                **{name: body[name] for name in _REVIEW_FIELDS if name in body},
            },
            body["idempotency_key"],
        )
        return JSONResponse({"record_id": record_id, "state": state})

    async def queue_session(request: Request) -> Device:
        device = await session(request)
        if "queue" not in device.scopes:
            raise GatewayError(403, "not_granted")  # D6, S4: queueing is its own grant
        return device

    async def actions(request: Request) -> Response:
        device = await queue_session(request)
        body = await read_json(request)
        if body.keys() != _ACTION_FIELDS:
            raise GatewayError(422, "invalid_record")
        record_id, state = await run_in_threadpool(
            store.request_action,
            device.device_id,
            {"library_id": body["library_id"], "sha256": body["sha256"]},
            {"action": body["action"], "params": body["params"]},
            body["idempotency_key"],
        )
        return JSONResponse({"record_id": record_id, "state": state})

    async def controls(request: Request) -> Response:
        device = await queue_session(request)
        body = await read_json(request)
        if body.keys() != _CONTROL_FIELDS:
            raise GatewayError(422, "invalid_record")
        record_id, state = await run_in_threadpool(
            store.request_control,
            device.device_id,
            {name: body[name] for name in ("control", "target", "params")},
            body["idempotency_key"],
        )
        return JSONResponse({"record_id": record_id, "state": state})

    async def catalog_section(request: Request) -> Response:
        await queue_session(request)
        name = request.path_params["name"]
        found = None
        if catalog_sections.NAME.fullmatch(name):
            found = await run_in_threadpool(store.catalog_section, name)
        if found is None:
            raise GatewayError(404, "not_found")
        return JSONResponse(found)

    async def item_actions(request: Request) -> Response:
        device = await queue_session(request)
        # PHONE-REQUEST-LOOKUP: a phone closed before the answer came asks by the key it sent the request with.
        key = request.query_params.get("idempotency_key")
        if key is not None:
            if not 0 < len(key) <= 128:
                raise GatewayError(422, "invalid_request")
            found = await run_in_threadpool(store.action_by_key, device.device_id, key)
            return JSONResponse({"found": found})
        library_id = request.query_params.get("library_id", "")
        sha256 = request.query_params.get("sha256", "")
        if not (0 < len(library_id) <= 64 and is_digest(sha256)):
            raise GatewayError(422, "invalid_request")
        target = {"library_id": library_id, "sha256": sha256}
        listed = await run_in_threadpool(store.item_actions, device.device_id, target)
        return JSONResponse({"actions": listed})

    async def action(request: Request) -> Response:
        device = await queue_session(request)
        record_id = request.path_params["record_id"]
        if not _UUID.fullmatch(record_id):
            raise GatewayError(404, "not_found")
        # PHONE-LATENCY: ``wait=<seconds>`` holds a pending answer's read until the PC answers (or the wait ends).
        # An older phone does not ask and is answered at once; an older gateway ignores the question.
        wait = wait_seconds(request.query_params.get("wait"), ANSWER_WAIT_MAX)
        deadline = time.monotonic() + wait
        while True:
            generation = store.answered.generation
            found = await run_in_threadpool(store.action_record, device.device_id, record_id)
            if found is None:
                raise GatewayError(404, "not_found")
            left = deadline - time.monotonic()
            if found["state"] != "pending" or left <= 0:
                return JSONResponse(found)
            if not store.answer_places.enter(device.device_id):
                return JSONResponse(found)  # this phone has its share of waits: it asks again
            try:
                changed = await store.answered.wait(generation, left)
            finally:
                store.answer_places.leave(device.device_id)
            if not changed or store.answered.closed:
                return JSONResponse(
                    found
                )  # the wait ended, too many wait, or the service stops: what there is

    # RG-160: what the phone may choose while the PC is away, its waiting requests, and cancel.
    async def catalog(request: Request) -> Response:
        await queue_session(request)
        return JSONResponse(await run_in_threadpool(store.choice_catalog))

    async def waiting_requests(request: Request) -> Response:
        device = await queue_session(request)
        return JSONResponse(await run_in_threadpool(store.deferred_requests, device.device_id))

    async def cancel_action(request: Request) -> Response:
        device = await queue_session(request)
        record_id = request.path_params["record_id"]
        if not _UUID.fullmatch(record_id):
            raise GatewayError(404, "not_found")
        state = await run_in_threadpool(store.cancel_action, device.device_id, record_id)
        if state is None:
            raise GatewayError(404, "not_found")
        return JSONResponse({"record_id": record_id, "state": state})

    # LAUNCH-UPDATE-2: remote update, only for a phone paired from the desktop's dedicated offer (D2).
    async def admin_session(request: Request) -> Device:
        device = await session(request, review=False)
        if "admin" not in device.scopes:
            raise GatewayError(403, "not_granted")
        return device

    async def admin(request: Request) -> Response:
        device = await admin_session(request)
        return JSONResponse(await run_in_threadpool(store.admin_view, device.device_id))

    async def update_requests(request: Request) -> Response:
        device = await admin_session(request)
        body = await read_json(request)
        if body.keys() != _UPDATE_FIELDS:
            raise GatewayError(422, "invalid_record")
        record_id, state = await run_in_threadpool(
            store.request_update,
            device.device_id,
            {"action": body["action"], "expected_sha": body["expected_sha"]},
            body["idempotency_key"],
        )
        return JSONResponse({"record_id": record_id, "state": state})

    async def update_request(request: Request) -> Response:
        device = await admin_session(request)
        record_id = request.path_params["record_id"]
        if not _UUID.fullmatch(record_id):
            raise GatewayError(404, "not_found")
        found = await run_in_threadpool(store.admin_record, device.device_id, record_id)
        if found is None:
            raise GatewayError(404, "not_found")
        return JSONResponse(found)

    async def media(request: Request) -> Response:
        await session(request)
        params = request.path_params
        variant = _VARIANTS.get(params["variant"])
        if variant is None or not is_digest(params["sha256"]):
            raise GatewayError(404, "not_found")
        path, content_type = await run_in_threadpool(
            store.media_file, params["library_id"], params["sha256"], variant
        )
        # S6: originals are never cached; the small derivatives may stay on this phone for a while. A thumbnail or
        # rendition is of the bytes the URL names, so the phone need not ask for it again (PHONE-FAST).
        cache = _CACHE.get(variant, "private, max-age=3600")
        return FileResponse(path, media_type=content_type, headers={"Cache-Control": cache})

    return Starlette(
        routes=[
            Route("/", page, methods=["GET"]),
            Route("/sw.js", service_worker, methods=["GET"]),
            Route("/manifest.webmanifest", manifest, methods=["GET"]),
            Route("/s/{version}/files.json", static_list, methods=["GET"]),
            Route("/s/{version}/{path:path}", static_file, methods=["GET"]),
            Route("/api/pair", pair, methods=["POST"]),
            Route("/api/session", whoami, methods=["GET"]),
            Route(
                "/api/start",
                start_handler(
                    whoami=whoami,
                    sections=sections,
                    runs=runs,
                    status=status,
                    catalog=catalog,
                    catalog_section=catalog_section,
                ),
                methods=["GET"],
            ),
            Route("/api/runs", runs, methods=["GET"]),
            Route("/api/sections", sections, methods=["GET"]),
            Route("/api/runs/{run_id}", run, methods=["GET"]),
            Route("/api/status", status, methods=["GET"]),
            Route("/api/decisions", decisions, methods=["POST"]),
            Route("/api/actions", actions, methods=["POST"]),
            Route("/api/actions", item_actions, methods=["GET"]),
            Route("/api/actions/{record_id}", action, methods=["GET"]),
            Route("/api/actions/{record_id}/cancel", cancel_action, methods=["POST"]),
            Route("/api/catalog", catalog, methods=["GET"]),
            Route("/api/catalog/{name:path}", catalog_section, methods=["GET"]),
            Route("/api/controls", controls, methods=["POST"]),
            Route("/api/requests", waiting_requests, methods=["GET"]),
            Route("/api/admin", admin, methods=["GET"]),
            Route("/api/admin/updates", update_requests, methods=["POST"]),
            Route("/api/admin/updates/{record_id}", update_request, methods=["GET"]),
            Route("/media/{library_id}/{sha256}/{variant}", media, methods=["GET"]),
            *phone_test_picture_routes(store, session),
            *phone_rating_routes(ratings, session),
            *phone_timing_routes(timings, session),
            *(phone_use_routes(uses, static_root, session) if uses is not None else []),
            *phone_event_routes(store, session),
            *(phone_push_routes(pushes, push_key, session) if pushes and push_key else []),
            *(phone_motion_routes(motions, session) if motions is not None else []),
            *(phone_upload_routes(uploads, queue_session) if uploads is not None else []),
        ],
        middleware=[Middleware(_Guard)],
        exception_handlers=EXCEPTION_HANDLERS,
    )
