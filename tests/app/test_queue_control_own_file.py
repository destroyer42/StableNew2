"""QUEUE-CONTROL-OWN-FILE: another process cannot cut a running app off from ``tools/queue_control.py``."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.app import queue_control_api
from src.app.queue_control_api import QueueControlServer, default_state_dir
from tests.app.test_queue_control_api import FakeApp, _cli, cli

REPO = Path(__file__).resolve().parents[2]
AT_COLLECTION = os.environ.get(queue_control_api.STATE_DIR_ENV)


@pytest.fixture
def servers(tmp_path, monkeypatch):
    monkeypatch.setattr(queue_control_api, "CHECK_SECONDS", 0.05, raising=False)
    started: list[QueueControlServer] = []

    def start() -> QueueControlServer:
        server = QueueControlServer(FakeApp([]), state_dir=tmp_path)
        if started:
            server._since = started[-1]._since + 1.0  # strictly younger, whatever the clock's step
        server.start()
        started.append(server)
        return server

    yield start
    for server in started:
        server.stop()


def _token(directory: Path) -> str | None:
    try:
        return json.loads((directory / "endpoint.json").read_text(encoding="utf-8"))["token"]
    except (OSError, ValueError, KeyError):
        return None


def _wait_for_token(directory: Path, token: str) -> bool:
    deadline = time.monotonic() + 5.0
    while _token(directory) != token:
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def test_stop_leaves_another_processs_file(tmp_path, servers, monkeypatch):
    # stop() alone is under test: a listener that looked in between would take the file back.
    monkeypatch.setattr(queue_control_api, "CHECK_SECONDS", 3600.0)
    server = servers()
    other = {"host": "127.0.0.1", "port": 1, "token": "someone-else", "pid": 1}
    (tmp_path / "endpoint.json").write_text(json.dumps(other), encoding="utf-8")
    server.stop()
    assert _token(tmp_path) == "someone-else"


@pytest.mark.parametrize(
    "damage",
    [None, "not json", '{"host": "127.0.0.1", "port": 1, "token": "gone", "since": 0.0}'],
    ids=["removed", "garbled", "stale-other-owner"],
)
def test_running_server_writes_its_file_again(tmp_path, servers, caplog, damage):
    server = servers()
    path = tmp_path / "endpoint.json"
    with caplog.at_level(logging.DEBUG):
        if damage is None:
            path.unlink()
        else:
            path.write_text(damage, encoding="utf-8")
        assert _wait_for_token(tmp_path, server.token)
        assert _cli(["status"], tmp_path)[0] == cli.EXIT_OK
    assert server.token not in caplog.text


def test_a_second_server_neither_takes_nor_removes_the_running_ones_file(tmp_path, servers):
    first = servers()
    second = servers()
    assert _token(tmp_path) == first.token
    time.sleep(0.8)  # past the listener's next poll
    assert _token(tmp_path) == first.token
    second.stop()
    assert _token(tmp_path) == first.token


def test_older_server_takes_its_file_back_and_the_younger_one_follows(tmp_path, servers):
    first = servers()
    (tmp_path / "endpoint.json").unlink()
    second = servers()  # takes the file while the first one has not looked yet
    assert _wait_for_token(tmp_path, first.token)
    first.stop()
    assert _wait_for_token(tmp_path, second.token)


@pytest.mark.parametrize("command", [["status"], ["close", "--timeout", "1"]])
def test_cli_does_not_claim_the_app_is_stopped_when_it_cannot_know(tmp_path, command):
    code, out = _cli(command, tmp_path)
    assert code == cli.EXIT_NOT_RUNNING
    assert "no control file; the app may still be running" in out
    assert "app not running" not in out


def test_cli_stale_file_says_the_app_may_still_be_running(tmp_path, servers):
    server = servers()
    port = server.port
    server.stop()
    (tmp_path / "endpoint.json").write_text(
        json.dumps({"host": "127.0.0.1", "port": port, "token": "stale"}), encoding="utf-8"
    )
    code, out = _cli(["status"], tmp_path)
    assert code == cli.EXIT_NOT_RUNNING
    assert "may still be running" in out and "stale" not in out


def test_no_test_process_reaches_the_real_control_folder(tmp_path):
    real = Path(os.environ.get("LOCALAPPDATA") or tmp_path) / "StableNew" / "queue-control"
    assert os.environ.get(queue_control_api.STATE_DIR_ENV)
    assert default_state_dir() == tmp_path / "QueueControl" != real
    assert cli.state_dir() != real
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "from src.app.queue_control_api import default_state_dir; print(default_state_dir())",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert Path(child.stdout.strip()) == default_state_dir()


def test_collection_and_session_fixtures_are_covered_too():
    """They run outside the per-test fixture: the value read while this module was imported is the conftest's."""

    assert AT_COLLECTION and Path(AT_COLLECTION).name.startswith("stablenew-pytest-queue-control-")
