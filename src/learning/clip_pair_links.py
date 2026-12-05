"""LEARN-PAIR P1b: one small row per finished clip that proves which picture it was made from.

Design: ``docs/work_packages/LEARN-PAIR_picture_to_clip_preference_design.md`` section 3.2 ("Link row", "Backfill") and
the P1b row of section 3.7. The one thing about a clip that decays is the proof of its source picture: picture files are
archived by a Delete or copied elsewhere by a Keep. So when a clip job finishes, the join of P1a
(``clip_pairs.join_clip``, reused here, never copied) runs once while the picture is still where the clip found it, and
one ``clip_pair_link`` row is appended to the evidence file per clip file:

* the clip job id and the SHA-256 of the clip's bytes (the CR-2 key ``(job_id, artifact_sha256)``);
* the picture's SHA-256, the picture's job, the job that holds its prompt (``ancestor``), how it was joined, whether
  the join is ``verified`` and the prompt's ``origin`` (txt2img or img2img).

**No prompt text, no framing** (framing is derived on read, so a better lexicon is never stale) and none of the image
rating keys (``user_rating``, ``image_path``, a top-level ``artifact_sha256``, ``source_job_id``): everything sits under
``metadata.clip_pair``, a kind ``RecommendationEngine`` and analytics skip (invariant 8a). A clip that cannot be joined
gets no row; P1a's report shows it with its reason.

Writing is append-only and idempotent: a ``(clip job, clip bytes)`` already recorded is never written again, checked
under the evidence file's lock. ``attach_clip_pair_recorder`` wires the completion handler at composition (the
``attach_rework_recorder`` pattern); ``plan_backfill`` and ``apply_backfill`` are ``tools/backfill_clip_pair_links.py``,
which also catches a job that finished while the app was closing.

Blocking (it hashes files and reads the job repository read-only) and Tk-free.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from src.learning.clip_pairs import ClipPair, PairSources, PictureFile, join_clip, picture_path
from src.learning.learning_paths import get_learning_records_path
from src.learning.learning_record import (
    CLIP_PAIR_LINK_KIND,
    LearningRecord,
    LearningRecordWriter,
    evidence_file_lock,
)

log = logging.getLogger(__name__)

LINK_KEY = "clip_pair"
LINK_VERSION = 1
RECORDED_AT_COMPLETION = "completion"
RECORDED_BY_BACKFILL = "backfill"

#: Why the backfill appends nothing for a clip, besides P1a's unjoined reasons (``clip_pairs.UNJOINED_REASONS``).
SKIP_NO_OUTPUT = "no_clip_output"
SKIP_CLIP_MISSING = "clip_missing"
#: ``--apply`` re-reads each file just before writing: a picture or clip whose bytes changed since the report is refused.
REFUSED_PICTURE_CHANGED = "picture_changed_since_report"
REFUSED_CLIP_CHANGED = "clip_changed_since_report"

#: The same suffixes ``review.clip_job`` and ``decision_rates`` count as clips.
CLIP_SUFFIXES = (".mp4", ".webm", ".mov", ".gif")
_HEX = frozenset("0123456789abcdef")
_ERRORS = (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _sha(value: Any) -> str:
    text = _text(value).lower()
    return text if len(text) == 64 and set(text) <= _HEX else ""


def is_clip(path: str) -> bool:
    return str(path or "").lower().endswith(CLIP_SUFFIXES)


@dataclass(frozen=True, slots=True)
class ClipPairLink:
    """One proven picture-to-clip link. Ids, digests and closed values only."""

    clip_job_id: str
    clip_sha256: str
    picture_sha256: str
    picture_job_id: str
    ancestor_job_id: str
    verified: bool
    method: str
    origin: str

    @property
    def key(self) -> tuple[str, str]:
        return self.clip_job_id, self.clip_sha256

    @classmethod
    def of(cls, pair: ClipPair, clip_sha256: str) -> ClipPairLink | None:
        """The link a joined pair proves for one clip file; ``None`` for an unjoined pair or a bad digest."""

        if not pair.joined or not pair.clip_job_id or not _sha(clip_sha256):
            return None
        return cls(
            clip_job_id=pair.clip_job_id,
            clip_sha256=_sha(clip_sha256),
            picture_sha256=pair.picture_sha256,
            picture_job_id=pair.picture_job_id,
            ancestor_job_id=pair.ancestor_job_id,
            verified=pair.verified,
            method=pair.method,
            origin=pair.origin,
        )

    def payload(self, recorded_by: str) -> dict[str, Any]:
        return {
            "v": LINK_VERSION,
            "clip_job_id": self.clip_job_id,
            "clip_sha256": self.clip_sha256,
            "picture_sha256": self.picture_sha256,
            "picture_job_id": self.picture_job_id,
            "ancestor_job_id": self.ancestor_job_id,
            "verified": self.verified,
            "method": self.method,
            "origin": self.origin,
            "recorded_by": recorded_by,
        }


def _parsed(payload: Any) -> ClipPairLink | None:
    if not isinstance(payload, Mapping) or payload.get("v") != LINK_VERSION:
        return None
    clip_job = _text(payload.get("clip_job_id"))
    clip_sha = _sha(payload.get("clip_sha256"))
    if not clip_job or not clip_sha or type(payload.get("verified")) is not bool:
        return None
    return ClipPairLink(
        clip_job_id=clip_job,
        clip_sha256=clip_sha,
        picture_sha256=_sha(payload.get("picture_sha256")),
        picture_job_id=_text(payload.get("picture_job_id")),
        ancestor_job_id=_text(payload.get("ancestor_job_id")),
        verified=payload["verified"],
        method=_text(payload.get("method")),
        origin=_text(payload.get("origin")),
    )


def read_links(records_path: str | Path) -> dict[tuple[str, str], ClipPairLink]:
    """Every valid link row by ``(clip job, clip bytes)``; the first row for a key stands. Read-only."""

    path = Path(records_path)
    found: dict[tuple[str, str], ClipPairLink] = {}
    if not path.is_file():
        return found
    with open(path, encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if CLIP_PAIR_LINK_KIND not in line:
                continue  # cheap prefilter: most lines are large image records that are never parsed
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            metadata = row.get("metadata") if isinstance(row, dict) else None
            if not isinstance(metadata, dict) or metadata.get("record_kind") != CLIP_PAIR_LINK_KIND:
                continue
            link = _parsed(metadata.get(LINK_KEY))
            if link is not None:
                found.setdefault(link.key, link)
    return found


def _record(link: ClipPairLink, recorded_by: str) -> LearningRecord:
    # No primary model or settings, no image_path or user_rating: the row is not evidence about a picture's settings,
    # and no image reader may count it as one.
    return LearningRecord(
        run_id=f"clip-pair-{uuid.uuid4().hex}",
        timestamp=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
        base_config={},
        variant_configs=[],
        randomizer_mode="",
        randomizer_plan_size=0,
        primary_model="",
        primary_sampler="",
        primary_scheduler="",
        primary_steps=0,
        primary_cfg_scale=0.0,
        metadata={"record_kind": CLIP_PAIR_LINK_KIND, LINK_KEY: link.payload(recorded_by)},
    )


def append_links(
    records_path: str | Path,
    links: Iterable[ClipPairLink],
    *,
    recorded_by: str,
    still_same: Callable[[ClipPairLink], bool] | None = None,
) -> int:
    """Append the links not yet recorded; returns how many rows were written.

    The recorded keys are read and the rows appended under the evidence file's lock, so two writers (the completion
    handler and a backfill) cannot both write one clip. ``still_same`` is asked just before each row is written and a
    link it answers ``False`` for is skipped. Raises ``OSError`` when a row was not confirmed saved.
    """

    path = Path(records_path)
    writer = LearningRecordWriter(path)
    written = 0
    with evidence_file_lock(path):
        recorded = set(read_links(path))
        for link in links:
            if link.key in recorded or (still_same is not None and not still_same(link)):
                continue
            if writer.append_record(_record(link, recorded_by)) is False:
                raise OSError("A clip pair link was not confirmed saved.")
            recorded.add(link.key)
            written += 1
    return written


# -- the clip files of a job ------------------------------------------------------------------------------------------


def clip_outputs(result: Any) -> tuple[str, ...]:
    """The clip files a finished job's result names (canonical result artifacts only, never a checkpoint)."""

    from src.queue.batch_projection import collect_artifact_refs

    if not isinstance(result, Mapping):
        return ()
    return tuple(
        ref.path
        for ref in collect_artifact_refs(result)
        if ref.origin == "result" and is_clip(ref.path)
    )


