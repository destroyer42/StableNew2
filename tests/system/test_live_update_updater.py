"""LAUNCH-UPDATE-1: ``scripts/update_and_restart.ps1`` against disposable repositories (Windows).

The live checkout is a clone of a temporary bare ``origin``; its ``scripts/launch_stablenew.ps1`` is a stub that writes
the started marker the real app writes and exits with the code stored in the commit, or (for the health deadline) starts
a stand-in ``python -m src.main`` from that temporary checkout. The "old app" is a short-lived Python process the test
owns. No real checkout, launcher or StableNew process is involved.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil
import pytest

from src.app.live_update_service import STALE_INTENT_SECONDS
from src.utils.instance_guard import OsInstanceLock, os_lock_name
from tests.helpers.live_update_repos import git, make_repos

ROOT = Path(__file__).resolve().parents[2]
UPDATER = ROOT / "scripts" / "update_and_restart.ps1"
POWERSHELL = shutil.which("powershell.exe") if sys.platform == "win32" else None
windows_only = pytest.mark.skipif(
    POWERSHELL is None or shutil.which("git") is None, reason="Windows PowerShell updater behavior"
)

STUB_LAUNCHER = r"""
$state = $env:STABLENEW_LIVE_UPDATE_DIR
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$code = [int](Get-Content -LiteralPath (Join-Path $root "exit_code.txt") -Raw)
$head = (& git -C $root rev-parse HEAD).Trim()
Add-Content -LiteralPath (Join-Path $state "launches.log") -Value $head
Add-Content -LiteralPath (Join-Path $state "started_by.log") -Value "by=$env:STABLENEW_STARTED_BY"
if ($code -eq 0) {
    $intent = Get-Content -LiteralPath (Join-Path $state "intent.json") -Raw | ConvertFrom-Json
    @{ update_id = $intent.update_id; head_sha = $head; pid = $PID } | ConvertTo-Json -Compress |
        Set-Content -LiteralPath (Join-Path $state "started.json") -Encoding UTF8
}
exit $code
"""

# A "new build" that ends with success without ever writing the started marker.
QUIET_LAUNCHER = "exit 0\n"
# A "new build" that edits a tracked file the update changed, then fails: Git must then refuse the rollback.
DIRTYING_LAUNCHER = r"""
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
Set-Content -LiteralPath (Join-Path $root "src\main.py") -Value "written by the app"
exit 11
"""

# A launcher that does what the real one ends with: it runs ``python -m src.main`` and returns its exit code.
RUNNING_LAUNCHER = r"""
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$head = (& git -C $root rev-parse HEAD).Trim()
Add-Content -LiteralPath (Join-Path $env:STABLENEW_LIVE_UPDATE_DIR "launches.log") -Value $head
Set-Location -LiteralPath $root
& $env:STABLENEW_TEST_PYTHON -m src.main
exit $LASTEXITCODE
"""
# Stand-ins for the app: each records its own and its parent's process id and start time, then stays up.
SILENT_APP = r"""
import json, os, time
from pathlib import Path

import psutil

state = Path(os.environ["STABLENEW_LIVE_UPDATE_DIR"])
me = psutil.Process()
with (state / "apps.log").open("a", encoding="utf-8") as log:
    print(json.dumps([[p.pid, p.create_time()] for p in (me, me.parent())]), file=log)
"""
HUNG_APP = SILENT_APP + "time.sleep(90)\n"
SLOW_APP = (
    SILENT_APP
    + """
