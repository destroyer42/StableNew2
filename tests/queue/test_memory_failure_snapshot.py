"""OOM-SNAPSHOT: an out-of-memory failure records who holds the memory, and nothing else changes."""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.queue import memory_failure_snapshot as memory
from src.queue.job_model import JobStatus
from src.queue.memory_failure_snapshot import CARD, PC, SNAPSHOT_KEY, UNCLEAR, MemoryFailureRecorder
from src.utils import process_inspector_v2 as inspector
from src.utils.gpu_device_health import AcceleratorFault, classify_accelerator_fault
from src.utils.gpu_process_memory import usage_by_pid
from tests.queue.test_webui_outage_containment_171 import Stack, failed, image, wait_for

OOM = "txt2img error: OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB"
DONE = {"success": True, "variants": [{"path": "out/a.png"}]}


def forge_error(text: str = OOM) -> dict[str, Any]:
    return {**failed(http_status=500), "error": text}


@pytest.fixture
def make(tmp_path: Path):
    stacks: list[Stack] = []

    def build(behavior, collect) -> Stack:
        stack = Stack(tmp_path, behavior, up=True)
        stack.coordinator._memory = MemoryFailureRecorder(collect=collect, limit_s=0.2)
        stacks.append(stack)
        return stack

    yield build
    for stack in stacks:
        stack.close()


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("CUDA out of memory. Tried to allocate 20 MiB", CARD),
        ("RuntimeError: CUDA error: out of memory", CARD),
        ("torch.OutOfMemoryError: Allocation on device", CARD),
        ("Allocation on device 0 would exceed allowed memory", CARD),
        ("[enforce fail] DefaultCPUAllocator: not enough memory", PC),
        ("not enough memory: you tried to allocate 4096 bytes", PC),
        ("The paging file is too small for this operation to complete. (os error 1455)", PC),
        ("MemoryError: Unable to allocate 1.2 GiB", PC),
        ("SVDOutOfMemoryError", CARD),
        ("the worker ran out of memory", UNCLEAR),
        ("You do not have CLIP state dict!", None),
        ("CUDA error: unknown error", None),
        ("", None),
    ],
)
def test_the_text_says_which_memory_ran_out(text: str, kind: str | None) -> None:
    assert memory.memory_kind(text) == kind


@pytest.mark.parametrize(
    "text", ["Allocation on device", "The paging file is too small for this operation"]
)
def test_the_new_texts_stay_out_of_the_list_that_decides_about_the_card(text: str) -> None:
    assert memory.memory_kind(text) is not None
    assert classify_accelerator_fault(text) is not AcceleratorFault.OUT_OF_MEMORY


def test_a_memory_failure_is_stored_with_the_job_and_logged_once(make, caplog) -> None:
    stack = make(
        lambda job: DONE if job.job_id == "a" else forge_error(),
        lambda parts: parts.update(cards=[{"free_mib": 10}]),
    )
    stack.submit(image("a"), image("b"))
    with caplog.at_level(logging.WARNING):
        stack.start()
        wait_for(lambda: stack.status("b") is JobStatus.FAILED)

    stored = stack.queue.get_job("b").result["metadata"][SNAPSHOT_KEY]
    assert (stored["memory"], stored["engine"], stored["status"]) == (CARD, "Forge", "ok")
    assert stored["cards"] == [{"free_mib": 10}]
    assert stored["previous_job"]["engine"] == "Forge"
    assert stored["seconds_to_failure"] >= 0
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("OOM_SNAPSHOT")]
    assert len(lines) == 1
    # The logger adds its own context after the snapshot.
    assert json.JSONDecoder().raw_decode(lines[0].split(" | ", 1)[1])[0] == stored


def test_a_raised_memory_error_keeps_the_snapshot_in_its_envelope(make) -> None:
    def explode(_job: Any) -> Any:
        raise RuntimeError("CUDA out of memory")

    stack = make(explode, lambda parts: parts.update(cards="x"))
    stack.submit(image("a"))
    stack.start()
    wait_for(lambda: stack.status("a") is JobStatus.FAILED)
    envelope = stack.queue.get_job("a").error_envelope
    assert envelope.subsystem == "queue"
    assert envelope.context[SNAPSHOT_KEY]["cards"] == "x"


def test_an_ordinary_error_takes_no_snapshot(make) -> None:
    taken: list[Any] = []
    stack = make(lambda job: forge_error("KeyError: 'x'"), taken.append)
    stack.submit(image("a"))
    stack.start()
    wait_for(lambda: stack.status("a") is JobStatus.FAILED)
    assert taken == []
    assert SNAPSHOT_KEY not in stack.queue.get_job("a").result["metadata"]


def _broken(_parts: dict[str, Any]) -> None:
    raise OSError("no counter")


