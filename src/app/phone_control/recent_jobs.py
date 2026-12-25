"""The newest History jobs, each read once (PC-LEARNED-SLOW).

A full History row carries the job's whole snapshot and result, and reading a few hundred takes seconds. The phone
sections need a few facts of each, again and again, so only ids and update times are asked for each time and a row is
read in full only when it is new or was written since.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from src.queue.job_stamps import read_job_stamps


class RecentJobs[T]:
    """``slim(entry)`` for the newest ``limit`` jobs of ``statuses``, newest first. One cache per use, kept on the
    repository it was read from. The slim value is shared between calls: the caller must not change it."""

    def __init__(self, slim: Callable[[Any], T]) -> None:
        self._slim = slim
        self._lock = threading.Lock()
        self._name = f"_recent_jobs_{id(self)}"

    def read(self, repository: Any, statuses: Any, limit: int) -> list[T]:
        return [value for _, value in self.read_written(repository, statuses, limit)]

    def read_written(self, repository: Any, statuses: Any, limit: int) -> list[tuple[str, T]]:
        """Each value with when its row was last written, for a caller that keeps what it derives from the row."""

        stamps = read_job_stamps(repository, statuses, limit)
        with self._lock:
            held: dict[str, tuple[str, T]] = getattr(repository, self._name, {})
            changed = [job for job, at in stamps if job not in held or held[job][0] != at]
            fresh = repository.get_job_entries(changed) if changed else {}
            kept: dict[str, tuple[str, T]] = {}
            for job, at in stamps:
                if job in fresh:
                    kept[job] = (at, self._slim(fresh[job]))
                elif job in held and held[job][0] == at:
                    kept[job] = held[job]
            setattr(repository, self._name, kept)
        return [kept[job] for job, _ in stamps if job in kept]


__all__ = ["RecentJobs"]
