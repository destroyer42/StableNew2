"""Retention for the managed ComfyUI runtime's input folder (COMFY-INPUT-RETENTION).

Every clip job uploads its inputs (start pictures, last frames, driving clips) into
``<runtime_dir>/input`` and nothing ever removed them; ComfyUI stats every file there on each
``/object_info``, so a large folder made readiness time out. This deletes files whose mtime is older
than ``launch_policy.input_retention_days`` (default 7) in ``config/managed_comfy_runtime.json``.

Safety rules, all covered by tests: only regular files are deleted; symlinks and junctions are never
followed or removed; nothing outside the input folder is touched; ``example.png`` and ComfyUI's own
top-level ``3d/`` folder are kept; a file that cannot be deleted is logged and skipped. Uploads
overwrite (fresh mtime), so a file a current job needs is never older than the cutoff. A file that a waiting or running job
names is kept all the same: by its own name, or for a reference picture of an edit (``stablenew_klein_<hash>``) by the
hash the job froze. The log lists what a sweep will delete before it deletes anything.
"""

from __future__ import annotations

import json
import logging
import os
import re
import stat
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from src.video.managed_comfy_runtime import (
    MANAGED_COMFY_MANIFEST_PATH,
    ManagedComfyContractError,
    _expand,
    load_managed_comfy_contract,
)

logger = logging.getLogger(__name__)

DEFAULT_RETENTION_DAYS = 7
#: Top-level names ComfyUI itself ships or owns in its input folder.
KEEP_TOP_LEVEL_FILES = frozenset({"example.png"})
KEEP_TOP_LEVEL_DIRS = frozenset({"3d"})
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
#: The copy ComfyUI gets of a reference picture, named by its content (``_upload_klein_references``).
_REFERENCE_COPY = re.compile(r"stablenew_klein_([0-9a-f]{32})\.")
_NAMES_PER_LINE = 50


@dataclass(frozen=True)
class InputRetentionResult:
    deleted: int = 0
    bytes_freed: int = 0
    skipped: int = 0
    aborted: bool = False
    dry_run: bool = False
    input_dir: str = ""

    def summary(self) -> str:
        verb = "would delete" if self.dry_run else "deleted"
        tail = " (stopped early: a job started)" if self.aborted else ""
        return (
            f"ComfyUI input retention: {verb} {self.deleted} file(s), "
            f"{self.bytes_freed / (1024 * 1024):.1f} MB; {self.skipped} could not be deleted{tail}"
        )


def _is_link(st: os.stat_result, entry: os.DirEntry[str]) -> bool:
    if entry.is_symlink() or stat.S_ISLNK(st.st_mode):
        return True
    if getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT:
        return True  # NTFS junction or other reparse point
    is_junction = getattr(entry, "is_junction", None)
    return bool(is_junction()) if callable(is_junction) else False


def _is_link_path(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return (
        stat.S_ISLNK(st.st_mode)
        or bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)
        or os.path.isjunction(path)
    )


def _named(name: str, jobs: str) -> bool:
    copy = _REFERENCE_COPY.match(name)
    return name in jobs or (copy is not None and copy.group(1) in jobs)


def _unfinished_jobs(job_service: object) -> list[str]:
    """Each waiting or running job as text, with every file name and hash it froze."""

    from src.queue.job_model import JobStatus

    queue = job_service.job_queue  # type: ignore[attr-defined]
    found = []
    for status in (JobStatus.QUEUED, JobStatus.RUNNING):
        for job in queue.list_jobs(status_filter=status):
            record = getattr(job, "_normalized_record", None)
            frozen = [record.to_dict() if record is not None else None, job.snapshot]
            found.append(json.dumps(frozen, default=str, ensure_ascii=False))
    return found