@pytest.mark.parametrize("trouble", ["none", "fails", "hangs"])
def test_holds_and_results_are_the_same_whatever_the_snapshot_does(make, trouble: str) -> None:
    release = threading.Event()

    def hang(parts: dict[str, Any]) -> None:
        parts["pc"] = {"free_mib": 1}
        release.wait(10)

    collect = {"none": lambda parts: None, "fails": _broken, "hangs": hang}[trouble]
    stack = make(lambda job: forge_error(), collect)
    stack.submit(*(image(name) for name in ("a", "b", "c", "d")))
    snapshots: list[dict[str, Any]] = []
    record = stack.coordinator._memory.record_failure
    stack.coordinator._memory.record_failure = lambda job, **failure: (
        snapshots.append(record(job, **failure)) or snapshots[-1]
    )
    started = time.monotonic()
    stack.start()
    try:
        # An engine StableNew does not own: one job fails, the next goes back to its place and the engine is held.
        wait_for(lambda: stack.queue.dispatch_summary()["held_admission"] == 3)
        wait_for(lambda: stack.status("b") is JobStatus.QUEUED)
        assert time.monotonic() - started < 5
    finally:
        release.set()
    assert stack.calls == ["a", "b"]
    assert [stack.status(name) for name in "abcd"] == [
        JobStatus.FAILED,
        JobStatus.QUEUED,
        JobStatus.QUEUED,
        JobStatus.QUEUED,
    ]
    first = stack.queue.get_job("a")
    assert first.error_message == OOM
    assert first.result["metadata"][SNAPSHOT_KEY]["status"] == snapshots[0]["status"]
    shown = [snapshot["status"] for snapshot in snapshots]
    # A stuck read keeps what it had, and is not stacked under a second one.
    assert (
        shown
        == {"none": ["ok"] * 2, "fails": ["failed"] * 2, "hangs": ["timeout", "busy"]}[trouble]
    )
    if trouble == "hangs":
        assert first.result["metadata"][SNAPSHOT_KEY]["pc"] == {"free_mib": 1}


def test_the_snapshot_is_taken_before_the_first_aid_frees_any_memory(make) -> None:
    stack = make(lambda job: DONE, None)
    order: list[str] = []
    stack.coordinator._memory.record_failure = lambda job, **_: order.append("recorded")
    stack.coordinator.first_aid._care.unload = lambda engine: bool(order.append(f"unload {engine}"))
    job = image("a")
    stack.submit(job)
    stack.coordinator.assess(job, result=forge_error())
    assert order == ["recorded", "unload Forge"]


def test_any_other_failure_is_looked_at_after_the_decision(make) -> None:
    stack = make(lambda job: DONE, None)
    order: list[str] = []
    stack.coordinator._brake.assess = lambda job, **_: order.append("decided")
    stack.coordinator._memory.record_failure = lambda job, **_: order.append("recorded")
    stack.coordinator.assess(image("a"), result=forge_error("KeyError: 'x'"))
    assert order == ["decided", "recorded"]


def _process(
    pid: int, parent: int | None, *command: str, rss: float = 100.0
) -> inspector.ProcessInfo:
    return inspector.ProcessInfo(
        pid, parent, "python.exe", command, "C:/secret/work", 1000.0, rss, ()
    )


def test_other_programs_are_named_without_path_or_command_line(monkeypatch) -> None:
    own = [
        _process(1, None, "python", "-m", "src.main", rss=900),
        _process(2, 1, "python", "C:/secret/ComfyUI/main.py", rss=5000),
    ]
    sizes = {1: 0, 2: 9000, 30: 700, 31: 600, 32: 500, 33: 400, 34: 300, 35: 200, 36: 0}

    class Other:
        def __init__(self, pid: int) -> None:
            self.pid = pid

        def name(self) -> str:
            return f"C:\\secret\\folder\\game{self.pid}.exe"

        def cmdline(self) -> list[str]:
            raise AssertionError("another program's command line was read")

        def memory_info(self) -> Any:
            return SimpleNamespace(rss=self.pid * 1024 * 1024)

    monkeypatch.setattr(inspector, "iter_stablenew_like_processes", lambda: iter(own))
    monkeypatch.setattr(memory.psutil, "Process", Other)
    monkeypatch.setattr(memory.psutil, "process_iter", lambda: (Other(pid) for pid in sizes))
    monkeypatch.setattr(memory, "card_memory_by_pid", lambda: sizes)
    monkeypatch.setattr(memory, "read_cards", lambda: ("1.2", [{"free_mib": 5}]))

    parts: dict[str, Any] = {}
    memory.collect_holders(parts)

    assert [(p["pid"], p["kind"], p["card_mib"]) for p in parts["own_processes"]] == [
        (2, "ComfyUI", 9000),
        (1, "app", 0),
    ]
    names = [row["program"] for row in parts["largest_other_card_users"]]
    assert names == ["game30.exe", "game31.exe", "game32.exe", "game33.exe", "game34.exe"]
    assert parts["largest_other_pc_users"][0] == {"program": "game36.exe", "pc_mib": 36}
    assert (parts["driver_now"], parts["cards"]) == ("1.2", [{"free_mib": 5}])
    assert "secret" not in json.dumps(parts)


def test_a_missing_counter_is_said_and_not_guessed(monkeypatch) -> None:
    monkeypatch.setattr(
        inspector, "iter_stablenew_like_processes", lambda: iter([_process(1, None, "python")])
    )
    monkeypatch.setattr(memory.psutil, "process_iter", lambda: iter(()))
    monkeypatch.setattr(memory, "card_memory_by_pid", lambda: None)
    monkeypatch.setattr(memory, "read_cards", lambda: None)
    parts: dict[str, Any] = {}
    memory.collect_holders(parts)
    assert parts["own_processes"][0]["card_mib"] == memory.NOT_AVAILABLE
    for name in ("cards", "driver_now", "card_sum_of_processes_mib", "largest_other_card_users"):
        assert parts[name] == memory.NOT_AVAILABLE


def test_only_the_graphics_card_counts_not_a_built_in_chip() -> None:
    mib = 1024 * 1024
    card, chip = "luid_0x00000000_0x0000AAAA", "luid_0x00000000_0x0000BBBB"
    adapters = [(f"{card}_phys_0", 900 * mib), (f"{chip}_phys_0", 20 * mib)]
    processes = [
        (f"pid_7_{card}_phys_0", 300 * mib),
        (f"pid_7_{chip}_phys_0", 4000 * mib),
        (f"pid_8_{card}_phys_0", 50 * mib),
    ]
    assert usage_by_pid(processes, adapters) == {7: 300, 8: 50}
    assert usage_by_pid(processes, []) is None
