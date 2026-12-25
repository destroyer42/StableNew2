"""QUEUE-API: a local, authenticated queue-control endpoint for Claude sessions on the same PC.

A script (``tools/queue_control.py``) can read the queue's state, pause and resume it and reorder waiting jobs. Nothing
here is a second queue path: every change is the call the desktop Queue panel makes (``AppController.on_pause_queue_v2``,
``on_resume_queue_v2`` and ``move_queue_job_*``, which end in ``queue_commands.edit_job``), run on the GUI thread through
``queue_ops._on_ui`` so the panel and the phone refresh as they do after a click.

Channel: a stdlib ``ThreadingHTTPServer`` bound to 127.0.0.1 on a free port. The port and a per-run random token are
written to ``%LOCALAPPDATA%\\StableNew\\queue-control\\endpoint.json`` (user-only) and removed on shutdown. Every request
needs ``Authorization: Bearer <token>`` and a loopback ``Host``. Cancel, clear, remove and submit are not offered.

The file belongs to the longest-running server that still answers. ``stop`` removes it only when it holds this server's
token. Every few seconds the listener thread's own poll loop (``service_actions``; no extra thread or timer) writes it
again when it is missing or holds somebody else's token, unless that somebody is an older server that answers.

APP-CLOSE-CLI: ``close`` ends the app through the window's own graceful exit (``request_graceful_exit``, what the update
restart uses). It is refused, and the app left alone, while a job runs or stops, while the queue is not paused and jobs
wait, while an ADetailer draft cannot be saved, while a dialog is open or while the app is already closing. The check and
the scheduling of the exit are one call on the GUI thread, so no job can start in between. The exit itself runs from the
GUI loop a moment after the answer ("closing") was sent, because it stops this endpoint. Nothing here kills a process.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.queue_ops import _on_ui
from src.app.phone_control.sections_queue import running_rows
from src.gui.main_window_close import close_blocker, schedule_graceful_exit
from src.queue.job_model import JobStatus
from src.queue.pause_note import shown_name
from src.queue.serial_attempt import worker_of_job
from src.utils.atomic_io import atomic_write_json
from src.utils.thread_registry import get_thread_registry

_logger = logging.getLogger(__name__)

LOOPBACK = "127.0.0.1"
STATE_DIR_ENV = "STABLENEW_QUEUE_CONTROL_DIR"
ENDPOINT_FILE = "endpoint.json"
#: ``move`` directions and the desktop call each one makes.
MOVES = {
    "up": "move_queue_job_up",
    "down": "move_queue_job_down",
    "front": "move_queue_job_to_front",
    "back": "move_queue_job_to_back",
}
MAX_BODY = 4096
DISCARD_SECONDS = 1.0  # longest wait for a refused request's body
CLOSE_REASON = "queue-control"
CLOSE_DELAY_MS = 500  # the answer leaves before the exit stops this endpoint
CHECK_SECONDS = 5.0  # how often the listener looks whether the endpoint file is still this server's
PROBE_TIMEOUT = 1.0


def default_state_dir() -> Path:
    override = os.environ.get(STATE_DIR_ENV)
    if override:
        return Path(override)
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute():
        raise OSError("Windows local application data is unavailable")
    return local / "StableNew" / "queue-control"


def _kind(job: Any) -> str:
    record = getattr(job, "_normalized_record", None)
    kind = getattr(record, "workload_kind", None) or getattr(job, "run_mode", "") or "unknown"
    return str(getattr(kind, "value", kind))


def queue_status(app: Any) -> dict[str, Any]:
    """The queue as one reader sees it; read-only.

    ``running`` is the first entry of ``running_jobs`` without its worker, for a tool from before the list. ``idle``
    waits for every computer; ``pc_idle`` only for this PC: no job runs here and none waits for it.
    """

    service = getattr(app, "job_service", None)
    if service is None:
        raise ActionRefused("app_busy")
    queue = service.job_queue
    ordered = queue.list_active_jobs_ordered()
    running = [
        {"id": job.job_id, "kind": _kind(job), "stopping": stopping, "worker": worker_of_job(job)}
        for job, stopping in running_rows(service, ordered)
    ]
    first = next(iter(running), None)
    queued = [job for job in ordered if job.status is JobStatus.QUEUED]
    waiting = [job.job_id for job in queued]
    workers = {job["worker"] for job in running} | {worker_of_job(job) for job in queued}
    return {
        "paused": bool(queue.is_paused()),
        **_pause_note(queue),
        "running": (
            None
            if first is None
            else {name: value for name, value in first.items() if name != "worker"}
        ),
        "running_jobs": running,
        "queued_count": len(waiting),
        "queued_ids": waiting,
        "idle": not running and not waiting,
        "pc_idle": "local" not in workers,
    }


def _pause_note(queue: Any) -> dict[str, str]:
    """Who paused the queue and since when, where the queue knows it."""
    info = getattr(queue, "pause_info", None)
    note = info() if callable(info) else None
    if not isinstance(note, dict):
        return {}
    return {"paused_by": str(note.get("by", "")), "paused_since": str(note.get("since", ""))}


def _pause(app: Any, pausing: bool, caller: str = "") -> dict[str, Any]:
    queue = app.job_service.job_queue

    def pause() -> None:
        name = getattr(queue, "name_next_pause", None)
        if callable(name):
            name(shown_name(caller))
        app.on_pause_queue_v2()

    if queue.is_paused() != pausing:
        _on_ui(app, pause if pausing else app.on_resume_queue_v2)
    return queue_status(app)


def _move(app: Any, job_id: str, direction: str) -> dict[str, Any]:
    if direction not in MOVES:
        raise ActionRefused("bad_direction")
    waiting = queue_status(app)["queued_ids"]
    if job_id not in waiting:
        raise ActionRefused("job_not_waiting")
    moved: list[bool] = []
    _on_ui(app, lambda: moved.append(bool(getattr(app, MOVES[direction])(job_id))))
    return {**queue_status(app), "moved": bool(moved and moved[0])}


def _close(app: Any) -> dict[str, Any]:
    """Check and schedule the graceful exit in one GUI-thread call; refuse with a reason otherwise."""

    window = getattr(app, "main_window", None)
    if window is None or not callable(getattr(window, "request_graceful_exit", None)):
        raise ActionRefused("close_unavailable")
    outcome: list[str] = []
    working: list[dict[str, Any]] = []

    def check_and_schedule() -> None:
        status = queue_status(app)
        runner = getattr(getattr(app, "job_service", None), "runner", None)
        running = status["running_jobs"]
        working.extend(running)
        if running:
            ending = all(job["stopping"] for job in running)
            outcome.append("job_stopping" if ending else "job_running")
        elif getattr(runner, "running_jobs", list)():
            outcome.append("job_running")
        elif not status["paused"] and status["queued_count"]:
            outcome.append("queue_not_paused")
        else:
            blocker = close_blocker(window)
            if blocker:
                outcome.append(blocker)
            else:
                schedule_graceful_exit(window, CLOSE_REASON, CLOSE_DELAY_MS)
        # An empty outcome means the exit is scheduled.

    _on_ui(app, check_and_schedule)
    if outcome:
        # With two jobs the reply names both, each with its computer.
        raise ActionRefused(
            outcome[0], result={"running_jobs": working} if len(working) > 1 else None
        )
    return {"closing": True, "pid": os.getpid()}


def _answers(endpoint: dict[str, Any]) -> bool:
    """Whether a queue-control server accepts the token of another process's endpoint file."""

    try:
        request = urllib.request.Request(
            f"http://{LOOPBACK}:{int(endpoint['port'])}/v1/status",
            headers={"Authorization": f"Bearer {endpoint['token']}", "X-Caller": "endpoint-check"},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=PROBE_TIMEOUT):
            return True
    except urllib.error.HTTPError as error:
        return error.code != 401  # a refusal other than the token's still comes from its owner
    except (OSError, HTTPException, KeyError, TypeError, ValueError):
        return False


