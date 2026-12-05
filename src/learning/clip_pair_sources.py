"""LEARN-PAIR P1a: the read-only sources the pair join reads (the job repository and the picture files).

``clip_pairs.PairSources`` implemented over the real thing, for the report tool:

* the job repository is opened ``mode=ro`` with ``PRAGMA query_only`` (no schema change, no write, no shared lock: a WAL
  reader never blocks the live app's writer); a locked or busy database is retried a few times with backoff;
* picture files are opened for reading only: their bytes are hashed in bounded chunks and their embedded StableNew
  record is read through ``extract_embedded_metadata``. Nothing is ever written, moved or copied;
* the owner's decision rows are given in, already read (``decision_rates.read_current_decisions``).

Blocking file and database work: call it from a worker or a command line, never from Tk.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

from src.learning.clip_pairs import PictureFile
from src.learning.decision_rates import Decision
from src.pipeline.output_naming import recorded_naming
from src.utils.image_metadata import extract_embedded_metadata

log = logging.getLogger(__name__)

#: Clip jobs: completed jobs whose source or prompt source is the video workflow (``jobs`` columns, no snapshot read).
CLIP_JOBS_QUERY = (
    "SELECT job_id FROM jobs WHERE status = 'completed' "
    "AND (source = 'video_workflow' OR prompt_source = 'video_workflow') ORDER BY created_at"
)
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_IMAGE_LIMIT = 64 * 1024 * 1024
_HASH_CHUNK = 1024 * 1024
_RETRIES = 5
_BACKOFF_SECONDS = 0.5
_BUSY = ("locked", "busy")
_CACHE_LIMIT = 4096


def open_read_only(database: str | Path) -> sqlite3.Connection:
    """A connection that cannot write, even by accident (``mode=ro`` plus ``query_only``)."""

    uri = f"file:{Path(database).resolve().as_posix()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=30.0, check_same_thread=False)
    connection.execute("PRAGMA query_only = ON")
    return connection


def _retrying[T](read: Callable[[], T], sleep: Callable[[float], None] = time.sleep) -> T:
    """Run a read, retrying a locked or busy database a few times with backoff; any other error is raised."""

    for attempt in range(_RETRIES):
        try:
            return read()
        except sqlite3.OperationalError as error:
            if attempt == _RETRIES - 1 or not any(word in str(error).lower() for word in _BUSY):
                raise
            sleep(_BACKOFF_SECONDS * 2**attempt)
    raise AssertionError("unreachable")  # pragma: no cover


def sha256_of_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(_HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


class RepositorySources:
    """``PairSources`` over a job repository file, picture files and the owner's decision rows (all read-only)."""

    def __init__(
        self,
        database: str | Path,
        *,
        app_root: str | Path,
        decisions: Iterable[Decision] = (),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._connection = open_read_only(database)
        self._root = Path(app_root)
        self._sleep = sleep
        self._snapshots: dict[str, Mapping[str, Any] | None] = {}
        self._files: dict[str, PictureFile] = {}
        self._by_digest = {
            decision.digest: decision.job_id
            for decision in decisions
            if decision.job_id and not decision.video
        }

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> RepositorySources:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # -- the repository -------------------------------------------------------------------------------------------

    def clip_job_ids(self) -> list[str]:
        rows = _retrying(lambda: self._connection.execute(CLIP_JOBS_QUERY).fetchall(), self._sleep)
        return [str(row[0]) for row in rows]

    def snapshot(self, job_id: str) -> Mapping[str, Any] | None:
        if job_id in self._snapshots:
            return self._snapshots[job_id]
        row = _retrying(
            lambda: self._connection.execute(
                "SELECT njr_snapshot FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone(),
            self._sleep,
        )
        found: Mapping[str, Any] | None
        if row is None:
            found = None
        else:
            try:
                loaded = json.loads(row[0])
            except (TypeError, ValueError, RecursionError):
                loaded = None
            found = loaded if isinstance(loaded, dict) else {}
        if len(self._snapshots) >= _CACHE_LIMIT:
            self._snapshots.clear()
        self._snapshots[job_id] = found
        return found

    # -- the picture files ----------------------------------------------------------------------------------------

    def picture_file(self, path: str) -> PictureFile:
        if path in self._files:
            return self._files[path]
        found = self._read_picture(path)
        if len(self._files) >= _CACHE_LIMIT:
            self._files.clear()
        self._files[path] = found
        return found

    def picture_file_now(self, path: str) -> PictureFile:
        """The picture at ``path`` read again, past the cache (P1b: a file changed since the report is caught)."""

        return self._read_picture(path)

    def resolve(self, text: str) -> Path:
        """A recorded path as the app wrote it: relative paths are relative to the app's checkout."""

        path = Path(text)
        return path if path.is_absolute() else self._root / path

    def artifact_references(self, job_id: str) -> list[str]:
        """The output paths the repository recorded for a job (P1b), ``[]`` when none or the column is absent."""

        try:
            row = _retrying(
                lambda: self._connection.execute(
                    "SELECT artifact_references FROM jobs WHERE job_id = ?", (job_id,)
                ).fetchone(),
                self._sleep,
            )
        except sqlite3.OperationalError as error:
            if "no such column" in str(error).lower():
                return []
            raise  # a database still locked after the retries is an error, not "no clip"
        try:
            loaded = json.loads(row[0]) if row is not None and row[0] else []
        except (TypeError, ValueError, RecursionError):
            return []
        return (
            [str(item) for item in loaded if isinstance(item, str)]
            if isinstance(loaded, list)
            else []
        )

    def _read_picture(self, text: str) -> PictureFile:
        path = self.resolve(text)
        try:
            if not path.is_file():
                return PictureFile()
            size = path.stat().st_size
            if path.suffix.lower() not in _IMAGE_SUFFIXES or not 0 < size <= _IMAGE_LIMIT:
                return PictureFile(exists=True)
            digest = sha256_of_file(path)
            read = extract_embedded_metadata(path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            log.debug("A picture could not be read for the pair join")
            return PictureFile()
        if read.status != "ok":
            return PictureFile(exists=True, sha256=digest)
        return PictureFile(
            exists=True,
            sha256=digest,
            job_id=recorded_naming(read.payload).job_id,
            recorded=True,
        )

    def job_of_digest(self, sha256: str) -> str:
        return self._by_digest.get(sha256, "")

    def clip_snapshots(self) -> Iterator[tuple[str, Mapping[str, Any]]]:
        """Every completed clip job with its readable snapshot (an unreadable one is yielded as ``{}``)."""

        for job_id in self.clip_job_ids():
            snapshot = self.snapshot(job_id)
            if snapshot is not None:
                yield job_id, snapshot


__all__ = ["CLIP_JOBS_QUERY", "RepositorySources", "open_read_only", "sha256_of_file"]