def _stages(snapshot: Any) -> tuple[str, ...]:
    snapshot = _mapping(snapshot)
    job = _mapping(snapshot.get("normalized_job")) or snapshot
    listed = job.get("stages")
    return tuple(
        str(_mapping(stage).get("stage_type") or "")
        for stage in (listed if isinstance(listed, list) else [])
        if _mapping(stage).get("enabled", True)
    )


def is_clip_job(snapshot: Any) -> bool:
    """A job the pair join reads: a Comfy Video Workflow job (its frozen NJR has the ``video_workflow`` stage)."""

    return "video_workflow" in _stages(snapshot)


def _hash(path: Path) -> str:
    from src.learning.clip_pair_sources import sha256_of_file

    try:
        return sha256_of_file(path) if path.is_file() else ""
    except OSError:
        return ""


# -- the completion handler ---------------------------------------------------------------------------------------------


class _LinkSources(PairSources, Protocol):
    def resolve(self, text: str) -> Path: ...

    def close(self) -> None: ...


def record_finished_clip(
    records_path: Path,
    job: Any,
    result: Any,
    sources_factory: Callable[[], _LinkSources],
) -> int:
    """Append the links of one finished clip ``Job``; ``0`` when it is not a completed clip job, cannot be joined, or
    is already recorded."""

    from src.queue.job_model import JobStatus

    snapshot = getattr(job, "snapshot", None)
    if getattr(job, "status", None) is not JobStatus.COMPLETED or not is_clip_job(snapshot):
        return 0
    outputs = clip_outputs(getattr(job, "result", None) or result)
    if not outputs:
        return 0
    job_id = str(job.job_id)
    sources = sources_factory()
    try:
        pair = join_clip(job_id, _mapping(snapshot), sources)
        if not pair.joined:
            return 0
        links = [
            link
            for output in outputs
            if (link := ClipPairLink.of(pair, _hash(sources.resolve(output)))) is not None
        ]
    finally:
        sources.close()
    return append_links(records_path, links, recorded_by=RECORDED_AT_COMPLETION) if links else 0


