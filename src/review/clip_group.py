"""CLIP-REVIEW CR-3: which finished clips are variants of one another (design sections 3.3 and 4).

The PC forms the group; the phone never guesses from names or times. Two kinds of job are variants:

1. **Explicit variants**: jobs of one named ``stablenew.batch.v1`` batch whose name is the phone's ``Clip variants``
   (Make video or Again with changes with variants, PHONE-CONTROL P4). A packs x models batch, a desktop batch over
   several source images and a Make-clips batch carry other names and are never a group.
2. **Re-run family** (OD-C3, accepted 2026-11-30): a clip and its "Again with changes" / "Re-run with tweaks" children,
   joined by the recorded ``parent_job_id`` and the re-run marker, with the same source image. A continuation has no
   such marker, so it is never a variant.

Every lookup is by job id: the job itself, the jobs next to it that its batch id names, its recorded parent and the jobs
that name it as their parent. Nothing scans a newest-N window, so a family older than a long run of later jobs is still
found (BUG-CONTINUE-CLIP was this mistake in the Continue lookup).

The source image is compared, not assumed. A job's NJR freezes it as ``source_identity.original_sha256`` when it records
one, else by the content-addressed name of its prepared source image (``prepared_video_sources/<sha256[:20]>_...``). A
job with neither has an unknown source: a batch still groups it (one batch is one source), a re-run family does not.

Groups are related components of at most six clips; a larger family is split by age (oldest six first), so a member
that arrives later never moves an earlier clip into another group. The group id is the first 16 hex of the SHA-256 of
the oldest member's job id, which is also stable while the family grows. Blocking (SQLite reads): call it from the
publisher's worker, never from Tk. Read only: it stores nothing and owns no queue or runner.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from src.pipeline.history_variation_marker import VARIATION_KEY
from src.pipeline.output_naming import workflow_short_name
from src.queue.job_model import JobStatus
from src.video.motion_rerun import RERUN_KIND
from src.video.storyboard_import import recorded_output_paths

log = logging.getLogger(__name__)

#: The phone's name for a batch of clip variants (``src/app/phone_control/clip_assembly.py`` ``GROUP_NAME``).
VARIANTS_NAME = "Clip variants"
MAX_GROUP = 6
#: How many jobs one derivation reads at most; a family larger than this is cut (the oldest stay together).
MAX_VISITED = 48
#: Rows each side of a batch member that are searched for the rest of the batch (one admission is consecutive rows).
BATCH_SPAN = 64
CHILD_LIMIT = 50
VARIES_MAX = 40

_VIDEO = (".mp4", ".webm", ".mov", ".gif")
_PREFIX = re.compile(r"([0-9a-f]{20})_[0-9]+x[0-9]+_")
_SHA = re.compile(r"[0-9a-f]{64}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_UNREADABLE = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    RuntimeError,
    sqlite3.Error,
)
_FAILED = frozenset({JobStatus.FAILED, JobStatus.CANCELLED})

BatchIdentity = Callable[[Any], "Mapping[str, Any] | None"]


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


@dataclass(frozen=True)
class _Node:
    """One job, with what the derivation needs of it."""

    job_id: str
    created: str
    status: JobStatus
    njr: Mapping[str, Any]
    outputs: tuple[str, ...]

    @property
    def sort_key(self) -> tuple[str, str]:
        return (self.created, self.job_id)


def _node(entry: Any) -> _Node | None:
    """A repository row (a history entry or a batch candidate) as a node; ``None`` when it is not a video job."""

    snapshot = _mapping(getattr(entry, "snapshot", None))
    njr = _mapping(snapshot.get("normalized_job")) or snapshot
    if not njr or str(njr.get("workload_kind") or "") != "video":
        return None
    created = getattr(entry, "created_at", None)
    outputs = tuple(
        path
        for path in recorded_output_paths(getattr(entry, "result", None))
        if path.lower().endswith(_VIDEO)
    )
    return _Node(
        str(entry.job_id),
        str(created.isoformat() if isinstance(created, datetime) else created or ""),
        entry.status,
        njr,
        outputs,
    )


def _metadata(njr: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(_mapping(njr.get("provenance")).get("metadata"))


def _workflow(njr: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(_mapping(_mapping(njr.get("workload")).get("config")).get("video_workflow"))


def source_digest(njr: Mapping[str, Any]) -> str:
    """The first 20 hex of the SHA-256 of the clip's source image as the job froze it, or ``""`` when it did not."""

    identity = _mapping(_mapping(_metadata(njr).get("video_workflow")).get("source_identity"))
    sha = str(identity.get("original_sha256") or "").lower()
    if _SHA.fullmatch(sha):
        return sha[:20]
    paths = _mapping(njr.get("workload")).get("input_image_paths")
    first = str(paths[0]) if isinstance(paths, (list, tuple)) and paths else ""
    parts = re.split(r"[\\/]", first)
    if len(parts) >= 2 and parts[-2] == "prepared_video_sources":
        found = _PREFIX.match(parts[-1])
        if found:
            return found.group(1)
    return ""


