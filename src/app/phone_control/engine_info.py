"""PHONE-ENGINE: the ``engine_info`` catalog section, what the phone's engine sheet says about each video engine.

For every engine the phone can make a clip with (the ``engines`` section) and the engine Follow a movement runs on (the
``follow_engine`` section) it says:

* approved or experimental, and the engine's own warnings, read from the same records and the same rule the desktop's
  pickers use (``make_modes.mode_engine``, the catalog record's ``policy_warnings``), never a copy;
* the engine's last ten finished clips from the job history (done or failed) and how many of them were rated, with the
  Clip Review tallies of those ratings (``clip_review_tallies``: per category, good out of rated, never one score);
* whether the engine takes Align Motion (``motion_alignment_support.alignment_support``) and, for the Follow engine
  only, an Align offer: the phone opens its existing Follow a movement screen, where Align Motion is on by default. No
  second line-up path is made here, and no engine other than the Follow engine is offered one, because Follow runs on
  that engine alone.

Read-only: nothing is queued, written or decided. No prompt, path, seed or picture crosses; a result is its time, whether
it finished and whether it was rated.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from src.app.phone_control.plan import Section
from src.app.phone_control.recent_jobs import RecentJobs
from src.app.phone_control.sections_engines import Engine, EngineCatalog
from src.app.phone_control.sections_follow import engine_length, engine_warnings
from src.learning.clip_review_tallies import CATEGORY_LABELS, build_clip_review_report
from src.learning.decision_rates import job_facts
from src.queue.job_model import JobStatus
from src.queue.job_repository import JobRepository
from src.review.clip_review import SavedClipRating, read_clip_reviews
from src.utils import review_gateway_flags as gateway_flags
from src.utils.file_cache import FileCache
from src.video.follow_clip import FollowEngine
from src.video.make_modes import mode_engine
from src.video.motion_alignment_support import alignment_support

log = logging.getLogger(__name__)

#: The gateway feature the section needs: nothing is published to a gateway that does not list it.
FEATURE: Final = gateway_flags.ENGINE_INFO
#: How many of an engine's latest results are counted.
RECENT: Final = 10
#: How many of the newest finished jobs are looked through to find them (a section bound, not a quota).
SCANNED: Final = 500
#: The engines section 16 and the Follow engine.
MAX_ENGINES: Final = 17
_MAX_WARNINGS: Final = 6
_FINISHED: Final = frozenset({JobStatus.COMPLETED, JobStatus.FAILED})


@dataclass(frozen=True)
class Result:
    """One finished clip of an engine."""

    at: str
    ok: bool
    job_id: str


def _utc_text(moment: datetime | None) -> str:
    if moment is None:
        return ""
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class _Clip:
    """What the sheet needs of one finished job."""

    workflow: str
    result: Result


def _clip(entry: Any) -> _Clip | None:
    if entry.status not in _FINISHED or not isinstance(entry.snapshot, Mapping):
        return None
    at = _utc_text(entry.completed_at or entry.created_at)
    done = entry.status is JobStatus.COMPLETED
    return _Clip(job_facts(entry.snapshot).workflow, Result(at, done, entry.job_id))


_CLIPS: RecentJobs[_Clip | None] = RecentJobs(_clip)
_RATINGS = FileCache()


def recent_results(entries: Iterable[Any], engine_ids: Iterable[str]) -> dict[str, list[Result]]:
    """Each engine's latest ``RECENT`` finished clips, newest first, from history entries (newest first), or from
    what ``_clip`` kept of them."""

    wanted = set(engine_ids)
    found: dict[str, list[Result]] = {engine: [] for engine in wanted}
    for entry in entries:
        clip = entry if entry is None or isinstance(entry, _Clip) else _clip(entry)
        if clip is None:
            continue
        results = found.get(clip.workflow)
        if results is not None and len(results) < RECENT:
            results.append(clip.result)
    return found


def _rated_by_job(records_path: Any) -> dict[str, SavedClipRating]:
    """The current rating of each rated clip, by the job that made it (a clip rated twice counts once, by its latest
    revision)."""

    if records_path is None:
        return {}
    # The records file is large; it is parsed again only when it changed. The result is shared: read only.
    return _RATINGS.read(records_path, lambda: _read_ratings(records_path)) or {}


def _read_ratings(records_path: Any) -> dict[str, SavedClipRating] | None:
    try:
        rows = read_clip_reviews(records_path).values()
    except OSError:
        log.warning("Clip ratings could not be read for the engine sheet", exc_info=True)
        return None  # not kept: the next build tries again
    by_job: dict[str, SavedClipRating] = {}
    for row in rows:
        if not row.job_id or not row.categories:
            continue
        held = by_job.get(row.job_id)
        if held is None or row.revision > held.revision:
            by_job[row.job_id] = row
    return by_job


def _tallies(engine_id: str, ratings: Sequence[SavedClipRating]) -> list[dict[str, Any]]:
    """Good out of rated for each category of the clips rated, through the desktop's own tally. The ratings are set
    under one key first, so a clip whose job was not found when it was rated still counts for the engine its job names
    now."""

    same = [
        dataclasses.replace(rating, engine="engine", workflow_id=engine_id) for rating in ratings
    ]
    report = build_clip_review_report(same)
    if not report.rows:
        return []
    return [
        {
            "id": tally.category,
            "label": CATEGORY_LABELS[tally.category],
            "rated": tally.rated,
            "good": tally.good,
            "partly": tally.partly,
        }
        for tally in report.rows[0].categories
        if tally.rated
    ]


def _results(
    results: Sequence[Result], rated: Mapping[str, SavedClipRating], engine_id: str
) -> dict[str, Any]:
    ratings = [rated[result.job_id] for result in results if result.job_id in rated]
    return {
        "count": len(results),
        "ok": sum(1 for result in results if result.ok),
        "failed": sum(1 for result in results if not result.ok),
        "rated": len(ratings),
        "recent": [
            {"at": result.at, "ok": result.ok, "rated": result.job_id in rated}
            for result in results
        ],
        "ratings": _tallies(engine_id, ratings),
    }


def _clean(text: Any, limit: int) -> str:
    return " ".join(str(text).replace("\\", " ").replace("/", " ").split())[:limit]


def _length(length: Mapping[str, Any]) -> dict[str, Any]:
    return {key: length[key] for key in ("min_s", "max_s", "default_s", "fps")}


def _catalog_entry(engine: Engine) -> dict[str, Any]:
    entry = engine.entry
    support = alignment_support(engine.spec)
    return {
        "id": engine.key,
        "label": entry["label"],
        "approved": entry["approved"],
        "experimental": entry["experimental"],
        "warnings": list(entry["warnings"])[:_MAX_WARNINGS],
        "length": _length(entry["length"]),
        "follow": False,
        "align": {"supported": bool(support.supported), "offer": False},
    }


def _follow_entry(engine: FollowEngine) -> dict[str, Any]:
    shown = mode_engine(engine.record)
    return {
        "id": engine.workflow_id,
        "label": _clean(engine.label, 80),
        "approved": shown.approved,
        "experimental": shown.experimental,
        "warnings": engine_warnings(engine)[:_MAX_WARNINGS],
        "length": engine_length(engine),
        "follow": True,
        "align": {"supported": engine.aligns, "offer": engine.aligns},
    }


def engine_info_body(
    catalog: EngineCatalog,
    follow: FollowEngine | None,
    entries: Iterable[Any],
    rated: Mapping[str, SavedClipRating],
) -> dict[str, Any]:
    """The section body. ``entries``: the newest finished jobs of the history, newest first."""

    shown: dict[str, dict[str, Any]] = {}
    for engine in catalog.engines:
        shown[engine.key] = _catalog_entry(engine)
    if follow is not None:
        found = _follow_entry(follow)
        held = shown.get(found["id"])
        if held is not None:
            # One engine both pickers know: the Follow entry's Align offer wins, the rest is the same record.
            held["follow"], held["align"] = True, found["align"]
        else:
            shown[found["id"]] = found
    for engine in (
        catalog.ending
    ):  # PHONE-END-PICTURE: facts about them too, last, so no other engine loses its place
        shown.setdefault(engine.key, _catalog_entry(engine))
    results = recent_results(entries, shown)
    engines = list(shown.values())[:MAX_ENGINES]
    for entry in engines:
        entry["results"] = _results(results[entry["id"]], rated, entry["id"])
    return {"engines": engines}


def _finished_jobs(repository: Any) -> list[Any]:
    lister = getattr(repository, "list_recent_jobs", None)
    if lister is None:
        return []
    try:
        if isinstance(repository, JobRepository):  # only new or rewritten jobs are read in full
            return _CLIPS.read(repository, set(_FINISHED), SCANNED)
        return list(lister(statuses=set(_FINISHED), limit=SCANNED))
    except Exception:  # noqa: BLE001 - the history is the PC's own file; what it cannot say is left out
        log.warning("The job history could not be read for the engine sheet", exc_info=True)
        return []


def engine_info_section(
    catalog: EngineCatalog,
    follow: FollowEngine | None,
    *,
    repository: Any = None,
    records_path: Any = None,
) -> Section:
    """``engine_info``: read from the job history (``repository``) and the Clip Review ratings (``records_path``);
    with neither, every engine says it has no results."""

    entries = _finished_jobs(repository) if repository is not None else []
    return Section(
        "engine_info", engine_info_body(catalog, follow, entries, _rated_by_job(records_path))
    )


__all__ = [
    "FEATURE",
    "MAX_ENGINES",
    "RECENT",
    "SCANNED",
    "Result",
    "engine_info_body",
    "engine_info_section",
    "recent_results",
]
