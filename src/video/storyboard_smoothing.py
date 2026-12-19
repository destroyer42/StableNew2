"""CONT-SMOOTH: the parent take's smoothed-movie record a Continue freezes at admission (Tk-free).

Kept apart from the submission service so the controller stays under its size ratchet.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from src.video.sequence_plan import ROOT_PARENT
from src.video.storyboard_cuts import parent_smoothed_lead_in
from src.video.storyboard_root import _metadata
from src.video.storyboard_tree import StoryboardTree


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def root_clip_smoothed_lead_in(repository: Any, job_id: str) -> dict[str, Any] | None:
    """VIDEO-SEQ-WARM: the smoothed movie of a root clip job, in the shape ``parent_smoothed_lead_in`` gives a take.

    A phone Continue starts from a finished clip (the tree's root), not from a take, so there is no take ledger to read.
    The clip's own backend manifest records its RIFE pass (``interpolation``: movie, multiplier, rates, frame counts);
    that movie is the clip's primary output and holds ``multiplier`` frames per generated frame, so the executor can
    reuse its first ``(K - 1) * multiplier`` frames as the Continue's lead-in. ``None`` for a clip that was not smoothed.
    """

    if not job_id:
        return None
    job = repository.get_job_model(job_id)
    artifact = _metadata(getattr(job, "result", None)).get("video_workflow_artifact")
    if not isinstance(artifact, dict):
        return None
    paths = [str(item) for item in artifact.get("manifest_paths") or () if item]
    if not paths or not Path(paths[0]).is_file():
        return None
    manifest = json.loads(Path(paths[0]).read_text(encoding="utf-8"))
    interpolation = manifest.get("interpolation") if isinstance(manifest, dict) else None
    if not isinstance(interpolation, dict):
        return None
    movie = str(interpolation.get("video_path") or "")
    path = Path(movie)
    if not movie or not path.is_file():
        return None
    return {
        "job_id": job_id,
        "path": movie,
        "sha256": _sha256(path),
        "multiplier": int(interpolation["multiplier"]),
        "output_fps": int(interpolation["output_fps"]),
        "native_fps": int(interpolation["input_fps"]),
        "frames": int(interpolation["input_frame_count"]),
        "output_frames": int(interpolation["output_frame_count"]),
    }


def smoothed_lead_in(
    repository: Any, tree: StoryboardTree, request: Any, lead_in: Any, output_root: str
) -> dict[str, Any] | None:
    """What the executor needs to reuse the parent take's already-smoothed frames, or ``None``.

    ``None`` when there is no lead-in, smoothing is off, the root clip was not smoothed or its record is unreadable,
    the parent take is unknown, or the parent attempt's ledger shows no usable smoothed assembly;
    the job then smooths its whole cut. The executor re-checks multiplier, rate, file and hash when it runs.
    """

    if lead_in is None or not request.smooth:
        return None
    if request.parent_id == ROOT_PARENT:
        try:
            return root_clip_smoothed_lead_in(repository, tree.root.job_id)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ):  # unreadable record: smooth the whole cut
            return None
    take = next((item for item in tree.takes if item.take_id == request.parent_id), None)
    if take is None:
        return None
    try:
        return parent_smoothed_lead_in(repository, take, [output_root])
    except (OSError, ValueError, KeyError):
        return None


__all__ = ["smoothed_lead_in"]
