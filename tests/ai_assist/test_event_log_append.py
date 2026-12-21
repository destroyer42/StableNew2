"""The event log is a true append-only log: concurrent writers (threads, objects, processes) never lose records (F5)."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from src.ai_assist.events import MAX_BYTES, EventLog

REPO_ROOT = Path(__file__).resolve().parents[2]


def _ids(log: EventLog, count: int = 100000) -> list[str]:
    return [str(record["request_id"]) for record in log.tail(count)]


def test_one_record_is_one_complete_line_and_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    assert EventLog(path).append({"request_id": "r1", "outcome": "suggestion"})
    assert EventLog(path).append({"request_id": "r2", "outcome": "refused_by_model"})
    lines = path.read_bytes().splitlines()
    assert len(lines) == 2 and all(json.loads(line)["request_id"] for line in lines)
    assert _ids(EventLog(path)) == ["r1", "r2"]


def test_many_log_objects_in_one_process_share_one_lock_and_lose_nothing(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    logs = [EventLog(path) for _ in range(4)]

    def work(index: int) -> None:
        for number in range(25):
            assert logs[index].append({"request_id": f"w{index}-{number}"})

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    ids = _ids(EventLog(path))
    assert len(ids) == 100 and len(set(ids)) == 100


_CHILD = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {root!r})
    from src.ai_assist import events
    from src.ai_assist.events import EventLog
    # Only a give-up limit for a starved runner (the production 2 s limit starved a writer on hosted CI,
    # which then returned False and exited 3); a passing run never waits this long.
    events._WRITER_LOCK_TIMEOUT_S = 60.0
    log = EventLog({path!r})
    ok =all(log.append({{"request_id": "p{index}-" + str(n)}}) for n in range({count}))
    sys.exit(0 if ok else 3)
    """
)


def test_separate_processes_appending_to_the_same_log_lose_no_record(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                _CHILD.format(root=str(REPO_ROOT), path=str(path), index=index, count=60),
            ],
        )
        for index in range(4)
    ]
    assert [process.wait(timeout=300) for process in processes] == [0, 0, 0, 0]
    ids = _ids(EventLog(path))
    assert len(ids) == 240 and len(set(ids)) == 240
    for index in range(4):
        assert [n for n in range(60) if f"p{index}-{n}" in set(ids)] == list(range(60))
    for line in path.read_bytes().splitlines():
        json.loads(line)  # no interleaved or partial line anywhere


def test_a_torn_final_line_is_skipped_and_the_next_record_starts_a_fresh_line(
    tmp_path: Path,
) -> None:
    path = tmp_path / "events.jsonl"
    path.write_bytes(b'{"request_id":"ok"}\n{"request_id":"to')
    log = EventLog(path)
    assert _ids(log) == ["ok"]
    assert log.append({"request_id": "after"})
    assert _ids(log) == ["ok", "after"]
    assert (
        path.read_bytes().endswith(b'{"request_id":"after"}\n') or b'"after"' in path.read_bytes()
    )
    assert log.tail(1)[0]["request_id"] == "after"


def test_a_reader_racing_a_writer_never_raises_and_never_sees_a_partial_record(
    tmp_path: Path,
) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    stop = threading.Event()
    problems: list[BaseException] = []

    def read() -> None:
        reader = EventLog(path)
        try:
            while not stop.is_set():
                for record in reader.tail(50):
                    assert set(record) <= {"utc", "request_id"}
        except BaseException as exc:  # noqa: BLE001 - recorded and asserted below
            problems.append(exc)

    thread = threading.Thread(target=read)
    thread.start()
    for index in range(300):
        assert log.append({"request_id": f"r{index}"})
    stop.set()
    thread.join(20)
    assert not problems
    assert len(_ids(log)) == 300


def test_the_log_rotates_by_size_keeps_one_generation_and_loses_nothing_it_keeps(
    tmp_path: Path,
) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path, max_bytes=2048)
    for index in range(200):
        assert log.append({"request_id": f"r{index:04d}", "reason": "x" * 40})
    rotated = path.with_name(path.name + ".1")
    assert rotated.exists() and path.stat().st_size <= 2048 + 300
    ids = _ids(log)
    assert ids == sorted(ids) and ids[-1] == "r0199"
    assert len(ids) == len(set(ids))
    assert MAX_BYTES > 100 * 1024


