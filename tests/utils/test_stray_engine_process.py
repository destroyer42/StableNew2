"""OOM-FIRST-AID: only a process with a gone StableNew's launch token is a leftover engine. No real process is touched."""

from __future__ import annotations

import os
from types import SimpleNamespace

import psutil
import pytest

from src.utils import stray_engine_process as strays
from src.utils.managed_process import OWNER_TOKEN_ENV

FORGE_CMD = ("python.exe", "launch.py", "--api")


class Host:
    """A made-up process list; ``stops`` is what was asked to end."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.rows: dict[int, dict] = {}
        self.stops: list[tuple[str, int]] = []
        self.survives = False
        monkeypatch.setattr(strays.inspector, "iter_python_processes", self.listed)
        monkeypatch.setattr(strays, "_engine_of", lambda process: self.rows[process.pid]["engine"])
        monkeypatch.setattr(strays.psutil, "Process", self.process)
        monkeypatch.setattr(strays.psutil, "wait_procs", self.wait)

    def add(
        self,
        pid: int,
        *,
        engine: str = "Forge",
        created: float = 100.0,
        token: str = "",
        mb: float = 512.0,
    ):
        self.rows[pid] = {"engine": engine, "created": created, "token": token, "mb": mb}

    def listed(self):
        return [
            SimpleNamespace(
                pid=pid, create_time=row["created"], rss_mb=row["mb"], cmdline=FORGE_CMD, cwd=""
            )
            for pid, row in self.rows.items()
        ]

    def process(self, pid: int):
        if pid not in self.rows:
            raise psutil.NoSuchProcess(pid)
        row = self.rows[pid]
        return SimpleNamespace(
            pid=pid,
            environ=lambda: {OWNER_TOKEN_ENV: row["token"]} if row["token"] else {},
            create_time=lambda: row["created"],
            terminate=lambda: self.stops.append(("terminate", pid)),
            kill=lambda: self.stops.append(("kill", pid)),
        )

    def wait(self, handles, timeout):
        return ([], handles) if self.survives else (handles, [])


@pytest.fixture
def host(monkeypatch):
    return Host(monkeypatch)


def test_an_engine_without_our_token_is_never_named(host) -> None:
    host.add(10)
    host.add(11, token="not-a-pid")
    assert strays.find() is None


def test_an_engine_of_a_running_stablenew_is_not_a_stray(host) -> None:
    host.add(50, engine="", created=10.0)  # the StableNew that launched it
    host.add(10, token="50-abc")
    host.add(11, token=f"{os.getpid()}-abc")
    assert strays.find() is None


def test_a_launcher_pid_that_was_used_again_does_not_protect_the_stray(host) -> None:
    host.add(50, engine="", created=500.0)  # younger than the engine, so not its launcher
    host.add(10, token="50-abc")
    assert strays.find().pid == 10


def test_the_processes_of_one_launch_are_one_stray_and_the_largest_is_named(host) -> None:
    host.add(10, token="50-abc", created=100.0, mb=10)
    host.add(12, token="50-abc", created=101.0, mb=4000)
    host.add(20, token="60-def", engine="ComfyUI", mb=900)
    found = strays.find()
    assert (found.engine, found.pid, found.pc_mib) == ("Forge", 10, 4010)
    assert "/" not in found.label and "Forge left over" in found.label


def test_stop_ends_exactly_that_launch(host) -> None:
    host.add(10, token="50-abc")
    host.add(12, token="50-abc", created=101.0)
    host.add(20, token="60-def")
    assert strays.stop(strays.StrayEngine("Forge", 10, 100.0, 1)) == strays.STOPPED
    assert host.stops == [("terminate", 10), ("terminate", 12)]


@pytest.mark.parametrize("change", ["ended", "pid_used_again", "launcher_runs"])
def test_stop_proves_everything_again_first(host, change) -> None:
    host.add(10, token="50-abc")
    shown = strays.find()
    if change == "ended":
        del host.rows[10]
    elif change == "pid_used_again":
        host.rows[10]["created"] = 900.0
    else:
        host.add(50, engine="", created=10.0)
    assert strays.stop(shown) == strays.GONE
    assert host.stops == []


def test_a_process_that_will_not_end_is_reported(host) -> None:
    host.add(10, token="50-abc")
    host.survives = True
    assert strays.stop(strays.find()) == strays.FAILED
    assert host.stops == [("terminate", 10), ("kill", 10)]


@pytest.mark.parametrize("inherited", ["", "999999-old", f"{os.getpid()}-mine"])
def test_every_contained_launch_carries_this_applications_own_token(monkeypatch, inherited) -> None:
    from src.utils import managed_process

    seen: list[dict[str, str]] = []

    def popen(_command, **options):
        seen.append(options["env"])
        raise OSError("not started")

    monkeypatch.setattr(managed_process.subprocess, "Popen", popen)
    env = {"A": "1", **({OWNER_TOKEN_ENV: inherited} if inherited else {})}
    with pytest.raises(OSError, match="not started"):
        managed_process.launch_contained(
            ["x"],
            label="test",
            required=False,
            container=managed_process.NullProcessContainer("test", None),
            env=env,
        )
    assert seen[0]["A"] == "1" and seen[0][OWNER_TOKEN_ENV].startswith(f"{os.getpid()}-")
    assert env.get(OWNER_TOKEN_ENV, "") == inherited  # the caller's mapping is not changed
    assert (seen[0][OWNER_TOKEN_ENV] == inherited) is inherited.endswith("mine")
