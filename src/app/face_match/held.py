"""Files a blind sitting still asks about. Their match is said nowhere, on the PC or the phone, until it is answered."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.app.face_match.failures import EXPECTED
from src.video.video_eval_rating_task import file_digest

_CHUNK = 1024 * 1024


def stoppable_digest(path: Path, check: Callable[[], None]) -> str:
    """The SHA-256 of ``path``. ``check`` runs before every megabyte and raises to give the file up."""

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            check()
            chunk = stream.read(_CHUNK)
            if not chunk:
                return digest.hexdigest()
            digest.update(chunk)


class FileDigests:
    """SHA-256 by path, read again only when the file changed."""

    def __init__(self, read: Callable[[Path], str] = file_digest) -> None:
        self._read = read
        self._known: dict[str, tuple[tuple[int, int], str]] = {}

    def of(self, path: Path) -> str:
        stat = path.stat()
        stamp = (stat.st_size, stat.st_mtime_ns)
        key = os.path.normcase(os.path.abspath(path))
        known = self._known.get(key)
        if known is None or known[0] != stamp:
            known = self._known[key] = (stamp, self._read(path))
        return known[1]


@dataclass(frozen=True, slots=True)
class RatedFile:
    """One clip or picture of an answered sitting, with the source picture it was shown beside."""

    task_id: str
    item_id: str
    clip_id: str
    path: Path
    reference: Path | None


@dataclass(frozen=True, slots=True)
class Sittings:
    held: frozenset[str]
    rated: tuple[RatedFile, ...]


def _sent_done(folder: Path, task_id: str) -> bool:
    try:
        state = json.loads((folder / "state" / f"{task_id}.json").read_bytes())
    except (OSError, ValueError):
        return False
    return isinstance(state, dict) and state.get("status") == "done"


def read_sittings(
    folder: Path,
    digests: FileDigests,
    *,
    newest: int = 20,
    check: Callable[[], None] = lambda: None,
) -> Sittings:
    """``check`` runs before every sitting and raises to give the reading up."""

    from src.video.video_eval_rating_task import is_rated, load_rating_specs

    if not folder.is_dir():
        return Sittings(frozenset(), ())
    held: set[str] = set()
    done: list[tuple[str, Any]] = []
    for _path, spec, _error in load_rating_specs(folder):
        check()
        if spec is None:
            continue  # not a valid set: it is never shown to anyone to answer
        try:
            answered = _sent_done(folder, spec.task_id) or is_rated(spec)
        except EXPECTED:  # when in doubt it is not answered
            answered = False
        if answered:
            done.append((str(spec.data.get("created_at", "")), spec))
            continue
        for item in spec.items:
            for clip in item.get("clips", []):
                try:
                    held.add(digests.of(spec.path(clip["path"])))
                except OSError:
                    continue  # the file is gone, so there is nothing to show beside it either
    rated: list[RatedFile] = []
    for _at, spec in sorted(done, key=lambda pair: pair[0], reverse=True)[:newest]:
        for item in spec.items:
            reference = item.get("reference")
            for clip in item.get("clips", []):
                rated.append(
                    RatedFile(
                        spec.task_id,
                        item["item_id"],
                        clip["clip_id"],
                        spec.path(clip["path"]),
                        spec.path(reference) if reference else None,
                    )
                )
    return Sittings(frozenset(held), tuple(rated))
