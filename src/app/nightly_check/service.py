"""When the nightly check runs, one job at a time, and what it found.

It starts only on an empty queue that nobody paused: once a night, and once for each new app version. Only one of its
jobs is in the queue at a time, at low priority, so a job from the phone or the PC goes first and the rest waits. After
45 minutes it stops. Both "once"s are saved, so a restart does not run it again. It never talks to a backend: the
queue's runner does the work.
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import threading
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from src.app.nightly_check import checks
from src.app.nightly_check.jobs import JOB_ID_PREFIX, Step
from src.app.nightly_check.names import NameBook
from src.controller.submission_policy_v26 import SubmissionPolicy
from src.queue.job_model import JobPriority, JobStatus
from src.utils.atomic_io import atomic_write_json
from src.utils.thread_registry import get_thread_registry

logger = logging.getLogger(__name__)

#: Per-user setting. On unless it is exactly ``False``.
SETTING_KEY = "nightly_check_enabled"
#: A night run starts in these local hours.
NIGHT_HOURS = range(0, 7)
TIME_LIMIT = timedelta(minutes=45)
#: The check's own pictures and clips are removed after this long.
KEEP_DAYS = 4
JOBS_IN_A_RUN = 6
_QUEUE_ERRORS = (AttributeError, OSError, RuntimeError, TypeError, ValueError, sqlite3.Error)
_JOB_ERRORS = (*_QUEUE_ERRORS, ImportError, KeyError)
_DONE = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED})


class NightlyCheck:
    def __init__(
        self,
        folder: Path,
        output_root: Path,
        *,
        job_service: Any,
        steps: Callable[[], Sequence[Step]],
        outputs_of: Callable[[str], Sequence[str]],
        version: Callable[[], str],
        enabled: Callable[[], bool],
        forge_off: Callable[[], Callable[[], None]] | None = None,
        clock: Callable[[], datetime] = datetime.now,
        names: NameBook | None = None,
    ) -> None:
        self._state_path = folder / "state.json"
        self.output_root = output_root
        self._jobs = job_service
        self._steps = steps
        self._outputs_of = outputs_of
        self._version = version
        self.enabled = enabled
        self._forge_off = forge_off
        self._restore_forge: Callable[[], None] | None = None
        self._forge_off_job = ""  # the job this process switched Forge off for
        self._clock = clock
        #: What the PC and the phone choose the check's models with.
        self.names = names
        self._lock = threading.Lock()

    # -- state -----------------------------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        try:
            found = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return found if isinstance(found, dict) else {}

    def line(self) -> tuple[str, list[str]]:
        """The line the PC and the phone show, and what failed."""

        last = self.state().get("last")
        return line_text(last), list(last.get("failed", ())) if isinstance(last, dict) else []

    def _save(self, state: dict[str, Any]) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self._state_path, state, indent=2)

    def changed_at(self) -> tuple[float, ...]:
        """When what the screens show last changed on disk."""

        paths = [self._state_path]
        if self.names is not None:
            paths.append(self.names.path)
        return tuple(path.stat().st_mtime if path.is_file() else 0.0 for path in paths)

    # -- one pass --------------------------------------------------------------------------------

    def tick(self) -> None:
        with self._lock:
            state = self.state()
            run = state.get("run")
            if isinstance(run, dict):
                self._advance(state, run)
            elif self.enabled():
                if self._due(state) and self._free():
                    self._start(state)

    def _due(self, state: dict[str, Any]) -> bool:
        now = self._clock()
        version = self._version()
        if version and state.get("version") != version:
            return True
        return now.hour in NIGHT_HOURS and state.get("night") != now.date().isoformat()

    def _free(self) -> bool:
        """Whether nothing waits or runs, and nobody paused the queue."""

        try:
            if self._jobs.history_store.get_setting("queue_paused", False):
                return False
        except _QUEUE_ERRORS:
            logger.warning("The nightly check could not read the queue", exc_info=True)
            return False
        return self._idle()

    def _idle(self) -> bool:
        """Whether nothing waits or runs."""

        try:
            queue = self._jobs.queue
            if queue.is_dispatch_fenced():
                return False
            return not any(
                queue.list_jobs(status) for status in (JobStatus.QUEUED, JobStatus.RUNNING)
            )
        except _QUEUE_ERRORS:
            logger.warning("The nightly check could not read the queue", exc_info=True)
            return False

    def _start(self, state: dict[str, Any]) -> None:
        now = self._clock()
        self._clean(now)
        state["version"] = self._version()
        state["night"] = now.date().isoformat()
        state["run"] = {
            "started": now.isoformat(timespec="seconds"),
            "next": 0,
            "job": "",
            "results": {},
            "outputs": {},
        }
        self._save(state)

    def _advance(self, state: dict[str, Any], run: dict[str, Any]) -> None:
        steps = list(self._steps())
        index = int(run.get("next", 0))
        job_id = str(run.get("job") or "")
        too_long = self._clock() - datetime.fromisoformat(run["started"]) >= TIME_LIMIT
        stop = "time ran out" if too_long else "" if self.enabled() else "switched off"
        if job_id:
            entry = self._jobs.history_store.get_job(job_id)
            if getattr(entry, "status", None) not in _DONE:
                if stop:
                    self._withdraw(job_id)
                    self._finish(state, run, steps, stop)
                return
            self._judge(run, steps[index], job_id, entry)
            if steps[index].forge_off and self._forge_off and self._forge_off_job != job_id:
                # A restart starts Forge again, so a job that waited through one proves nothing.
                self._note(run, steps[index], "the app restarted, so Forge off was not proven")
            run["job"], run["next"] = "", index + 1
            self._bring_forge_back()
            self._save(state)
        elif index >= len(steps):
            self._finish(state, run, steps, "")
        elif stop:
            self._finish(state, run, steps, stop)
        elif self._free():
            self._submit(state, run, steps[index], index)

    def _submit(self, state: dict[str, Any], run: dict[str, Any], step: Step, index: int) -> None:
        stamp = datetime.fromisoformat(run["started"]).strftime("%Y%m%d-%H%M%S")
        job_id = f"{JOB_ID_PREFIX}{stamp}-{step.key}"
        try:
            record = step.build(job_id)
            if step.forge_off and self._forge_off is not None:
                if not self._free():
                    return  # a job arrived while ours was made; it keeps its Forge
                self._restore_forge = self._forge_off()
                self._forge_off_job = job_id
            run["job"] = job_id
            self._save(state)  # before admission: a restart looks the job up, never queues it twice
            self._jobs.submit_njrs([record], SubmissionPolicy(priority=JobPriority.LOW))
        except _JOB_ERRORS as exc:  # a job that cannot be made is a named result
            logger.warning("Nightly check: %s could not be queued", step.label, exc_info=True)
            why = str(exc)[:160] if isinstance(exc, ValueError) else type(exc).__name__
            self._note(run, step, why)
            run["job"], run["next"] = "", index + 1
            self._bring_forge_back()
            self._save(state)

    def _withdraw(self, job_id: str) -> None:
        """Take a waiting job of ours out of the queue; a running one is left to finish."""

        from src.controller.job_service_queue_batch import remove_queued_jobs

        try:
            waiting = self._jobs.queue.list_jobs(JobStatus.QUEUED)
            if any(job.job_id == job_id for job in waiting):
                remove_queued_jobs(self._jobs, [job_id], "nightly check stopped")
        except _QUEUE_ERRORS:
            logger.warning("Nightly job %s could not be withdrawn", job_id, exc_info=True)

    def _bring_forge_back(self) -> None:
        restore, self._restore_forge = self._restore_forge, None
        # With work in the queue Forge is left off: the queue's handoff starts it for a job that needs it.
        if restore is not None and self._idle():
            try:
                restore()
            except _JOB_ERRORS:
                logger.warning("Forge could not be started again", exc_info=True)

    # -- judging ---------------------------------------------------------------------------------

    def _note(self, run: dict[str, Any], step: Step, why: str) -> None:
        """Keep the first thing that went wrong with a job; a variant reports to the job it compares."""

        key = step.variant_of or step.key
        held = run["results"].get(key)
        if held is None or (held["ok"] and why):
            run["results"][key] = {"label": step.label, "ok": not why, "why": why}

    def _judge(self, run: dict[str, Any], step: Step, job_id: str, entry: Any) -> None:
        if getattr(entry, "status", None) is not JobStatus.COMPLETED:
            error = str(getattr(entry, "error_message", "") or "").strip().splitlines()
            self._note(run, step, error[0][:160] if error else "the job did not finish")
            return
        paths = [path for item in self._outputs_of(job_id) if (path := Path(item)).is_file()]
        if not paths:
            self._note(run, step, "no output file was written")
            return
        path = paths[-1]
        why = (
            checks.clip_problem(path)
            if step.size is None
            else checks.picture_problem(path, step.size)
        )
        if not step.variant_of:
            run["outputs"][step.key] = str(path)
        elif not why:
            first = run["outputs"].get(step.variant_of)
            if first and checks.same_picture(Path(first), path):
                why = f"the {step.part} did not change the picture"
        self._note(run, step, why)

    def _finish(
        self, state: dict[str, Any], run: dict[str, Any], steps: Sequence[Step], unrun: str
    ) -> None:
        if unrun:
            for step in steps[int(run.get("next", 0)) :]:
                self._note(run, step, f"not run: {unrun}")
        self._bring_forge_back()
        results = list(run["results"].values())
        state["last"] = {
            "at": self._clock().isoformat(timespec="seconds"),
            "worked": sum(1 for item in results if item["ok"]),
            "of": JOBS_IN_A_RUN,
            "failed": [f"{item['label']}: {item['why']}" for item in results if not item["ok"]],
        }
        del state["run"]
        self._save(state)

    # -- housekeeping ----------------------------------------------------------------------------

    def _clean(self, now: datetime) -> None:
        """Remove what the check wrote more than ``KEEP_DAYS`` ago, in its own folder only."""

        oldest = (now - timedelta(days=KEEP_DAYS)).timestamp()
        if not self.output_root.is_dir():
            return
        for child in self.output_root.iterdir():
            try:
                if child.is_symlink() or child.stat().st_mtime >= oldest:
                    continue
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            except OSError:
                logger.warning("Nightly check: %s could not be removed", child.name, exc_info=True)

    def start(self, *, interval_s: float = 30.0) -> threading.Event:
        stop = threading.Event()
        registry = get_thread_registry()
        remove_listener = registry.add_shutdown_listener(stop.set)

        def loop() -> None:
            try:
                while not stop.wait(interval_s):
                    try:
                        self.tick()
                    except _JOB_ERRORS:
                        logger.exception("The nightly check pass failed")
            finally:
                remove_listener()

        try:
            registry.spawn(target=loop, name="nightly-check", purpose="Nightly real-run check")
        except RuntimeError:  # the app is already shutting down
            remove_listener()
            stop.set()
        return stop


def line_text(last: Any) -> str:
    """The one line the PC and the phone show."""

    if not isinstance(last, dict):
        return "Nightly check: not run yet"
    at = str(last.get("at", ""))[11:16]
    return f"Nightly check: {last.get('worked', 0)} of {last.get('of', JOBS_IN_A_RUN)} worked, {at}"
