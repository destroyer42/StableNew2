"""DATA-HOLES: which job made a video clip, for the review decisions about it.

A decision about a picture reads the job id from the picture's own metadata; a clip carries none, so no video decision
joined to a job. A clip's job is taken only from repository or run evidence, never from a name alone:

1. ``resolve_published_clip``: a completed job recorded this very file (or a byte-identical copy of it);
2. else the job id the run manifest beside the clip names, when that job is in the repository (the clip may have been
   archived by a Delete, so the recorded path no longer matches).

Anything else, two jobs recording the same file included, is unknown and stays unknown.

A review decision (``clip_decision_job``) has one more: a job that failed or was cancelled can leave a clip it never
recorded. That job made it when the file's name carries its id **and** the clip lies in the run folder the job recorded.
A decision that still finds no job says why under ``MISSING_JOB_KEY``.

``plan_job_links`` and ``apply_job_links`` are the one-time backfill for decisions saved before this, by the same
proof (``clip_decision_job``). They never
rewrite a decision row: one ``review_job_link`` row is appended per proven clip, which ``decision_rates`` reads only
when no decision row names a job.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.learning.learning_record import (
    JOB_LINK_KIND,
    LearningRecord,
    LearningRecordWriter,
)
from src.review.output_info import recorded_clip_job

log = logging.getLogger(__name__)

#: The same suffixes ``decision_rates`` counts as clips.
CLIP_SUFFIXES = (".mp4", ".webm", ".mov", ".gif")
LINK_SOURCE = "review_job_backfill"

#: Why a decision was not linked (the backfill's report).
UNPROVEN = "unproven"
CHANGED = "file_changed"

#: Additive decision metadata: why a clip's decision names no job.
MISSING_JOB_KEY = "source_job_missing"
#: Neither the file's name nor a run manifest names a job (an imported or hand-made file).
NO_JOB_NAMED = "no_job_named"
#: One of them does, but nothing proves that job made these bytes.
JOB_UNPROVEN = "job_not_proven"


def is_clip(path: str | Path) -> bool:
    return str(path or "").lower().endswith(CLIP_SUFFIXES)


def clip_source_job(path: str | Path, *, repository: Any = None) -> str:
    """The id of the job that made the clip at ``path`` when the evidence proves it, else ``""``.

    Without a repository only the run manifest can be asked. Blocking (it may hash files); run it off the Tk thread.
    A relative recorded output path is resolved against the working directory, as the app writes it.
    """

    clip = Path(path)
    if repository is not None:
        from src.video.storyboard_import import resolve_published_clip

        known = resolve_published_clip(clip, repository=repository)
        if known.status == "unique":
            return str(known.job_id)
        if known.status == "ambiguous":
            return ""
    named = recorded_clip_job(clip)
    if not named or repository is None:
        return named
    finder = getattr(repository, "job_statuses_by_id_prefix", None)
    if not callable(finder):
        return ""
    try:
        return named if named in finder((named,)) else ""
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        log.debug("A clip's job could not be checked in the repository")
        return ""


def clip_decision_job(path: str | Path, *, repository: Any) -> str:
    """``clip_source_job``, else the failed or cancelled job whose run left the clip at ``path`` (else ``""``)."""

    clip = Path(path)
    return clip_source_job(clip, repository=repository) or _stopped_run_job(clip, repository)


def _stopped_run_job(clip: Path, repository: Any) -> str:
    if repository is None:
        return ""
    from src.video.storyboard_cuts import read_job
    from src.video.storyboard_import import jobs_named_by

    name = clip.name.lower()
    named = [job for job in jobs_named_by(repository, clip) if job[:8].lower() in name]
    if len(named) != 1:
        return ""
    job = read_job(repository, named[0])
    status = str(getattr(getattr(job, "status", None), "value", ""))
    result = getattr(job, "result", None)
    folder = result.get("output_dir") if isinstance(result, Mapping) else None
    if status not in ("failed", "cancelled") or not folder:
        return ""
    try:
        return named[0] if Path(str(folder)).resolve() == clip.parent.resolve() else ""
    except OSError:
        return ""


def missing_job_reason(path: str | Path) -> str:
    """Why the clip at ``path`` has no job: from its name and run manifest only, so no repository is needed."""

    from src.video.storyboard_import import path_job_tokens

    clip = Path(path)
    return JOB_UNPROVEN if recorded_clip_job(clip) or path_job_tokens(clip) else NO_JOB_NAMED


@dataclass(frozen=True, slots=True)
class JobLink:
    digest: str
    image_path: str
    job_id: str


@dataclass(frozen=True)
class LinkPlan:
    links: tuple[JobLink, ...]
    #: Clips with a decision, those already joined, and those left unknown by reason.
    clips: int
    joined: int
    skipped: Mapping[str, int]


def _metadata_rows(records_path: Path) -> Iterator[Mapping[str, Any]]:
    if not records_path.is_file():
        return
    with open(records_path, encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if "artifact_sha256" not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            metadata = row.get("metadata") if isinstance(row, dict) else None
            if isinstance(metadata, dict):
                yield metadata


def plan_job_links(records_path: str | Path, *, repository: Any) -> LinkPlan:
    """What the backfill would link. Reads only; a file at the recorded path must still hold the decided bytes."""

    from src.review.review_evidence import file_sha256  # review_evidence imports this module

    paths: dict[str, str] = {}
    joined: set[str] = set()
    for metadata in _metadata_rows(Path(records_path)):
        kind = metadata.get("record_kind")
        digest = str(metadata.get("artifact_sha256") or "").strip().lower()
        if not digest or kind not in ("review_disposition", JOB_LINK_KIND):
            continue
        if str(metadata.get("source_job_id") or "").strip():
            joined.add(digest)
        image_path = str(metadata.get("image_path") or "")
        if kind == "review_disposition" and is_clip(image_path):
            paths[digest] = image_path

    links: list[JobLink] = []
    skipped: Counter[str] = Counter()
    for digest, image_path in paths.items():
        if digest in joined:
            continue
        clip = Path(image_path)
        if clip.is_file() and file_sha256(clip) != digest:
            skipped[CHANGED] += 1
            continue
        job_id = clip_decision_job(clip, repository=repository)
        if job_id:
            links.append(JobLink(digest, image_path, job_id))
        else:
            skipped[UNPROVEN] += 1
    return LinkPlan(tuple(links), len(paths), len(joined & set(paths)), dict(skipped))


def apply_job_links(records_path: str | Path, plan: LinkPlan) -> int:
    """Append one link row per planned clip; returns how many were saved. Raises ``OSError`` when one was not."""

    writer = LearningRecordWriter(records_path)
    for link in plan.links:
        record = LearningRecord.from_pipeline_context(
            base_config={},
            variant_configs=[],
            randomizer_mode=JOB_LINK_KIND,
            metadata={
                "source": LINK_SOURCE,
                "record_kind": JOB_LINK_KIND,
                "artifact_sha256": link.digest,
                "image_path": link.image_path,
                "source_job_id": link.job_id,
            },
        )
        if writer.append_record(record) is False:
            raise OSError("A job link was not confirmed saved; see the log before retrying.")
    return len(plan.links)


__all__ = [
    "CHANGED",
    "CLIP_SUFFIXES",
    "JOB_UNPROVEN",
    "LINK_SOURCE",
    "MISSING_JOB_KEY",
    "NO_JOB_NAMED",
    "UNPROVEN",
    "JobLink",
    "LinkPlan",
    "apply_job_links",
    "clip_decision_job",
    "clip_source_job",
    "is_clip",
    "missing_job_reason",
    "plan_job_links",
]
