"""REWORK-FAILED-STUCK: tell the phone and the lanes that a rework's job failed or was cancelled.

A finished rework tells the phone itself: its result is published beside the original. A failed or cancelled one has
no result, so each sync cycle asks the job repository (the authority; nothing is kept here about a running job) how the
reworks still open are doing. Queued, held and running jobs are not an end. An end is final: a requeue only ever takes
a running job back to queued, and a retry is a new job.

The end is a note, never a decision. Runs on the sync worker thread.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Mapping
from threading import Event
from typing import Any

from src.app.review_gateway_protocol import SCHEMA_VERSION, scrub_text
from src.queue.failure_triage import triage_failure
from src.queue.job_model import JobStatus
from src.review.review_lanes import LaneIndex
from src.utils.review_gateway_flags import REWORK_ENDED

log = logging.getLogger(__name__)

#: Ends sent in one request, and failed jobs read in full in one cycle.
BATCH = 200
#: The longest reason the gateway takes.
MAX_REASON = 120


class ReworkEnds:
    def __init__(self, ledger: Any, lanes: LaneIndex, repository: Callable[[], Any]) -> None:
        self._ledger = ledger
        self._lanes = lanes
        self._repository = repository
        #: Ends noted here that the gateway has not taken (an older one never does, so they wait for a newer one).
        self._unsent: dict[str, dict[str, str]] = {}
        self._refused = False

    def step(self, client: Any, cancel: Event | None = None) -> None:
        try:
            self._look()
        except (sqlite3.Error, OSError, LookupError, RuntimeError, ValueError) as error:
            # Looked at again in the next cycle; the sync goes on.
            log.warning("The ended reworks could not be read (%s)", type(error).__name__)
        if self._refused or REWORK_ENDED not in client.features:
            return
        while self._unsent and not (cancel is not None and cancel.is_set()):
            some = dict(list(self._unsent.items())[:BATCH])
            if not client.send_rework_ends(rework_ends(some)):
                self._refused = True  # asked again after a restart
                log.warning("The review gateway refused the ended reworks")
                return
            self._ledger.close_reworks(list(some))
            for job_id in some:
                del self._unsent[job_id]

    def _look(self) -> None:
        waiting = [job for job in self._ledger.open_reworks() if job not in self._unsent]
        repository = self._repository() if waiting else None
        if repository is None:
            return
        found = repository.job_statuses_by_id_prefix(waiting)
        states = {job: found[job] for job in waiting if job in found}
        finished = [job for job, state in states.items() if state == JobStatus.COMPLETED.value]
        if finished:
            self._ledger.close_reworks(finished)
        failed = [job for job, state in states.items() if state == JobStatus.FAILED.value][:BATCH]
        entries = repository.get_job_entries(failed) if failed else {}
        ends = {job: _failed(entries[job]) for job in failed if job in entries}
        ends.update(
            {
                job: {"outcome": "cancelled"}
                for job, state in states.items()
                if state == JobStatus.CANCELLED.value
            }
        )
        if ends:
            self._lanes.note_job_ends(ends)
            self._unsent.update(ends)


def rework_ends(ends: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """The request for ``{job id: {outcome, reason?}}``."""

    return {
        "schema_version": SCHEMA_VERSION,
        "type": "rework_ends",
        "jobs": [{"job_id": job_id, "end": dict(end)} for job_id, end in ends.items()],
    }


def _failed(entry: Any) -> dict[str, str]:
    """The failure in the words the PC's Batches uses, never the raw error (it can hold paths)."""

    triage = triage_failure(
        error_message=entry.error_message,
        envelope=entry.error_envelope,
        result=entry.result if isinstance(entry.result, Mapping) else None,
    )
    reason = scrub_text(triage.label, MAX_REASON)
    return {"outcome": "failed", **({"reason": reason} if reason else {})}


__all__ = ["ReworkEnds", "rework_ends"]
