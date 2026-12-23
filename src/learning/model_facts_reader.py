"""MODEL-PAGE: read the sources of ``model_facts`` with their own readers, and keep the result until one changes.

Blocking: call :meth:`ModelFactsReader.read` on a worker thread, never on the Tk thread. ``cancelled`` is asked between
the pages of the job history, the groups of decided jobs and the models; it raises ``InterruptedError``.

**What is kept.** Each source is read again only when its files changed (size or write time):

* decisions: the evidence file; the jobs behind them are immutable, so only jobs not seen before are looked up;
* history: the job repository. It changes with every job, so a summary is reused for ``history_max_age`` seconds even
  when the file changed; ``refresh=True`` reads everything again. ``report.read_at`` says when the result was made;
* catalogue, verdicts, recipes and the checkpoint library: small, checked every time.

Nothing is written. The caller passes the app's open ``JobRepository``: creating one would create files.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.analytics.model_catalogue import default_catalogue_path, load_catalogue
from src.learning.decision_rates import Decision, JobFacts, job_facts, read_current_decisions
from src.learning.model_facts import (
    LibraryFile,
    ModelFactsReport,
    SavedRecipe,
    Sources,
    build_model_facts,
)
from src.learning.model_run_history import ModelRunSummary, read_run_history
from src.learning.probe_verdict import VerdictStore

_JOBS_AT_ONCE = 500
HISTORY_MAX_AGE = 600.0

#: What reading a missing, locked, damaged or older file raises. One such source must not hide the others.
_UNREADABLE = (
    OSError,
    sqlite3.Error,
    ValueError,
    LookupError,
    TypeError,
    AttributeError,
    RuntimeError,
)

_Stamp = tuple[tuple[str, int, int], ...]


def _stamp(*paths: Path | None) -> _Stamp:
    found = []
    for path in paths:
        try:
            if path is not None:
                stat = path.stat()
                found.append((str(path), stat.st_size, stat.st_mtime_ns))
        except OSError:
            continue
    return tuple(found)


class ModelFactsReader:
    """One per app. ``read`` may be called from any worker; two calls at once wait for each other."""

    def __init__(
        self,
        *,
        records_path: Path,
        repository: Any | None,
        registry: Any | None = None,
        profiles: Any | None = None,
        verdicts: VerdictStore | None = None,
        catalogue_path: Path | None = None,
        history_max_age: float = HISTORY_MAX_AGE,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._records = Path(records_path)
        self._repository = repository
        self._registry = registry
        self._profiles = profiles
        self._verdicts = verdicts
        self._catalogue_path = catalogue_path
        self._max_age = history_max_age
        self._clock = clock
        self._lock = threading.Lock()
        self._decisions: tuple[_Stamp, list[Decision]] | None = None
        self._jobs: dict[str, JobFacts] = {}
        self._history: tuple[_Stamp, float, dict[str, ModelRunSummary]] | None = None
        self._result: tuple[Any, ModelFactsReport] | None = None

    def read(
        self, *, cancelled: Callable[[], bool] = lambda: False, refresh: bool = False
    ) -> ModelFactsReport:
        """The facts of every model. A source that cannot be read is named in ``problems``; the rest still counts."""

        with self._lock:
            if refresh:
                self._decisions = self._history = self._result = None
                self._jobs = {}
            problems: list[str] = []

            def attempt(label: str, action: Callable[[], Any], fallback: Any) -> Any:
                if cancelled():
                    raise InterruptedError("Model facts cancelled")
                try:
                    return action()
                except InterruptedError:
                    raise
                except _UNREADABLE as exc:
                    problems.append(f"The {label} could not be read ({type(exc).__name__}).")
                    return fallback

            registry = attempt("checkpoint library", self._open_registry, None)
            profiles = attempt("saved recipes", lambda: self._open_profiles(registry), None)
            verdicts = self._verdicts or attempt("probe verdicts", VerdictStore, None)
            decisions = attempt("keep and delete decisions", self._read_decisions, [])
            jobs = attempt(
                "jobs behind the decisions", lambda: self._read_jobs(decisions, cancelled), {}
            )
            history = attempt("job history", lambda: self._read_history(cancelled), {})

            catalogue_path = self._catalogue_path or default_catalogue_path()
            store_root = getattr(getattr(profiles, "store", None), "root", None)
            key = (
                _stamp(catalogue_path, getattr(registry, "cache_path", None)),
                verdicts.stamp() if verdicts is not None else (),
                _stamp(*sorted(Path(store_root).rglob("*.json"))) if store_root else (),
                self._decisions[0] if self._decisions else None,
                len(jobs),
                self._history[1] if self._history else None,
            )
            if self._result is not None and self._result[0] == key and not problems:
                return self._result[1]

            catalogue = load_catalogue(catalogue_path)
            if not catalogue.ok:
                problems.append(
                    "There is no model catalogue file yet."
                    if catalogue.status == "missing"
                    else catalogue.message
                )
            resolver = _Resolver(profiles, problems)
            report = build_model_facts(
                Sources(
                    library=attempt("checkpoint library", lambda: library_files(registry), []),
                    policy_for=resolver.policy,
                    recipe_for=resolver.recipe,
                    history=history,
                    decisions=decisions,
                    jobs=jobs,
                    verdicts=attempt("probe verdicts", verdicts.load_all, {}) if verdicts else {},
                    catalogue=catalogue.doc,
                ),
                cancelled=cancelled,
            )
            report = replace(
                report,
                problems=tuple(dict.fromkeys(problems)),
                read_at=datetime.now(UTC).isoformat(timespec="seconds"),
            )
            self._result = (key, report)
            return report

    def _open_registry(self) -> Any:
        if self._registry is not None:
            return self._registry
        from src.assets import AssetRegistry

        # Opened per read: an instance keeps the library as it was when first read.
        return AssetRegistry()

    def _open_profiles(self, registry: Any) -> Any:
        if self._profiles is not None or registry is None:
            return self._profiles
        from src.generation_profiles.identity import ModelIdentityResolver, RegistryShaLookup
        from src.generation_profiles.service import GenerationProfileService
        from src.image_backends.model_policy import RegistryFamilyLookup

        return GenerationProfileService(
            resolver=ModelIdentityResolver(
                family_lookup=RegistryFamilyLookup(registry), sha_lookup=RegistryShaLookup(registry)
            )
        )

    def _read_decisions(self) -> list[Decision]:
        stamp = _stamp(self._records)
        if self._decisions is None or self._decisions[0] != stamp:
            self._decisions = (stamp, read_current_decisions(self._records))
        return self._decisions[1]

    def _read_jobs(
        self, decisions: list[Decision], cancelled: Callable[[], bool]
    ) -> Mapping[str, JobFacts]:
        path = getattr(self._repository, "path", None)
        if self._repository is None or path is None:
            return self._jobs
        wanted = sorted({d.job_id for d in decisions if d.job_id and d.job_id not in self._jobs})
        for start in range(0, len(wanted), _JOBS_AT_ONCE):
            if cancelled():
                raise InterruptedError("Model facts cancelled")
            part = wanted[start : start + _JOBS_AT_ONCE]
            for job_id, snapshot in self._repository.read_snapshots_for_jobs(path, part).items():
                self._jobs[job_id] = job_facts(snapshot)
        return self._jobs

    def _read_history(self, cancelled: Callable[[], bool]) -> dict[str, ModelRunSummary]:
        if self._repository is None:
            return {}
        path = getattr(self._repository, "path", None)
        stamp = _stamp(path, Path(f"{path}-wal") if path else None)
        now = self._clock()
        if self._history is not None:
            seen, read, summaries = self._history
            if (stamp and seen == stamp) or now - read < self._max_age:
                return summaries
        summaries = read_run_history(self._repository, cancelled=cancelled)
        self._history = (stamp, now, summaries)
        return summaries


class _Resolver:
    """What the profile service says of a model: its rules and the recipe its picker applies."""

    def __init__(self, service: Any | None, problems: list[str]) -> None:
        self._service = service
        self._problems = problems

    def policy(self, name: str) -> Any | None:
        if self._service is None:
            return None
        try:
            return self._service.resolve(name).policy
        except _UNREADABLE as exc:
            self._problems.append(
                f"The app rules of a model could not be read ({type(exc).__name__})."
            )
            return None

    def recipe(self, name: str) -> SavedRecipe | None:
        if self._service is None:
            return None
        try:
            return saved_recipe(self._service, name)
        except _UNREADABLE as exc:
            self._problems.append(
                f"The recipe of a model could not be read ({type(exc).__name__})."
            )
            return None


def saved_recipe(service: Any, name: str) -> SavedRecipe | None:
    """The profile the picker and a packs x models batch use for ``name`` (``plan_for_model``), if it applies."""

    from src.generation_profiles.application import STATUS_IDENTITY_CONFLICT
    from src.generation_profiles.contract import IDENTITY_FAMILY

    plan, profile = service.plan_for_model(name, {"model": name})
    if profile is None or plan.status == STATUS_IDENTITY_CONFLICT:
        return None
    extras = profile.extras
    adds = [
        *([f"prompt text: {extras.positive}"] if extras.positive else ()),
        *([f"negative text: {extras.negative}"] if extras.negative else ()),
        *(f"LoRA {lora} at {strength:g}" for lora, strength in extras.loras),
    ]
    return SavedRecipe(
        label=f"{profile.kind}: {profile.name}",
        settings=dict(profile.settings),
        created_at=profile.created_at,
        family_wide=profile.model.kind == IDENTITY_FAMILY,
        adds=tuple(adds),
    )


def library_files(registry: Any | None) -> list[LibraryFile]:
    """The checkpoints of the registry's last scan, one per content. Nothing is scanned or hashed here."""

    if registry is None:
        return []
    from src.assets import AssetKind

    files = []
    for record in registry.cached_snapshot().records_for(AssetKind.CHECKPOINT):
        places = [place for place in record.locations if place.kind is AssetKind.CHECKPOINT]
        # The same bytes under two names are two selectable models, each with its own history.
        by_name: dict[str, list[Any]] = {}
        for place in places:
            by_name.setdefault(place.path.name.lower(), []).append(place)
        evidence = record.compatibility.evidence if record.compatibility is not None else ()
        structure = record.structural_evidence or {}
        for same in by_name.values():
            files.append(
                LibraryFile(
                    name=same[0].path.name,
                    sha256=record.sha256,
                    paths=tuple(str(place.path) for place in same),
                    architecture=str(structure.get("architecture") or ""),
                    family_evidence=tuple(
                        (item.family.value, item.source)
                        for item in evidence
                        if item.confidence.value != "filename_hint"
                    ),
                )
            )
    return files


__all__ = ["HISTORY_MAX_AGE", "ModelFactsReader", "library_files", "saved_recipe"]
