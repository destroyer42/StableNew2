"""APP-CLOSE-CLI: the ``close`` operation and command, against a fake app and a fake window (never a real app)."""

from __future__ import annotations

import json
import threading
import tkinter as tk
from types import SimpleNamespace

import pytest

from src.app.queue_control_api import QueueControlServer
from src.queue.job_model import JobStatus
from tests.app.test_queue_control_api import FakeApp, _cli, _job, _raw, cli


class _Dialog:
    winfo_viewable = staticmethod(lambda: 1)


class FakeWindow:
    """The window state the close reads; ``root.after`` records the exit, ``fire`` stands for the Tk loop."""

    def __init__(self):
        self.blocker: str | None = None
        self.scheduled: list[
            tuple[int, str]
        ] = []  # (delay ms, reason), filled when the loop would run it
        self.exit_thread: str | None = None
        self.on_exit = lambda: None
        self.checked_on: list[str] = []
        self._pending: list = []
        self._disposed = False
        self.root = SimpleNamespace(winfo_children=self._children, after=self._after)

    @property
    def _close_in_progress(self):
        self.checked_on.append(threading.current_thread().name)
        return self.blocker == "already_closing"

    def _flush_adetailer_draft(self):
        return self.blocker != "draft_not_saved"

    def _children(self):
        if self.blocker == "dialog_open":
            dialog = tk.Toplevel.__new__(tk.Toplevel)
            dialog.winfo_viewable = lambda: 1
            return [dialog]
        return []

    def _after(self, ms, fn):
        self._pending.append((ms, fn))

    def request_graceful_exit(self, reason):
        self.exit_thread = threading.current_thread().name
        self.exit_reason = reason
        self.on_exit()

    def fire(self):
        for _ms, fn in self._pending:
            fn()


def _served(tmp_path, jobs, *, paused=False, window=True):
    app = FakeApp(jobs)
    app.job_service.job_queue.paused = paused
    app.main_window = FakeWindow() if window else None
    server = QueueControlServer(app, state_dir=tmp_path)
    server.start()
    return app, server


@pytest.fixture
def paused_idle(tmp_path):
    app, server = _served(tmp_path, [_job("a", JobStatus.QUEUED)], paused=True)
    yield app, server, tmp_path
    server.stop()


def _close(server):
    return _raw(server, "/v1/close", token=server.token, method="POST", body={"caller": "t"})


def test_close_checks_and_schedules_in_one_gui_thread_call(paused_idle):
    app, server, _dir = paused_idle
    code, reply = _close(server)
    assert code == 200 and reply["closing"] is True
    window = app.main_window
    assert [ms for ms, _ in window._pending] == [500] and window.exit_thread is None
    assert window.checked_on == ["FakeTk"]  # the check ran on the GUI thread, with the scheduling
    assert any("t: close -> 200" in line for line in app.log)


@pytest.mark.parametrize(
    ("jobs", "paused", "blocker", "reason"),
    [
        ([_job("r", JobStatus.RUNNING)], False, None, "job_running"),
        (
            [_job("r", JobStatus.RUNNING)],
            True,
            None,
            "job_running",
        ),  # paused, the running job continues
        ([_job("a", JobStatus.QUEUED)], False, None, "queue_not_paused"),
        ([], False, "draft_not_saved", "draft_not_saved"),
        ([], False, "dialog_open", "dialog_open"),
        ([], False, "already_closing", "already_closing"),
    ],
)
def test_close_refused_and_nothing_scheduled(tmp_path, jobs, paused, blocker, reason):
    app, server = _served(tmp_path, jobs, paused=paused)
    try:
        app.main_window.blocker = blocker
        code, reply = _close(server)
    finally:
        server.stop()
    assert code == 409 and reply == {"error": reason}
    assert app.main_window._pending == []


def test_close_refused_while_the_running_job_is_stopping(tmp_path):
    app, server = _served(tmp_path, [_job("r", JobStatus.RUNNING)])
    app.job_service.runner.cancel_requested = True
    try:
        code, reply = _close(server)
    finally:
        server.stop()
    assert code == 409 and reply["error"] in {"job_running", "job_stopping"}
    assert app.main_window._pending == []


def test_close_allowed_with_an_empty_unpaused_queue(tmp_path):
    app, server = _served(tmp_path, [])
    try:
        assert _close(server)[0] == 200
    finally:
        server.stop()
    assert len(app.main_window._pending) == 1


def test_close_without_a_window_is_refused(tmp_path):
    app, server = _served(tmp_path, [], window=False)
    try:
        assert _close(server) == (409, {"error": "close_unavailable"})
    finally:
        server.stop()


def test_close_needs_the_token_and_post(paused_idle):
    app, server, _dir = paused_idle
    assert _raw(server, "/v1/close", method="POST")[0] == 401  # no body: the 401 is sent unread
    assert _raw(server, "/v1/close", token=server.token)[0] == 404  # GET
    assert app.main_window._pending == []


