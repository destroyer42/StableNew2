"""The running jobs a screen shows: at most one per computer, this PC's first (no Tk calls).

``running_job`` is the first of ``running_jobs``. A state that only has the one job is a list of one, so with one job
at a time every screen reads what it always read.
"""

from __future__ import annotations

from typing import Any

from src.pipeline.job_facts import facts_of

_COMPUTERS = {"local": "This PC", "mac": "The Mac"}


def running_jobs_of(state: Any) -> tuple[Any, ...]:
    """The running rows of ``state``. A list that does not begin with its ``running_job`` is out of date."""
    shown = getattr(state, "running_job", None)
    if shown is None:
        return ()
    listed = getattr(state, "running_jobs", None)
    if isinstance(listed, tuple | list) and listed and listed[0] == shown:
        return tuple(listed)
    return (shown,)


def computer_name(worker: Any) -> str:
    return _COMPUTERS.get(str(worker or ""), "Unknown computer")


def computer_of(job: Any) -> str:
    """The computer a job runs on, in words."""
    return computer_name(facts_of(job).worker)


def pc_job_first(jobs: list[Any]) -> list[Any]:
    """The same summaries with this PC's in front."""
    return sorted(jobs, key=lambda job: facts_of(job).worker != "local")


__all__ = ["computer_name", "computer_of", "pc_job_first", "running_jobs_of"]