class QueueControlServer:
    """Owns the listener thread, the token and the endpoint file."""

    def __init__(self, app: Any, *, state_dir: Path | None = None) -> None:
        self._app = app
        self._dir = state_dir if state_dir is not None else default_state_dir()
        self.token = secrets.token_urlsafe(32)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._remove_listener: Callable[[], None] | None = None
        self._since = time.time()
        self._next_check = 0.0

    @property
    def endpoint_path(self) -> Path:
        return self._dir / ENDPOINT_FILE

    @property
    def port(self) -> int:
        return 0 if self._server is None else int(self._server.server_address[1])

    def start(self) -> None:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "StableNewQueueControl"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - quiet
                return

            def _reply(self, code: int, body: dict[str, Any]) -> None:
                data = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _authorized(self) -> bool:
                given = self.headers.get("Authorization", "")
                host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
                return (
                    host in (LOOPBACK, "localhost")
                    and given.startswith("Bearer ")
                    and hmac.compare_digest(given[7:].encode(), owner.token.encode())
                )

            def _discard_body(self) -> None:
                """Read a refused request's body: closing with it unread resets the connection,
                and the caller can lose the answer (WinError 10053)."""

                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    if length > 0:
                        self.connection.settimeout(DISCARD_SECONDS)
                        self.rfile.read(min(length, MAX_BODY))
                except (OSError, ValueError):
                    return  # the refusal is sent either way

            def _handle(self, method: str) -> None:
                if not self._authorized():
                    self._discard_body()
                    self._reply(401, {"error": "unauthorized"})
                    return
                body: dict[str, Any] = {}
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_BODY:
                    self._reply(413, {"error": "too_large"})
                    return
                if length:
                    try:
                        parsed = json.loads(self.rfile.read(length))
                        body = parsed if isinstance(parsed, dict) else {}
                    except ValueError:
                        self._reply(400, {"error": "bad_json"})
                        return
                caller = str(body.get("caller") or self.headers.get("X-Caller") or "unknown")[:80]
                op = self.path.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
                code, result = owner.dispatch(method, op, body, caller)
                self._reply(code, result)

            def do_GET(self) -> None:  # noqa: N802
                self._handle("GET")

            def do_POST(self) -> None:  # noqa: N802
                self._handle("POST")

        self._server = ThreadingHTTPServer((LOOPBACK, 0), Handler)
        self._server.service_actions = self._keep_endpoint  # type: ignore[method-assign]
        self._next_check = time.monotonic() + CHECK_SECONDS
        self._thread = get_thread_registry().spawn(
            target=self._server.serve_forever,
            name="QueueControlApi",
            daemon=False,  # stopped by stop(), which the thread registry's shutdown also calls
            purpose="Local queue-control endpoint for sessions on this PC",
        )
        if not self._claim_endpoint():
            _logger.warning("Queue control file not written: an older running server holds it")
        self._remove_listener = get_thread_registry().add_shutdown_listener(self.stop)
        _logger.info("Queue control API listening on %s:%s", LOOPBACK, self.port)

    def dispatch(
        self, method: str, op: str, body: dict[str, Any], caller: str
    ) -> tuple[int, dict[str, Any]]:
        """Run one call and log it with the caller's label. Returns ``(http code, json body)``."""

        app = self._app
        detail = ""
        try:
            if op == "status" and method == "GET":
                code, result = 200, queue_status(app)
            elif method != "POST" or op not in {"pause", "resume", "move", "close"}:
                code, result = 404, {"error": "unknown_operation"}
            elif op == "move":
                job_id = str(body.get("job_id") or "")
                direction = str(body.get("direction") or "")
                detail = f" job={job_id} direction={direction}"
                code, result = 200, _move(app, job_id, direction)
            elif op == "close":
                code, result = 200, _close(app)
            else:
                code, result = 200, _pause(app, op == "pause", caller)
        except ActionRefused as error:
            code, result = 409, {"error": str(error), **(error.result or {})}
        except (
            AttributeError,
            KeyError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as error:  # one bad call never takes the endpoint down
            _logger.exception("Queue control %s failed", op)
            code, result = 500, {"error": type(error).__name__}
        _logger.info("Queue control call caller=%s op=%s%s -> %s", caller, op, detail, code)
        append = getattr(app, "_append_log", None)
        if callable(append) and op != "status":
            append(f"[queue-control] {caller}: {op}{detail} -> {code}")
        return code, result

    def _read_endpoint(self) -> dict[str, Any] | None:
        """The endpoint file's content; empty when missing or garbled, ``None`` when it cannot be read just now."""

        try:
            data = json.loads(self.endpoint_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}
        except OSError:
            return None
        return data if isinstance(data, dict) else {}

    def _claim_endpoint(self) -> bool:
        """Write the file unless it is already ours or an older running server's. ``False`` for the latter."""

        current = self._read_endpoint()
        if current is None or current.get("token") == self.token:
            return True
        since = current.get("since")
        if isinstance(since, float) and since < self._since and _answers(current):
            return False
        self._write_endpoint()
        return True

    def _keep_endpoint(self) -> None:
        """``serve_forever``'s poll hook: it must never raise, or the listener ends."""

        if time.monotonic() < self._next_check:
            return
        self._next_check = time.monotonic() + CHECK_SECONDS
        try:
            current = self._read_endpoint()
            if current is None or current.get("token") == self.token:
                return
            if self._claim_endpoint():
                _logger.info("Queue control file was missing or not this app's; written again")
        except OSError:
            _logger.warning("Queue control file could not be written again", exc_info=True)

    def _write_endpoint(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        path = self.endpoint_path
        atomic_write_json(
            path,
            {
                "host": LOOPBACK,
                "port": self.port,
                "token": self.token,
                "pid": os.getpid(),
                "since": self._since,
            },
        )
        try:
            os.chmod(
                path, 0o600
            )  # user-only where the file system honours it; the profile folder's ACL otherwise
        except OSError:
            pass

    def stop(self) -> None:
        server, self._server = self._server, None
        if self._remove_listener is not None:
            self._remove_listener()
            self._remove_listener = None
        if server is not None:
            if self._thread is not None:  # shutdown() waits for a loop that never ran
                server.shutdown()
            server.server_close()
        current = self._read_endpoint()
        if not current or current.get("token") != self.token:
            return  # missing, unreadable or another process's file: not ours to remove
        try:
            self.endpoint_path.unlink()
        except OSError:
            pass


def start_queue_control(app: Any, *, state_dir: Path | None = None) -> Callable[[], None]:
    """Start the endpoint; returns the call that stops it. A failure to start never stops the app."""

    server: QueueControlServer | None = None
    try:
        # Building the server resolves the state folder, which raises where local app data is unavailable.
        server = QueueControlServer(app, state_dir=state_dir)
        server.start()
    except (OSError, RuntimeError):  # the endpoint is optional
        _logger.exception("Queue control API is unavailable")
        if server is not None:
            server.stop()
        return lambda: None
    return server.stop


__all__ = ["QueueControlServer", "queue_status", "start_queue_control"]