time.sleep(4)
intent = json.loads((state / "intent.json").read_text(encoding="utf-8"))
(state / "started.json").write_text(json.dumps({"update_id": intent["update_id"]}), encoding="utf-8")
time.sleep(90)
"""
)
# ``src/__init__.py`` keeps the stand-in ahead of any other package named ``src``.
APP_FILES = {
    "src/__init__.py": "",
    "src/main.py": HUNG_APP,
    "scripts/launch_stablenew.ps1": RUNNING_LAUNCHER,
}

FILES = {
    "src/main.py": "print('v1')\n",
    "scripts/launch_stablenew.ps1": STUB_LAUNCHER,
    "exit_code.txt": "0\n",
}


@pytest.fixture
def repos(tmp_path):
    return make_repos(tmp_path, FILES)


@pytest.fixture
def state(tmp_path):
    path = tmp_path / "live update state"
    path.mkdir()
    return path


def _old_app(seconds: float) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({seconds})"])


def _write_intent(state: Path, old: str, new: str, update_id: str = "u-test-1") -> None:
    intent = {"update_id": update_id, "old_sha": old, "target_sha": new, "record_id": "r1"}
    (state / "intent.json").write_text(json.dumps(intent), encoding="utf-8")


def run_updater(
    repos, state, old_pid, old, new, *, exit_wait=20, health=30, new_health=None, lock_name=None
):
    assert POWERSHELL is not None
    env = {
        **os.environ,
        "STABLENEW_LIVE_UPDATE_DIR": str(state),
        "STABLENEW_TEST_PYTHON": sys.executable,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    completed = subprocess.run(
        [
            POWERSHELL,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(UPDATER),
            "-RepoRoot",
            str(repos.live),
            "-StateDir",
            str(state),
            "-OldPid",
            str(old_pid),
            "-OldSha",
            old,
            "-TargetSha",
            new,
            "-ExitWaitSeconds",
            str(exit_wait),
            "-HealthSeconds",
            str(health),
            "-NewBuildHealthSeconds",
            str(new_health or health),
            # Never the real lock: the owner's StableNew may be running on this PC.
            "-InstanceLockName",
            lock_name or f"Local\\StableNew.Test.{uuid.uuid4().hex}",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    result_path = state / "result.json"
    assert result_path.exists(), completed.stdout + completed.stderr
    return json.loads(result_path.read_text(encoding="utf-8-sig")), completed


def launches(state: Path) -> list[str]:
    path = state / "launches.log"
    if not path.exists():
        return []
    return [
        line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()
    ]


# --- Static contract ----------------------------------------------------------------------------


def _code(path: Path) -> str:
    text = re.sub(r"<#.*?#>", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
    return "\n".join(
        line for line in text.splitlines() if line.strip() and not line.strip().startswith("#")
    )


def _function(code: str, name: str) -> str:
    start = code.index(f"function {name} {{")
    return code[start : code.index("\n}\n", start)]


def test_updater_never_installs_or_touches_origin_and_has_no_other_way_to_end_a_process() -> None:
    code = _code(UPDATER).lower()

    for forbidden in (
        "stop-process",
        "taskkill",
        "terminate",
        "closemainwindow",
        "invoke-cimmethod",
        "invoke-wmimethod",
        "pip",
        "bootstrap",
        "git push",
        "push",
        "--force",
        "reset --hard",
        "clean -",
        "invoke-expression",
        "iex ",
        "remove-item",
    ):
        assert forbidden not in code, forbidden
    assert not re.search(r"(?<![\w.$-])(?:kill|spps)\s", code)  # the aliases of Stop-Process
    assert '"merge", "--ff-only"' in code
    assert '"reset", "--keep"' in code
    assert "launch_stablenew.ps1" in code


def test_updater_can_end_only_the_copy_it_launched_and_only_after_the_deadline() -> None:
    code = _code(UPDATER).lower()
    start_app = _function(code, "start-app")

    assert code.count(".kill(") == 1 and ".kill(" in _function(code, "stop-launchedcopy")
    assert code.count("stop-launchedcopy") == 2  # its definition and the one call
    steps = [
        start_app.index("$process = start-process"),  # what it launched itself
        start_app.index("while ((get-date) -lt $deadline)"),
        start_app.index("-not $endifsilent"),
        start_app.rindex("test-started"),  # one last look at the marker
        start_app.index("stop-launchedcopy -launched $process"),
    ]
    assert steps == sorted(steps)
    assert code.count("-endifsilent") == 1  # only the new build is ever launched with it
    assert "start-app -seconds $newbuildhealthseconds -endifsilent" in code
    # Anything further is reached only below a process already held, never looked up by name.
    assert code.count("get-ciminstance") == 1
    assert 'filter "parentprocessid=$($parent.id)"' in code
    assert "get-process -name" not in code


def test_updater_deadlines_end_before_the_app_calls_the_updater_lost_and_share_its_lock() -> None:
    code = _code(UPDATER)

    def seconds(name: str) -> int:
        return int(re.search(rf"\[int\]\${name} = (\d+)", code).group(1))

    waits = sum(map(seconds, ("ExitWaitSeconds", "NewBuildHealthSeconds", "HealthSeconds")))
    ending = 3 * 60  # launcher, venv redirector and interpreter, each given a minute to end
    assert waits + ending < STALE_INTENT_SECONDS
    assert f'"Local\\{os_lock_name()}"' in code


def test_updater_validates_both_shas_before_any_git_call() -> None:
    code = _code(UPDATER)

    assert "function Invoke-Git" in code
    assert code.index("^[0-9a-f]{40}$") < code.index("Invoke-Git @(")


# --- Behavior (Windows) -------------------------------------------------------------------------


@windows_only
def test_fast_forward_then_relaunch_reports_old_and_new_sha(repos, state):
    old = repos.head
    new = repos.merge_upstream({"src/main.py": "print('v2')\n"})
    git(repos.live, "fetch", "-q", "origin", "main")
    (repos.live / "data").mkdir()
    (repos.live / "data" / "history.db").write_bytes(b"owner state")
    (repos.live / "my-notes.txt").write_text("untracked\n", encoding="utf-8")
    _write_intent(state, old, new)
    app = _old_app(1)

    result, run = run_updater(repos, state, app.pid, old, new)

    assert result["status"] == "applied", run.stdout + run.stderr
    assert (result["old_sha"], result["new_sha"], result["health"]) == (old, new, "confirmed")
    assert result["update_id"] == "u-test-1"
    assert repos.head == new
    assert (repos.live / "src/main.py").read_text(encoding="utf-8") == "print('v2')\n"
    assert (repos.live / "data" / "history.db").read_bytes() == b"owner state"
    assert (repos.live / "my-notes.txt").read_text(encoding="utf-8") == "untracked\n"
    assert launches(state) == [new]
    # START-ROUTE-LOG: the app the updater starts is told who started it.
    assert (state / "started_by.log").read_text(encoding="utf-8-sig").split() == ["by=update"]
    assert git(repos.live, "rev-parse", "origin/main") == new  # origin untouched
    assert git(repos.origin, "rev-parse", "main") == new


@windows_only
def test_a_failed_start_rolls_local_main_back_and_relaunches_the_old_code(repos, state):
    old = repos.head
    new = repos.merge_upstream({"exit_code.txt": "11\n"}, message="breaks the launch")
    git(repos.live, "fetch", "-q", "origin", "main")
    _write_intent(state, old, new)

    result, run = run_updater(repos, state, _old_app(0.5).pid, old, new)

    assert (result["status"], result["reason"]) == ("refused", "rolled_back"), (
        run.stdout + run.stderr
    )
    assert result["old_sha"] == old and result["new_sha"] == old
    assert "11" in result["detail"]
    assert repos.head == old
    assert launches(state) == [new, old]
    assert git(repos.origin, "rev-parse", "main") == new  # origin untouched


@windows_only
def test_target_moved_after_the_old_app_exited_relaunches_unchanged(repos, state):
    old = repos.head
    shown = repos.merge_upstream({"a.txt": "a\n"})
    repos.merge_upstream({"b.txt": "b\n"})
    git(repos.live, "fetch", "-q", "origin", "main")
    _write_intent(state, old, shown)

    result, _run = run_updater(repos, state, _old_app(0.5).pid, old, shown)

    assert (result["status"], result["reason"]) == ("refused", "target_moved")
    assert repos.head == old
    assert launches(state) == [old]  # the owner's app is never left stopped


@windows_only
def test_a_tracked_edit_made_after_the_preflight_is_refused(repos, state):
    old = repos.head
    new = repos.merge_upstream({"a.txt": "a\n"})
    git(repos.live, "fetch", "-q", "origin", "main")
    (repos.live / "src/main.py").write_text("print('edited meanwhile')\n", encoding="utf-8")
    _write_intent(state, old, new)

    result, _run = run_updater(repos, state, _old_app(0.5).pid, old, new)

    assert (result["status"], result["reason"]) == ("refused", "checkout_changed")
    assert repos.head == old
    assert (repos.live / "src/main.py").read_text(encoding="utf-8") == "print('edited meanwhile')\n"
    assert launches(state) == [old]


@windows_only
def test_head_moved_since_the_preflight_is_refused(repos, state):
    old = repos.head
    new = repos.merge_upstream({"a.txt": "a\n"})
    git(repos.live, "fetch", "-q", "origin", "main")
    git(repos.live, "merge", "-q", "--ff-only", new)  # someone updated at the desk meanwhile
    _write_intent(state, old, new)

    result, _run = run_updater(repos, state, _old_app(0.5).pid, old, new)

    assert (result["status"], result["reason"]) == ("refused", "checkout_changed")
    assert launches(state) == [new]


@windows_only
def test_old_app_that_does_not_exit_is_left_alone(repos, state):
    old = repos.head
    new = repos.merge_upstream({"a.txt": "a\n"})
    git(repos.live, "fetch", "-q", "origin", "main")
    _write_intent(state, old, new)
    app = _old_app(60)
    try:
        started = time.monotonic()
        result, _run = run_updater(repos, state, app.pid, old, new, exit_wait=2)

        assert (result["status"], result["reason"]) == ("refused", "old_app_did_not_exit")
        assert time.monotonic() - started < 60
        assert app.poll() is None  # never killed
        assert repos.head == old
        assert launches(state) == []  # the old app is still the running instance
    finally:
        app.kill()
        app.wait(timeout=10)


@windows_only
def test_malformed_sha_is_refused_without_touching_the_checkout(repos, state):
    old = repos.head
    _write_intent(state, old, "main")

    result, _run = run_updater(repos, state, _old_app(0.2).pid, old, "main")

    assert (result["status"], result["reason"]) == ("refused", "invalid_request")
    assert repos.head == old
    assert launches(state) == [old]  # relaunched unchanged


@windows_only
def test_a_new_build_that_ends_cleanly_without_reporting_in_is_rolled_back(repos, state):
    old = repos.head
    new = repos.merge_upstream({"scripts/launch_stablenew.ps1": QUIET_LAUNCHER})
    git(repos.live, "fetch", "-q", "origin", "main")
    _write_intent(state, old, new)

    result, run = run_updater(repos, state, _old_app(0.5).pid, old, new)

    assert (result["status"], result["reason"]) == ("refused", "rolled_back"), (
        run.stdout + run.stderr
    )
    assert "exited:0" in result["detail"]
    assert repos.head == old and launches(state) == [old]


@windows_only
def test_a_rollback_git_refuses_is_reported_and_keeps_the_local_change(repos, state):
    old = repos.head
    new = repos.merge_upstream(
        {"scripts/launch_stablenew.ps1": DIRTYING_LAUNCHER, "src/main.py": "print('v2')\n"}
    )
    git(repos.live, "fetch", "-q", "origin", "main")
    _write_intent(state, old, new)

    result, run = run_updater(repos, state, _old_app(0.5).pid, old, new)

    assert (result["status"], result["reason"]) == ("refused", "rollback_failed"), (
        run.stdout + run.stderr
    )
    assert result["new_sha"] == new and repos.head == new
    assert (repos.live / "src/main.py").read_text(encoding="utf-8").strip() == "written by the app"


@windows_only
def test_a_merge_git_refuses_keeps_the_untracked_file_and_relaunches_the_old_code(repos, state):
    old = repos.head
    new = repos.merge_upstream({"notes.txt": "from upstream\n"})
    git(repos.live, "fetch", "-q", "origin", "main")
    (repos.live / "notes.txt").write_text("mine\n", encoding="utf-8")
    _write_intent(state, old, new)

    result, _run = run_updater(repos, state, _old_app(0.5).pid, old, new)

    assert (result["status"], result["reason"]) == ("refused", "merge_failed")
    assert repos.head == old and launches(state) == [old]
    assert (repos.live / "notes.txt").read_text(encoding="utf-8") == "mine\n"


# --- The health deadline (Windows) --------------------------------------------------------------


def _apps(state: Path) -> list[list[list[float]]]:
    path = state / "apps.log"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [json.loads(line) for line in lines]


def _alive(identity: list[float]) -> bool:
    """Is that very process still running? Windows soon gives an ended process's id to a new one."""

    pid, started = identity
    try:
        return psutil.Process(int(pid)).create_time() == started
    except psutil.Error:  # gone, or the id is now a process that is not ours to read
        return False


