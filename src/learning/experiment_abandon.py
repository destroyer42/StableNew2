"""LEARNED-1: reconcile a saved experiment's plan statuses with History, and close one as abandoned.

A saved plan keeps the variant statuses it had when it was last saved. A variant saved as "queued" whose job later
finished, failed, was cancelled or was pruned from History stayed "queued" in the file for weeks, so
``closure_blocker`` ("Generation has not finished") refused the close and nothing could be done from the phone or the PC.

* ``reconcile_payload`` returns a **copy** of a session payload with those statuses brought in line with History:
  a job that ended is shown as it ended; a variant with no job, or whose job History no longer holds, is shown as
  ``cancelled``; a variant whose job is still queued or running is left alone (it is live work). Nothing is saved.
* ``is_live`` says whether any variant still has a live job: only then is an experiment "still running".
* ``abandon_experiment`` writes the same closure block the Close button writes (``set_closure``, nothing else), marked
  ``abandoned`` with the reason, and it needs no finished generation: it is the operator's decision to give up.
* ``history_statuses`` reads ``state/jobs.sqlite3`` through a read-only URI. It never writes.

Reopen (``reopen_experiment``) undoes an abandoned close like any other.
"""

from __future__ import annotations

import copy
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.learning.experiment_outcome import (
    CLOSURE_SCHEMA,
    OUTCOME_AWAITING_RATINGS,
    OUTCOME_INSUFFICIENT_EVIDENCE,
    TERMINAL_STATUSES,
    ClosureRefused,
    closure_of,
    derive_outcome,
)

#: Every abandoned close's note starts with this, so a list can tell them from a Close made after a finished run.
ABANDON_MARK = "Closed as abandoned"
DEFAULT_REASON = "its generation never finished and no job is left"
LIVE_STATUSES = frozenset({"queued", "running"})

#: ``job id -> status`` for the ids History holds; an id it does not hold is absent. ``None`` when History cannot be read.
HistoryLookup = Callable[[Iterable[str]], "Mapping[str, str] | None"]


def history_statuses(db_path: Path | str | None = None) -> HistoryLookup:
    """A lookup over the job History file, read-only (``mode=ro``); it never creates or writes anything."""

    def lookup(job_ids: Iterable[str]) -> dict[str, str] | None:
        path = db_path
        if path is None:
            from src.state import workspace_paths

            path = workspace_paths.workspace_paths.job_repository()
        wanted = sorted({str(item) for item in job_ids if item})
        if not Path(path).is_file():
            return None
        found: dict[str, str] = {}
        try:
            connection = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
            try:
                for start in range(0, len(wanted), 500):
                    chunk = wanted[start : start + 500]
                    marks = ",".join("?" * len(chunk))
                    rows = connection.execute(
                        f"SELECT job_id, status FROM jobs WHERE job_id IN ({marks})", chunk
                    )
                    found.update({str(job): str(status).lower() for job, status in rows})
            finally:
                connection.close()
        except sqlite3.Error:
            return None
        return found

    return lookup


def default_lookup() -> HistoryLookup | None:
    """The app's History lookup; none under pytest (a test passes its own, never the machine's real History)."""

    import os

    return None if os.environ.get("PYTEST_CURRENT_TEST") else history_statuses()


