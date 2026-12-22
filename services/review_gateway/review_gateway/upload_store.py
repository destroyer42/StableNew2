"""PHONE-UPLOAD: pictures and videos a phone sends to the PC, held here only until the PC has them.

The row in ``phone_upload`` is the authority and the file follows it: a piece is synced to disk before its offset is
recorded, a file is cut back to the recorded offset before the next piece, and a file whose row is no longer live is
deleted (at once, and again by ``retention``). A row outlives its file, so an ``upload_id`` is used only once and the
24-hour allowance counts what was cancelled too.

``Store`` calls the functions inside its own writes (an answer, a cancel, a revocation). Log lines hold the first 8
characters of the id, a size and a closed code: never a name, a digest or content.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import uuid
import zlib
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import catalog_sections
from .contract import SCHEMA_VERSION
from .errors import GatewayError
from .media import FREE_SPACE_RESERVE, is_digest
from .upload_check import BadUpload, check

if TYPE_CHECKING:
    from .store import Store

_LOG = logging.getLogger("review_gateway")
MIB = 1024**2
CONTROL = "file_upload"
SECTION = "uploads"
PIECE_BYTES = MIB
PICTURE_BYTES = 16 * MIB
VIDEO_BYTES = 64 * MIB
#: One phone's uploads that are open or not answered yet.
PHONE_FILES = 4
PHONE_BYTES = 256 * MIB
#: What one phone may start in 24 hours, cancelled ones included.
DAY = timedelta(hours=24)
DAY_FILES = 100
DAY_BYTES = 1024 * MIB
#: Every phone's uploads together.
GATEWAY_BYTES = 1024 * MIB
OPEN_LIFETIME = timedelta(hours=24)
FINISHED_LIFETIME = timedelta(days=7)
#: How long the row of an upload that never became a record is kept, so its id is not used again.
CLOSED_ROW_KEPT = timedelta(days=30)

_PICTURES = ("image/png", "image/jpeg")
_VIDEOS = ("video/mp4", "video/quicktime")
TYPES = {"start_picture": _PICTURES, "drag_video": _VIDEOS, "mask_video": _VIDEOS}
_FIELDS = ("purpose", "media_type", "size", "sha256")
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
#: The states with a file: ``open`` (pieces are coming) and ``finished`` (waiting for the PC's answer).
_LIVE = "('open', 'finished')"

_TABLE = """
CREATE TABLE IF NOT EXISTS phone_upload (
    upload_id TEXT PRIMARY KEY, device_id TEXT NOT NULL, purpose TEXT NOT NULL, media_type TEXT NOT NULL,
    size INTEGER NOT NULL, sha256 TEXT NOT NULL, state TEXT NOT NULL, received INTEGER NOT NULL DEFAULT 0,
    code TEXT, record_id TEXT, created_at TEXT NOT NULL, touched_at TEXT NOT NULL
)
"""


class UploadConflict(GatewayError):
    """A refusal that also says how much of the upload is held."""

    def __init__(self, code: str, received: int) -> None:
        super().__init__(409, code)
        self.received = received


def is_upload_id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _text(moment: datetime) -> str:
    return moment.isoformat(timespec="microseconds").replace("+00:00", "Z")


def initialize(db: sqlite3.Connection) -> None:
    db.execute(_TABLE)
    db.execute(
        "CREATE INDEX IF NOT EXISTS phone_upload_device ON phone_upload (device_id, created_at)"
    )
    db.execute("CREATE INDEX IF NOT EXISTS phone_upload_record ON phone_upload (record_id)")


def close_record(db: sqlite3.Connection, record_id: str, state: str) -> list[str]:
    """The record was answered or cancelled. Returns the upload whose file must go once this is committed."""

    rows = db.execute(
        "UPDATE phone_upload SET state = ? WHERE record_id = ? RETURNING upload_id",
        (state, record_id),
    ).fetchall()
    return [row[0] for row in rows]


def close_device(db: sqlite3.Connection, device_id: str) -> list[str]:
    """The phone was revoked: all its uploads go."""

    rows = db.execute(
        f"UPDATE phone_upload SET state = 'revoked' WHERE device_id = ? AND state IN {_LIVE}"
        " RETURNING upload_id",
        (device_id,),
    ).fetchall()
    return [row[0] for row in rows]


def counts(db: sqlite3.Connection) -> dict[str, int]:
    files, held = db.execute(
        f"SELECT count(*), COALESCE(sum(received), 0) FROM phone_upload WHERE state IN {_LIVE}"
    ).fetchone()
    return {"phone_uploads": files, "phone_upload_bytes": held}


class UploadFiles:
    """One private file per live upload, named by its id."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    def path(self, upload_id: str) -> Path:
        if not is_upload_id(upload_id):
            raise GatewayError(404, "not_found")
        return self.directory / upload_id

    def write(self, upload_id: str, offset: int, data: bytes | bytearray) -> int:
        """Put ``data`` at ``offset`` and sync it. Returns the bytes then held: fewer than ``offset`` (and nothing
        written) when the disk lost some of what was recorded."""

        path = self.path(upload_id)
        created = not path.exists()
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags, 0o600), "r+b") as stream:
            held = stream.seek(0, os.SEEK_END)
            if held < offset:
                return held
            stream.truncate(offset)  # what a crash left behind the recorded offset
            stream.seek(offset)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if created and os.name == "posix":
            handle = os.open(self.directory, os.O_RDONLY)
            try:
                os.fsync(handle)
            finally:
                os.close(handle)
        return offset + len(data)

    def delete(self, upload_ids: Iterable[str]) -> int:
        """A file that cannot go now is left to the hourly sweep: the answer or revocation itself stands."""

        removed = 0
        for upload_id in upload_ids:
            with contextlib.suppress(FileNotFoundError):
                try:
                    self.path(upload_id).unlink()
                    removed += 1
                except PermissionError:
                    _LOG.warning("phone upload %s: its file is deleted later", upload_id[:8])
        return removed