def _end_stand_ins(repos, state) -> None:
    """End the stand-in apps a test left running: only those running ``src.main`` in its own checkout."""

    for pid, started in (identity for pair in _apps(state) for identity in pair):
        if not _alive([pid, started]):
            continue
        try:
            process = psutil.Process(int(pid))
            if "src.main" in process.cmdline() and Path(process.cwd()) == repos.live:
                process.kill()
                process.wait(timeout=10)
        except psutil.Error:
            pass


@pytest.fixture
def app_repos(tmp_path, state):
    repos = make_repos(tmp_path, APP_FILES)
    yield repos
    _end_stand_ins(repos, state)


def _update_to(repos, state, files: dict[str, str]) -> tuple[str, str]:
    old = repos.head
    new = repos.merge_upstream(files)
    git(repos.live, "fetch", "-q", "origin", "main")
    _write_intent(state, old, new)
    return old, new


@windows_only
def test_a_new_build_that_never_reports_is_ended_and_rolled_back(app_repos, state):
    old, new = _update_to(app_repos, state, {"a.txt": "a\n"})

    result, run = run_updater(
        app_repos, state, _old_app(0.5).pid, old, new, new_health=20, health=10
    )

    assert (result["status"], result["reason"]) == ("refused", "rolled_back"), (
        run.stdout + run.stderr
    )
    assert "was ended" in result["detail"]
    assert app_repos.head == old and launches(state) == [new, old]
    hung, relaunched = _apps(state)
    assert not any(map(_alive, hung)), f"{hung=} {relaunched=} {result['detail']}"
    # The old build stayed just as silent past its own deadline, and is left running.
    assert result["health"] == "unconfirmed" and all(map(_alive, relaunched))


