"""QUEUE-API: a local, authenticated queue-control endpoint for Claude sessions on the same PC.

A script (``tools/queue_control.py``) can read the queue's state, pause and resume it and reorder waiting jobs. Nothing
here is a second queue path: every change is the call the desktop Queue panel makes (``AppController.on_pause_queue_v2``,
``on_resume_queue_v2`` and ``move_queue_job_*``, which end in ``queue_commands.edit_job``), run on the GUI thread through
``queue_ops._on_ui`` so the panel and the phone refresh as they do after a click.

Channel: a stdlib ``ThreadingHTTPServer`` bound to 127.0.0.1 on a free port. The port and a per-run random token are
written to ``%LOCALAPPDATA%\\StableNew\\queue-control\\endpoint.json`` (user-only) and removed on shutdown. Every request
needs ``Authorization: Bearer <token>`` and a loopback ``Host``. Cancel, clear, remove and submit are not offered.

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
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.queue_ops import _on_ui
from src.app.phone_control.sections_queue import running_job
from src.gui.main_window_close import close_blocker, schedule_graceful_exit
from src.queue.job_model import JobStatus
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
CLOSE_REASON = "queue-control"
CLOSE_DELAY_MS = 500  # the answer leaves before the exit stops this endpoint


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
    """The queue as one reader sees it; read-only."""

    service = getattr(app, "job_service", None)
    if service is None:
        raise ActionRefused("app_busy")
    queue = service.job_queue
    ordered = queue.list_active_jobs_ordered()
    running, stopping = running_job(service, ordered)
    waiting = [job.job_id for job in ordered if job.status is JobStatus.QUEUED]
    return {
        "paused": bool(queue.is_paused()),
        "running": (
            None
            if running is None
            else {"id": running.job_id, "kind": _kind(running), "stopping": stopping}
        ),
        "queued_count": len(waiting),
        "queued_ids": waiting,
        "idle": running is None and not waiting,
    }


def _pause(app: Any, pausing: bool) -> dict[str, Any]:
    queue = app.job_service.job_queue
    if queue.is_paused() != pausing:
        _on_ui(app, app.on_pause_queue_v2 if pausing else app.on_resume_queue_v2)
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

    def check_and_schedule() -> None:
        status = queue_status(app)
        runner = getattr(getattr(app, "job_service", None), "runner", None)
        running = status["running"]
        if running is not None:
            outcome.append("job_stopping" if running["stopping"] else "job_running")
        elif getattr(runner, "current_job_id", None):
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
        raise ActionRefused(outcome[0])
    return {"closing": True, "pid": os.getpid()}


class QueueControlServer:
    """Owns the listener thread, the token and the endpoint file."""

    def __init__(self, app: Any, *, state_dir: Path | None = None) -> None:
        self._app = app
        self._dir = state_dir if state_dir is not None else default_state_dir()
        self.token = secrets.token_urlsafe(32)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._remove_listener: Callable[[], None] | None = None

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

            def _handle(self, method: str) -> None:
                if not self._authorized():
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
        self._thread = get_thread_registry().spawn(
            target=self._server.serve_forever,
            name="QueueControlApi",
            daemon=False,  # stopped by stop(), which the thread registry's shutdown also calls
            purpose="Local queue-control endpoint for sessions on this PC",
        )
        self._write_endpoint()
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
                code, result = 200, _pause(app, op == "pause")
        except ActionRefused as error:
            code, result = 409, {"error": str(error)}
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

    def _write_endpoint(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        path = self.endpoint_path
        atomic_write_json(
            path, {"host": LOOPBACK, "port": self.port, "token": self.token, "pid": os.getpid()}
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
