"""What the search for a Learned card's start pictures worked out before, kept while nothing behind it changed.

Every finished job makes the search walk the same newest pictures again (PHONE-SECTIONS-SLOW). Reading a picture, hashing
it and matching it to its job costs about a tenth of a second each, and the answer stays the same while the file and the
job's History row do. Kept in memory only, on the repository it was worked out from. A test that is really started
proves its picture again from the bytes; nothing here is used for that.
"""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from typing import Any

#: More pictures than the newest jobs of one search record; the oldest answers go first.
MAX_KEPT = 4096

Mark = tuple[int, int]


def mark_of(path: Path) -> Mark | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_size, found.st_mtime_ns


class StartProofs:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._digests: dict[Path, tuple[Mark, str]] = {}
        self._models: dict[Path, tuple[Mark, str, str, str]] = {}

    def _keep(self, kept: dict[Path, Any], path: Path, value: Any) -> None:
        with self._lock:
            kept.pop(path, None)
            while len(kept) >= MAX_KEPT:
                del kept[next(iter(kept))]
            kept[path] = value

    def sha256(self, path: Path) -> str:
        """The file's SHA-256 (``""``: it cannot be read), read again only when its size or time changed."""

        mark = mark_of(path)
        held = self._digests.get(path)
        if held is not None and held[0] == mark:
            return held[1]
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return ""
        if mark is not None and mark == mark_of(path):
            self._keep(self._digests, path, (mark, digest))
        return digest

    def model(self, path: Path, digest: str, written: str) -> str | None:
        """The checkpoint of the job proven to have made ``path`` (``None``: prove it), while the file is the same and
        the job's row was last written at ``written``."""

        held = self._models.get(path)
        if held is None or held[:3] != (mark_of(path), digest, written):
            return None
        return held[3]

    def keep_model(
        self, path: Path, mark: Mark | None, digest: str, written: str, model: str
    ) -> None:
        if mark is not None and written:
            self._keep(self._models, path, (mark, digest, written, model))


def proofs_of(repository: Any) -> StartProofs:
    """One for each History repository, shared by every search over it."""

    proofs = getattr(repository, "_learned_start_proofs", None)
    if proofs is None:
        proofs = repository._learned_start_proofs = StartProofs()
    return proofs


__all__ = ["StartProofs", "mark_of", "proofs_of"]