@windows_only
def test_nothing_more_changes_while_the_single_instance_lock_is_still_held(app_repos, state):
    old, new = _update_to(app_repos, state, {"a.txt": "a\n"})
    name = f"StableNew.Test.{uuid.uuid4().hex}"
    lock = OsInstanceLock(name)
    assert lock.acquire()
    try:
        result, run = run_updater(
            app_repos, state, _old_app(0.5).pid, old, new, new_health=20, lock_name=f"Local\\{name}"
        )
    finally:
        lock.release()

    assert (result["status"], result["reason"]) == ("refused", "rollback_failed"), (
        run.stdout + run.stderr
    )
    assert result["new_sha"] == new and app_repos.head == new
    assert launches(state) == [new]  # nothing relaunched over whatever holds the lock


@windows_only
def test_a_new_build_that_reports_late_but_in_time_is_left_running(app_repos, state):
    old, new = _update_to(app_repos, state, {"src/main.py": SLOW_APP})

    result, run = run_updater(app_repos, state, _old_app(0.5).pid, old, new, new_health=60)

    assert (result["status"], result["health"]) == ("applied", "confirmed"), run.stdout + run.stderr
    assert all(map(_alive, _apps(state)[0]))


# --- LAUNCH-UPDATE-CLI: the intent comes from the headless command, the updater is the unchanged script -----