def _parent_of_rerun(njr: Mapping[str, Any]) -> str:
    """The parent job id of a re-run with tweaks; ``""`` for any other job (a continuation included)."""

    source = _mapping(njr.get("source"))
    if source.get("kind") != "history_replay":
        return ""
    marker = _mapping(_mapping(source.get("metadata")).get(VARIATION_KEY))
    if marker.get("kind") != RERUN_KIND:
        return ""
    return str(source.get("parent_job_id") or "")


@dataclass(frozen=True)
class GroupMember:
    job_id: str
    order: int
    varies: str
    #: The clip files the job's result names (empty until it has finished); how a published sibling is found.
    outputs: tuple[str, ...] = ()


@dataclass(frozen=True)
class ClipGroup:
    """A group of two to six variants. ``order`` is 1-based, oldest first."""

    group: str
    members: tuple[GroupMember, ...]

    @property
    def of(self) -> int:
        return len(self.members)

    def member(self, job_id: str) -> GroupMember | None:
        return next((entry for entry in self.members if entry.job_id == job_id), None)

    def manifest(self, job_id: str) -> dict[str, Any] | None:
        """The manifest's ``clip_group`` member for one of the group's jobs."""

        found = self.member(job_id)
        if found is None:
            return None
        body: dict[str, Any] = {"group": self.group, "order": found.order, "of": self.of}
        if found.varies:
            body["varies"] = found.varies
        return body


def _seconds(workflow: Mapping[str, Any]) -> str:
    frames, fps = workflow.get("frame_count"), workflow.get("fps")
    if type(frames) is int and type(fps) is int and fps > 0:
        return f"{frames / fps:.1f} s"
    return ""


def _facts(node: _Node) -> dict[str, str]:
    workflow = _workflow(node.njr)
    intent = _mapping(_mapping(_metadata(node.njr).get("video_workflow")).get("motion_intent"))
    seed = workflow.get("seed")
    return {
        "seed": "" if seed is None or isinstance(seed, bool) else f"Seed {seed}",
        "engine": workflow_short_name(workflow.get("workflow_id")),
        "length": _seconds(workflow),
        "motion": str(intent.get("preset") or intent.get("motion_phrase") or ""),
        "prompt": " ".join(str(workflow.get("prompt") or "").split()),
    }


def _labels(nodes: Sequence[_Node]) -> dict[str, str]:
    """What differs between the clips, as a short label for each: the first of seed, engine, length, motion and
    words that is not the same in every clip (``" +"`` when more than one differs)."""

    facts = {node.job_id: _facts(node) for node in nodes}
    differing = [
        name
        for name in next(iter(facts.values()))
        if len({entry[name] for entry in facts.values()}) > 1
    ]
    if not differing:
        return {}
    first = differing[0]
    more = " +" if len(differing) > 1 else ""
    labels: dict[str, str] = {}
    for job_id, entry in facts.items():
        value = _CONTROL.sub(" ", entry[first]) or "none"
        if first == "motion":
            value = f"Motion: {value}"
        elif first == "prompt":
            value = f"Words: {value}"
        labels[job_id] = f"{value[: VARIES_MAX - len(more)]}{more}"
    return labels


