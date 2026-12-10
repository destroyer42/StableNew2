# Subsystem: App
# Role: Owner-facing view and commands for idle-batch inbox batches (IDLE-GPU-100 slice IG-4).

"""One row per admitted inbox batch, and the owner's commands on it: Hold, Resume, Cancel, OK, Hold all batches.

Nothing here touches Tk, a backend or a second queue. A *row* is read from the inbox's own records, the repository
(job counts) and the queue's own hold set and dispatch summary. A *command* goes to the existing owners:

* hold and resume: ``JobQueue.hold_batch`` / ``release_batch`` (the persisted held-batch set of IG-1);
* cancel and the OK tap: ``BatchInboxService.cancel_batch`` / ``approve_batch``, which take the admission lock so no
  pass admits a job meanwhile, and remove waiting jobs through ``remove_queued_jobs`` (as the phone's cancel does);
* Hold all batches: a persisted switch the service honours, plus the holds of the batches already known.

Rows and commands read and write storage: call them off the Tk thread (the controller runs them on a worker).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.app.batch_inbox.service import (
    HOLD_ALL_SETTING,
    TERMINAL_STATUSES,
    BatchInboxService,
    _status_of,
    batch_token,
)
from src.app.batch_inbox.store import (
    STATUS_CANCELLED,
    STATUS_DONE,
    STATUS_NEEDS_OK,
    STATUS_RECEIVED,
    STATUS_STALLED,
    BatchRecord,
)
from src.queue.batch_membership import BatchKind
from src.queue.idle_batch_eligibility import DEFER_HELD_HIGHER, DEFER_PHONE_CONFIRM
from src.queue.job_model import JobStatus

logger = logging.getLogger(__name__)

#: ``BatchRow.state`` values (IDLE-GPU-100 section 4), plus ``stalled`` and ``cancelled`` for the two other records.
STATE_RUNNING = "running"
STATE_WAITING = "waiting for your work"
STATE_HELD = "held"
STATE_DEFERRED = "deferred"
STATE_NEEDS_OK = "needs your OK"
STATE_DONE = "done"
STATE_STALLED = "stalled"
STATE_CANCELLED = "cancelled"

DEFER_TEXT = {
    DEFER_PHONE_CONFIRM: "a phone request is being confirmed",
    DEFER_HELD_HIGHER: "a higher-priority job is waiting for the WebUI",
}
ACTIONS = ("hold", "resume", "cancel", "approve", "hold_all", "release_all")


@dataclass(frozen=True)
class BatchRow:
    """What the Queue panel shows for one batch. Counts are ``None`` until the service has planned the batch."""

    batch_id: str
    token: str
    label: str
    reason: str
    state: str
    detail: str = ""
    priority: str = "LOW"
    waiting: int | None = None
    running: int | None = None
    done: int | None = None
    failed: int | None = None
    cancelled: int | None = None
    not_admitted: int | None = None
    intent_count: int = 0
    held: bool = False
    can_hold: bool = False
    can_resume: bool = False
    can_cancel: bool = False
    can_approve: bool = False

    @property
    def state_text(self) -> str:
        """``deferred: <reason>``, ``needs your OK: <codes>``, ``stalled: <why>`` or the bare state."""

        if self.detail and self.state in (STATE_DEFERRED, STATE_NEEDS_OK, STATE_STALLED):
            return f"{self.state}: {self.detail}"
        return self.state

    @property
    def counts_text(self) -> str:
        if self.waiting is None:
            return f"{self.intent_count} intent{'s' if self.intent_count != 1 else ''}, not planned yet"
        parts = [
            f"{self.waiting} waiting",
            f"{self.running} running",
            f"{self.done} done",
            f"{self.failed} failed",
        ]
        if self.cancelled:
            parts.append(f"{self.cancelled} cancelled")
        parts.append(f"{self.not_admitted} not yet admitted")
        return ", ".join(parts)


@dataclass(frozen=True)
class BatchSnapshot:
    rows: tuple[BatchRow, ...] = ()
    hold_all: bool = False


@dataclass(frozen=True)
class ActionResult:
    ok: bool
    message: str
    level: str = "info"


def _count(statuses: Mapping[str, JobStatus | None], *wanted: JobStatus | None) -> int:
    return sum(1 for status in statuses.values() if status in wanted)


class BatchInboxControls:
    """The Queue panel's boundary to the inbox: ``snapshot()`` for display, ``run(action, batch_id)`` for commands."""

    def __init__(self, service: BatchInboxService, job_service: Any) -> None:
        self._service = service
        self._jobs = job_service

    # -- display ---------------------------------------------------------------------------------

    def snapshot(self) -> BatchSnapshot:
        hold_all = self.hold_all_enabled()
        try:
            records, _unreadable = self._service.store.records()
        except OSError:
            logger.warning(
                "The batch inbox state could not be read for the Queue panel", exc_info=True
            )
            return BatchSnapshot((), hold_all)
        held = self._held()
        defer = self._defer_reason()
        # A finished batch keeps no row (it is History's, and later the To Rate sitting); neither does a cancelled
        # one once its running job has finished.
        rows = [
            row
            for record in records
            if record.status != STATUS_DONE
            for row in (self._row(record, held, defer, hold_all),)
            if not (row.state == STATE_CANCELLED and not row.running)
        ]
        return BatchSnapshot(tuple(rows), hold_all)

    def _row(
        self, record: BatchRecord, held: frozenset[str], defer: str | None, hold_all: bool
    ) -> BatchRow:
        token = batch_token(record.batch_id)
        ids = self._service.job_ids_of(record.batch_id)
        statuses: dict[str, JobStatus | None] = {}
        if ids:
            entries = self._repository().get_job_entries(list(ids))
            statuses = {job_id: _status_of(entry) for job_id, entry in entries.items()}
        planned = ids is not None
        queued = _count(statuses, JobStatus.QUEUED)
        running = _count(statuses, JobStatus.RUNNING)
        is_held = token in held
        active = record.status in (STATUS_RECEIVED, STATUS_NEEDS_OK, STATUS_STALLED)
        state, detail = self._state(
            record,
            planned=planned,
            queued=queued,
            running=running,
            held=is_held,
            defer=defer,
            settled=bool(statuses)
            and all(s in TERMINAL_STATUSES for s in statuses.values())
            and len(statuses) == len(ids or ()),
        )
        return BatchRow(
            batch_id=record.batch_id,
            token=token,
            label=record.label,
            reason=record.reason,
            state=state,
            detail=detail,
            waiting=queued if planned else None,
            running=running if planned else None,
            done=_count(statuses, JobStatus.COMPLETED) if planned else None,
            failed=_count(statuses, JobStatus.FAILED) if planned else None,
            cancelled=_count(statuses, JobStatus.CANCELLED) if planned else None,
            not_admitted=(len(ids or ()) - len(statuses)) if planned else None,
            intent_count=record.intent_count,
            held=is_held,
            can_hold=active and not is_held and record.status == STATUS_RECEIVED,
            # With "Hold all batches" on the service would hold a resumed batch again: turn the switch off first.
            can_resume=active and is_held and not hold_all,
            can_cancel=active,
            can_approve=record.status == STATUS_NEEDS_OK,
        )

    @staticmethod
    def _state(
        record: BatchRecord,
        *,
        planned: bool,
        queued: int,
        running: int,
        held: bool,
        defer: str | None,
        settled: bool,
    ) -> tuple[str, str]:
        if record.status == STATUS_CANCELLED:
            return STATE_CANCELLED, ""
        if record.status == STATUS_NEEDS_OK:
            return STATE_NEEDS_OK, record.detail
        if record.status == STATUS_STALLED:
            return STATE_STALLED, record.detail
        if record.status == STATUS_DONE or settled:
            return STATE_DONE, ""
        if held:
            return STATE_HELD, ""
        if running:
            return STATE_RUNNING, ""
        if queued and defer:
            return STATE_DEFERRED, DEFER_TEXT.get(defer, defer.replace("_", " "))
        return STATE_WAITING, ""

    def _defer_reason(self) -> str | None:
        try:
            summary = self._jobs.queue.dispatch_summary()
        except Exception:  # noqa: BLE001 - the reason is advice; the row shows without it
            logger.debug("No dispatch summary for the Queue panel", exc_info=True)
            return None
        reason = summary.get("deferred_low_reason") if isinstance(summary, Mapping) else None
        return str(reason) if reason else None

    def _held(self) -> frozenset[str]:
        try:
            return frozenset(str(token) for token in self._jobs.queue.held_batches())
        except Exception:  # noqa: BLE001 - an unreadable hold set shows nothing as held, as the queue treats it
            return frozenset()

    def _repository(self) -> Any:
        return self._jobs.history_store

    # -- commands --------------------------------------------------------------------------------

    def hold_all_enabled(self) -> bool:
        return self._service.hold_all_enabled()

    def run(self, action: str, batch_id: str | None = None) -> ActionResult:
        """Run one owner command; refusals and failures come back as a message, never as a raise."""

        try:
            if action == "hold_all":
                return self._set_hold_all(True)
            if action == "release_all":
                return self._set_hold_all(False)
            if action not in ACTIONS or not batch_id:
                return ActionResult(False, "Unknown batch command", "warning")
            if action == "hold":
                return self._hold(batch_id)
            if action == "resume":
                return self._resume(batch_id)
            if action == "cancel":
                return self._cancel(batch_id)
            return self._approve(batch_id)
        except KeyError:
            return ActionResult(False, "That batch is no longer in the inbox", "warning")
        except Exception as exc:  # noqa: BLE001 - the panel reports a failed command instead of crashing
            logger.exception("Inbox batch command %s failed", action)
            return ActionResult(False, f"Batch command failed: {exc}", "warning")

    def _queue(self) -> Any:
        return self._jobs.queue

    def _hold(self, batch_id: str) -> ActionResult:
        changed = self._queue().hold_batch(batch_token(batch_id))
        return ActionResult(True, "Batch held" if changed else "Batch was already held")

    def _resume(self, batch_id: str) -> ActionResult:
        if self.hold_all_enabled():
            return ActionResult(False, "Turn off Hold all batches first", "warning")
        changed = self._queue().release_batch(batch_token(batch_id))
        return ActionResult(True, "Batch resumed" if changed else "Batch was not held")

    def _cancel(self, batch_id: str) -> ActionResult:
        removed, running = self._service.cancel_batch(batch_id)
        text = f"Batch cancelled: {removed} waiting job{'s' if removed != 1 else ''} removed"
        if running:
            text += f"; {running} running job{'s' if running != 1 else ''} will finish (stop it separately)"
        return ActionResult(True, text)

    def _approve(self, batch_id: str) -> ActionResult:
        if not self._service.approve_batch(batch_id):
            return ActionResult(False, "That batch is not waiting for an OK", "warning")
        return ActionResult(True, "Batch approved; it will be admitted at the next pass")

    def _set_hold_all(self, enabled: bool) -> ActionResult:
        self._repository().set_setting(HOLD_ALL_SETTING, enabled)
        queue = self._queue()
        if enabled:
            records, _ = self._service.store.records()
            for record in records:
                if record.status in (STATUS_RECEIVED, STATUS_NEEDS_OK, STATUS_STALLED):
                    queue.hold_batch(batch_token(record.batch_id))
            return ActionResult(True, "All batches held; new batches start held")
        prefix = f"{BatchKind.INBOX.value}:"
        for token in queue.held_batches():
            if token.startswith(prefix):
                queue.release_batch(token)
        return ActionResult(True, "All batches resumed")


__all__ = [
    "ACTIONS",
    "ActionResult",
    "BatchInboxControls",
    "BatchRow",
    "BatchSnapshot",
]