def _cli_intent(repos, state, old: str, new: str, app_pid: int) -> None:
    from src.app import live_update as lu
    from src.app import live_update_cli as cli

    code = cli.run_update(
        expected_sha=None,
        store=lu.LiveUpdateStore(state),
        preflight=lambda sha: lu.Preflight(True, "", old, new, commits_ahead=1),
        launch_updater=lambda launch: None,  # nothing real is started: the test runs the updater itself
        repo_root=repos.live,
        pid=app_pid,
        app_running=lambda: False,
        out=lambda line: None,
    )
    assert code == 0


@windows_only
def test_an_update_started_by_the_cli_confirms_through_the_apps_started_marker(repos, state):
    old = repos.head
    new = repos.merge_upstream({"src/main.py": "print('v2')\n"})
    git(repos.live, "fetch", "-q", "origin", "main")
    app = _old_app(1)
    _cli_intent(repos, state, old, new, app.pid)
    update_id = json.loads((state / "intent.json").read_text(encoding="utf-8"))["update_id"]

    result, run = run_updater(repos, state, app.pid, old, new)

    assert (result["status"], result["health"]) == ("applied", "confirmed"), run.stdout + run.stderr
    assert result["update_id"] == update_id
    assert repos.head == new


@windows_only
def test_an_update_started_by_the_cli_rolls_back_when_the_new_build_fails(repos, state):
    old = repos.head
    new = repos.merge_upstream({"exit_code.txt": "11\n"}, message="breaks the launch")
    git(repos.live, "fetch", "-q", "origin", "main")
    app = _old_app(0.5)
    _cli_intent(repos, state, old, new, app.pid)

    result, run = run_updater(repos, state, app.pid, old, new)

    assert (result["status"], result["reason"]) == ("refused", "rolled_back"), (
        run.stdout + run.stderr
    )
    assert repos.head == old
