"""QUEUE-API: the local queue-control endpoint and its CLI, against a fake app (no real queue, GPU or window)."""

from __future__ import annotations

import importlib.util
import io
import json
import socket
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app.queue_control_api import QueueControlServer, start_queue_control
from src.queue.job_model import JobStatus

_spec = importlib.util.spec_from_file_location(
    "queue_control_cli", Path(__file__).resolve().parents[2] / "tools" / "queue_control.py"
)
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


class FakeQueue:
    def __init__(self, jobs):
        self.jobs = jobs
        self.paused = False

    def list_active_jobs_ordered(self):
        return list(self.jobs)

    def is_paused(self):
        return self.paused

    def name_next_pause(self, by):
        self.named = by

    def pause_info(self):
        named = getattr(self, "named", "")
        return (
            {"by": named, "since": "2026-12-25T10:00:00+00:00"} if self.paused and named else None
        )


class FakeApp:
    """``_ui_dispatch`` runs calls on one named thread, standing in for Tk."""

    def __init__(self, jobs):
        self.job_service = SimpleNamespace(
            job_queue=FakeQueue(jobs), runner=SimpleNamespace(current_job=None)
        )
        self.calls: list[tuple[str, str | None]] = []
        self.threads: list[str] = []
        self.log: list[str] = []
        self._is_shutting_down = False
        self._ui = threading.Thread  # marker only

    def _ui_dispatch(self, fn):
        done = threading.Event()

        def on_ui():
            fn()
            done.set()

        thread = threading.Thread(target=on_ui, name="FakeTk")
        thread.start()
        thread.join()

    def _note(self, name, job_id=None):
        self.calls.append((name, job_id))
        self.threads.append(threading.current_thread().name)

    def on_pause_queue_v2(self):
        self._note("pause")
        self.job_service.job_queue.paused = True

    def on_resume_queue_v2(self):
        self._note("resume")
        self.job_service.job_queue.paused = False

    def _move(self, name, job_id):
        self._note(name, job_id)
        return True

    def move_queue_job_up(self, job_id):
        return self._move("up", job_id)

    def move_queue_job_down(self, job_id):
        return self._move("down", job_id)

    def move_queue_job_to_front(self, job_id):
        return self._move("front", job_id)

    def move_queue_job_to_back(self, job_id):
        return self._move("back", job_id)

    def _append_log(self, text):
        self.log.append(text)


def _job(job_id, status):
    return SimpleNamespace(job_id=job_id, status=status, run_mode="queue", _normalized_record=None)


@pytest.fixture
def served(tmp_path):
    app = FakeApp(
        [_job("r1", JobStatus.RUNNING), _job("a", JobStatus.QUEUED), _job("b", JobStatus.QUEUED)]
    )
    server = QueueControlServer(app, state_dir=tmp_path)
    server.start()
    yield app, server, tmp_path
    server.stop()


def _raw(server, path, *, token=None, method="GET", body=None, host=None):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if host:
        headers["Host"] = host
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.port}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_refused_without_or_with_wrong_token(served):
    _app, server, _dir = served
    assert _raw(server, "/v1/status")[0] == 401
    assert _raw(server, "/v1/status", token="wrong")[0] == 401
    assert _raw(server, "/v1/pause", token="wrong", method="POST", body={})[0] == 401
    assert _app.calls == []
    assert _raw(server, "/v1/status", token=server.token, host="evil.example:80")[0] == 401


def _post_head(server, length):
    client = socket.create_connection(("127.0.0.1", server.port), timeout=5)
    client.sendall(
        f"POST /v1/pause HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer wrong\r\n"
        f"Content-Length: {length}\r\n\r\n".encode()
    )
    return client


def test_refusal_waits_for_the_body_before_closing(served):
    """Closing with the body unread resets the connection and the caller can lose the 401."""
    app, server, _dir = served
    with _post_head(server, 2) as client:
        client.settimeout(0.2)
        with pytest.raises(TimeoutError):
            client.recv(1)
        client.sendall(b"{}")
        client.settimeout(5)
        answer = b"".join(iter(lambda: client.recv(4096), b""))
    assert answer.split()[1] == b"401"
    assert app.calls == []


def test_refusal_is_still_sent_when_the_body_never_arrives(served):
    app, server, _dir = served
    with _post_head(server, 2) as client:
        answer = client.recv(4096)
    assert answer.split()[1] == b"401"
    assert app.calls == []


def test_bound_to_loopback_only(served):
    _app, server, _dir = served
    assert server._server.server_address[0] == "127.0.0.1"


def test_endpoint_file_written_and_removed(tmp_path):
    server = QueueControlServer(FakeApp([]), state_dir=tmp_path)
    server.start()
    data = json.loads((tmp_path / "endpoint.json").read_text())
    assert data["port"] == server.port and data["token"] == server.token
    server.stop()
    assert not (tmp_path / "endpoint.json").exists()
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", data["port"]), timeout=1):
        pass


