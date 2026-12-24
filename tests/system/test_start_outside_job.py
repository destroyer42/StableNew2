"""APP-SURVIVES-CLAUDE-RESTART: StableNew outlives the program that started it.

Real processes and a real Windows job object that ends its members when it closes, as a desktop app's can. Everything
started here is a stand-in from a disposable folder; no StableNew, no live checkout and no real state folder is touched.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

import psutil
import pytest

from src.utils import start_outside_job as soj
from tests.system.test_launch_stablenew_180 import _make_checkout, template_venv  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects")

# Reports who it is, then stays up for a while (never forever, should a test fail to end it).
STAND_IN = """\
import json, os, sys, time
from pathlib import Path

out = Path(os.environ["STUB_RECORD"])
record = {
    "pid": os.getpid(), "parent": os.getppid(), "argv": sys.argv[1:], "cwd": os.getcwd(),
    "env": {k: v for k, v in os.environ.items() if k.startswith(("STABLENEW_", "STUB_", "TEMP", "PATH"))},
}
out.with_suffix(".tmp").write_text(json.dumps(record), encoding="utf-8")
os.replace(out.with_suffix(".tmp"), out)
time.sleep(float(os.environ.get("STUB_SECONDS", "90")))
raise SystemExit(int(os.environ.get("STUB_EXIT", "0")))
"""

STAND_IN_UPDATER = r"""
param($RepoRoot, $StateDir, $OldPid, $OldSha, $TargetSha)
@{ update_id = $env:STUB_UPDATE_ID; pid = $PID } | ConvertTo-Json -Compress |
    Set-Content -LiteralPath (Join-Path $StateDir "progress.json") -Encoding UTF8
Start-Sleep -Seconds 90
"""

UPDATE_CALLER = """\
import logging, os, sys, time
from pathlib import Path

from src.app import live_update as lu

