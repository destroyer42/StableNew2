"""What the rating sittings on this PC say, cheaply enough to ask at every look (PHONE-SECTIONS-SLOW).

The sync worker saves an open sitting's state again every ten minutes, mostly unchanged. A state file therefore counts
by what it says, not by when it was written, and is read again only after it was written.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from src.app.phone_control.start_proofs import Mark, mark_of


class SittingMarks:
    def __init__(self) -> None:
        #: Each state file's size and time, and the digest of what it says.
        self._said: dict[Path, tuple[Mark, str]] = {}

    def read(self, folder: Path | None) -> list[tuple[Any, ...]]:
        """Changes when a sitting in ``folder`` is added, removed or changed, or its state says something else."""

        if folder is None or not folder.is_dir():
            return []
        found: list[tuple[Any, ...]] = []
        for path in sorted(folder.glob("*.json")):
            found.append((path.name, mark_of(path)))
        said: dict[Path, tuple[Mark, str]] = {}
        for path in sorted((folder / "state").glob("*.json")):
            mark = mark_of(path)
            held = self._said.get(path)
            if held is None or held[0] != mark:
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:  # being replaced: read at the next look
                    digest = ""
                if mark is None or not digest:
                    found.append((path.name, mark))
                    continue
                held = (mark, digest)
            said[path] = held
            found.append((path.name, held[1]))
        self._said = said
        return found


__all__ = ["SittingMarks"]