class ClipGroupReader:
    """Reads the group of a finished clip's job from the job repository (read only, by id)."""

    def __init__(self, repository: Any, identity: BatchIdentity) -> None:
        self._repository = repository
        self._identity = identity

    # -- reads, all by id ---------------------------------------------------------------------------------------

    def _job(self, job_id: str) -> _Node | None:
        entry = self._repository.get_job(job_id)
        return _node(entry) if entry is not None else None

    def _variants_batch(self, njr: Mapping[str, Any]) -> str:
        batch = self._identity(njr)
        if batch is None:
            return ""
        name = batch.get("name")
        if isinstance(name, str) and name.startswith(VARIANTS_NAME):
            return str(batch.get("batch_id") or "")
        return ""

    def _batch_mates(self, node: _Node) -> list[_Node]:
        """The rest of this job's variants batch, or none when the batch is not one source image's."""

        batch_id = self._variants_batch(node.njr)
        finder = getattr(self._repository, "list_experiment_sibling_entries", None)
        if not batch_id or not callable(finder):
            return []
        mates = [
            found
            for entry in finder(node.job_id, batch_id, window=BATCH_SPAN)
            if (found := _node(entry)) is not None and self._variants_batch(found.njr) == batch_id
        ]
        if len({digest for found in mates if (digest := source_digest(found.njr))}) > 1:
            return []  # one batch over several source images is not variants
        return mates

    def _reruns_of(self, node: _Node) -> list[_Node]:
        reader = getattr(self._repository, "read_review_child_rows", None)
        if not callable(reader):
            return []
        rows = reader(parent_job_ids=[node.job_id], limit=CHILD_LIMIT)
        return [
            found
            for row in rows
            if (found := _node(row)) is not None and _parent_of_rerun(found.njr) == node.job_id
        ]

    def _neighbours(self, node: _Node) -> list[_Node]:
        near = self._batch_mates(node)
        mine = source_digest(node.njr)
        parent_id = _parent_of_rerun(node.njr)
        relatives = self._reruns_of(node)
        if parent_id and (parent := self._job(parent_id)) is not None:
            relatives.append(parent)
        # A re-run family is one source image, proven by the same digest on both ends of each link.
        near += [found for found in relatives if mine and source_digest(found.njr) == mine]
        return near

    # -- the group ------------------------------------------------------------------------------------------------

    def group_of(self, job_id: str) -> ClipGroup | None:
        """The group ``job_id`` is in, or ``None`` when it is a single clip (or cannot be read: never an error)."""

        try:
            start = self._job(job_id)
            if start is None:
                return None
            seen: dict[str, _Node] = {start.job_id: start}
            waiting = deque([start])
            while waiting and len(seen) < MAX_VISITED:
                for found in self._neighbours(waiting.popleft()):
                    if found.job_id not in seen and len(seen) < MAX_VISITED:
                        seen[found.job_id] = found
                        waiting.append(found)
        except _UNREADABLE:
            log.debug("A clip's variants could not be read")
            return None
        ordered = sorted(seen.values(), key=lambda node: node.sort_key)
        at = next(index for index, node in enumerate(ordered) if node.job_id == job_id)
        chunk = ordered[at // MAX_GROUP * MAX_GROUP :][:MAX_GROUP]
        if len(chunk) < 2:
            return None
        labels = _labels(chunk)
        group = hashlib.sha256(f"clip-group:v1:{chunk[0].job_id}".encode()).hexdigest()[:16]
        return ClipGroup(
            group,
            tuple(
                GroupMember(node.job_id, order, labels.get(node.job_id, ""), node.outputs)
                for order, node in enumerate(chunk, start=1)
            ),
        )


__all__ = [
    "MAX_GROUP",
    "VARIANTS_NAME",
    "BatchIdentity",
    "ClipGroup",
    "ClipGroupReader",
    "GroupMember",
    "source_digest",
]
