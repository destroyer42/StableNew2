"""FARM-2A: no new code may read "the" running job, because the PC and a Mac are each to run one.

New code takes ``running_jobs()`` (this PC's job first) or names a job by its id. The readers below are today's; the
FARM-2A packages move them one by one. A reader that is gone must leave the list too, so the list can only shrink.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
#: Reading one of these is reading "the" running job.
NAMES = {"current_job", "current_job_id", "get_current_job"}

ALLOWED = {
    "src/app/phone_control/sections_queue.py::running_job",
    "src/app/queue_control_api.py::_close.check_and_schedule",
    "src/app/runtime_stack.py::build_live_update_service.busy",
    "src/app/runtime_stack.py::build_remote_update.queue_state",
    "src/app/runtime_stack.py::build_review_gateway_sync.busy",
    "src/controller/app_controller.py::AppController.__init__",
    "src/controller/app_controller.py::AppController.on_stop_clicked",
    "src/controller/app_controller_services/shutdown_coordinator.py::close_repository_for_forced_exit",
    "src/controller/job_service.py::JobService.get_diagnostics_snapshot",
    "src/controller/job_service_shutdown.py::cancel_current_job",
    "src/gui/site_connection_dialog.py::SiteConnectionDialog.__init__.preview_idle",
    "src/gui/views/daily_ten_window.py::open_daily_ten.busy",
    "src/queue/job_queue.py::JobQueue._running_locked",
    "src/services/watchdog_system_v2.py::SystemWatchdogV2._execution_owner",
    "src/utils/diagnostics_bundle_v2.py::_select_bundle_job_summary",
}


def _asks_running(node: ast.AST) -> bool:
    """``JobStatus.RUNNING``, or a comparison with the text "running", somewhere in ``node``."""

    def asks(part: ast.AST) -> bool:
        if isinstance(part, ast.Attribute):
            return part.attr == "RUNNING" and getattr(part.value, "id", "") == "JobStatus"
        return isinstance(part, ast.Compare) and any(
            isinstance(side, ast.Constant) and str(side.value).lower() == "running"
            for side in part.comparators
        )

    return any(asks(part) for part in ast.walk(node))


def _by_id(node: ast.AST) -> bool:
    return any(isinstance(part, ast.Attribute) and part.attr == "job_id" for part in ast.walk(node))


def _called(node: ast.AST) -> str:
    if not isinstance(node, ast.Call):
        return ""
    return getattr(node.func, "attr", None) or getattr(node.func, "id", "")


def _keeps_it(node: ast.stmt) -> bool:
    """The loop ends with this job in hand. ``return True`` only says that something runs."""
    if isinstance(node, ast.Return):
        return node.value is not None and not isinstance(node.value, ast.Constant)
    return isinstance(node, ast.Break)


def _takes_first(node: ast.AST) -> bool:
    """One job picked out of all: ``next(... RUNNING ...)``, ``list_jobs(RUNNING)[0]``, or a loop that stops there."""
    listed = any(_called(part) == "running_jobs" for part in ast.walk(node))
    if _called(node) == "next":
        return _asks_running(node) or (listed and not _by_id(node))
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
        return node.slice.value == 0 and (listed or _asks_running(node.value))
    if isinstance(node, ast.For):
        return any(
            isinstance(inner, ast.If)
            and any(
                isinstance(test, ast.Compare)
                and isinstance(test.ops[0], ast.Eq | ast.Is)
                and _asks_running(test)
                for test in ast.walk(inner.test)
            )
            and any(_keeps_it(end) for end in inner.body)
            for inner in ast.walk(node)
        ) or (_asks_running(node.iter) and any(_keeps_it(end) for end in node.body))
    return False


def _names_it(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr in NAMES
    if _called(node) == "getattr" and isinstance(node, ast.Call) and len(node.args) > 1:
        name = node.args[1]
        return isinstance(name, ast.Constant) and name.value in NAMES
    return False


def _readers(tree: ast.AST, scope: str = "") -> Iterator[str]:
    for node in ast.iter_child_nodes(tree):
        inner = scope
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            inner = f"{scope}.{node.name}" if scope else node.name
        elif _takes_first(node) or _names_it(node):
            yield scope or "<module>"
        yield from _readers(node, inner)


def _found() -> set[str]:
    return {
        f"{path.relative_to(ROOT).as_posix()}::{scope}"
        for folder in ("src", "tools")
        for path in sorted((ROOT / folder).rglob("*.py"))
        for scope in _readers(ast.parse(path.read_text(encoding="utf-8-sig")))
    }


def test_nothing_new_reads_the_first_running_job() -> None:
    found = _found()
    assert not found - ALLOWED, "use running_jobs() or a job id instead of the one running job"
    assert not ALLOWED - found, "these no longer read it: take them off the list"


def test_the_guard_knows_each_way_of_taking_the_first() -> None:
    first = [
        "next((j for j in jobs if j.status is JobStatus.RUNNING), None)",
        "queue.list_jobs(JobStatus.RUNNING)[0]",
        "for j in jobs:\n    if j.status == JobStatus.RUNNING:\n        return j",
        'for j in rows:\n    if j.get("status") == "running":\n        return j',
        "queue.running_jobs()[0]",
        "next(iter(queue.running_jobs()), None)",
        "for j in queue.list_jobs(JobStatus.RUNNING):\n    return j",
        "runner.current_job",
        'getattr(runner, "current_job_id", None)',
        "runner.get_current_job()",
    ]
    for code in first:
        assert list(_readers(ast.parse(code))), code
    every = [
        "queue.running_jobs()",
        "next((j for j in queue.running_jobs() if j.job_id == wanted), None)",
        "bool(queue.list_jobs(JobStatus.RUNNING))",
        "[j for j in jobs if j.status == JobStatus.RUNNING]",
        "for j in jobs:\n    if j.status == JobStatus.RUNNING:\n        shown.append(j)",
        "for j in jobs:\n    if j.status == JobStatus.RUNNING:\n        return True",
        "self._current_job_id",
    ]
    for code in every:
        assert not list(_readers(ast.parse(code))), code