logging.basicConfig(level=logging.WARNING)
state = Path(sys.argv[1])
lu.UPDATER_SCRIPT = Path(sys.argv[2])
lu.launch_updater_process(lu.UpdaterLaunch(state, state, 0, "a" * 40, "b" * 40, "u-1"))
(state / "returned").write_text("yes")
time.sleep(90)
"""


class CallersJob:
    """A desktop app in small: its members cannot leave, and closing it ends them."""

    def __init__(self) -> None:
        from src.utils import win_jobobject as wj

        self._wj = wj
        self._handle = wj.kernel32.CreateJobObjectW(None, None)
        limits = wj.JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        limits.BasicLimitInformation.LimitFlags = wj.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        assert wj.kernel32.SetInformationJobObject(
            self._handle,
            wj.JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(limits),
            ctypes.sizeof(limits),
        )

    def start(self, command, **options) -> subprocess.Popen:
        process = subprocess.Popen(
            command,
            creationflags=0x00000004 | 0x08000000,  # suspended, no window
            stdin=subprocess.DEVNULL,
            **options,
        )
        handle = int(process._handle)
        assert self._wj.kernel32.AssignProcessToJobObject(self._handle, handle)
        assert self._wj.ntdll.NtResumeProcess(handle) == 0
        return process

    def close(self) -> None:
        if self._handle:
            self._wj.kernel32.CloseHandle(self._handle)
            self._handle = None


@pytest.fixture
def job():
    value = CallersJob()
    yield value
    value.close()


@pytest.fixture
def started():
    """Ids of the stand-ins that left the job; ended here, with the venv redirector above them."""

    held: list[psutil.Process] = []
    yield held
    for process in held:
        with suppress(psutil.Error):
            process.kill()
            process.wait(timeout=10)


def _read(path: Path, process: subprocess.Popen, seconds: float = 90.0) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with suppress(OSError, ValueError):
            return json.loads(path.read_text(encoding="utf-8-sig"))
        time.sleep(0.1)
    raise AssertionError(f"no {path.name}; the caller's exit code is {process.poll()}")


@pytest.fixture
def checkout(tmp_path, template_venv):  # noqa: F811
    value = _make_checkout(tmp_path, template_venv)
    (value.root / "src" / "main.py").write_text(STAND_IN, encoding="utf-8")
    value.env["STUB_WORD"] = "Größe = 1; ünï"
    return value


def _launcher(checkout, *args: str) -> str:
    # What Start-Process on the .bat runs.
    words = [str(checkout.root / "scripts" / "launch_stablenew.bat"), *args]
    return 'cmd.exe /d /s /c "' + " ".join(f'"{word}"' for word in words) + '"'


@windows_only
def test_a_program_started_the_plain_way_ends_with_the_callers_job(job, tmp_path) -> None:
    """The fault itself: nothing asked the stand-in to stop, and it is gone."""

    env = {**os.environ, "STUB_RECORD": str(tmp_path / "record.json")}
    process = job.start([sys._base_executable, "-c", STAND_IN], env=env)
    stand_in = psutil.Process(_read(tmp_path / "record.json", process)["pid"])

    job.close()

    stand_in.wait(timeout=20)
    assert process.wait(timeout=20) is not None


@windows_only
def test_the_app_started_by_the_launcher_outlives_the_callers_job(job, checkout, started) -> None:
    caller = job.start(
        _launcher(checkout, "--flag", "value with space"), cwd=checkout.work, env=checkout.env
    )
    record = _read(checkout.record, caller)
    app = psutil.Process(record["pid"])
    started += [app, *([app.parent()] if app.parent() else [])]
    assert caller.poll() is None  # the launcher still waits for the app, as before

    job.close()
    caller.wait(timeout=20)
    time.sleep(1.0)

    assert app.is_running()
    assert record["argv"] == ["--flag", "value with space"]
    assert os.path.samefile(record["cwd"], checkout.root)
    assert record["env"]["STUB_WORD"] == checkout.env["STUB_WORD"]
    for name in ("PATH", "TEMP"):
        assert record["env"][name] == checkout.env[name]
    assert record["env"]["STABLENEW_START_ROUTE"].startswith("outside: left the calling program")


@windows_only
def test_the_launcher_returns_the_exit_code_of_an_app_outside_the_job(job, checkout) -> None:
    checkout.env.update(STUB_SECONDS="0", STUB_EXIT="7")

    caller = job.start(
        _launcher(checkout), cwd=checkout.work, env=checkout.env, stdout=subprocess.PIPE
    )
    output, _ = caller.communicate(timeout=120)

    assert caller.returncode == 7
    assert b"outside the calling program" in output


@windows_only
def test_a_launcher_that_cannot_leave_the_job_says_so_and_still_starts_the_app(
    job, checkout
) -> None:
    helper = checkout.root / "scripts" / "start_outside_job.ps1"
    text = helper.read_text(encoding="utf-8")
    helper.write_text(text.replace("-ClassName Win32_Process -M", "-ClassName No_Such_Class -M"))
    checkout.env.update(STUB_SECONDS="0", STUB_EXIT="7")

    caller = job.start(
        _launcher(checkout), cwd=checkout.work, env=checkout.env, stdout=subprocess.PIPE
    )
    output, _ = caller.communicate(timeout=120)

    assert caller.returncode == 7
    assert b"WARNING: StableNew will be ended when the program that started it closes" in output
    assert _read(checkout.record, caller)["env"]["STABLENEW_START_ROUTE"].startswith("inside: ")


@windows_only
def test_the_updaters_launcher_keeps_the_app_as_its_own_child(job, checkout) -> None:
    """The updater finds a hung build by its parent, so its launcher must not hand the start over."""

    checkout.env.update(STUB_SECONDS="0", STABLENEW_START_DIRECT="1")

    caller = job.start(_launcher(checkout), cwd=checkout.work, env=checkout.env)
    assert caller.wait(timeout=120) == 0

    env = _read(checkout.record, caller)["env"]
    assert env["STABLENEW_START_ROUTE"].startswith("inside: the updater could not leave")
    assert "STABLENEW_START_DIRECT" not in env


@windows_only
def test_the_live_updater_outlives_the_callers_job(job, tmp_path, started) -> None:
    state = tmp_path / "live update state"
    state.mkdir()
    script = tmp_path / "stand_in_updater.ps1"
    script.write_text(STAND_IN_UPDATER, encoding="utf-8")
    log = tmp_path / "caller.log"
    env = {**os.environ, "STUB_UPDATE_ID": "u-1", "PYTHONPATH": str(ROOT)}
    with log.open("wb") as sink:
        caller = job.start(
            [sys.executable, "-c", UPDATE_CALLER, str(state), str(script)],
            cwd=ROOT,
            env=env,
            stdout=sink,
            stderr=sink,
        )
    updater = psutil.Process(_read(state / "progress.json", caller)["pid"])
    started.append(updater)
    deadline = time.monotonic() + 30
    while not (state / "returned").exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert (state / "returned").exists(), log.read_text(errors="replace")

    job.close()
    caller.wait(timeout=20)
    time.sleep(1.0)

    assert updater.is_running()
    assert "could not leave" not in log.read_text(errors="replace")


@windows_only
def test_an_updater_that_cannot_leave_is_started_once_and_reported(tmp_path, monkeypatch) -> None:
    calls = tmp_path / "calls.txt"
    script = tmp_path / "once.ps1"
    script.write_text(f'Add-Content -LiteralPath "{calls}" -Value "ran"\n', encoding="utf-8")
    monkeypatch.setattr(soj, "_release_if_outside", lambda process: False)
    monkeypatch.setattr(soj, "HELPER_SCRIPT", tmp_path / "missing.ps1")
    powershell = shutil.which("powershell.exe")
    argv = [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]

    process, reason = soj.start_outside_job(argv, creationflags=0x08000000, cwd=tmp_path)

    assert reason
    assert process.wait(timeout=60) == 0
    assert calls.read_text().split() == ["ran"]


@pytest.mark.parametrize(
    ("route", "started_by", "facts", "level", "expected"),
    [
        (
            "outside: started from Explorer",
            "",
            ("powershell.exe", False),
            logging.INFO,
            "outside: started from Explorer; started by=launch script; parent=powershell.exe; in job object=no",
        ),
        (
            "outside: the launcher is in no job object",
            "update",
            ("powershell.exe", False),
            logging.INFO,
            "started by=update tool; parent=powershell.exe; in job object=no",
        ),
        (
            "outside: left the calling program's job object (started by Windows, WMI)",
            "",
            ("WmiPrvSE.exe", False),
            logging.INFO,
            "started by=launch script; parent=WmiPrvSE.exe",
        ),
        (
            "inside: no way out",
            "",
            ("cmd.exe", True),
            logging.WARNING,
            "in job object=yes. StableNew is ended when that program closes.",
        ),
        (
            "",
            "",
            ("Code.exe", True),
            logging.INFO,
            "not through the launcher; started by=other; parent=Code.exe; in job object=yes",
        ),
        ("", "", ("", None), logging.INFO, "parent=unknown; in job object=unknown"),
    ],
)
def test_the_log_says_how_the_app_was_started(
    monkeypatch, caplog, route, started_by, facts, level, expected
) -> None:
    monkeypatch.setattr(soj, "_route_logged", False)
    monkeypatch.setattr(soj, "_start_facts", lambda: facts)
    monkeypatch.setenv(soj.START_ROUTE_ENV, route)
    monkeypatch.setenv(soj.STARTED_BY_ENV, started_by)

    with caplog.at_level(logging.INFO, logger=soj.logger.name):
        soj.log_start_route()
        soj.log_start_route()

    assert [record.levelno for record in caplog.records] == [level]  # written once
    assert caplog.records[0].getMessage().startswith("Start route: ")
    assert expected in caplog.records[0].getMessage()
    # not for the programs StableNew starts
    assert soj.START_ROUTE_ENV not in os.environ
    assert soj.STARTED_BY_ENV not in os.environ


@pytest.mark.parametrize(
    "path",
    [
        r"C:\Users\someone\AppData\helper.ps1",
        r"\\server\share\helper.ps1",
        "/home/someone/helper.ps1",
    ],
)
def test_the_start_route_line_holds_no_path(path) -> None:
    line = soj.start_route_line(
        f"inside: could not leave: cannot open '{path}' now", "", path, True
    )

    assert "someone" not in line and "server" not in line
    assert "<path>" in line and "parent=helper.ps1;" in line


def test_the_start_facts_skip_the_venvs_own_python(monkeypatch) -> None:
    class Fake:
        def __init__(self, pid, name, parent=None) -> None:
            self.pid, self._name, self._parent = pid, name, parent

        def name(self) -> str:
            return self._name

        def parent(self):
            return self._parent

    shell = Fake(1, "powershell.exe")
    redirector = Fake(2, "python.exe", shell)
    app = Fake(3, "python.exe", redirector)
    asked: list[int] = []
    monkeypatch.setattr(soj.psutil, "Process", lambda pid: app)
    monkeypatch.setattr(soj, "_process_in_job", lambda pid: bool(asked.append(pid)))

    assert soj._start_facts() == ("powershell.exe", False)
    assert asked == [redirector.pid]  # the venv's own job is not the caller's


@windows_only
def test_the_start_facts_of_this_process_can_be_read() -> None:
    parent, in_job = soj._start_facts()

    assert parent and "\\" not in parent
    assert isinstance(in_job, bool)
