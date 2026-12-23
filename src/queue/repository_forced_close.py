"""Close the job repository for a forced exit without waiting for its lock forever.

A normal close waits for the repository lock, because the application is still alive to wait. A forced exit cannot: the
thread that holds the lock may be the one that hangs, and a process that waits for it stays behind without a window and
keeps the single-instance lock. Ending the process without the close is safe for the file: SQLite rolls a write that was
cut off back at the next open, exactly as after a crash.
"""

from __future__ import annotations

from typing import Any

from src.queue.job_model import Job


def close_within(store: Any, *, lock_timeout: float, interrupted: Job | None = None) -> bool:
    """Close ``store`` once its lock is free; ``False`` when it was not free within ``lock_timeout`` seconds.

    ``interrupted`` is the job whose worker never stopped (see ``JobRepository.close_leaving_interrupted``). The lock is
    re-entrant, so the ordinary close methods run unchanged under it.
    """
    lock = getattr(store, "_lock", None)
    if lock is not None and not lock.acquire(timeout=lock_timeout):
        return False
    try:
        if interrupted is not None:
            store.close_leaving_interrupted(interrupted)
        else:
            (getattr(store, "close", None) or store.shutdown)()
    finally:
        if lock is not None:
            lock.release()
    return True
