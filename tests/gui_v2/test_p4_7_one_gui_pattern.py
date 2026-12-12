"""P4-7: one GUI background-work pattern - a bounded, tracked pool; decoding and saving stay off the Tk thread."""

from __future__ import annotations

import ast
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts import media_image_decode
from src.gui.view_contracts.background_work import (
    BackgroundWorkRunner,
    WorkOutcome,
    pooled_spawn,
)
from src.gui.view_contracts.media_image_decode import decode_inspection_image
from src.utils.bounded_work_pool import BoundedWorkPool, get_gui_work_pool
from src.utils.lru_cache import LruCache
from src.utils.thread_registry import get_thread_registry
from tests.helpers.process_state import reset_process_global_runtime_state

ROOT = Path(__file__).resolve().parents[2]


def _wait(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert predicate(), "condition was not met in time"


def _pump(root, predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        root.update()
        time.sleep(0.005)
    assert predicate(), "condition was not met in time"


# --------------------------------------------------------------------------- the pool


def test_pool_never_runs_more_than_its_bound_and_finishes_everything() -> None:
    pool = BoundedWorkPool(max_workers=3, idle_seconds=0.2)
    gate = threading.Event()
    done: list[int] = []

    def job(index: int) -> int:
        gate.wait(5)
        done.append(index)
        return index

    futures = [pool.submit(job, index, name=f"job-{index}") for index in range(12)]
    _wait(lambda: pool.stats()["running"] == 3)
    time.sleep(0.05)  # a fourth worker, if the bound leaked, would have started by now
    assert pool.stats()["running"] == 3 and pool.stats()["queued"] == 9
    gate.set()
    assert sorted(future.result(5) for future in futures) == list(range(12))
    assert pool.stats()["peak_running"] == 3
    assert pool.stats()["threads_started"] <= 3


def test_pool_workers_are_registry_tracked_non_daemon_and_exit_when_idle() -> None:
    pool = BoundedWorkPool(max_workers=2, idle_seconds=0.05, name_prefix="p4-7-tracked")
    seen: dict[str, object] = {}

    def probe() -> None:
        thread = threading.current_thread()
        seen["name"] = thread.name
        seen["daemon"] = thread.daemon

    pool.submit(probe, name="probe").result(5)
    assert seen["daemon"] is False
    tracked = {entry.name for entry in get_thread_registry().get_active_threads()}
    assert seen["name"] in tracked or pool.stats()["workers"] == 0  # tracked while alive
    _wait(lambda: pool.stats()["workers"] == 0)  # no lingering idle threads


class _ShuttingDownRegistry:
    """The real registry, with an app-shutdown flag the test controls."""

    def __init__(self) -> None:
        self.shutting_down = False
        self._real = get_thread_registry()

    def spawn(self, **kwargs):
        return self._real.spawn(**kwargs)

    def add_shutdown_listener(self, listener):
        return lambda: None

    def is_shutdown_requested(self) -> bool:
        return self.shutting_down


def test_two_jobs_queued_together_do_not_share_the_only_idle_worker() -> None:
    pool = BoundedWorkPool(max_workers=3, idle_seconds=5.0)
    pool.submit(lambda: None, name="warm up").result(5)
    _wait(lambda: pool.stats()["idle"] == 1)
    gate = threading.Event()
    try:
        slow = pool.submit(gate.wait, 5, name="slow")
        assert pool.submit(lambda: "quick", name="quick").result(2) == "quick"
        assert not slow.done()
    finally:
        gate.set()
        pool.stop()


def test_the_per_test_reset_leaves_a_shared_pool_that_still_stops_with_the_registry() -> None:
    """The reset clears the registry's listeners; a pool an earlier test used must not keep workers waiting."""
    get_gui_work_pool().submit(lambda: None, name="earlier test").result(5)
    reset_process_global_runtime_state()
    gate = threading.Event()
    jobs = [get_gui_work_pool().submit(gate.wait, 5, name=f"job {n}") for n in range(2)]
    _wait(lambda: get_gui_work_pool().stats()["running"] == 2)
    gate.set()
    assert [job.result(5) for job in jobs] == [True, True]
    assert get_thread_registry().shutdown_all(timeout=2.0)["timeout"] == 0


def test_pool_stop_drops_queued_jobs_and_refuses_new_ones_during_shutdown() -> None:
    registry = _ShuttingDownRegistry()
    pool = BoundedWorkPool(max_workers=1, idle_seconds=0.2, registry=registry)
    gate = threading.Event()
    running = pool.submit(gate.wait, 5, name="holder")
    _wait(lambda: pool.stats()["running"] == 1)
    queued = pool.submit(lambda: "never", name="queued")
    registry.shutting_down = True
    pool.stop()
    gate.set()
    running.result(5)
    assert pool.stats()["queued"] == 0 and not queued.done()
    with pytest.raises(RuntimeError):
        pool.submit(lambda: None, name="late")
    # a re-armed registry (restarted app, test reset) lets the pool accept work again
    registry.shutting_down = False
    assert pool.submit(lambda: "again", name="again").result(5) == "again"


def test_pool_executor_cancels_queued_work_on_shutdown() -> None:
    pool = BoundedWorkPool(max_workers=1, idle_seconds=0.2)
    gate = threading.Event()
    executor = pool.executor("p4-7-executor")
    first = executor.submit(gate.wait, 5)
    _wait(lambda: pool.stats()["running"] == 1)
    second = executor.submit(lambda: "later")
    executor.shutdown(wait=False, cancel_futures=True)
    gate.set()
    first.result(5)
    assert second.cancelled()
    with pytest.raises(RuntimeError):
        executor.submit(lambda: None)


def test_a_failing_job_reports_through_its_future_and_does_not_kill_the_worker() -> None:
    pool = BoundedWorkPool(max_workers=1, idle_seconds=0.2)

    def boom() -> None:
        raise ValueError("bad job")

    with pytest.raises(ValueError, match="bad job"):
        pool.submit(boom, name="boom").result(5)
    assert pool.submit(lambda: 7, name="after").result(5) == 7


# --------------------------------------------------------------------------- off the Tk thread


def test_runner_work_runs_off_the_tk_thread_and_delivers_on_it(tk_root) -> None:
    pool = BoundedWorkPool(max_workers=2, idle_seconds=0.2)
    tk_thread = threading.get_ident()
    seen: dict[str, int] = {}
    delivered: list[WorkOutcome] = []

    def work() -> WorkOutcome:
        seen["work"] = threading.get_ident()
        return WorkOutcome(value="decoded")

    def done(outcome: WorkOutcome) -> None:
        seen["done"] = threading.get_ident()
        delivered.append(outcome)

    runner = BackgroundWorkRunner(
        spawn=pooled_spawn("test", pool=pool), dispatch=tk_dispatcher_for(tk_root).invoke
    )
    runner.start("P47-Runner", work, done)
    _pump(tk_root, lambda: bool(delivered))
    assert seen["work"] != tk_thread
    assert seen["done"] == tk_thread
    assert delivered[0].value == "decoded"


def test_runner_reports_a_raising_worker_on_the_tk_thread(tk_root) -> None:
    pool = BoundedWorkPool(max_workers=1, idle_seconds=0.2)
    delivered: list[tuple[WorkOutcome, int]] = []

    def work() -> WorkOutcome:
        raise OSError("disk gone")

    runner = BackgroundWorkRunner(
        spawn=pooled_spawn("test", pool=pool), dispatch=tk_dispatcher_for(tk_root).invoke
    )
    runner.start(
        "P47-Raise", work, lambda outcome: delivered.append((outcome, threading.get_ident()))
    )
    _pump(tk_root, lambda: bool(delivered))
    assert delivered[0][0].error == "disk gone" and delivered[0][1] == threading.get_ident()


def test_photo_workspace_load_and_operations_run_off_the_tk_thread(
    tk_root, tmp_path, monkeypatch
) -> None:
    """The workspace verification and every photo operation (import, archive, ...) run on pool workers."""

    from src.gui.views import photo_optimize_tab_frame_v2 as tab_module
    from src.photo_optimize.store import PhotoOptimizeStore

    tk_thread = threading.get_ident()
    threads: dict[str, int] = {}

    def fake_store(output_root=None):
        threads["workspace"] = threading.get_ident()
        return PhotoOptimizeStore(tmp_path / "photo_optimize")

    monkeypatch.setattr(tab_module, "get_photo_optimize_store", fake_store)
    controller = SimpleNamespace(build_photo_optimize_defaults=lambda: {})
    tab = tab_module.PhotoOptimizeTabFrameV2(tk_root, app_controller=controller)
    _pump(tk_root, lambda: tab.store is not None)
    assert threads["workspace"] != tk_thread

    completed: list[int] = []

    def operation() -> str:
        threads["operation"] = threading.get_ident()
        return "ok"

    tab._run_photo_operation(operation, lambda _result: completed.append(threading.get_ident()))
    _pump(tk_root, lambda: bool(completed))
    assert threads["operation"] != tk_thread
    assert completed == [tk_thread]
    tab.destroy()


def test_photo_views_take_their_executors_from_the_shared_pool() -> None:
    for name in (
        "views/photo_optimize_results.py",
        "views/photo_optimize_tab_frame_v2.py",
        "stage_cards_v2/adetailer_stage_card_v2.py",
    ):
        source = (ROOT / "src" / "gui" / name).read_text(encoding="utf-8")
        assert "get_gui_work_pool()" in source, name


# --------------------------------------------------------------------------- the LRU and the Review decode


def test_lru_cache_evicts_the_least_recently_used_entry() -> None:
    cache: LruCache[str, int] = LruCache(3)
    for index, key in enumerate("abc"):
        cache.put(key, index)
    assert cache.get("a") == 0  # a hit refreshes "a"
    cache.put("d", 3)
    assert cache.keys() == ["c", "a", "d"]
    assert cache.get("b") is None and len(cache) == 3


def test_review_decode_is_cached_returns_independent_copies_and_follows_file_changes(
    tmp_path, monkeypatch
) -> None:
    path = tmp_path / "shot.png"
    Image.new("RGB", (64, 48), (10, 20, 30)).save(path)
    media_image_decode._inspection_cache.clear()
    calls: list[str] = []
    real = media_image_decode.generate_thumbnail

    def counting(source, size):
        calls.append("decode")
        return real(source, size)

    monkeypatch.setattr(media_image_decode, "generate_thumbnail", counting)
    cancel = threading.Event()

    first = decode_inspection_image(str(path), cancel)
    second = decode_inspection_image(str(path), cancel)
    assert calls == ["decode"], "the second look at an unchanged file must not decode again"
    assert second.image is not first.image and second.image.size == first.image.size
    first.image.close()  # a caller closing its copy must not break the cached one
    assert decode_inspection_image(str(path), cancel).image.getpixel((0, 0)) == (10, 20, 30, 255)

    Image.new("RGB", (80, 60), (200, 0, 0)).save(path)
    changed = decode_inspection_image(str(path), cancel)
    assert calls == ["decode", "decode"] and changed.source_size == (80, 60)


def test_review_decode_cache_is_bounded() -> None:
    assert (
        media_image_decode._inspection_cache.max_items
        == media_image_decode.INSPECTION_CACHE_ITEMS
        <= 8
    )


# --------------------------------------------------------------------------- one pattern, kept that way


def _gui_python_files() -> list[Path]:
    return sorted((ROOT / "src" / "gui").rglob("*.py"))


def test_every_background_work_runner_is_built_on_the_shared_pool() -> None:
    offenders: list[str] = []
    for path in _gui_python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", "") == "BackgroundWorkRunner"
            ):
                spawn = next((kw.value for kw in node.keywords if kw.arg == "spawn"), None)
                if spawn is None:
                    continue
                shared = (
                    isinstance(spawn, ast.Call) and getattr(spawn.func, "id", "") == "pooled_spawn"
                )
                if not shared:
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    # smart_review_dialog keeps its own spawn helper (its worker is a long model call, not pool work)
    assert [item for item in offenders if "smart_review_dialog" not in item] == []


def test_the_runner_has_a_single_definition() -> None:
    definitions = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "src").rglob("*.py")
        if "class BackgroundWorkRunner" in path.read_text(encoding="utf-8")
        and any(
            isinstance(node, ast.ClassDef)
            and node.name == "BackgroundWorkRunner"
            and node.bases == []
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        )
    ]
    assert definitions == ["src\\gui\\view_contracts\\background_work.py"] or definitions == [
        "src/gui/view_contracts/background_work.py"
    ]


def test_no_gui_module_owns_a_private_thread_pool_executor() -> None:
    offenders = [
        str(path.relative_to(ROOT))
        for path in _gui_python_files()
        if "ThreadPoolExecutor" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_the_shared_pool_is_one_process_wide_instance() -> None:
    assert get_gui_work_pool() is get_gui_work_pool()
