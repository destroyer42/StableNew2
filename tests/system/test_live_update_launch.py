"""LIVE-UPDATE-UPDATER-LOST: the real launch function and updater script, on disposable repositories.

``test_live_update_updater.py`` runs the script with ``subprocess.run``, so it never saw how the app and the CLI start
it: with ``DETACHED_PROCESS``, under which Windows PowerShell exits 0 without running anything. These tests start it the
way production does. Nothing here touches the live checkout, the real state folder or a running StableNew.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.app import live_update as lu
from src.app import live_update_cli as cli
from tests.helpers.live_update_repos import git, make_repos
from tests.system.test_live_update_updater import FILES, _end_stand_ins

windows_only = pytest.mark.skipif(
    sys.platform != "win32", reason="the live updater is Windows-only"
)
pytestmark = windows_only

#: An earlier attempt's receipt: it must never be shown as the answer for a new one.
STALE = {"update_id": "earlier", "status": "refused", "reason": lu.UPDATER_LOST}


@pytest.fixture
def repos(tmp_path):
    return make_repos(tmp_path, FILES)


@pytest.fixture
def state(tmp_path, monkeypatch, repos):
    path = tmp_path / "live update state"
    path.mkdir()
    (path / "last_result.json").write_text(json.dumps(STALE), encoding="utf-8")
    monkeypatch.setenv("STABLENEW_LIVE_UPDATE_DIR", str(path))
    monkeypatch.setenv("STABLENEW_TEST_PYTHON", sys.executable)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    yield path
    _end_stand_ins(repos, path)


def _new_commit(repos) -> tuple[str, str]:
    old = repos.head
    new = repos.merge_upstream({"src/main.py": "print('v2')\n"})
    git(repos.live, "fetch", "-q", "origin", "main")
    return old, new


def _update(repos, state, old, new, *, pid=0, **extra) -> tuple[int, list[str]]:
    lines: list[str] = []
    code = cli.run_update(
        expected_sha=None,
        store=lu.LiveUpdateStore(state),
        preflight=lambda sha: lu.Preflight(True, "", old, new, commits_ahead=1),
        launch_updater=lu.launch_updater_process,
        repo_root=repos.live,
        pid=pid,
        app_running=lambda: False,
        out=lines.append,
        **extra,
    )
    return code, lines


def _json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _wait_for(read, seconds: float = 90.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = read()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError("timed out")


def test_the_updater_started_as_production_starts_it_really_updates(repos, state):
    """Failed before the fix: the detached PowerShell ran nothing, so no result ever appeared."""

    old, new = _new_commit(repos)
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])

    code, _lines = _update(repos, state, old, new, pid=app.pid)

    assert code == cli.EXIT_OK
    result = _wait_for(lambda: _json(state / "result.json"))
    assert (result["status"], result["health"]) == ("applied", "confirmed")
    assert repos.head == new


def test_the_cli_waits_for_this_attempts_result(repos, state):
    old, new = _new_commit(repos)

    code, lines = _update(repos, state, old, new, wait_seconds=90)

    assert code == cli.EXIT_OK, lines
    assert lines[-1] == f"applied: StableNew is back on {new[:12]}"


def test_an_updater_that_never_starts_is_recorded_at_once(repos, state, tmp_path, monkeypatch):
    old, new = _new_commit(repos)
    silent = tmp_path / "silent.ps1"
    silent.write_text("exit 0\n", encoding="utf-8")
    monkeypatch.setattr(lu, "UPDATER_SCRIPT", silent)

    code, lines = _update(repos, state, old, new, wait_seconds=30)

    assert code == cli.EXIT_REFUSED and lu.UPDATER_FAILED in lines[0]
    receipt = _json(state / "last_result.json")
    assert receipt["reason"] == lu.UPDATER_FAILED and receipt["update_id"] != STALE["update_id"]
    assert not (state / "intent.json").exists() and repos.head == old


def test_an_updater_that_dies_leaves_a_fresh_receipt_for_its_attempt(repos, state):
    old, new = _new_commit(repos)
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        code, _lines = _update(repos, state, old, new, pid=app.pid)  # it waits for that "app"
        assert code == cli.EXIT_OK
        progress = _json(state / "progress.json")
        update_id = _json(state / "intent.json")["update_id"]
        assert progress["update_id"] == update_id and lu.updater_alive(update_id)

        os.kill(progress["pid"], signal.SIGTERM)  # our own updater, on the disposable repository
        _wait_for(lambda: not lu.updater_alive(update_id), 30)
        service = cli.build_service(
            store=lu.LiveUpdateStore(state),
            preflight=lambda sha: lu.Preflight(False, lu.ALREADY_CURRENT, old, old),
            launch_updater=lambda launch: None,
            repo_root=repos.live,
            pid=0,
        )
        receipt = service.collect_result()
    finally:
        app.kill()
        app.wait()

    assert receipt["update_id"] == update_id and receipt["reason"] == lu.UPDATER_LOST
    assert receipt["detail"] == "last step reported: waiting_for_exit"
    assert service.last_result() == receipt and repos.head == old


def test_a_script_error_still_writes_a_result(repos, state, monkeypatch):
    old, new = _new_commit(repos)
    system = Path(os.environ["SystemRoot"]) / "System32"
    monkeypatch.setenv("PATH", str(system))  # no git: the script's first Git call throws

    code, lines = _update(repos, state, old, new, wait_seconds=90)

    assert code == cli.EXIT_FAILED, lines
    assert lu.UPDATER_FAILED in lines[-1] and "error while checking" in lines[-1]