def _live_sources(job_service: Any) -> Callable[[], _LinkSources] | None:
    """Read-only sources over the live repository file (``mode=ro``), the files relative to the app's working
    directory, and no decision rows: a new clip names its picture itself; older ones are left to the backfill."""

    store = getattr(job_service, "history_store", None)
    database = getattr(store, "path", None)
    if database is None:
        return None

    def open_sources() -> _LinkSources:
        from src.learning.clip_pair_sources import RepositorySources

        return RepositorySources(database, app_root=Path.cwd())

    return open_sources


def attach_clip_pair_recorder(
    job_service: Any,
    records_path: Callable[[], Path] = get_learning_records_path,
    *,
    sources_factory: Callable[[], _LinkSources] | None = None,
) -> None:
    """Record which picture each clip came from when its job finishes (composition root; a no-op for other jobs)."""

    register = getattr(job_service, "register_completion_handler", None)
    if not callable(register):
        return
    factory = sources_factory or _live_sources(job_service)
    if factory is None:
        return

    def finished(job: Any, result: Any) -> None:
        try:
            if is_clip_job(getattr(job, "snapshot", None)):
                record_finished_clip(records_path(), job, result, factory)
        except _ERRORS as error:
            log.warning("A clip's source picture was not recorded (%s)", type(error).__name__)

    register(finished)


# -- the backfill ----------------------------------------------------------------------------------------------------


class BackfillSources(_LinkSources, Protocol):
    """``clip_pair_sources.RepositorySources`` as the backfill reads it (read-only)."""

    def clip_snapshots(self) -> Iterable[tuple[str, Mapping[str, Any]]]: ...

    def artifact_references(self, job_id: str) -> list[str]: ...

    def picture_file_now(self, path: str) -> PictureFile: ...