def prune_comfy_input(
    input_dir: str | os.PathLike[str],
    *,
    max_age_days: float = DEFAULT_RETENTION_DAYS,
    now: float | None = None,
    dry_run: bool = False,
    should_continue: Callable[[], bool] | None = None,
    waiting: Callable[[], Iterable[str]] | None = None,
) -> InputRetentionResult:
    """Delete regular files under ``input_dir`` older than ``max_age_days``; never raises for one file.

    ``should_continue`` is polled before every deletion; returning False stops the sweep (used so a
    clip job that starts mid-sweep is never raced). ``waiting`` gives each unfinished job as text and is asked only when
    something is old enough to go; a file one of them names is kept.
    """

    root = Path(input_dir)
    shown = str(root)
    if max_age_days <= 0:
        return InputRetentionResult(dry_run=dry_run, input_dir=shown)
    if not root.is_dir() or _is_link_path(root):
        logger.warning("ComfyUI input retention skipped: %s is not a plain directory", root)
        return InputRetentionResult(dry_run=dry_run, input_dir=shown)
    cutoff = (time.time() if now is None else now) - max_age_days * 86400.0
    deleted = freed = skipped = 0
    aborted = False
    old: list[tuple[str, int]] = []
    pending: list[tuple[str, bool]] = [(str(root), True)]
    while pending:
        directory, top = pending.pop()
        try:
            with os.scandir(directory) as scan:
                entries = list(scan)
        except OSError as exc:
            logger.warning("ComfyUI input retention cannot read %s: %s", directory, exc)
            skipped += 1
            continue
        for entry in entries:
            try:
                st = entry.stat(follow_symlinks=False)
                if _is_link(st, entry):
                    continue
                if stat.S_ISDIR(st.st_mode):
                    if not (top and entry.name in KEEP_TOP_LEVEL_DIRS):
                        pending.append((entry.path, False))
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                if top and entry.name in KEEP_TOP_LEVEL_FILES:
                    continue
                if st.st_mtime >= cutoff:
                    continue
                old.append((entry.path, st.st_size))
            except OSError as exc:
                skipped += 1
                logger.warning("ComfyUI input retention could not read %s: %s", entry.path, exc)
    if old and waiting is not None:
        jobs = "\n".join(waiting())
        old = [found for found in old if not _named(Path(found[0]).name, jobs)]
    names = [os.path.relpath(path, root) for path, _size in old]
    for start in range(0, len(names), _NAMES_PER_LINE):
        logger.info(
            "ComfyUI input retention %s: %s",
            "would delete" if dry_run else "will delete",
            ", ".join(names[start : start + _NAMES_PER_LINE]),
        )
    for path, size in old:
        if should_continue is not None and not should_continue():
            aborted = True
            break
        try:
            if os.lstat(path).st_mtime >= cutoff:
                continue  # uploaded again since it was listed
            if not dry_run:
                os.unlink(path)
            deleted += 1
            freed += size
        except OSError as exc:
            skipped += 1
            logger.warning("ComfyUI input retention could not delete %s: %s", path, exc)
    result = InputRetentionResult(deleted, freed, skipped, aborted, dry_run, shown)
    logger.info(result.summary())
    return result


def configured_input_dir_and_days(
    manifest_path: Path = MANAGED_COMFY_MANIFEST_PATH,
) -> tuple[Path, int]:
    """``<runtime_dir>/input`` exactly as ``build_managed_launch_command`` builds it, and the days."""

    contract = load_managed_comfy_contract(manifest_path)
    return _expand(contract.default_runtime_dir) / "input", contract.input_retention_days


_RUN_LOCK = threading.Lock()


def run_input_retention(
    is_busy: Callable[[], bool],
    *,
    trigger: str = "",
    waiting: Callable[[], Iterable[str]] | None = None,
) -> InputRetentionResult | None:
    """One sweep of the configured folder unless a job is running or another sweep is under way."""

    if not _RUN_LOCK.acquire(blocking=False):
        return None
    try:
        if is_busy():
            return None
        try:
            input_dir, days = configured_input_dir_and_days()
        except ManagedComfyContractError as exc:
            logger.warning("ComfyUI input retention skipped (%s): %s", trigger, exc)
            return None
        return prune_comfy_input(
            input_dir,
            max_age_days=days,
            should_continue=lambda: not is_busy(),
            waiting=waiting,
        )
    except (
        AttributeError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ):  # housekeeping must never disturb the queue
        logger.warning("ComfyUI input retention failed (%s)", trigger, exc_info=True)
        return None
    finally:
        _RUN_LOCK.release()


def schedule_input_retention(
    job_service: object | None,
    spawn: Callable[..., object],
    *,
    trigger: str,
) -> bool:
    """Start a sweep on a registry-tracked thread; ``False`` when it was not scheduled.

    Under pytest it never runs, so no test can sweep the operator's real runtime folder.
    """

    if job_service is None or "PYTEST_CURRENT_TEST" in os.environ:
        return False
    from src.queue.job_model import JobStatus

    def _busy() -> bool:
        try:
            return bool(job_service.job_queue.list_jobs(status_filter=JobStatus.RUNNING))  # type: ignore[attr-defined]
        except (AttributeError, TypeError, RuntimeError, OSError):  # unknown state counts as busy
            return True

    spawn(
        run_input_retention,
        args=(_busy,),
        kwargs={"trigger": trigger, "waiting": lambda: _unfinished_jobs(job_service)},
        name="ComfyInputRetention",
        daemon=False,
        purpose="Delete ComfyUI input copies older than the retention window",
    )
    return True


def attach_input_retention(job_service: object | None, spawn: Callable[..., object]) -> None:
    """Composition-root hook: sweep once now (startup) and again whenever the queue goes empty."""

    register = getattr(job_service, "register_callback", None)
    if not callable(register) or "PYTEST_CURRENT_TEST" in os.environ:
        return
    from src.controller.job_service import JobService

    register(
        JobService.EVENT_QUEUE_EMPTY,
        lambda *_a, **_k: schedule_input_retention(job_service, spawn, trigger="queue_idle"),
    )
    schedule_input_retention(job_service, spawn, trigger="startup")
