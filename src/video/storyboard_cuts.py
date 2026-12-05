"""Read storyboard cuts back from the repository and pin lead-ins (PR-VID-STORY-380, spec 7.5).

Tk-free helpers for the storyboard submission service. A node's cut is the root's hash-pinned manifest or, for a
take, the prefix through the take's own range of one attempt's cut manifest. Job records are read defensively: a
corrupt repository row or a changed manifest on one attempt is skipped (and logged), and an older usable attempt is
used instead.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from src.queue.job_repository import JobRepositoryError
from src.video.sequence_ledger import SequenceLedgerError, read_ledger
from src.video.sequence_locator import locate_ledger
from src.video.sequence_plan import StoryboardLeadIn
from src.video.sequence_resume import find_ledger_path
from src.video.storyboard_cut import (
    CutFrame,
    CutManifest,
    CutManifestError,
    read_cut_manifest,
    write_cut_manifest,
)
from src.video.storyboard_root import STORYBOARDS_FOLDER
from src.video.storyboard_tree import Take, TreeRoot

LEADINS_FOLDER: Final = "leadins"

logger = logging.getLogger(__name__)


def read_job(repository: Any, job_id: str) -> Any | None:
    """``repository.get_job_model(job_id)``, or ``None`` when the job is absent or its record cannot be read."""

    if repository is None:
        return None
    try:
        return repository.get_job_model(job_id)
    except (JobRepositoryError, ValueError) as exc:
        logger.warning("storyboard: skipping job %s; its record cannot be read: %s", job_id, exc)
        return None


def _status(job: Any) -> str:
    status = getattr(job, "status", None)
    return str(getattr(status, "value", status) or "")


def _reference(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping) and value.get("path") and value.get("sha256"):
        return value
    return None


def manifest_reference(
    job_id: str, job: Any, output_roots: Iterable[str | None]
) -> Mapping[str, Any] | None:
    """The ``{path, sha256}`` of a take job's cut manifest: its result, else its ledger (running or stopped)."""

    result = getattr(job, "result", None)
    metadata = result.get("metadata") if isinstance(result, Mapping) else None
    artifact = metadata.get("sequence_artifact") if isinstance(metadata, Mapping) else None
    reference = _reference(artifact.get("cut_manifest") if isinstance(artifact, Mapping) else None)
    if reference is not None:
        return reference
    njr = getattr(job, "_normalized_record", None)
    roots = [*output_roots, getattr(njr, "path_output_dir", None)]
    path = find_ledger_path(result) or locate_ledger(job_id, [r for r in roots if r])
    if not path:
        return None
    try:
        ledger = read_ledger(Path(path))
    except SequenceLedgerError:
        return None
    return _reference(ledger.cut_manifest) if ledger.job_id == job_id else None


def root_cut(root: TreeRoot) -> CutManifest | None:
    """The root clip's cut (hash-pinned), or ``None`` for an image root."""

    if root.kind != "clip" or not root.manifest_path:
        return None
    return read_cut_manifest(root.manifest_path, expected_sha256=root.manifest_sha256)


def take_cut(repository: Any, take: Take, output_roots: Iterable[str | None]) -> CutManifest | None:
    """The take's cut: the prefix through its own range of its newest completed attempt's manifest, else its newest
    attempt's manifest that covers it.

    An attempt whose record cannot be read, or whose manifest is missing or changed, is skipped for an older usable
    one. ``None`` when no attempt has frames for the take; when every candidate failed, the first failure is raised.
    """

    found = take_cut_source(repository, take, output_roots)
    return None if found is None else found[0]


def take_cut_source(
    repository: Any, take: Take, output_roots: Iterable[str | None]
) -> tuple[CutManifest, str, Mapping[str, Any]] | None:
    """``take_cut`` and where it came from: ``(cut, attempt job id, the attempt's whole-manifest reference)``."""

    roots = list(output_roots)
    completed: list[tuple[str, Mapping[str, Any]]] = []
    others: list[tuple[str, Mapping[str, Any]]] = []
    for job_id in reversed(take.attempts):
        job = read_job(repository, job_id)
        reference = None if job is None else manifest_reference(job_id, job, roots)
        if reference is not None:
            (completed if _status(job) == "completed" else others).append((job_id, reference))
    first_error: CutManifestError | None = None
    for job_id, reference in (*completed, *others):
        try:
            manifest = read_cut_manifest(
                str(reference["path"]), expected_sha256=str(reference["sha256"])
            )
        except CutManifestError as exc:
            logger.warning(
                "storyboard: attempt %s of take %s is unusable: %s", job_id, take.take_id, exc
            )
            first_error = first_error or exc
            continue
        owned = [item for item in manifest.segment_ranges() if item.owner == take.take_id]
        if owned:
            return manifest.prefix(owned[-1].end + 1), job_id, reference
    if first_error is not None:
        raise first_error
    return None