@dataclass(frozen=True, slots=True)
class PlannedLink:
    link: ClipPairLink
    clip_path: str
    #: The picture file the report read and its bytes then; ``""`` when the join did not rely on the file.
    picture_path: str = ""
    picture_sha256_seen: str = ""


@dataclass(frozen=True)
class BackfillPlan:
    """What a backfill would append. Counts and closed reasons only."""

    clips: int
    links: tuple[PlannedLink, ...]
    #: Clip files already linked.
    already: int
    #: Clip jobs left without a link, by reason (P1a's unjoined reasons, ``no_clip_output``, ``clip_missing``).
    skipped: Mapping[str, int]


def plan_backfill(sources: BackfillSources, recorded: Iterable[tuple[str, str]]) -> BackfillPlan:
    """Walk completed clip jobs read-only and plan a link for each clip file whose picture joins (steps 1 to 3)."""

    known = set(recorded)
    planned: list[PlannedLink] = []
    skipped: Counter[str] = Counter()
    already = clips = 0
    for job_id, snapshot in sources.clip_snapshots():
        clips += 1
        outputs = [ref for ref in sources.artifact_references(job_id) if is_clip(ref)]
        if not outputs:
            skipped[SKIP_NO_OUTPUT] += 1
            continue
        pair = join_clip(job_id, snapshot, sources)
        if not pair.joined:
            skipped[pair.reason] += 1
            continue
        path = picture_path(snapshot)
        seen = sources.picture_file(path) if path else PictureFile()
        relied = seen.exists and seen.sha256 == pair.picture_sha256
        found = 0
        for output in outputs:
            link = ClipPairLink.of(pair, _hash(sources.resolve(output)))
            if link is None:
                continue
            found += 1
            if link.key in known:
                already += 1
                continue
            known.add(link.key)
            planned.append(
                PlannedLink(
                    link,
                    output,
                    path if relied else "",
                    seen.sha256 if relied else "",
                )
            )
        if not found:
            skipped[SKIP_CLIP_MISSING] += 1
    return BackfillPlan(clips, tuple(planned), already, dict(skipped))


@dataclass(frozen=True)
class BackfillResult:
    appended: int
    refused: Mapping[str, int]


def apply_backfill(
    records_path: str | Path, plan: BackfillPlan, sources: BackfillSources
) -> BackfillResult:
    """Append the planned links. Each picture and clip file the report read is read again first; one whose bytes
    changed since is refused and nothing is written for it. A second run adds nothing."""

    refused: Counter[str] = Counter()
    by_key = {item.link.key: item for item in plan.links}

    def still_same(link: ClipPairLink) -> bool:
        item = by_key[link.key]
        if item.picture_path:
            now = sources.picture_file_now(item.picture_path)
            if not now.exists or now.sha256 != item.picture_sha256_seen:
                refused[REFUSED_PICTURE_CHANGED] += 1
                return False
        if _hash(sources.resolve(item.clip_path)) != link.clip_sha256:
            refused[REFUSED_CLIP_CHANGED] += 1
            return False
        return True

    appended = append_links(
        records_path,
        (item.link for item in plan.links),
        recorded_by=RECORDED_BY_BACKFILL,
        still_same=still_same,
    )
    return BackfillResult(appended, dict(refused))


__all__ = [
    "LINK_KEY",
    "LINK_VERSION",
    "RECORDED_AT_COMPLETION",
    "RECORDED_BY_BACKFILL",
    "REFUSED_CLIP_CHANGED",
    "REFUSED_PICTURE_CHANGED",
    "SKIP_CLIP_MISSING",
    "SKIP_NO_OUTPUT",
    "BackfillPlan",
    "BackfillResult",
    "BackfillSources",
    "ClipPairLink",
    "PlannedLink",
    "append_links",
    "apply_backfill",
    "attach_clip_pair_recorder",
    "clip_outputs",
    "is_clip",
    "is_clip_job",
    "plan_backfill",
    "read_links",
    "record_finished_clip",
]