def test_status(served):
    _app, server, _dir = served
    code, status = _raw(server, "/v1/status", token=server.token)
    assert code == 200
    assert status == {
        "paused": False,
        "running": {"id": "r1", "kind": "queue", "stopping": False},
        "running_jobs": [{"id": "r1", "kind": "queue", "stopping": False, "worker": "local"}],
        "queued_count": 2,
        "queued_ids": ["a", "b"],
        "idle": False,
        "pc_idle": False,
    }


def test_idle_when_nothing_running_or_queued(tmp_path):
    server = QueueControlServer(FakeApp([]), state_dir=tmp_path)
    server.start()
    try:
        assert _raw(server, "/v1/status", token=server.token)[1]["idle"] is True
    finally:
        server.stop()


def test_pause_resume_and_moves_run_on_the_ui_thread_and_are_logged(served):
    app, server, _dir = served
    token = server.token
    assert (
        _raw(server, "/v1/pause", token=token, method="POST", body={"caller": "sess-1"})[1][
            "paused"
        ]
        is True
    )
    assert (
        _raw(server, "/v1/resume", token=token, method="POST", body={"caller": "sess-1"})[1][
            "paused"
        ]
        is False
    )
    for direction in ("up", "down", "front", "back"):
        code, result = _raw(
            server,
            "/v1/move",
            token=token,
            method="POST",
            body={"job_id": "b", "direction": direction, "caller": "sess-1"},
        )
        assert code == 200 and result["moved"] is True
    assert [name for name, _ in app.calls] == ["pause", "resume", "up", "down", "front", "back"]
    assert set(app.threads) == {"FakeTk"}
    assert any("sess-1: pause" in line for line in app.log)
    assert any("move job=b direction=front" in line for line in app.log)


def test_move_refuses_unknown_job_direction_and_running_job(served):
    app, server, _dir = served
    for body in (
        {"job_id": "nope", "direction": "up"},
        {"job_id": "r1", "direction": "up"},  # running, not waiting
        {"job_id": "a", "direction": "sideways"},
    ):
        assert _raw(server, "/v1/move", token=server.token, method="POST", body=body)[0] == 409
    assert app.calls == []


def test_no_cancel_clear_remove_or_submit(served):
    app, server, _dir = served
    for op in ("cancel", "clear", "remove", "submit"):
        assert _raw(server, f"/v1/{op}", token=server.token, method="POST", body={})[0] == 404
    assert app.calls == []


def test_shutdown_stops_the_server(tmp_path):
    server = QueueControlServer(FakeApp([]), state_dir=tmp_path)
    server.start()
    thread = server._thread
    server.stop()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_shutdown_listener_stops_the_server(tmp_path):
    from src.utils.thread_registry import get_thread_registry

    server = QueueControlServer(FakeApp([]), state_dir=tmp_path)
    server.start()
    thread = server._thread
    for listener in list(getattr(get_thread_registry(), "_shutdown_listeners", [])):
        if getattr(listener, "__self__", None) is server:
            listener()
    thread.join(timeout=5)
    assert not thread.is_alive()


# -- the CLI -------------------------------------------------------------------------------------------------------


def _cli(args, directory):
    out = io.StringIO()
    return cli.run(args, directory=directory, out=out), out.getvalue()


def test_cli_status_json_and_text(served):
    _app, _server, directory = served
    code, text = _cli(["status", "--json", "--caller", "t"], directory)
    assert code == 0 and json.loads(text)["queued_ids"] == ["a", "b"]
    code, text = _cli(["status"], directory)
    assert code == 0 and "idle: no" in text and "r1" in text


def test_cli_pause_resume_move(served):
    app, _server, directory = served
    assert _cli(["pause", "--caller", "t"], directory)[0] == 0
    assert _cli(["resume"], directory)[0] == 0
    assert _cli(["move", "a", "back"], directory)[0] == 0
    assert _cli(["move", "zzz", "back"], directory)[0] == cli.EXIT_FAILED
    assert [name for name, _ in app.calls] == ["pause", "resume", "back"]


def test_cli_not_running_exits_2_without_hanging(tmp_path):
    assert _cli(["status"], tmp_path)[0] == cli.EXIT_NOT_RUNNING  # no endpoint file
    with socket.socket() as sock:  # a stale file: a port nobody listens on
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    (tmp_path / "endpoint.json").write_text(
        json.dumps({"host": "127.0.0.1", "port": port, "token": "x"})
    )
    code, text = _cli(["pause"], tmp_path)
    assert code == cli.EXIT_NOT_RUNNING and "may still be running" in text


def test_cli_wait_idle_times_out_then_succeeds(served):
    app, _server, directory = served
    code, text = _cli(["wait-idle", "--timeout", "0.3", "--interval", "0.1"], directory)
    assert code == cli.EXIT_TIMEOUT and "not idle" in text
    app.job_service.job_queue.jobs.clear()
    code, text = _cli(["wait-idle", "--timeout", "2"], directory)
    assert code == 0 and "idle" in text


