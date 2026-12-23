"""Which pictures a result was made from: its face reference when the job had one, else its start picture."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from src.app.face_match.failures import EXPECTED
from src.assets.controlnet_identity import IDENTITY_MODALITY

log = logging.getLogger(__name__)

PICTURE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})
MAX_REFERENCES = 8
_IDENTITY_KEYS = ("identity_image", "identity_image_path", "reference_image", "reference_images")
_MAX_DEPTH = 8


def _texts(value: Any) -> Iterator[str]:
    for entry in value if isinstance(value, (list, tuple)) else (value,):
        if isinstance(entry, str) and entry.strip():
            yield entry


def _identity(value: Any, depth: int = 0) -> Iterator[str]:
    """Every face reference a recorded config names: identity units and the identity inputs of a video workflow."""

    if depth > _MAX_DEPTH:
        return
    if isinstance(value, Mapping):
        if value.get("modality") == IDENTITY_MODALITY:
            if value.get("enabled", True) is not False:
                yield from _texts(value.get("asset"))
            return
        for key, entry in value.items():
            if key in _IDENTITY_KEYS:
                yield from _texts(entry)
            yield from _identity(entry, depth + 1)
    elif isinstance(value, (list, tuple)):
        for entry in value:
            yield from _identity(entry, depth + 1)


def _pictures(paths: Iterator[str] | list[str], output: Path) -> tuple[Path, ...]:
    found: dict[Path, None] = {}
    for text in paths:
        path = Path(text)
        if (
            path.is_absolute()
            and path.suffix.lower() in PICTURE_SUFFIXES
            and path.is_file()
            and path.resolve() != output.resolve()
        ):
            found[path] = None
    return tuple(found)[:MAX_REFERENCES]


def references_of_record(record: Any, output: Path) -> tuple[Path, ...]:
    """The face references of ``record``, else its one start picture. Several plain inputs say nothing about who."""

    identity = _pictures(_identity(getattr(record, "config", None) or {}), output)
    if identity:
        return identity
    inputs = _pictures([str(p) for p in getattr(record, "input_image_paths", ()) or ()], output)
    return inputs if len(inputs) == 1 else ()


def references_of(path: Path, repository: Any) -> tuple[Path, ...]:
    """What ``path`` was made from, by the job that wrote it. Reads files and the job repository: never on Tk."""

    from src.review.clip_job import clip_source_job
    from src.review.review_evidence import image_source_job
    from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot

    try:
        picture = path.suffix.lower() in PICTURE_SUFFIXES
        job_id = image_source_job(path) if picture else clip_source_job(path, repository=repository)
        entry = repository.get_job(job_id) if job_id else None
        record = normalized_job_from_snapshot(getattr(entry, "snapshot", None) or {})
        return references_of_record(record, path) if record is not None else ()
    except EXPECTED:  # the line is extra; without a known reference it says nothing
        log.debug("A result's reference could not be read")
        return ()