def parent_smoothed_lead_in(
    repository: Any, take: Take, output_roots: Iterable[str | None]
) -> dict[str, Any] | None:
    """CONT-SMOOTH: what the executor needs to reuse the parent take's already-smoothed frames, or ``None``.

    Read from the ledger of the attempt whose manifest is the take's cut: its assembly must be smoothed (an
    ``interpolation`` block, no ``interpolation_error``), must have been assembled from that same manifest, and must
    record the movie's path and SHA-256 and a frame count that matches the manifest. Anything else gives ``None`` and
    the Continue smooths its whole cut. The executor re-checks the multiplier, rate, file and hash at run time.
    """

    roots = list(output_roots)
    try:
        found = take_cut_source(repository, take, roots)
    except CutManifestError:
        return None
    if found is None:
        return None
    _cut, job_id, reference = found
    job = read_job(repository, job_id)
    njr = getattr(job, "_normalized_record", None)
    result = getattr(job, "result", None)
    path = find_ledger_path(result) or locate_ledger(
        job_id, [r for r in (*roots, getattr(njr, "path_output_dir", None)) if r]
    )
    if not path:
        return None
    try:
        ledger = read_ledger(Path(path))
    except SequenceLedgerError:
        return None
    assembly = ledger.assembly
    if ledger.job_id != job_id or not isinstance(assembly, Mapping):
        return None
    interpolation = assembly.get("interpolation")
    native = assembly.get("native")
    cut_manifest = ledger.cut_manifest
    if (
        not isinstance(interpolation, Mapping)
        or not isinstance(native, Mapping)
        or assembly.get("interpolation_error")
        or not isinstance(cut_manifest, Mapping)
        or str(cut_manifest.get("sha256", "")).lower() != str(reference.get("sha256", "")).lower()
    ):
        return None
    movie, movie_sha = assembly.get("output_path"), assembly.get("output_sha256")
    if not (isinstance(movie, str) and movie and isinstance(movie_sha, str) and movie_sha):
        return None
    try:
        descriptor = {
            "job_id": job_id,
            "path": movie,
            "sha256": movie_sha.lower(),
            "multiplier": int(interpolation["multiplier"]),
            "output_fps": int(assembly["fps"]),
            "native_fps": int(native["fps"]),
            "frames": int(native["total_frames"]),
            "output_frames": int(assembly["total_frames"]),
        }
    except (KeyError, TypeError, ValueError):
        return None
    if movie == native.get("output_path"):
        return None  # the primary output is the native movie, so nothing was smoothed
    return descriptor


def write_lead_in(
    output_root: str | Path, storyboard_id: str, batch_id: str, cut: CutManifest
) -> StoryboardLeadIn:
    """Copy the lead-in's frame references (never frames) to ``<output_root>/storyboards/<id>/leadins/<batch>.json``.

    The plan pins this copy, not the parent's job manifest, because a still-running chain rewrites that after every
    segment. Frame paths are written resolved (ruling R1), matching the exact-source path admission records.
    """

    frames = tuple(
        CutFrame(path=str(Path(frame.path).resolve()), sha256=frame.sha256) for frame in cut.frames
    )
    target = (
        Path(output_root).expanduser().resolve()
        / STORYBOARDS_FOLDER
        / storyboard_id
        / LEADINS_FOLDER
        / f"{batch_id}.json"
    )
    written = write_cut_manifest(target, replace(cut, frames=frames))
    return StoryboardLeadIn(
        manifest_path=written.path,
        manifest_sha256=written.sha256,
        frame_count=len(frames),
        handoff_path=frames[-1].path,
        handoff_sha256=frames[-1].sha256,
    )


__all__ = [
    "LEADINS_FOLDER",
    "manifest_reference",
    "parent_smoothed_lead_in",
    "read_job",
    "root_cut",
    "take_cut",
    "take_cut_source",
    "write_lead_in",
]