def test_the_answer_is_sent_before_the_exit_stops_the_endpoint(paused_idle):
    """The trap: the exit stops this endpoint, so it must neither run before the answer nor on the HTTP thread."""

    app, server, directory = paused_idle
    window = app.main_window
    answered = threading.Event()
    window.on_exit = server.stop  # what the graceful exit does to the endpoint
    code, reply = _close(server)
    answered.set()
    assert (
        code == 200 and reply["closing"] is True and window.exit_thread is None
    )  # not run by the call
    loop = threading.Thread(target=window.fire, name="FakeTkLoop")
    loop.start()
    loop.join(timeout=5)
    assert not loop.is_alive()  # stop() did not deadlock joining the serve thread
    assert window.exit_thread == "FakeTkLoop" and window.exit_reason == "queue-control"
    assert not (directory / "endpoint.json").exists()


# -- the CLI -------------------------------------------------------------------------------------------------------


def _processes(monkeypatch, *identities):
    """``process_start`` answers these in order, then the last one forever."""

    items = list(identities)
    monkeypatch.setattr(
        cli, "process_start", lambda pid: items.pop(0) if len(items) > 1 else items[0]
    )


def _endpoint_pid(directory, pid=4242):
    path = directory / "endpoint.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, "pid": pid}))


def test_cli_close_returns_0_only_once_the_process_has_ended(paused_idle, monkeypatch):
    app, _server, directory = paused_idle
    _endpoint_pid(directory)
    _processes(monkeypatch, 77, 77, 77, None)
    code, text = _cli(["close", "--timeout", "5", "--interval", "0.01", "--caller", "t"], directory)
    assert code == 0 and "closed" in text
    assert len(app.main_window._pending) == 1


def test_cli_close_a_reused_pid_counts_as_ended(paused_idle, monkeypatch):
    _app, _server, directory = paused_idle
    _endpoint_pid(directory)
    _processes(monkeypatch, 77, 77, 99)  # the pid now belongs to another process
    assert _cli(["close", "--timeout", "5", "--interval", "0.01"], directory)[0] == 0


def test_cli_close_times_out_with_exit_3_and_kills_nothing(paused_idle, monkeypatch):
    _app, _server, directory = paused_idle
    _endpoint_pid(directory)
    _processes(monkeypatch, 77)
    killed = []
    monkeypatch.setattr(cli.os, "kill", lambda *a: killed.append(a), raising=False)
    code, text = _cli(["close", "--timeout", "0.2", "--interval", "0.05"], directory)
    assert code == cli.EXIT_TIMEOUT and "still running" in text and "nothing was killed" in text
    assert killed == []


def test_cli_close_refusal_exits_1_with_a_plain_reason(tmp_path, monkeypatch):
    app, server = _served(tmp_path, [_job("r", JobStatus.RUNNING)])
    try:
        _endpoint_pid(tmp_path)
        _processes(monkeypatch, 77)
        code, text = _cli(["close", "--timeout", "1"], tmp_path)
    finally:
        server.stop()
    assert code == cli.EXIT_FAILED and "a job is running" in text and "untouched" in text
    assert app.main_window._pending == []


def test_cli_close_queue_not_paused_says_pause_first(tmp_path, monkeypatch):
    _app, server = _served(tmp_path, [_job("a", JobStatus.QUEUED)])
    try:
        _endpoint_pid(tmp_path)
        _processes(monkeypatch, 77)
        code, text = _cli(["close", "--timeout", "1"], tmp_path)
    finally:
        server.stop()
    assert code == cli.EXIT_FAILED and "pause it first" in text


def test_cli_close_app_not_running_exits_2(tmp_path):
    assert _cli(["close", "--timeout", "1"], tmp_path)[0] == cli.EXIT_NOT_RUNNING


def test_cli_close_an_older_app_says_it_needs_its_update(monkeypatch):
    import io

    _processes(monkeypatch, 77)
    out = io.StringIO()
    code = cli.close_app(
        lambda *a, **k: (404, {"error": "unknown_operation"}),
        4242,
        timeout=1,
        interval=0.01,
        out=out,
    )
    assert code == cli.EXIT_FAILED and "needs its update" in out.getvalue()


def test_cli_close_without_a_pid_is_refused(paused_idle):
    app, _server, directory = (
        paused_idle  # the endpoint file written by the server has a pid; remove it
    )
    path = directory / "endpoint.json"
    data = json.loads(path.read_text())
    data.pop("pid")
    path.write_text(json.dumps(data))
    code, text = _cli(["close", "--timeout", "1"], directory)
    assert code == cli.EXIT_FAILED and "cannot be identified" in text
    assert app.main_window._pending == []


def test_process_start_sees_this_process_and_not_a_dead_pid():
    import os

    mine = cli.process_start(os.getpid())
    assert mine is not None and cli.process_start(os.getpid()) == mine
    assert cli.process_start(2**22 + 12345) is None


def test_close_blocker_and_schedule_helpers_on_real_window_state():
    from src.gui.main_window_close import close_blocker, schedule_graceful_exit

    window = FakeWindow()
    assert close_blocker(window) is None
    window._disposed = True
    assert close_blocker(window) == "already_closing"
    window._disposed = False
    window.blocker = "dialog_open"
    assert close_blocker(window) == "dialog_open"
    window.blocker = None
    schedule_graceful_exit(window, "r", 7)
    assert window.exit_thread is None and window._pending[0][0] == 7
    window.fire()
    assert window.exit_reason == "r"
