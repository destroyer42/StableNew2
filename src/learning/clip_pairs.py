"""LEARN-PAIR P1a: the join from a clip job to its source picture and the prompt that made that picture.

Design: ``docs/work_packages/LEARN-PAIR_picture_to_clip_preference_design.md`` sections 2.2, 3.1 and 3.2. For one clip
job this finds the picture the clip was made from, then walks back from the picture's job, at most ``MAX_HOPS`` jobs
counted from the clip (the clip's own picture job is hop 1, as ``OutputDescriber._lineage_pack`` bounds its walk), to
the job that holds the txt2img prompt. The result is one ``ClipPair``: the paired fields the report counts.

Pure over a ``PairSources`` seam (job snapshots, picture files, the owner's decision rows); this module reads no file
and no database and writes nothing. **No prompt text leaves this module**: the prompt is read in memory to derive the
picture's closed ``PictureKind`` (``framing_rules``) and is never stored on a pair.

The join method says how the picture's job was found, in order of trust:

* ``lineage``: the clip's own provenance names the picture's job (a Make Video hand-off from History or Review);
* ``batch``: a multi-picture batch recorded the picture's SHA-256, and a decision row or the unchanged file names the job;
* ``hash``: a single clip recorded the picture's SHA-256 (exact-motion workflows, phone hand-offs, and every single clip
  since P1b), resolved the same way, or by the job id the clip read from those bytes when it hashed them (P1b);
* ``path``: nothing was recorded but the path; the file at that path *now* names the job. Unverified.

A clip that cannot be joined is still a pair, with one reason from ``UNJOINED_REASONS``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from src.learning.framing_rules import PictureKind, picture_kind
from src.pipeline.output_naming import original_source
from src.review.output_info import MAX_HOPS

METHODS = ("lineage", "batch", "hash", "path")

#: Why a clip stays unjoined: the closed list the report shows (design 3.2; ``picture_changed`` splits "missing").
REASON_IDENTITY = "picture_identity"
REASON_MISSING = "picture_missing"
REASON_CHANGED = "picture_changed"
REASON_UNRECORDED = "picture_unrecorded"
REASON_JOB_NOT_FOUND = "job_not_found"
REASON_NO_PROMPT = "no_txt2img_prompt"
REASON_UNREADABLE = "snapshot_unreadable"
REASON_NOT_STILL = "not_a_still_source"
UNJOINED_REASONS = (
    REASON_IDENTITY,
    REASON_MISSING,
    REASON_CHANGED,
    REASON_UNRECORDED,
    REASON_JOB_NOT_FOUND,
    REASON_NO_PROMPT,
    REASON_UNREADABLE,
    REASON_NOT_STILL,
)

#: How a clip was made (design 3.1); the first four teach in Stage 2, the rest are context only.
KIND_SINGLE = "single"
KIND_BATCH = "batch_member"
KIND_RERUN = "rerun"
KIND_DRIVING = "driving"
KIND_SVD = "svd"
KIND_CONTINUATION = "continuation"
KIND_SEQUENCE = "sequence"
KIND_STORYBOARD = "storyboard"
KIND_MOVIE = "movie"
CLIP_KINDS = (
    KIND_SINGLE,
    KIND_BATCH,
    KIND_RERUN,
    KIND_DRIVING,
    KIND_SVD,
    KIND_CONTINUATION,
    KIND_SEQUENCE,
    KIND_STORYBOARD,
    KIND_MOVIE,
)
_NOT_STILL_KINDS = frozenset({KIND_CONTINUATION, KIND_SEQUENCE, KIND_STORYBOARD, KIND_MOVIE})
_TEACHING_KINDS = frozenset({KIND_SINGLE, KIND_BATCH, KIND_RERUN})

ORIGIN_TXT2IMG = "txt2img"
ORIGIN_IMG2IMG = "img2img"


@dataclass(frozen=True, slots=True)
class PictureFile:
    """What the picture file at a recorded path says now (the seam's answer; no pixels, no text)."""

    exists: bool = False
    sha256: str = ""
    #: The ``stablenew:job_id`` embedded in the file ("" when it carries none).
    job_id: str = ""
    #: The file carries a StableNew record at all.
    recorded: bool = False


class PairSources(Protocol):
    """Everything the join reads. Every method is read-only; the report's implementation opens files and the job
    repository read-only (``clip_pair_sources``), the tests use dictionaries."""

    def snapshot(self, job_id: str) -> Mapping[str, Any] | None:
        """The stored NJR snapshot of a job: ``None`` when the repository has no such job, ``{}`` when it is unreadable."""

    def picture_file(self, path: str) -> PictureFile:
        """The picture at ``path`` as it is now."""

    def job_of_digest(self, sha256: str) -> str:
        """The job id the owner's own decision rows record for a picture with this SHA-256 ("" when none)."""


@dataclass(frozen=True, slots=True)
class ClipPair:
    """One clip joined (or not) to its picture. Ids, closed values and numbers only; never prompt text."""

    clip_job_id: str
    kind: str
    workflow_id: str
    workflow_version: str
    #: ``""`` when unjoined; else one of ``METHODS``.
    method: str = ""
    #: Joined through a recorded identity (a named job, or a recorded hash the file or a decision row confirms).
    verified: bool = False
    reason: str = ""
    picture_sha256: str = ""
    picture_job_id: str = ""
    ancestor_job_id: str = ""
    #: Jobs stepped from the clip to the one that holds the prompt (the picture's own job is hop 1).
    hops: int = 0
    origin: str = ""
    picture: PictureKind | None = None
    model_name: str = ""
    pack_row: str = ""
    # -- the recipe, from the clip's frozen NJR ------------------------------------------------------------------
    preset_id: str = ""
    preset_version: int | None = None
    preset_modified: bool = False
    #: The clip carries motion words (the words themselves are never copied); ``False`` for jobs from before V1.
    has_motion_words: bool = False
    has_motion_record: bool = False
    recipe_id: str = ""
    recipe_revision: int | None = None
    frame_count: int | None = None
    fps: int | None = None
    seconds: float | None = None
    helper_ids: tuple[str, ...] = ()

    @property
    def joined(self) -> bool:
        return bool(self.method)

    @property
    def teaches(self) -> bool:
        """Evidence for Stage 2: verified, joined, a single clip from one still picture (OD-P2)."""

        return self.joined and self.verified and self.kind in _TEACHING_KINDS

    @property
    def picture_key(self) -> str:
        """The unit of support is the picture (design fact 4): its bytes when known, else its job."""

        return self.picture_sha256 or (f"job:{self.picture_job_id}" if self.picture_job_id else "")


# -- reading a stored snapshot ---------------------------------------------------------------------------------------


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def snapshot_job(snapshot: Mapping[str, Any]) -> Mapping[str, Any]:
    """The NJR record of a stored snapshot (the ``normalized_job`` envelope or the bare record)."""

    return _mapping(snapshot.get("normalized_job")) or snapshot


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _number(value: Any) -> int | None:
    return value if type(value) is int else None


def _config(job: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(_mapping(job.get("workload")).get("config")) or _mapping(job.get("config"))


def _provenance_metadata(job: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(_mapping(job.get("provenance")).get("metadata"))


def _stage_types(job: Mapping[str, Any]) -> tuple[str, ...]:
    stages = job.get("stages")
    return tuple(
        str(_mapping(stage).get("stage_type") or "")
        for stage in (stages if isinstance(stages, (list, tuple)) else ())
        if _mapping(stage).get("enabled", True)
    )


def clip_kind(job: Mapping[str, Any]) -> str:
    """How the clip was made, from its frozen NJR (design 3.1, "How the clip was made")."""

    metadata = _provenance_metadata(job)
    workflow = _mapping(metadata.get("video_workflow"))
    config = _config(job)
    sequence = _mapping(_mapping(config.get("video_workflow")).get("sequence_metadata"))
    stages = _stage_types(job)
    if "movie" in stages or "movie_assembly" in stages:
        return KIND_MOVIE
    if sequence.get("storyboard") or _mapping(workflow.get("sequence")).get("storyboard"):
        return KIND_STORYBOARD
    if "continue_handoff" in metadata:
        return KIND_CONTINUATION
    if sequence or "sequence" in workflow:
        return KIND_SEQUENCE
    if "svd_native" in stages and "video_workflow" not in stages:
        return KIND_SVD
    if "pose_video" in workflow:
        return KIND_DRIVING
    if _mapping(job.get("source")).get("kind") == "history_replay":
        return KIND_RERUN
    if _mapping(metadata.get("batch")):
        return KIND_BATCH
    return KIND_SINGLE


def _recipe(job: Mapping[str, Any]) -> dict[str, Any]:
    """The clip's own recipe fields (no text): engine, preset, length, helpers, recipe id."""

    metadata = _provenance_metadata(job)
    workflow = _mapping(metadata.get("video_workflow"))
    config_workflow = _mapping(_config(job).get("video_workflow"))
    intent = _mapping(workflow.get("motion_intent"))
    preset = _mapping(intent.get("preset"))
    recipe = _mapping(workflow.get("recipe"))
    helpers = workflow.get("helper_loras")
    seconds = workflow.get("approximate_seconds")
    workflow_id = _text(workflow.get("workflow_id") or config_workflow.get("workflow_id"))
    if not workflow_id and "svd_native" in _stage_types(job):
        workflow_id = "svd_native"
    return {
        "workflow_id": workflow_id,
        "workflow_version": _text(
            workflow.get("workflow_version") or config_workflow.get("workflow_version")
        ),
        "preset_id": _text(preset.get("id")),
        "preset_version": _number(preset.get("version")),
        "preset_modified": preset.get("modified") is True,
        "has_motion_record": bool(intent),
        "has_motion_words": bool(_text(intent.get("motion_phrase"))),
        "recipe_id": _text(recipe.get("id")),
        "recipe_revision": _number(recipe.get("revision")),
        "frame_count": _number(workflow.get("frame_count") or config_workflow.get("frame_count")),
        "fps": _number(workflow.get("fps") or config_workflow.get("fps")),
        "seconds": float(seconds) if isinstance(seconds, (int, float)) else None,
        "helper_ids": tuple(
            slot["helper"]
            for slot in (helpers if isinstance(helpers, (list, tuple)) else ())
            if isinstance(slot, Mapping) and isinstance(slot.get("helper"), str)
        ),
    }


# -- the picture a clip was made from -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _PictureRef:
    path: str
    sha256: str
    source_job_id: str
    batch: bool
    #: P1b: the job id the picture file carried when the clip hashed it (the file's claim, not a hand-off).
    picture_job_id: str = ""


def _sha(value: Any) -> str:
    text = _text(value).lower().removeprefix("sha256:")
    return text if len(text) == 64 and all(char in "0123456789abcdef" for char in text) else ""


def _picture_ref(job: Mapping[str, Any]) -> _PictureRef:
    metadata = _provenance_metadata(job)
    workflow = _mapping(metadata.get("video_workflow"))
    identity = _mapping(workflow.get("source_identity"))
    config = _config(job)
    reference = _mapping(_mapping(config.get("video_workflow")).get("reference_identity"))
    inputs = _mapping(job.get("workload")).get("input_image_paths")
    first = inputs[0] if isinstance(inputs, (list, tuple)) and inputs else ""
    path = _text(
        identity.get("original_path")
        or reference.get("original_path")
        or original_source(config)
        or first
    )
    sha = (
        _sha(identity.get("original_sha256"))
        or _sha(reference.get("original_sha256"))
        or _sha(identity.get("source_artifact_id"))
    )
    return _PictureRef(
        path=path,
        sha256=sha,
        source_job_id=_text(identity.get("source_job_id")),
        batch=bool(_mapping(metadata.get("batch"))),
        picture_job_id=_text(identity.get("picture_job_id")) if sha else "",
    )


def picture_path(snapshot: Mapping[str, Any]) -> str:
    """The path a clip job recorded for its source picture ("" when none); read-only, as the join reads it."""

    return _picture_ref(snapshot_job(snapshot)).path


@dataclass(frozen=True, slots=True)
class _Found:
    method: str
    verified: bool
    picture_job_id: str
    picture_sha256: str


def _find_picture_job(ref: _PictureRef, sources: PairSources) -> _Found | str:
    """The job of the clip's picture and how it was found, or the reason it was not."""

    if ref.source_job_id:
        return _Found("lineage", True, ref.source_job_id, ref.sha256)
    if ref.sha256:
        method = "batch" if ref.batch else "hash"
        if ref.picture_job_id:
            # P1b: the clip read this id from the very bytes it hashed, so no file has to survive for the proof.
            return _Found(method, True, ref.picture_job_id, ref.sha256)
        if job_id := sources.job_of_digest(ref.sha256):
            return _Found(method, True, job_id, ref.sha256)
        if not ref.path:
            return REASON_MISSING
        file = sources.picture_file(ref.path)
        if not file.exists:
            return REASON_MISSING
        if file.sha256 != ref.sha256:
            return REASON_CHANGED
        if not file.recorded or not file.job_id:
            return REASON_UNRECORDED
        return _Found(method, True, file.job_id, ref.sha256)
    if not ref.path:
        return REASON_IDENTITY
    file = sources.picture_file(ref.path)
    if not file.exists:
        return REASON_MISSING
    if not file.recorded or not file.job_id:
        return REASON_UNRECORDED
    return _Found("path", False, file.job_id, file.sha256)


# -- walking back to the job that holds the prompt ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Ancestor:
    job_id: str
    hops: int
    origin: str
    kind: PictureKind
    model_name: str
    pack_row: str


def _prompt_of(job: Mapping[str, Any], key: str) -> str:
    return _text(_mapping(_mapping(job.get("provenance")).get(key)).get("final_prompt"))


def _size(job: Mapping[str, Any]) -> tuple[Any, Any]:
    config = _config(job)
    for section in (config, *(_mapping(config.get(name)) for name in ("txt2img", "img2img"))):
        if section.get("width") and section.get("height"):
            return section["width"], section["height"]
    return None, None


def _parent_of(job: Mapping[str, Any], sources: PairSources) -> str:
    """The job that made this job's input picture: recorded parent first, else the input file's embedded job id."""

    parent = _text(_mapping(job.get("source")).get("parent_job_id")) or _text(
        _provenance_metadata(job).get("parent_job_id")
    )
    if parent:
        return parent
    config = _config(job)
    inputs = _mapping(job.get("workload")).get("input_image_paths")
    first = inputs[0] if isinstance(inputs, (list, tuple)) and inputs else ""
    path = _text(original_source(config) or first)
    return sources.picture_file(path).job_id if path else ""


def _ancestor(start: str, sources: PairSources) -> _Ancestor | str:
    """Walk from the picture's job (hop 1) to the first job with a txt2img prompt, at most ``MAX_HOPS`` hops from the
    clip. A picture that came from img2img keeps its img2img prompt and is labelled ``origin: img2img``, used only
    when no txt2img prompt is found."""

    from src.learning.decision_rates import job_facts

    seen: set[str] = set()
    fallback: _Ancestor | None = None
    job_id = start
    for hop in range(1, MAX_HOPS + 1):
        snapshot = sources.snapshot(job_id)
        if snapshot is None:
            return fallback or REASON_JOB_NOT_FOUND
        job = snapshot_job(snapshot)
        if not job:
            return fallback or REASON_UNREADABLE
        seen.add(job_id)
        for key, origin in (
            ("txt2img_prompt_info", ORIGIN_TXT2IMG),
            ("img2img_prompt_info", ORIGIN_IMG2IMG),
        ):
            prompt = _prompt_of(job, key)
            if not prompt:
                continue
            facts = job_facts(snapshot)
            found = _Ancestor(
                job_id,
                hop,
                origin,
                picture_kind(prompt, *_size(job)),
                facts.model_name,
                facts.pack_row,
            )
            if origin == ORIGIN_TXT2IMG:
                return found
            fallback = fallback or found
        parent = _parent_of(job, sources)
        if not parent or parent in seen:
            break
        job_id = parent
    return fallback or REASON_NO_PROMPT


# -- the join ---------------------------------------------------------------------------------------------------------


def join_clip(clip_job_id: str, snapshot: Mapping[str, Any], sources: PairSources) -> ClipPair:
    """Join one clip job (its stored NJR snapshot) to its picture and the picture's prompt-bearing job."""

    job = snapshot_job(snapshot)
    kind = clip_kind(job)
    recipe = _recipe(job)
    base = {"clip_job_id": clip_job_id, "kind": kind, **recipe}

    def unjoined(reason: str, **more: Any) -> ClipPair:
        return ClipPair(**base, reason=reason, **more)

    if not job:
        return unjoined(REASON_UNREADABLE)
    if kind in _NOT_STILL_KINDS:
        return unjoined(REASON_NOT_STILL)
    ref = _picture_ref(job)
    found = _find_picture_job(ref, sources)
    if isinstance(found, str):
        return unjoined(found, picture_sha256=ref.sha256)
    ancestor = _ancestor(found.picture_job_id, sources)
    if isinstance(ancestor, str):
        return unjoined(
            ancestor, picture_sha256=found.picture_sha256, picture_job_id=found.picture_job_id
        )
    return ClipPair(
        **base,
        method=found.method,
        verified=found.verified,
        picture_sha256=found.picture_sha256,
        picture_job_id=found.picture_job_id,
        ancestor_job_id=ancestor.job_id,
        hops=ancestor.hops,
        origin=ancestor.origin,
        picture=ancestor.kind,
        model_name=ancestor.model_name,
        pack_row=ancestor.pack_row,
    )


__all__ = [
    "CLIP_KINDS",
    "MAX_HOPS",
    "METHODS",
    "UNJOINED_REASONS",
    "ClipPair",
    "PairSources",
    "PictureFile",
    "clip_kind",
    "join_clip",
    "picture_path",
    "snapshot_job",
]