def test_cli_wait_idle_running_only_ignores_queued_jobs(served):
    app, _server, directory = served
    args = ["wait-idle", "--running-only", "--timeout", "0.3", "--interval", "0.1"]
    code, text = _cli(args, directory)
    assert code == cli.EXIT_TIMEOUT and "still running" in text
    _nothing_runs(app)  # two jobs still wait
    code, text = _cli(args, directory)
    assert code == 0 and "nothing running" in text
    plain = ["wait-idle", "--timeout", "0.3", "--interval", "0.1"]
    assert _cli(plain, directory)[0] == cli.EXIT_TIMEOUT


def _hold(directory, *command, timeout="2"):
    return _cli(["hold", "--timeout", timeout, "--interval", "0.05", "--", *command], directory)


def _calls(app):
    return [name for name, _ in app.calls]


def _nothing_runs(app):
    app.job_service.job_queue.jobs = app.job_service.job_queue.jobs[1:]  # two still wait


@pytest.mark.parametrize("code", [0, 7])
def test_hold_runs_the_command_while_paused_and_resumes_after_it(served, monkeypatch, code):
    app, _, directory = served
    _nothing_runs(app)
    seen = []

    def command(argv):
        seen.append((argv, app.job_service.job_queue.paused))
        return code

    monkeypatch.setattr(cli, "run_command", command)
    result, text = _hold(directory, "runner.py", "--run")
    assert result == code and "queue resumed" in text
    assert seen == [(["runner.py", "--run"], True)]
    assert _calls(app) == ["pause", "resume"]


def test_hold_leaves_a_queue_it_did_not_pause(served, monkeypatch):
    app, _, directory = served
    _nothing_runs(app)
    app.job_service.job_queue.paused = True
    monkeypatch.setattr(cli, "run_command", lambda argv: 0)
    result, text = _hold(directory, "x")
    assert result == 0 and "stay paused" in text
    assert _calls(app) == [] and app.job_service.job_queue.paused


def test_hold_waits_for_the_running_job(served, monkeypatch):
    app, _, directory = served
    ran = []
    monkeypatch.setattr(cli, "run_command", lambda argv: ran.append(argv) or 0)
    result, text = _hold(directory, "x", timeout="0.2")
    assert result == cli.EXIT_TIMEOUT and "still running" in text
    assert ran == [] and _calls(app) == ["pause", "resume"]


@pytest.mark.parametrize("error", [KeyboardInterrupt, RuntimeError])
def test_hold_resumes_when_interrupted(served, monkeypatch, error):
    app, _, directory = served
    _nothing_runs(app)

    def command(argv):
        raise error

    monkeypatch.setattr(cli, "run_command", command)
    with pytest.raises(error):
        _hold(directory, "x")
    assert _calls(app) == ["pause", "resume"]


def test_hold_says_so_when_the_queue_could_not_be_resumed(served, monkeypatch):
    app, server, directory = served
    _nothing_runs(app)
    monkeypatch.setattr(cli, "RESUME_WAIT", 0.0)

    def command(argv):
        server.stop()
        return 0

    monkeypatch.setattr(cli, "run_command", command)
    result, text = _hold(directory, "x")
    assert result == cli.EXIT_FAILED and "STILL PAUSED" in text


def test_hold_runs_a_real_command_and_refuses_bad_ones(served):
    app, _, directory = served
    _nothing_runs(app)
    assert _hold(directory, sys.executable, "-c", "raise SystemExit(5)")[0] == 5
    result, text = _hold(directory, str(directory / "no-such-program"))
    assert result == cli.EXIT_FAILED and "could not start" in text
    assert _calls(app) == ["pause", "resume"] * 2
    assert _hold(directory)[0] == cli.EXIT_FAILED
    assert _calls(app) == ["pause", "resume"] * 2


def test_hold_without_the_app_runs_nothing(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(cli, "run_command", lambda argv: ran.append(argv) or 0)
    assert _hold(tmp_path, "x")[0] == cli.EXIT_NOT_RUNNING
    assert ran == []


def test_start_without_local_app_data_degrades_to_a_noop(monkeypatch):
    from src.app import queue_control_api

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv(queue_control_api.STATE_DIR_ENV, raising=False)
    stop = start_queue_control(SimpleNamespace())
    assert stop() is None


@pytest.mark.parametrize(
    ("caller", "shown"),
    [("gpu-night", "gpu-night"), ("cli", "a script"), (None, "a script")],
)
def test_a_pause_is_noted_with_the_name_the_caller_gave(served, caller, shown):
    _app, server, _dir = served
    body = {} if caller is None else {"caller": caller}

    paused = _raw(server, "/v1/pause", token=server.token, method="POST", body=body)[1]

    assert (paused["paused"], paused["paused_by"]) == (True, shown)
    assert paused["paused_since"] == "2026-12-25T10:00:00+00:00"
    status = _raw(server, "/v1/status", token=server.token)[1]
    assert status["paused_by"] == shown
    resumed = _raw(server, "/v1/resume", token=server.token, method="POST", body=body)[1]
    assert "paused_by" not in resumed and "paused_since" not in resumed
