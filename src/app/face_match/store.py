"""The scores already made and the owner's switch. A score is kept by the file's and the references' SHA-256 and the
scorer's version; no path, picture or embedding is kept."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from src.app.face_match.words import SCORER_VERSION, FaceMatch
from src.utils.atomic_io import atomic_write_json

log = logging.getLogger(__name__)
_SWITCH_SCHEMA = "stablenew.face_match_switch/1"


class FaceMatchStore:
    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        self.folder.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.folder / "scores.sqlite3", timeout=10)
        try:
            with connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS face_match (file TEXT, refs TEXT, version TEXT, status TEXT NOT NULL,"
                    " score REAL, PRIMARY KEY (file, refs, version))"
                )
                yield connection
        finally:
            connection.close()

    def get(self, file_sha256: str, references: str) -> FaceMatch | None:
        with self._open() as connection:
            row = connection.execute(
                "SELECT status, score FROM face_match WHERE file = ? AND refs = ? AND version = ?",
                (file_sha256, references, SCORER_VERSION),
            ).fetchone()
        return FaceMatch(str(row[0]), row[1]) if row else None

    def put(self, file_sha256: str, references: str, match: FaceMatch) -> None:
        with self._open() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO face_match VALUES (?, ?, ?, ?, ?)",
                (file_sha256, references, SCORER_VERSION, match.status, match.score),
            )

    # -- the switch: on when never set, off when its file cannot be trusted ---------------------------------------------

    def enabled(self) -> bool:
        try:
            document = json.loads((self.folder / "switch.json").read_bytes())
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            log.warning("The face match switch is unreadable; it stays off")
            return False
        return (
            isinstance(document, dict)
            and document.get("schema") == _SWITCH_SCHEMA
            and document.get("enabled") is True
        )

    def set_enabled(self, enabled: bool) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            self.folder / "switch.json", {"schema": _SWITCH_SCHEMA, "enabled": enabled is True}
        )
