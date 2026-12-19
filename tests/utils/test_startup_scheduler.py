"""AUDIT-23B: the startup scheduler, driven with a fake clock and no Tk."""

from __future__ import annotations

import threading

from src.utils.startup_scheduler import StartupScheduler


class FakeRoot:
    """Records ``after`` calls; ``advance`` runs the due ones in time order."""

    def __init__(self) -> None:
        self.now = 0
        self.pending: dict[str, tuple[int, object]] = {}
        self.idle: list[object] = []
        self._n = 0
        self.cancelled_ids: list[str] = []

    def after_idle(self, fn):
        self.idle.append(fn)

    def after(self, ms, fn):
        self._n += 1
        ident = f"t{self._n}"
        self.pending[ident] = (self.now + ms, fn)
        return ident

    def after_cancel(self, ident):
        self.cancelled_ids.append(ident)
        self.pending.pop(ident, None)

    def run_idle(self):
        callbacks, self.idle = self.idle, []
        for fn in callbacks:
            fn()

    def advance(self, ms):
        target = self.now + ms
        while True:
            due = sorted((t, i) for i, (t, _f) in self.pending.items() if t <= target)
            if not due:
                break
            t, ident = due[0]
            self.now = t
            _t, fn = self.pending.pop(ident)
            fn()
        self.now = target


def _scheduler(names, log, root=None):
    root = root or FakeRoot()
    sched = StartupScheduler(root, first_gap_ms=1000, gap_ms=500)
    for name in names:
        sched.add(name, lambda n=name: log.append((n, root.now)))
    return root, sched


def test_nothing_runs_before_first_idle_and_gap() -> None:
    log: list = []
    root, sched = _scheduler(["a", "b"], log)
    sched.start()
    root.advance(5000)
    assert log == []  # the window has not reported idle yet
    root.run_idle()
    root.advance(999)
    assert log == []
    root.advance(1)
    assert log == [("a", 5000 + 1000)]


def test_steps_run_in_order_one_per_gap() -> None:
    log: list = []
    root, sched = _scheduler(["lora", "site", "gateway", "gpu"], log)
    sched.start()
    root.run_idle()
    root.advance(10_000)
    assert [n for n, _ in log] == ["lora", "site", "gateway", "gpu"]
    times = [t for _, t in log]
    assert times == [1000, 1500, 2000, 2500]
    assert sched.ran == ["lora", "site", "gateway", "gpu"]


def test_cancel_before_first_step_runs_nothing() -> None:
    log: list = []
    root, sched = _scheduler(["a", "b"], log)
    sched.start()
    root.run_idle()
    sched.cancel()
    root.advance(10_000)
    assert log == []


def test_cancel_mid_way_skips_the_rest_and_stop_drops_the_timer() -> None:
    log: list = []
    root, sched = _scheduler(["a", "b", "c"], log)
    sched.start()
    root.run_idle()
    root.advance(1000)
    assert [n for n, _ in log] == ["a"]
    sched.cancel()
    root.advance(10_000)
    assert [n for n, _ in log] == ["a"]
    sched.stop()
    assert sched.skipped == ["b", "c"]


def test_stop_cancels_the_pending_timer() -> None:
    log: list = []
    root, sched = _scheduler(["a", "b"], log)
    sched.start()
    root.run_idle()
    root.advance(1000)
    pending_before = list(root.pending)
    sched.stop()
    assert set(root.cancelled_ids) == set(pending_before)
    assert root.pending == {}


def test_cancel_is_safe_from_another_thread_and_started_after_cancel_never_runs() -> None:
    log: list = []
    root, sched = _scheduler(["a"], log)
    worker = threading.Thread(target=sched.cancel)  # what the shutdown listener does
    worker.start()
    worker.join()
    assert sched.cancelled
    sched.start()
    root.run_idle()
    root.advance(10_000)
    assert log == []


def test_a_failing_step_does_not_stop_the_next() -> None:
    root = FakeRoot()
    sched = StartupScheduler(root, first_gap_ms=10, gap_ms=10)
    seen: list[str] = []

    def boom() -> None:
        raise RuntimeError("scan could not start")

    sched.add("bad", boom)
    sched.add("good", lambda: seen.append("good"))
    sched.start()
    root.run_idle()
    root.advance(100)
    assert seen == ["good"]
    assert sched.ran == ["good"]