def _plan(payload: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    return [item for item in (payload or {}).get("plan") or [] if isinstance(item, Mapping)]


def _status(item: Mapping[str, Any]) -> str:
    return str(item.get("status") or "").strip().lower()


def reconcile_payload(payload: Mapping[str, Any], lookup: HistoryLookup | None) -> dict[str, Any]:
    """A copy of ``payload`` whose unfinished variants are shown as History says (see the module note).

    With no lookup, or when History cannot be read, the copy is unchanged: an unreadable History proves nothing.
    """

    result = copy.deepcopy(dict(payload))
    pending: list[Any] = [item for item in _plan(result) if _status(item) not in TERMINAL_STATUSES]
    if not pending or lookup is None:
        return result
    known = lookup([str(item.get("job_id") or "") for item in pending])
    if known is None:
        return result
    for item in pending:
        job = str(item.get("job_id") or "")
        seen = known.get(job) if job else None
        if seen in LIVE_STATUSES:
            continue
        if seen in TERMINAL_STATUSES:
            item["status"] = seen
        else:
            item["status"] = "cancelled"
    return result


def asked_once(
    lookup: HistoryLookup | None, payloads: Iterable[Mapping[str, Any]]
) -> HistoryLookup | None:
    """``lookup`` for a pass over many experiments: History is asked once, for every unfinished variant of them all.

    Only for ids of ``payloads``. Each separate question opens the History file again, which is most of what a pass
    over the saved experiments costs."""

    if lookup is None:
        return None
    wanted = {
        str(item.get("job_id") or "")
        for payload in payloads
        for item in _plan(payload)
        if _status(item) not in TERMINAL_STATUSES
    }
    known = lookup(sorted(wanted)) if wanted else {}
    return lambda _job_ids: known


def is_live(payload: Mapping[str, Any], lookup: HistoryLookup | None) -> bool:
    """Whether a variant still has a queued or running job in History (so the experiment is still running)."""

    pending = [item for item in _plan(payload) if _status(item) not in TERMINAL_STATUSES]
    if not pending or lookup is None:
        return False
    known = lookup([str(item.get("job_id") or "") for item in pending]) or {}
    return any(known.get(str(item.get("job_id") or "")) in LIVE_STATUSES for item in pending)


def is_stuck(payload: Mapping[str, Any], lookup: HistoryLookup | None) -> bool:
    """Unfinished in the saved file, yet History holds no live job for it: it will never finish by itself."""

    if closure_of(payload) is not None or lookup is None:
        return False
    pending = [item for item in _plan(payload) if _status(item) not in TERMINAL_STATUSES]
    if not pending:
        return False
    known = lookup([str(item.get("job_id") or "") for item in pending])
    if known is None:
        return False
    return not any(known.get(str(item.get("job_id") or "")) in LIVE_STATUSES for item in pending)


def is_abandoned(payload: Mapping[str, Any] | None) -> bool:
    block = closure_of(payload)
    return bool(block and block.get("abandoned"))


def abandon_closure(
    payload: Mapping[str, Any],
    ratings: Mapping[str, Any] | None,
    *,
    reason: str = DEFAULT_REASON,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The closure block for giving the experiment up (pure). Refuses one that is already closed."""

    if closure_of(payload) is not None:
        raise ClosureRefused("This experiment is already closed.")
    outcome = derive_outcome(payload, ratings, closure=None)
    code = (
        OUTCOME_INSUFFICIENT_EVIDENCE if outcome.code == OUTCOME_AWAITING_RATINGS else outcome.code
    )
    text = str(reason or "").strip() or DEFAULT_REASON
    return {
        "schema": CLOSURE_SCHEMA,
        "closed_at": (now or datetime.now(UTC)).isoformat(),
        "evidence_fingerprint": outcome.fingerprint,
        "outcome_code": code,
        "note": f"{ABANDON_MARK}: {text}.",
        "abandoned": True,
        "reason": text,
    }


def abandon_experiment(
    store: Any,
    experiment_id: str,
    payload: Mapping[str, Any],
    ratings: Mapping[str, Any] | None,
    lookup: HistoryLookup | None,
    *,
    reason: str = DEFAULT_REASON,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record the abandoned close in the saved session (the closure block only). Returns the block.

    The fingerprint is taken from the reconciled view, the one every later read derives, so the saved block is not
    shown as "changed since closure".
    """

    closure = abandon_closure(reconcile_payload(payload, lookup), ratings, reason=reason, now=now)
    if not store.set_closure(experiment_id, closure):
        raise ClosureRefused("This experiment has no saved session to close. Save it first.")
    return closure


__all__ = [
    "ABANDON_MARK",
    "DEFAULT_REASON",
    "abandon_closure",
    "abandon_experiment",
    "asked_once",
    "default_lookup",
    "history_statuses",
    "is_abandoned",
    "is_live",
    "is_stuck",
    "reconcile_payload",
]