class UploadStore:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.files = store.phone_files
        #: Two writers of one upload share a lock; the rows guard against other processes.
        self._locks = tuple(threading.Lock() for _ in range(64))

    def _lock(self, upload_id: str) -> threading.Lock:
        return self._locks[zlib.crc32(upload_id.encode()) % len(self._locks)]

    @contextmanager
    def _write(self, device_id: str) -> Iterator[sqlite3.Connection]:
        """A write by a phone whose grants are read again inside it: a revocation may have come since (S11)."""

        with self.store.write() as db:
            row = db.execute(
                "SELECT scopes FROM device WHERE device_id = ? AND revoked_at IS NULL", (device_id,)
            ).fetchone()
            if row is None:
                raise GatewayError(401, "not_enrolled")
            if not {"review", "queue"} <= set(json.loads(row["scopes"])):
                raise GatewayError(403, "not_granted")
            yield db

    @staticmethod
    def _own(db: sqlite3.Connection, device_id: str, upload_id: str) -> sqlite3.Row:
        row = db.execute(
            "SELECT * FROM phone_upload WHERE upload_id = ? AND device_id = ?",
            (upload_id, device_id),
        ).fetchone()
        if row is None:
            raise GatewayError(404, "not_found")
        return row

    @staticmethod
    def _view(row: sqlite3.Row) -> dict[str, Any]:
        view = {"upload_id": row["upload_id"], "state": row["state"], "received": row["received"]}
        view["piece_bytes"] = PIECE_BYTES
        return view | {name: row[name] for name in ("record_id", "code") if row[name]}

    def start(self, device_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """A new upload, or the state of the one that was started with this same body."""

        if body.keys() != {"upload_id", *_FIELDS} or not is_upload_id(body["upload_id"]):
            raise GatewayError(422, "invalid_request")
        purpose, media_type, size = body["purpose"], body["media_type"], body["size"]
        if not isinstance(purpose, str) or media_type not in TYPES.get(purpose, ()):
            raise GatewayError(422, "not_allowed")
        if type(size) is not int or size < 1:
            raise GatewayError(422, "invalid_request")
        if not (isinstance(body["sha256"], str) and is_digest(body["sha256"])):
            raise GatewayError(422, "invalid_request")
        if size > (PICTURE_BYTES if purpose == "start_picture" else VIDEO_BYTES):
            raise GatewayError(413, "too_large")
        upload_id, now = body["upload_id"], self.store.clock()
        with self._write(device_id) as db:
            known = db.execute(
                "SELECT * FROM phone_upload WHERE upload_id = ?", (upload_id,)
            ).fetchone()
            if known is not None:
                if known["device_id"] != device_id:
                    raise GatewayError(404, "not_found")
                if any(known[name] != body[name] for name in _FIELDS):
                    raise GatewayError(409, "upload_conflict")
                return self._view(known)
            section = catalog_sections.get(db, SECTION)
            taken = {entry["purpose"] for entry in section["body"]["purposes"]} if section else ()
            if purpose not in taken:
                raise GatewayError(409, "pc_unsupported")
            self._require_room(db, device_id, size, now)
            db.execute(
                "INSERT INTO phone_upload (upload_id, device_id, purpose, media_type, size, sha256,"
                " state, created_at, touched_at) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)",
                (upload_id, device_id, *(body[n] for n in _FIELDS), _text(now), _text(now)),
            )
            return self._view(self._own(db, device_id, upload_id))

    def _require_room(
        self, db: sqlite3.Connection, device_id: str, size: int, now: datetime
    ) -> None:
        """Every cap on declared sizes, inside the write that adds the row, so several cannot pass one together."""

        def used(where: str, *values: str) -> tuple[int, int]:
            query = f"SELECT count(*), COALESCE(sum(size), 0) FROM phone_upload WHERE {where}"
            return tuple(db.execute(query, values).fetchone())

        files, held = used(f"device_id = ? AND state IN {_LIVE}", device_id)
        if files >= PHONE_FILES or held + size > PHONE_BYTES:
            raise GatewayError(429, "too_many_uploads")
        files, held = used("device_id = ? AND created_at > ?", device_id, _text(now - DAY))
        if files >= DAY_FILES or held + size > DAY_BYTES:
            raise GatewayError(429, "daily_limit")
        if used(f"state IN {_LIVE}")[1] + size > GATEWAY_BYTES:
            raise GatewayError(507, "uploads_full")
        # What the live uploads have still to send is spoken for as well.
        owed = db.execute(
            f"SELECT COALESCE(sum(size - received), 0) FROM phone_upload WHERE state IN {_LIVE}"
        ).fetchone()[0]
        if shutil.disk_usage(self.files.directory).free < owed + size + FREE_SPACE_RESERVE:
            raise GatewayError(507, "storage_unavailable")

    def state(self, device_id: str, upload_id: str) -> dict[str, Any]:
        with self.store.connection() as db:
            return self._view(self._own(db, device_id, upload_id))

    def require_piece(self, device_id: str, upload_id: str, offset: int, length: int) -> None:
        """Refuse a piece that cannot be stored, before its body is read."""

        with self.store.connection() as db:
            row = self._own(db, device_id, upload_id)
        if row["state"] != "open":
            raise UploadConflict("not_open", row["received"])
        if offset != row["received"]:
            raise UploadConflict("wrong_offset", row["received"])
        if offset + length > row["size"]:
            raise GatewayError(413, "too_large")

    def write_piece(
        self, device_id: str, upload_id: str, offset: int, data: bytes | bytearray
    ) -> dict[str, Any]:
        """File first, synced, then the offset: a crash between the two only means the piece is sent again."""

        with self._lock(upload_id):
            self.require_piece(device_id, upload_id, offset, len(data))
            if shutil.disk_usage(self.files.directory).free < len(data) + FREE_SPACE_RESERVE:
                raise GatewayError(507, "storage_unavailable")
            held = self.files.write(upload_id, offset, data)
            try:
                with self._write(device_id) as db:
                    changed = db.execute(
                        "UPDATE phone_upload SET received = ?, touched_at = ?"
                        " WHERE upload_id = ? AND state = 'open' AND received = ?",
                        (held, _text(self.store.clock()), upload_id, offset),
                    ).rowcount
                    row = self._own(db, device_id, upload_id)
            except GatewayError:  # revoked, or its grant taken, while the piece was on its way
                self._drop_if_closed(upload_id)
                raise
            if not changed:  # cancelled, expired or revoked by another process meanwhile
                self._drop_if_closed(upload_id)
                raise UploadConflict("not_open", row["received"])
        if held < offset:
            raise UploadConflict("wrong_offset", held)
        return self._view(row)

    def _drop_if_closed(self, upload_id: str) -> None:
        with self.store.connection() as db:
            live = db.execute(
                f"SELECT 1 FROM phone_upload WHERE upload_id = ? AND state IN {_LIVE}", (upload_id,)
            ).fetchone()
        if live is None:
            self.files.delete([upload_id])

    def finish(self, device_id: str, upload_id: str) -> dict[str, Any]:
        """Check the whole file, then add the record for the PC in the write that closes the upload."""

        with self._lock(upload_id):
            with self.store.connection() as db:
                row = self._own(db, device_id, upload_id)
            if row["state"] == "rejected":
                raise GatewayError(422, row["code"])
            if row["record_id"]:
                return self._view(row)
            if row["state"] != "open":
                raise UploadConflict("not_open", row["received"])
            if row["received"] != row["size"]:
                raise UploadConflict("incomplete", row["received"])
            try:
                self._check(row)
            except BadUpload as refused:
                with self._write(device_id) as db:
                    db.execute(
                        "UPDATE phone_upload SET state = 'rejected', code = ?"
                        " WHERE upload_id = ? AND state = 'open'",
                        (refused.code, upload_id),
                    )
                self.files.delete([upload_id])
                _LOG.info(
                    "phone upload %s refused: %s, %d bytes",
                    upload_id[:8],
                    refused.code,
                    row["size"],
                )
                raise GatewayError(422, refused.code) from None
            with self._write(device_id) as db:
                row = self._own(db, device_id, upload_id)
                if row["state"] != "open":
                    raise UploadConflict("not_open", row["received"])
                now = _text(self.store.clock())
                record_id, _state, _new = self.store.enter_request(
                    db, self._record(row, now), ("", ""), None
                )
                db.execute(
                    "UPDATE phone_upload SET state = 'finished', record_id = ?, touched_at = ?"
                    " WHERE upload_id = ?",
                    (record_id, now, upload_id),
                )
                view = self._view(self._own(db, device_id, upload_id))
        self.store.request_entered()
        _LOG.info("phone upload %s finished, %d bytes", upload_id[:8], row["size"])
        return view

    def _record(self, row: sqlite3.Row, now: str) -> dict[str, Any]:
        params = {"step": "queue", **{name: row[name] for name in ("upload_id", *_FIELDS)}}
        record = {
            "record_id": str(uuid.uuid4()),
            "idempotency_key": row["upload_id"],
            "device_id": row["device_id"],
            "created_at": now,
            "kind": "control_request",
            "control_request": {"control": CONTROL, "target": {}, "params": params},
        }
        self.store.contract.validate("outbox_record", record)
        return record

    def _check(self, row: sqlite3.Row) -> None:
        digest, size = hashlib.sha256(), 0
        try:
            with self.files.path(row["upload_id"]).open("rb") as stream:
                while block := stream.read(MIB):
                    digest.update(block)
                    size += len(block)
                if size != row["size"] or digest.hexdigest() != row["sha256"]:
                    raise BadUpload("hash_mismatch")
                stream.seek(0)
                check(stream, size, row["media_type"])
        except FileNotFoundError:
            raise BadUpload("hash_mismatch") from None

    def cancel(self, device_id: str, upload_id: str) -> dict[str, Any]:
        """Drop an upload that is not finished; a finished one is cancelled through its record."""

        with self._lock(upload_id):
            with self._write(device_id) as db:
                row = self._own(db, device_id, upload_id)
                if row["state"] == "finished":
                    raise UploadConflict("already_finished", row["received"])
                db.execute(
                    "UPDATE phone_upload SET state = 'cancelled' WHERE upload_id = ? AND state = 'open'",
                    (upload_id,),
                )
                view = self._view(self._own(db, device_id, upload_id))
            self.files.delete([upload_id])
        return view

    def for_pc(self, upload_id: str) -> Path:
        """The file of a finished, unanswered upload; anything else does not exist for the PC."""

        path = self.files.path(upload_id)
        with self.store.connection() as db:
            row = db.execute(
                "SELECT 1 FROM phone_upload WHERE upload_id = ? AND state = 'finished'",
                (upload_id,),
            ).fetchone()
        if row is None or not path.is_file():
            raise GatewayError(404, "not_found")
        return path

    def retention(self) -> dict[str, int]:
        """Expire what waited too long, and delete every file whose upload is not live."""

        now = self.store.clock()
        answer = {
            "schema_version": SCHEMA_VERSION,
            "type": "acknowledgement",
            "outcome": "refused",
            "reason_code": "request_expired",
            "acknowledged_at": _text(now),
        }
        # Listed before the rows are read: a file's row is always there first, so a new upload is never taken for
        # a left-over.
        present = [path.name for path in self.files.directory.iterdir() if is_upload_id(path.name)]
        with self.store.write() as db:
            expired = db.execute(
                "UPDATE phone_upload SET state = 'expired' WHERE (state = 'open' AND touched_at <= ?)"
                " OR (state = 'finished' AND touched_at <= ?) RETURNING record_id",
                (_text(now - OPEN_LIFETIME), _text(now - FINISHED_LIFETIME)),
            ).fetchall()
            for record_id in (row[0] for row in expired if row[0]):
                db.execute(
                    "UPDATE outbox SET status = 'refused', answered_at = ?, acknowledgement = ?"
                    " WHERE record_id = ? AND status = 'pending'",
                    (_text(now), json.dumps({**answer, "record_id": record_id}), record_id),
                )
            db.execute(
                f"DELETE FROM phone_upload WHERE record_id IS NULL AND state NOT IN {_LIVE}"
                " AND created_at <= ?",
                (_text(now - CLOSED_ROW_KEPT),),
            )
            live = {
                row[0]
                for row in db.execute(f"SELECT upload_id FROM phone_upload WHERE state IN {_LIVE}")
            }
        removed = self.files.delete(name for name in present if name not in live)
        if expired:
            self.store.answered.notify()
            self.store.events.raised("actions")
        return {"phone_uploads_expired": len(expired), "phone_upload_files_removed": removed}