def test_a_write_failure_returns_false_and_never_raises(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    assert EventLog(blocked).append({"request_id": "x"}) is False


def test_oversized_or_foreign_fields_are_refused_before_anything_is_written(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    for bad in ({"prompt": "text"}, {"reason": "x" * 200}, {"request_id": ["a"]}):
        with pytest.raises(ValueError):
            log.append(bad)
    assert not path.exists()


def test_torn_tail_repair_cannot_inspect_another_process_mid_append(tmp_path: Path) -> None:
    """Force the old partial-tail/read/complete/prefix ordering without timing sleeps."""
    path = tmp_path / "events.jsonl"
    path.write_bytes(b'{"request_id":"seed"}\n')
    writer = r"""
import os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from src.ai_assist import events
path, sync = Path(sys.argv[2]), Path(sys.argv[3])
def wait(name):
    deadline = time.monotonic() + 20
    while not (sync / name).exists():
        if time.monotonic() > deadline:
            raise RuntimeError("barrier timeout: " + name)
        time.sleep(0.005)
def split_append(target, data):
    with target.open("ab", buffering=0) as handle:
        handle.write(data[:-1])
        os.fsync(handle.fileno())
        (sync / "partial").touch()
        wait("release")
        handle.write(data[-1:])
        os.fsync(handle.fileno())
    (sync / "finished").touch()
events._append_windows = split_append
events._append_posix = split_append
assert events.EventLog(path).append({"request_id": "first"})
"""
    contender = r"""
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from src.ai_assist import events
path, sync = Path(sys.argv[2]), Path(sys.argv[3])
def wait(name):
    deadline = time.monotonic() + 20
    while not (sync / name).exists():
        if time.monotonic() > deadline:
            raise RuntimeError("barrier timeout: " + name)
        time.sleep(0.005)
original = events.EventLog._ends_with_newline
def inspect(self):
    result = original(self)
    (sync / "inspected").touch()
    wait("finished")
    return result
events.EventLog._ends_with_newline = inspect
# Signal the native acquisition attempt when a repaired writer serializes first.
if sys.platform == "win32":
    import msvcrt
    locking = msvcrt.locking
    def attempt(fd, mode, size):
        if mode != msvcrt.LK_UNLCK:
            (sync / "lock-attempt").touch()
        return locking(fd, mode, size)
    msvcrt.locking = attempt
else:
    import fcntl
    flock = fcntl.flock
    def attempt(fd, mode):
        if mode != fcntl.LOCK_UN:
            (sync / "lock-attempt").touch()
        return flock(fd, mode)
    fcntl.flock = attempt
assert events.EventLog(path).append({"request_id": "second"})
"""
    processes = []
    try:
        processes.append(
            subprocess.Popen(
                [sys.executable, "-c", writer, str(REPO_ROOT), str(path), str(tmp_path)]
            )
        )
        _wait_for_test_barrier(tmp_path, ("partial",))
        processes.append(
            subprocess.Popen(
                [sys.executable, "-c", contender, str(REPO_ROOT), str(path), str(tmp_path)]
            )
        )
        _wait_for_test_barrier(tmp_path, ("inspected", "lock-attempt"))
        (tmp_path / "release").touch()
        assert [process.wait(timeout=25) for process in processes] == [0, 0]
        lines = path.read_bytes().splitlines()
        assert len(lines) == 3 and all(lines), lines
        assert [json.loads(line)["request_id"] for line in lines] == ["seed", "first", "second"]
    finally:
        (tmp_path / "release").touch()
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)


def _wait_for_test_barrier(root: Path, names: tuple[str, ...]) -> None:
    import time

    deadline = time.monotonic() + 20
    while not any((root / name).exists() for name in names):
        if time.monotonic() > deadline:
            pytest.fail(f"writer did not reach barrier: {names}")
        time.sleep(0.005)


def test_writer_crash_releases_lock_and_preserves_torn_tail_recovery(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    path.write_bytes(b'{"request_id":"seed"}\n')
    script = r"""
import os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from src.ai_assist.events import _writer_lock
path, sync = Path(sys.argv[2]), Path(sys.argv[3])
with _writer_lock(path):
    with path.open("ab", buffering=0) as handle:
        handle.write(b'{"request_id":"interrupted')
        os.fsync(handle.fileno())
    (sync / "locked").touch()
    time.sleep(120)
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(REPO_ROOT), str(path), str(tmp_path)]
    )
    try:
        _wait_for_test_barrier(tmp_path, ("locked",))
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)
    assert EventLog(path).append({"request_id": "after"})
    assert _ids(EventLog(path)) == ["seed", "after"]
    assert json.loads(path.read_bytes().splitlines()[-1])["request_id"] == "after"
    assert path.with_name(path.name + ".lock").exists()


@pytest.fixture(autouse=True)
def _no_leftover_pending():
    from src.ai_assist import events

    events._PENDING.clear()
    yield
    events._PENDING.clear()


class _FakeLock:
    """Stands in for ``file_writer_lock``: ``busy`` calls time out, the rest take the real lock. No sleeping."""

    def __init__(self, busy: int) -> None:
        self.busy = busy
        self.calls: list[float] = []

    def __call__(self, path, *, timeout):
        from src.utils.file_writer_lock import file_writer_lock

        self.calls.append(timeout)
        if self.busy > 0:
            self.busy -= 1
            raise TimeoutError("File writer lock timed out")
        return file_writer_lock(path, timeout=timeout)


def _on_worker(fn):
    """Run ``fn`` on a non-main thread (the main thread is the Tk thread and never waits)."""

    box: list[object] = []
    thread = threading.Thread(target=lambda: box.append(fn()))
    thread.start()
    thread.join()
    return box[0]


def test_busy_lock_succeeds_on_the_second_try(tmp_path: Path, monkeypatch) -> None:
    from src.ai_assist import events

    path = tmp_path / "events.jsonl"
    fake = _FakeLock(busy=1)
    monkeypatch.setattr(events, "file_writer_lock", fake)
    assert _on_worker(lambda: EventLog(path).append({"request_id": "a"})) is True
    assert fake.calls == [events._WRITER_LOCK_TIMEOUT_S] * 2
    assert _ids(EventLog(path)) == ["a"]


def test_three_busy_tries_keep_the_record_and_the_next_write_saves_both_in_order(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    from src.ai_assist import events

    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    fake = _FakeLock(busy=3)
    monkeypatch.setattr(events, "file_writer_lock", fake)
    assert _on_worker(lambda: log.append({"request_id": "first"})) is False
    assert len(fake.calls) == 3 and log.pending_count() == 1 and not path.exists()
    assert "kept for the next write" in caplog.text
    assert _on_worker(lambda: log.append({"request_id": "second"})) is True
    assert _ids(EventLog(path)) == ["first", "second"] and log.pending_count() == 0
    assert _on_worker(lambda: log.append({"request_id": "third"})) is True
    assert _ids(EventLog(path)) == ["first", "second", "third"]


def test_the_main_thread_makes_one_immediate_try_and_never_waits(
    tmp_path: Path, monkeypatch
) -> None:
    from src.ai_assist import events

    monkeypatch.setattr(events, "_on_tk_thread", lambda: True)

    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    fake = _FakeLock(busy=5)
    monkeypatch.setattr(events, "file_writer_lock", fake)
    assert log.append({"request_id": "tk"}) is False
    assert fake.calls == [0.0] and log.pending_count() == 1
    fake.busy = 0
    assert log.flush_pending() is True
    assert _ids(EventLog(path)) == ["tk"]


def test_main_thread_does_not_wait_for_a_thread_holding_the_in_process_lock(
    tmp_path: Path, monkeypatch
) -> None:
    from src.ai_assist import events

    monkeypatch.setattr(events, "_on_tk_thread", lambda: True)
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    with log._lock:
        assert log.append({"request_id": "tk"}) is False
    assert log.pending_count() == 1
    assert log.append({"request_id": "next"}) is True
    assert _ids(EventLog(path)) == ["tk", "next"]


def test_memory_limit_drops_the_oldest_and_logs_a_count(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    from src.ai_assist import events

    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    monkeypatch.setattr(events, "_MAX_PENDING", 3)
    monkeypatch.setattr(events, "file_writer_lock", _FakeLock(busy=1000))
    for number in range(5):
        _on_worker(lambda number=number: log.append({"request_id": f"r{number}"}))
    assert log.pending_count() == 3
    assert "dropped 1 oldest" in caplog.text
    monkeypatch.undo()
    assert _on_worker(lambda: log.append({"request_id": "last"})) is True
    assert _ids(EventLog(path)) == ["r2", "r3", "r4", "last"]


def test_a_failed_write_is_not_repeated(tmp_path: Path, monkeypatch) -> None:
    from src.ai_assist import events

    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    assert _on_worker(lambda: log.append({"request_id": "one"})) is True
    real = events._append_posix if sys.platform != "win32" else events._append_windows
    state = {"fail": True}

    def flaky(target, data):
        if state["fail"]:
            state["fail"] = False
            raise OSError("disk hiccup")
        real(target, data)

    monkeypatch.setattr(
        events, "_append_windows" if sys.platform == "win32" else "_append_posix", flaky
    )
    assert _on_worker(lambda: log.append({"request_id": "two"})) is False
    assert _on_worker(lambda: log.append({"request_id": "three"})) is True
    assert _ids(EventLog(path)) == ["one", "two", "three"]


def test_two_writers_with_a_busy_lock_keep_every_record_once(tmp_path: Path, monkeypatch) -> None:
    from src.ai_assist import events

    path = tmp_path / "events.jsonl"
    fake = _FakeLock(busy=0)
    real_call = fake.__call__
    counter = {"n": 0}
    guard = threading.Lock()

    def sometimes_busy(target, *, timeout):
        with guard:
            counter["n"] += 1
            busy = counter["n"] % 4 == 0
        if busy:
            raise TimeoutError("busy")
        return real_call(target, timeout=timeout)

    monkeypatch.setattr(events, "file_writer_lock", sometimes_busy)

    def work(index: int) -> None:
        log = EventLog(path)
        for number in range(30):
            log.append({"request_id": f"w{index}-{number}"})

    threads = [threading.Thread(target=work, args=(i,)) for i in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    monkeypatch.undo()
    assert EventLog(path).flush_pending() is True
    ids = _ids(EventLog(path))
    assert len(ids) == len(set(ids)) == 60
    for index in range(2):
        mine = [i for i in ids if i.startswith(f"w{index}-")]
        assert mine == [f"w{index}-{n}" for n in range(30)]


def test_writer_lock_timeout_is_visible_and_the_record_waits_for_the_next_write(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    from src.ai_assist import events
    from src.utils.file_writer_lock import file_writer_lock

    path = tmp_path / "events.jsonl"
    with file_writer_lock(path, timeout=1.0):
        monkeypatch.setattr(events, "_WRITER_LOCK_TIMEOUT_S", 0.0)
        assert _on_worker(lambda: EventLog(path).append({"request_id": "blocked"})) is False
    assert not path.exists()
    assert "kept for the next write" in caplog.text
    assert _on_worker(lambda: EventLog(path).append({"request_id": "after"}))
    assert _ids(EventLog(path)) == ["blocked", "after"]


def test_tk_append_returns_at_once_while_a_worker_is_in_its_retries_and_order_is_kept(
    tmp_path: Path, monkeypatch
) -> None:
    from src.ai_assist import events

    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    entered, release = threading.Event(), threading.Event()
    real = events._writer_lock

    def held(target, timeout=None):
        entered.set()
        assert release.wait(10)
        return real(target, timeout)

    monkeypatch.setattr(events, "_writer_lock", held)
    worker = threading.Thread(target=lambda: log.append({"request_id": "w1"}))
    worker.start()
    assert entered.wait(10)
    monkeypatch.setattr(events, "_on_tk_thread", lambda: True)
    assert log.append({"request_id": "tk1"}) is False  # returned without waiting for the worker
    release.set()
    worker.join()
    monkeypatch.undo()
    assert _on_worker(lambda: log.append({"request_id": "w2"})) is True
    assert _ids(EventLog(path)) == ["w1", "tk1", "w2"]
