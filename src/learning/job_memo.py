"""What Learning derives from each rated job's stored snapshot, kept between loads (PC-LEARNED-SLOW-LEFT).

A stored snapshot and its creation time never change, and reading and re-deriving thousands of them was most of the
time a new rating cost the phone's Learned list. Only the small derived facts are kept, never the snapshots, so a later
load reads just the jobs rated since. A job History does not hold is asked for again each time.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, NamedTuple

from src.learning.decision_rates import JobFacts, job_facts
from src.learning.learning_journal import JobRecipe, job_recipe
from src.learning.stage_picks import adetailer_profile


class _Derived(NamedTuple):
    facts: JobFacts
    profile: str
    #: Without its creation time, which only the journal asks for.
    recipe: JobRecipe


class JobMemo:
    """One per History database. Loads may run on different threads: an entry is derived from unchanging data, so two
    of them storing the same job store the same value."""

    def __init__(self) -> None:
        self._held: dict[str, _Derived] = {}
        self._created: dict[str, str] = {}

    def _derived(
        self,
        job_ids: Sequence[str],
        read_snapshots: Callable[[Sequence[str]], Mapping[str, Mapping[str, Any]]],
    ) -> dict[str, _Derived]:
        missing = [job for job in job_ids if job not in self._held]
        if missing:
            for job, snapshot in read_snapshots(missing).items():
                self._held[job] = _Derived(
                    job_facts(snapshot), adetailer_profile(snapshot), job_recipe(snapshot, "")
                )
        return {job: self._held[job] for job in job_ids if job in self._held}

    def facts(self, job_ids: Sequence[str], read_snapshots: Any) -> dict[str, JobFacts]:
        return {job: found.facts for job, found in self._derived(job_ids, read_snapshots).items()}

    def profiles(self, job_ids: Sequence[str], read_snapshots: Any) -> dict[str, str]:
        return {job: found.profile for job, found in self._derived(job_ids, read_snapshots).items()}

    def recipes(
        self,
        job_ids: Sequence[str],
        read_snapshots: Any,
        read_created: Callable[[Sequence[str]], Mapping[str, str]],
    ) -> dict[str, JobRecipe]:
        derived = self._derived(job_ids, read_snapshots)
        unknown = [job for job in derived if job not in self._created]
        if unknown:
            self._created.update(read_created(unknown))
        return {
            job: replace(found.recipe, created=self._created.get(job, "")[:19])
            for job, found in derived.items()
        }


__all__ = ["JobMemo"]
