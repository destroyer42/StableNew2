"""The owner's flaw-tagged pictures, selected by metadata only (design section 4).

Reads the evidence records and the pictures' embedded StableNew metadata, and copies chosen files into the study
folder. Nothing displays or inspects pixels, prints a path or a prompt, or writes to the records file or the output
library. Only the owner sees the pictures, in the classification sitting.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.pipeline.output_naming import recorded_naming, stage_id
from src.review.archive import archived_location
from src.review.review_evidence import REVIEW_REASONS, REVIEW_TAGS
from src.utils.checkpoint_identity import checkpoint_key
from src.utils.image_metadata import extract_embedded_metadata, resolve_rework_baseline
from tools.qualification.adetailer_study.study import Study, file_sha256

#: Reason ids and the older phone's tags that put a picture on the candidate list (eyes count as face).
FLAWS = frozenset({"face", "eyes", "hands"})
_DISPOSITION = "review_disposition"
_PICTURES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_MAX_CHAIN = 6

Reader = Callable[[Path], "dict[str, Any] | None"]


def read_payload(path: Path) -> dict[str, Any] | None:
    result = extract_embedded_metadata(path)
    return result.payload if result.status == "ok" else None


@dataclass(frozen=True)
class Tagged:
    digest: str
    path: str
    flaws: tuple[str, ...]
    model: str


def tagged_pictures(records: Path) -> list[Tagged]:
    """Pictures whose latest decision row names a face, eyes or hands flaw in ``review_reasons`` or ``review_tags``."""

    latest: dict[str, Mapping[str, Any]] = {}
    models: dict[str, str] = {}
    with Path(records).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if _DISPOSITION not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            metadata = row.get("metadata") if isinstance(row, Mapping) else None
            if not isinstance(metadata, Mapping) or metadata.get("record_kind") != _DISPOSITION:
                continue
            digest = str(metadata.get("artifact_sha256") or "").strip().lower()
            if not digest:
                continue
            latest[digest] = metadata
            if model := str(row.get("primary_model") or "").strip():
                models[digest] = model
    found = []
    for digest, metadata in latest.items():
        if metadata.get(_DISPOSITION) == "cleared":
            continue
        named: set[str] = set()
        for field in (REVIEW_REASONS, REVIEW_TAGS):
            values = metadata.get(field)
            if isinstance(values, list):
                named.update(str(v) for v in values if str(v) in FLAWS)
        path = str(metadata.get("image_path") or "")
        if named and Path(path).suffix.lower() in _PICTURES:
            found.append(Tagged(digest, path, tuple(sorted(named)), models.get(digest, "")))
    return sorted(found, key=lambda item: item.digest)


def _located(path: str, digest: str | None = None) -> Path | None:
    """The file at its recorded place or in Review's discard archive; with a digest, only those bytes."""

    direct = Path(path)
    if direct.is_file() and (digest is None or file_sha256(direct) == digest):
        return direct
    return archived_location(direct, digest=digest)


def _stage_of(payload: Mapping[str, Any]) -> str:
    manifest = payload.get("stage_manifest")
    current = payload.get("stage") or (manifest or {}).get("stage")
    return stage_id(current)


def _input_of(payload: Mapping[str, Any]) -> str:
    artifact = payload.get("artifact")
    return (
        str((artifact or {}).get("input_image_path") or "") if isinstance(artifact, Mapping) else ""
    )


def pre_adetailer(path: Path, payload: Mapping[str, Any], read: Reader) -> tuple[Path, Any] | None:
    """The txt2img (or img2img) output behind a picture where the job kept it, else the newest picture of its chain
    that was not upscaled; ``None`` when only an upscaled version exists."""

    fallback: tuple[Path, Any] | None = None
    current, data = path, payload
    for _ in range(_MAX_CHAIN):
        stage = _stage_of(data)
        history = recorded_naming(data).stages
        if "upscale" not in history:
            if stage in ("txt2img", "img2img"):
                return current, data
            fallback = fallback or (current, data)
        previous = _located(_input_of(data)) if _input_of(data) else None
        parent = read(previous) if previous is not None else None
        if previous is None or parent is None:
            break
        current, data = previous, parent
    return fallback


def select_owner_pictures(
    study: Study, records: Path, *, read: Reader = read_payload, dry: bool = False
) -> dict[str, int]:
    """Add the tagged pictures made on the study checkpoint. Returns counts only."""

    wanted = checkpoint_key(study.settings["checkpoint"])
    counts: Counter[str] = Counter()
    for item in tagged_pictures(records):
        counts["tagged"] += 1
        if item.model and checkpoint_key(item.model) != wanted:
            counts["other_checkpoint"] += 1
            continue
        path = _located(item.path, item.digest)
        if path is None:
            counts["file_missing_or_changed"] += 1
            continue
        payload = read(path)
        if payload is None:
            counts["no_metadata"] += 1
            continue
        if checkpoint_key(item.model or recorded_naming(payload).model) != wanted:
            counts["other_checkpoint"] += 1
            continue
        found = pre_adetailer(path, payload, read)
        if found is None:
            counts["only_upscaled"] += 1
            continue
        picture, data = found
        baseline = resolve_rework_baseline(data)
        if not baseline.prompt:
            counts["no_prompt"] += 1
            continue
        counts["eligible"] += 1
        counts[f"source_stage_{_stage_of(data) or 'unknown'}"] += 1
        counts.update(f"flaw_{flaw}" for flaw in item.flaws)
        if dry:
            continue
        added = study.add_source(
            picture,
            origin="owner",
            prompt=baseline.prompt,
            negative=baseline.negative_prompt,
            source_stage=_stage_of(data),
            tags=list(item.flaws),
        )
        counts["added" if added else "already_there"] += 1
    return dict(counts)
