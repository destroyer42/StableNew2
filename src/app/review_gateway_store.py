"""Local state of the review gateway sync worker (RG-120): its protected settings and its durable ledger.

* ``GatewaySettingsStore`` keeps the gateway address, the pinned TLS certificate fingerprint and the per-installation
  sync secret encrypted for the current Windows user (DPAPI, the same mechanism as the Operator Site phone grant).
* ``SyncLedger`` is a small SQLite file: what was published (library id, file version, SHA-256, relative path kept
  only on this PC), the outcome of every outbox record (so a retry is answered from the ledger, never applied twice),
  pairing offers, enrolled and revoked devices, the items a phone Discard archived, Immich receipts and counters.

Nothing here is an authority over jobs or review: review judgments live in the Learning evidence file, files live in
the Output folder. The ledger can be deleted; the worker then re-publishes and re-checks everything.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from threading import RLock
from typing import Any

from src.app.review_gateway_protocol import ActionInput, parse_timestamp, utc_now, utc_text
from src.app.site_phone_credentials import protect_for_current_user, unprotect_for_current_user
from src.review.stage_groups import PAIR_THEM, STAGE_VERSION_MODES, StageMember
from src.utils.atomic_io import atomic_write_bytes

FINGERPRINT = re.compile(r"[0-9a-f]{64}")
SYNC_SECRET = re.compile(r"[A-Za-z0-9_-]{32,128}")
_HOST_LABEL = re.compile(r"(?!-)[A-Za-z0-9-]{1,63}(?<!-)")
DEFAULT_PORT = 9443
#: REVIEW-LANES LANES-H: the ledger state of an earlier stage version held back by "Final only".
EARLIER_HELD_BACK = "earlier_version"
STAGE_VERSIONS_KEY = "stage_versions"
#: Meta keys of the one withdrawal of earlier versions after Final only is turned on.
EARLIER_WITHDRAWN = "earlier_versions_withdrawn"
EARLIER_WITHDRAW_CURSOR = "earlier_versions_withdraw_cursor"
_EARLIER_WITHDRAWAL_KEYS = (EARLIER_WITHDRAWN, EARLIER_WITHDRAW_CURSOR)
_SETTINGS_LIMIT = 16384
#: PHONE-PAIRING-TIGHTEN: how long after a pairing offer's end an enrollment with it is still taken, and how long after
#: it an offer nobody used is closed for good (longer: this PC's clock and the gateway's can differ).
ENROLL_GRACE = timedelta(minutes=2)
#: PHONE-IDLE-EXPIRY: the gateway refuses a phone not seen for longer than this (``PHONE_IDLE_LIMIT`` in its store).
PHONE_IDLE_LIMIT = timedelta(days=60)
OFFER_CLOSE_AFTER = timedelta(minutes=10)


def _local_state_dir() -> Path:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute():
        raise OSError("Windows local application data is unavailable")
    return local / "StableNew" / "review-gateway"


def read_published_image_digests(path: Path | None = None) -> set[str] | None:
    """SHA-256 of every image published to the phone, read-only (LEARN-JOIN); ``None`` when there is no ledger.

    Nothing is created: unlike ``SyncLedger`` this opens an existing ledger with ``mode=ro`` or not at all.
    """

    try:
        ledger = path if path is not None else _local_state_dir() / "ledger.sqlite3"
        if not ledger.is_file():
            return None
        connection = sqlite3.connect(f"file:{ledger.resolve().as_posix()}?mode=ro", uri=True)
        try:
            rows = connection.execute(
                "SELECT sha256 FROM published WHERE state = 'published' AND kind = 'image'"
            ).fetchall()
        finally:
            connection.close()
    except (OSError, sqlite3.Error):
        return None
    return {str(row[0]).lower() for row in rows}


def read_published_items(path: Path | None = None) -> list[tuple[str, str, str, str]] | None:
    """``(rel_path, sha256, kind, stage group)`` of what is published to the phone now, read-only (PHONE-AI-RESULTS).

    The group is ``""`` outside a stage pair; ``None`` when there is no ledger or it cannot be read.
    """

    try:
        ledger = path if path is not None else _local_state_dir() / "ledger.sqlite3"
        if not ledger.is_file():
            return None
        connection = sqlite3.connect(f"file:{ledger.resolve().as_posix()}?mode=ro", uri=True)
        try:
            rows = connection.execute(
                "SELECT published.rel_path, published.sha256, published.kind, stage_member.grp"
                " FROM published LEFT JOIN stage_member USING (library_id)"
                " WHERE published.state = 'published' AND published.kind IN ('image', 'video')"
            ).fetchall()
        finally:
            connection.close()
    except (OSError, sqlite3.Error):
        return None
    return [(str(a), str(b).lower(), str(c), str(d or "")) for a, b, c, d in rows]


def parse_address(text: str, default_port: int = DEFAULT_PORT) -> tuple[str, int]:
    """``host`` or ``host:port`` (an IPv6 literal in brackets), optionally written as the ``https://host:port`` sync
    URL the gateway installer prints (one trailing ``/`` allowed). No other scheme, no path, user or query."""

    value = text.strip()
    if value[:8].lower() == "https://":
        value = value[8:]
        if value.endswith("/"):
            value = value[:-1]
    if not value or len(value) > 255 or any(char in value for char in "/\\@?#% \t"):
        raise ValueError("Enter the gateway address as host:port or https://host:port.")
    port = default_port
    if value.startswith("["):
        host, _, rest = value[1:].partition("]")
        if rest:
            if not rest.startswith(":"):
                raise ValueError("Enter the gateway address as host:port or https://host:port.")
            port = _port(rest[1:])
        ipaddress.IPv6Address(host)
        return host, port
    if value.count(":") == 1:
        value, port_text = value.split(":")
        port = _port(port_text)
    try:
        ipaddress.ip_address(value)
        return value, port
    except ValueError:
        pass
    labels = value.rstrip(".").split(".")
    if not all(_HOST_LABEL.fullmatch(label) for label in labels):
        raise ValueError("Enter the gateway address as host:port or https://host:port.")
    return value.rstrip(".").lower(), port


def normalize_phone_address(text: str) -> str:
    """``https://host[:port]`` of the phone app, or "" for none (PHONE-CORE PP-1).

    Only https, with no path, user, query or fragment: the pairing code is appended to it and shown as a QR.
    """

    value = text.strip().removesuffix("/")
    if not value:
        return ""
    try:
        host, port = parse_address(value, default_port=443)
    except ValueError:
        raise ValueError(
            "Enter the phone app address as https://host or https://host:port."
        ) from None
    if ":" in host:
        host = f"[{host}]"
    return f"https://{host}" if port == 443 else f"https://{host}:{port}"


def pairing_link(phone_address: str, code: str) -> str:
    """What the QR holds. The code is in the fragment, which a browser never sends to a server."""

    return f"{phone_address}/#/pair/{code}"


def _port(text: str) -> int:
    if not text.isdigit() or not 1 <= int(text) <= 65535:
        raise ValueError("The gateway port must be a number from 1 to 65535.")
    return int(text)


def normalize_fingerprint(text: str) -> str:
    value = text.strip().replace(":", "").replace(" ", "").lower()
    if not FINGERPRINT.fullmatch(value):
        raise ValueError("The certificate fingerprint must be 64 hexadecimal characters (SHA-256).")
    return value


@dataclass(frozen=True, repr=False)
class GatewaySettings:
    host: str
    port: int
    fingerprint: str
    secret: str

    def __repr__(self) -> str:  # never print the secret
        return f"GatewaySettings(host={self.host!r}, port={self.port})"

    @property
    def address(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"

    @classmethod
    def build(cls, address: str, fingerprint: str, secret: str) -> GatewaySettings:
        host, port = parse_address(address)
        if not SYNC_SECRET.fullmatch(secret.strip()):
            raise ValueError("The sync secret must be 32 to 128 letters, digits, '-' or '_'.")
        return cls(host, port, normalize_fingerprint(fingerprint), secret.strip())


class GatewaySettingsStore:
    """DPAPI-protected settings file; ``protect``/``unprotect`` are injectable for hermetic tests.

    ``name`` picks the file from a closed set. The application only ever uses the unnamed one (production). The
    ``staging`` file (PHONE-CORE PS-1) is read by the operator tools alone, so StableNew can never sync to staging.
    """

    FILES = {"": "settings.dpapi", "staging": "settings-staging.dpapi"}

    def __init__(
        self,
        path: Path | None = None,
        *,
        name: str = "",
        protect: Callable[[bytes], bytes] = protect_for_current_user,
        unprotect: Callable[[bytes], bytes] = unprotect_for_current_user,
    ) -> None:
        if name not in self.FILES:
            raise ValueError("Unknown review gateway settings name")
        self._path = path
        self._file = self.FILES[name]
        self._protect = protect
        self._unprotect = unprotect

    @property
    def path(self) -> Path:
        return self._path if self._path is not None else _local_state_dir() / self._file

    def load(self) -> GatewaySettings | None:
        try:
            with self.path.open("rb") as source:
                encrypted = source.read(_SETTINGS_LIMIT + 1)
        except FileNotFoundError:
            return None
        if len(encrypted) > _SETTINGS_LIMIT:
            raise ValueError("Invalid review gateway settings")
        try:
            value = json.loads(self._unprotect(encrypted))
            if not isinstance(value, dict) or set(value) != {
                "host",
                "port",
                "fingerprint",
                "secret",
            }:
                raise ValueError("Invalid review gateway settings")
            address = f"[{value['host']}]" if ":" in str(value["host"]) else str(value["host"])
            return GatewaySettings.build(
                f"{address}:{int(value['port'])}", str(value["fingerprint"]), str(value["secret"])
            )
        except (TypeError, KeyError, ValueError) as error:
            raise ValueError("Invalid review gateway settings") from error

    def save(self, settings: GatewaySettings) -> None:
        payload = json.dumps(
            {
                "host": settings.host,
                "port": settings.port,
                "fingerprint": settings.fingerprint,
                "secret": settings.secret,
            },
            ensure_ascii=True,
        ).encode()
        atomic_write_bytes(self.path, self._protect(payload))

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


_LEDGER_SCHEMA = """
CREATE TABLE IF NOT EXISTS published (
    library_id TEXT PRIMARY KEY, version TEXT NOT NULL, rel_path TEXT NOT NULL, sha256 TEXT NOT NULL,
    kind TEXT NOT NULL, state TEXT NOT NULL, at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS published_digest ON published (sha256);
-- The lane sections look items up by path every few seconds, over a table of hundreds of thousands of rows.
CREATE INDEX IF NOT EXISTS published_path ON published (rel_path, state, at);
-- What an idle sync cycle asks every few seconds: the sent items, and the rows whose daily retry has fallen due.
CREATE INDEX IF NOT EXISTS published_sent ON published (kind, at) WHERE state = 'published';
CREATE INDEX IF NOT EXISTS published_missing ON published (at) WHERE state = 'missing';
-- PHONE-FAST: images whose phone rendition has been sent (a table, so an older app's inserts still work).
-- PHONE-UX-26A: and clips that have their phone-sized version, or can get none.
CREATE TABLE IF NOT EXISTS renditions (library_id TEXT PRIMARY KEY);
-- PHONE-UX-26: the phone-sized version of a clip's bytes (copy_sha256 '' when none can be made), so that sending the
-- clip again names it without converting it again.
CREATE TABLE IF NOT EXISTS clip_copies (
    library_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, copy_sha256 TEXT NOT NULL, bytes INTEGER NOT NULL
);
-- PHONE-FAST: images already looked at for the input image they were made from.
CREATE TABLE IF NOT EXISTS input_checked (library_id TEXT PRIMARY KEY);
-- PHONE-FAST: which admitted job reworks which item, and which published result came from which original.
CREATE TABLE IF NOT EXISTS rework_jobs (job_id TEXT PRIMARY KEY, library_id TEXT NOT NULL, sha256 TEXT NOT NULL);
-- REWORK-FAILED-STUCK: the ones that ended and need no more looking at.
CREATE TABLE IF NOT EXISTS rework_closed (job_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS rework_result (
    library_id TEXT PRIMARY KEY, original_id TEXT NOT NULL, original_sha256 TEXT NOT NULL
);
-- PHONE-FAST: media is sent without PC paths in its metadata, so the gateway may know it by other bytes than the file.
CREATE TABLE IF NOT EXISTS public_digest (
    library_id TEXT PRIMARY KEY, public_sha256 TEXT NOT NULL, file_sha256 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS public_digest_file ON public_digest (file_sha256);
CREATE TABLE IF NOT EXISTS records (
    record_id TEXT PRIMARY KEY, idempotency_key TEXT, outcome TEXT NOT NULL, reason TEXT NOT NULL,
    receipt TEXT NOT NULL, ack_sent INTEGER NOT NULL, at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS records_key ON records (idempotency_key) WHERE idempotency_key IS NOT NULL;
-- PHONE-UPLOAD: what a phone's file became. ``result`` is the receipt's; ``name`` is the clean copy's file name.
CREATE TABLE IF NOT EXISTS phone_upload (
    upload_id TEXT PRIMARY KEY, asked TEXT NOT NULL, state TEXT NOT NULL, name TEXT NOT NULL,
    result TEXT NOT NULL, seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS offers (
    offer_id TEXT PRIMARY KEY, scopes TEXT NOT NULL, label TEXT NOT NULL, expires_at TEXT NOT NULL,
    payload TEXT NOT NULL, sent INTEGER NOT NULL, device_id TEXT
);
CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY, offer_id TEXT NOT NULL, scopes TEXT NOT NULL, label TEXT NOT NULL,
    enrolled_at TEXT NOT NULL, revoked_at TEXT, revocation_sent INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS device_seen (device_id TEXT PRIMARY KEY, last_seen_at TEXT NOT NULL);
-- PHONE-UPDATE-TOGGLE: the newest change of a phone's update (``admin``) grant and whether the gateway has it. A table
-- of its own, so an app from before it can still write ``devices``. ``seq`` rises with each change of that phone.
CREATE TABLE IF NOT EXISTS device_grants (
    device_id TEXT PRIMARY KEY, admin INTEGER NOT NULL, seq INTEGER NOT NULL, changed_at TEXT NOT NULL,
    sent INTEGER NOT NULL
);
-- PHONE-QUEUE-TOGGLE-GATEWAY: the same for queueing, with a ``seq`` of its own. The value sent is read from
-- ``devices.scopes`` at send time, so an app from before this table that changes queueing cannot leave an old one owed.
CREATE TABLE IF NOT EXISTS device_queue_grants (
    device_id TEXT PRIMARY KEY, seq INTEGER NOT NULL, changed_at TEXT NOT NULL, sent INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS discards (
    library_id TEXT NOT NULL, sha256 TEXT NOT NULL, rel_path TEXT NOT NULL, record_id TEXT NOT NULL,
    PRIMARY KEY (library_id, sha256)
);
CREATE TABLE IF NOT EXISTS immich (
    record_id TEXT PRIMARY KEY, library_id TEXT NOT NULL, sha256 TEXT NOT NULL, status TEXT NOT NULL,
    asset_id TEXT NOT NULL, album TEXT NOT NULL, favorite INTEGER, error_code TEXT NOT NULL, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- A deleted publish row is an old item to do again, which the publisher must hear of whoever deleted it.
CREATE TRIGGER IF NOT EXISTS published_deleted AFTER DELETE ON published BEGIN
    INSERT INTO meta (key, value) VALUES ('published_deletions', '1')
    ON CONFLICT (key) DO UPDATE SET value = CAST(value AS INTEGER) + 1;
END;
-- REVIEW-LANES: the Gallery album a receipt names (its own table, so an older app's inserts still work). The lane
-- index tables (review_lane*) live in this file too; src/review/review_lanes.py owns them.
CREATE TABLE IF NOT EXISTS immich_lane_album (record_id TEXT PRIMARY KEY, album TEXT NOT NULL);
-- REVIEW-LANES LANES-H: an image's place in its job's stage group (src/review/stage_groups.py), recorded when it is
-- published or labelled, so a set-aside Delete can name the member that was kept.
CREATE TABLE IF NOT EXISTS stage_member (
    library_id TEXT PRIMARY KEY, grp TEXT NOT NULL, ord INTEGER NOT NULL, of_n INTEGER NOT NULL,
    stage TEXT NOT NULL, stage_path TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS stage_member_group ON stage_member (grp, ord);
CREATE TABLE IF NOT EXISTS action_prepares (
    record_id TEXT PRIMARY KEY, device_id TEXT NOT NULL, library_id TEXT NOT NULL, sha256 TEXT NOT NULL,
    action TEXT NOT NULL, seeds INTEGER, revision TEXT NOT NULL, at TEXT NOT NULL,
    admitted_by TEXT, receipt TEXT, options TEXT
);
"""


#: The published rows whose file on this PC has the digest ``?1``: as sent, or as it was before its metadata was
#: scrubbed. Two indexed searches; one ``OR`` across the join would read the whole table. ``{kind}`` is written so
#: that SQLite does not choose to walk every sent item of that kind instead.
_BY_FILE_DIGEST = (
    "SELECT * FROM published WHERE sha256 = ?1 AND state = 'published'{kind}"
    " UNION ALL"
    " SELECT published.* FROM public_digest"
    " JOIN published ON published.library_id = public_digest.library_id"
    " WHERE public_digest.file_sha256 = ?1 AND published.state = 'published'{kind}"
    " ORDER BY at LIMIT 1"
)


@dataclass(frozen=True)
class PhoneUpload:
    """PHONE-UPLOAD: ``state`` is ``waiting`` (to be fetched), ``clean`` (checked, not filed), ``filed``, ``refused``
    or ``dropped`` (answered or withdrawn before it was filed)."""

    upload_id: str
    asked: dict[str, Any]
    state: str
    name: str
    result: dict[str, Any]
    seen_at: str


def _phone_upload(row: sqlite3.Row) -> PhoneUpload:
    asked, result = json.loads(row["asked"]), json.loads(row["result"])
    return PhoneUpload(row["upload_id"], asked, row["state"], row["name"], result, row["seen_at"])


def _add_prepare_options(db: sqlite3.Connection) -> None:
    """RG-140 slice 2: a prepare remembers its choice and text; a ledger from slice 1 gains the column."""

    columns = {row[1] for row in db.execute("PRAGMA table_info(action_prepares)")}
    if "options" not in columns:
        db.execute("ALTER TABLE action_prepares ADD COLUMN options TEXT")


def _member(row: sqlite3.Row) -> StageMember:
    return StageMember(
        group=str(row["grp"]),
        order=int(row["ord"]),
        of=int(row["of_n"]),
        stage_path=str(row["stage_path"]),
        stage=str(row["stage"]),
    )


@dataclass(frozen=True)
class Device:
    device_id: str
    offer_id: str
    scopes: tuple[str, ...]
    label: str
    enrolled_at: str
    revoked_at: str | None
    revocation_sent: bool
    #: PHONE-CORE PP-1: as the gateway reported it; empty until it has.
    last_seen_at: str = ""

    @property
    def revoked(self) -> bool:
        return self.revoked_at is not None


@dataclass(frozen=True)
class RecordOutcome:
    record_id: str
    outcome: str
    reason: str
    receipt: dict[str, Any]
    ack_sent: bool


_QUEUE_DEFAULT_KEY = "rg140_queue_default"


def _grant_queue_once(db: sqlite3.Connection) -> None:
    """Owner decision 2026-11-26 (RG-140 Q4): queueing is on by default, phones paired before RG-140 included.

    Runs once per ledger; afterwards a phone's queueing is whatever the desktop last set (``set_device_queue``).
    """

    if db.execute("SELECT 1 FROM meta WHERE key = ?", (_QUEUE_DEFAULT_KEY,)).fetchone():
        return
    db.execute("BEGIN IMMEDIATE")
    try:
        for row in db.execute("SELECT device_id, scopes FROM devices").fetchall():
            scopes = json.loads(row[1])
            if "review" in scopes and "queue" not in scopes:
                db.execute(
                    "UPDATE devices SET scopes = ? WHERE device_id = ?",
                    (json.dumps([*scopes, "queue"]), row[0]),
                )
        db.execute("INSERT INTO meta VALUES (?, ?)", (_QUEUE_DEFAULT_KEY, "1"))
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")


class SyncLedger:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path if path is not None else _local_state_dir() / "ledger.sqlite3"
        self._lock = RLock()
        self._db: sqlite3.Connection | None = None
        #: REVIEW-LANES: the keys (library ids, file digests, output paths, receipt ids) the lane sections have looked
        #: up, and a count of the writes here that changed what such a lookup says.
        self.lane_watch: set[str] = set()
        self._lane_revision = 0

    def lane_revision(self) -> tuple[int, str]:
        """Changes when a publish row, public digest, rework result or Immich receipt that a lane section looked up is
        written, or any publish row is deleted. Written by this object only: a writer in another process is not seen
        (the lane sections build again every few minutes whatever this says)."""

        return self._lane_revision, self.get_meta("published_deletions")

    def _lanes_look_at(self, *keys: str) -> None:
        if not self.lane_watch.isdisjoint(keys):
            self._lane_revision += 1

    def _connection(self) -> sqlite3.Connection:
        if self._db is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(
                self.path, timeout=5, check_same_thread=False, isolation_level=None
            )
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.executescript(_LEDGER_SCHEMA)
            _add_prepare_options(db)
            _grant_queue_once(db)
            self._db = db
        return self._db

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            db = self._connection()
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    def _read(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._connection().execute(sql, params))

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    # -- meta ------------------------------------------------------------------------------------------------------

    def get_meta(self, key: str, default: str = "") -> str:
        rows = self._read("SELECT value FROM meta WHERE key = ?", (key,))
        return str(rows[0]["value"]) if rows else default

    def set_meta(self, values: Mapping[str, str]) -> None:
        with self._transaction() as db:
            db.executemany(
                "INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                list(values.items()),
            )

    # -- files from the phone (PHONE-UPLOAD) -------------------------------------------------------------------------

    def upload(self, upload_id: str) -> PhoneUpload | None:
        rows = self._read("SELECT * FROM phone_upload WHERE upload_id = ?", (upload_id,))
        return _phone_upload(rows[0]) if rows else None

    def uploads(self, *states: str) -> list[PhoneUpload]:
        """The uploads in one of ``states``, oldest first."""

        marks = ", ".join("?" for _ in states)
        return [
            _phone_upload(row)
            for row in self._read(
                f"SELECT * FROM phone_upload WHERE state IN ({marks}) ORDER BY rowid", states
            )
        ]

    def want_upload(self, upload_id: str, asked: Mapping[str, Any], name: str, at: str) -> None:
        """The phone's request is waiting for this file. An upload already known keeps its state."""

        with self._transaction() as db:
            db.execute(
                "INSERT INTO phone_upload VALUES (?, ?, 'waiting', ?, '{}', ?)"
                " ON CONFLICT(upload_id) DO UPDATE SET seen_at = excluded.seen_at",
                (upload_id, json.dumps(dict(asked), sort_keys=True), name, at),
            )

    def set_upload(
        self, upload_id: str, state: str, result: Mapping[str, Any], *, was: str
    ) -> bool:
        with self._transaction() as db:
            return (
                db.execute(
                    "UPDATE phone_upload SET state = ?, result = ? WHERE upload_id = ? AND state = ?",
                    (state, json.dumps(dict(result)), upload_id, was),
                ).rowcount
                == 1
            )

    # -- publish ---------------------------------------------------------------------------------------------------

    def published(self, library_id: str) -> sqlite3.Row | None:
        rows = self._read("SELECT * FROM published WHERE library_id = ?", (library_id,))
        return rows[0] if rows else None

    def mark_published(
        self,
        library_id: str,
        version: str,
        rel_path: str,
        sha256: str,
        kind: str,
        state: str,
        at: str,
    ) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT INTO published VALUES (?,?,?,?,?,?,?) ON CONFLICT(library_id) DO UPDATE SET"
                " version=excluded.version, rel_path=excluded.rel_path, sha256=excluded.sha256,"
                " kind=excluded.kind, state=excluded.state, at=excluded.at",
                (library_id, version, rel_path, sha256, kind, state, at),
            )
        self._lanes_look_at(library_id, sha256, rel_path)

    def set_public_digest(self, library_id: str, public_sha256: str, file_sha256: str) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT OR REPLACE INTO public_digest VALUES (?, ?, ?)",
                (library_id, public_sha256, file_sha256),
            )
        self._lanes_look_at(library_id, file_sha256, public_sha256)

    def file_digest(self, library_id: str, public_sha256: str) -> str:
        """The SHA-256 of the PC's file for an item the gateway knows by ``public_sha256``."""

        rows = self._read(
            "SELECT file_sha256 FROM public_digest WHERE library_id = ? AND public_sha256 = ?",
            (library_id, public_sha256),
        )
        return str(rows[0][0]) if rows else public_sha256

    def published_many(self, library_ids: Sequence[str]) -> dict[str, sqlite3.Row]:
        """The publish rows of up to a page of items, in one read."""

        if not library_ids:
            return {}
        marks = ",".join("?" * len(library_ids))
        rows = self._read(
            f"SELECT * FROM published WHERE library_id IN ({marks})", tuple(library_ids)
        )
        return {str(row["library_id"]): row for row in rows}

    def published_by_file(self, file_sha256: str) -> sqlite3.Row | None:
        """The published item (image or video) whose file on this PC has this digest."""

        rows = self._read(_BY_FILE_DIGEST.format(kind=""), (file_sha256,))
        return rows[0] if rows else None

    def published_by_path(self, rel_path: str) -> sqlite3.Row | None:
        rows = self._read(
            "SELECT * FROM published WHERE state = 'published' AND rel_path = ?"
            " ORDER BY at DESC LIMIT 1",
            (rel_path,),
        )
        return rows[0] if rows else None

    def mark_missing(self, rows: Sequence[tuple[str, str, str, str]], at: str) -> None:
        """``(library_id, version, rel_path, kind)`` of rows whose file is gone, in one transaction."""

        with self._transaction() as db:
            db.executemany(
                "INSERT INTO published (library_id, version, rel_path, sha256, kind, state, at)"
                " VALUES (?, ?, ?, '', ?, 'missing', ?) ON CONFLICT (library_id) DO UPDATE SET"
                " version = excluded.version, state = excluded.state, at = excluded.at"
                " WHERE published.state <> 'published'",
                [(key, version, path, kind, at) for key, version, path, kind in rows],
            )
        for key, _version, path, _kind in rows:
            self._lanes_look_at(key, path)

    def published_deletions(self) -> str:
        """Changes whenever a publish row is deleted (the ``published_deleted`` trigger)."""

        return self.get_meta("published_deletions")

    def missing_marked_between(self, after: str, up_to: str) -> list[str]:
        """``library_id`` of the rows last recorded as missing later than ``after`` and not later than ``up_to``."""

        rows = self._read(
            "SELECT library_id FROM published WHERE state = 'missing' AND at > ? AND at <= ?",
            (after, up_to),
        )
        return [str(row["library_id"]) for row in rows]

    def published_after(self, rowid: int, limit: int) -> list[sqlite3.Row]:
        """``(rowid, library_id, rel_path, kind)`` of sent items, oldest ledger row first."""

        return self._read(
            "SELECT rowid, library_id, rel_path, kind FROM published"
            " WHERE rowid > ? AND state = 'published' ORDER BY rowid LIMIT ?",
            (rowid, limit),
        )

    # -- stage groups (REVIEW-LANES LANES-H) ------------------------------------------------------------------------

    def stage_versions(self) -> str:
        """The owner's "earlier stage versions" setting: ``pair`` (the default, D4) or ``final_only``."""

        mode = self.get_meta(STAGE_VERSIONS_KEY)
        return mode if mode in STAGE_VERSION_MODES else PAIR_THEM

    def set_stage_versions(self, mode: str) -> None:
        """Save the setting. Turning Final only on starts one withdrawal of the undecided earlier versions sent so
        far; turning it off lets the earlier versions held back since be published."""

        if mode not in STAGE_VERSION_MODES:
            raise ValueError("unknown_stage_versions")
        with self._transaction() as db:
            db.execute(
                "INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (STAGE_VERSIONS_KEY, mode),
            )
            db.execute("DELETE FROM meta WHERE key IN (?, ?)", _EARLIER_WITHDRAWAL_KEYS)
            if mode == PAIR_THEM:
                db.execute("DELETE FROM published WHERE state = ?", (EARLIER_HELD_BACK,))

    def set_stage_member(self, library_id: str, member: StageMember | None) -> None:
        with self._transaction() as db:
            if member is None:
                db.execute("DELETE FROM stage_member WHERE library_id = ?", (library_id,))
                return
            db.execute(
                "INSERT OR REPLACE INTO stage_member VALUES (?, ?, ?, ?, ?, ?)",
                (
                    library_id,
                    member.group,
                    member.order,
                    member.of,
                    member.stage,
                    member.stage_path,
                ),
            )

    def stage_member(self, library_id: str) -> StageMember | None:
        rows = self._read("SELECT * FROM stage_member WHERE library_id = ?", (library_id,))
        return _member(rows[0]) if rows else None

    def stage_group_members(self, group: str) -> list[tuple[str, StageMember]]:
        """``(library_id, member)`` of a group's published images, in stage order."""

        rows = self._read(
            "SELECT stage_member.* FROM stage_member JOIN published USING (library_id)"
            " WHERE grp = ? AND published.state = 'published' ORDER BY ord, library_id",
            (group,),
        )
        return [(str(row["library_id"]), _member(row)) for row in rows]

    def published_earlier_versions(self, rowid: int, limit: int) -> list[sqlite3.Row]:
        """``(rowid, library_id)`` of published earlier stage versions, oldest ledger row first."""

        return self._read(
            "SELECT published.rowid AS rowid, published.library_id AS library_id FROM published"
            " JOIN stage_member USING (library_id) WHERE published.rowid > ?"
            " AND published.state = 'published' AND stage_member.ord < stage_member.of_n"
            " ORDER BY published.rowid LIMIT ?",
            (rowid, limit),
        )

    def set_rendition(self, library_id: str) -> None:
        with self._transaction() as db:
            db.execute("INSERT OR IGNORE INTO renditions VALUES (?)", (library_id,))

    def clear_rendition(self, library_id: str) -> None:
        """The bytes now on the phone have no phone-sized version yet."""

        with self._transaction() as db:
            db.execute("DELETE FROM renditions WHERE library_id = ?", (library_id,))
            db.execute("DELETE FROM clip_copies WHERE library_id = ?", (library_id,))

    def clip_copy(self, library_id: str, sha256: str) -> tuple[str, int] | None:
        """``(copy_sha256, bytes)`` of the version made from these bytes."""

        rows = self._read(
            "SELECT copy_sha256, bytes FROM clip_copies WHERE library_id = ? AND sha256 = ?",
            (library_id, sha256),
        )
        return (str(rows[0][0]), int(rows[0][1])) if rows else None

    def set_clip_copy(self, library_id: str, sha256: str, copy_sha256: str, size: int) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT OR REPLACE INTO clip_copies VALUES (?, ?, ?, ?)",
                (library_id, sha256, copy_sha256, size),
            )

    def without_rendition(self, limit: int, *, kind: str = "image") -> list[str]:
        """Published items of a kind not yet sent with a phone rendition, newest first."""

        rows = self._read(
            "SELECT library_id FROM published WHERE state = 'published' AND kind = ?"
            " AND library_id NOT IN (SELECT library_id FROM renditions) ORDER BY at DESC LIMIT ?",
            (kind, limit),
        )
        return [str(row["library_id"]) for row in rows]

    def set_input_checked(self, library_id: str) -> None:
        with self._transaction() as db:
            db.execute("INSERT OR IGNORE INTO input_checked VALUES (?)", (library_id,))

    def without_input_check(self, limit: int) -> list[str]:
        """Published images not yet looked at for an input image, newest first."""

        rows = self._read(
            "SELECT library_id FROM published WHERE state = 'published' AND kind = 'image'"
            " AND library_id NOT IN (SELECT library_id FROM input_checked) ORDER BY at DESC LIMIT ?",
            (limit,),
        )
        return [str(row["library_id"]) for row in rows]

    def sent_image(self, file_sha256: str) -> tuple[str, str] | None:
        """``(library_id, sha256 sent)`` of a published image whose file on this PC has this digest."""

        rows = self._read(
            _BY_FILE_DIGEST.format(kind=" AND +published.kind = 'image'"), (file_sha256,)
        )
        return (str(rows[0]["library_id"]), str(rows[0]["sha256"])) if rows else None

    def remember_rework(self, job_ids: Sequence[str], library_id: str, sha256: str) -> None:
        with self._transaction() as db:
            db.executemany(
                "INSERT OR REPLACE INTO rework_jobs VALUES (?, ?, ?)",
                [(job_id, library_id, sha256) for job_id in job_ids],
            )

    def open_reworks(self) -> list[str]:
        """The rework jobs whose end is not dealt with yet."""

        rows = self._read(
            "SELECT job_id FROM rework_jobs WHERE job_id NOT IN (SELECT job_id FROM rework_closed)"
            " ORDER BY rowid"
        )
        return [str(row["job_id"]) for row in rows]

    def close_reworks(self, job_ids: Sequence[str]) -> None:
        with self._transaction() as db:
            db.executemany(
                "INSERT OR IGNORE INTO rework_closed VALUES (?)", [(job_id,) for job_id in job_ids]
            )

    def has_rework(self) -> bool:
        return bool(self._read("SELECT 1 FROM rework_jobs LIMIT 1"))

    def rework_original(self, job_id: str) -> tuple[str, str] | None:
        """``(library_id, sha256)`` of the item this job reworks."""

        rows = self._read("SELECT library_id, sha256 FROM rework_jobs WHERE job_id = ?", (job_id,))
        return (str(rows[0]["library_id"]), str(rows[0]["sha256"])) if rows else None

    def remember_result(self, library_id: str, original_id: str, original_sha256: str) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT OR REPLACE INTO rework_result VALUES (?, ?, ?)",
                (library_id, original_id, original_sha256),
            )
        self._lanes_look_at(library_id, original_id)

    def rework_original_of(self, library_id: str) -> tuple[str, str] | None:
        rows = self._read(
            "SELECT original_id, original_sha256 FROM rework_result WHERE library_id = ?",
            (library_id,),
        )
        return (str(rows[0][0]), str(rows[0][1])) if rows else None

    def rework_results(self, original_id: str) -> list[str]:
        """The published results of reworking this item."""

        rows = self._read(
            "SELECT library_id FROM rework_result WHERE original_id = ? ORDER BY library_id",
            (original_id,),
        )
        return [str(row["library_id"]) for row in rows]

    def published_total(self) -> int:
        """How many items are published now."""

        return int(self._read("SELECT count(*) FROM published WHERE state = 'published'")[0][0])

    def newest_sent_at(self, kind: str) -> str:
        """When the newest published ``image`` or ``video`` was sent; empty with none."""

        rows = self._read(
            "SELECT max(at) FROM published WHERE state = 'published' AND kind = ?", (kind,)
        )
        return str(rows[0][0] or "")

    def newest_images(self, limit: int) -> list[tuple[str, str]]:
        """``(sha256 sent, the PC file's sha256)`` of the published images, newest first."""

        rows = self._read(
            "SELECT published.sha256, COALESCE(public_digest.file_sha256, published.sha256)"
            " FROM published LEFT JOIN public_digest"
            " ON public_digest.library_id = published.library_id"
            " AND public_digest.public_sha256 = published.sha256"
            " WHERE published.state = 'published' AND published.kind = 'image'"
            " ORDER BY published.at DESC LIMIT ?",
            (limit,),
        )
        return [(str(row[0]), str(row[1])) for row in rows]

    # -- records ---------------------------------------------------------------------------------------------------

    def outcome(self, record_id: str) -> RecordOutcome | None:
        rows = self._read("SELECT * FROM records WHERE record_id = ?", (record_id,))
        return self._outcome(rows[0]) if rows else None

    def outcome_for_key(self, idempotency_key: str) -> RecordOutcome | None:
        rows = self._read("SELECT * FROM records WHERE idempotency_key = ?", (idempotency_key,))
        return self._outcome(rows[0]) if rows else None

    @staticmethod
    def _outcome(row: sqlite3.Row) -> RecordOutcome:
        return RecordOutcome(
            str(row["record_id"]),
            str(row["outcome"]),
            str(row["reason"]),
            json.loads(row["receipt"]),
            bool(row["ack_sent"]),
        )

    def record_outcome(
        self,
        record_id: str,
        idempotency_key: str | None,
        outcome: str,
        reason: str,
        receipt: Mapping[str, Any],
        at: str,
    ) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO records VALUES (?,?,?,?,?,0,?)",
                (record_id, idempotency_key, outcome, reason, json.dumps(dict(receipt)), at),
            )

    def unsent_acknowledgements(self, limit: int = 500) -> list[RecordOutcome]:
        rows = self._read("SELECT * FROM records WHERE ack_sent = 0 ORDER BY at LIMIT ?", (limit,))
        return [self._outcome(row) for row in rows]

    def mark_ack_sent(self, record_id: str) -> None:
        with self._transaction() as db:
            db.execute("UPDATE records SET ack_sent = 1 WHERE record_id = ?", (record_id,))

    def refusal_count(self) -> int:
        rows = self._read("SELECT count(*) AS n FROM records WHERE outcome = 'refused'")
        return int(rows[0]["n"])

    def recent_refusals(self, limit: int = 20) -> list[tuple[str, str]]:
        rows = self._read(
            "SELECT at, reason FROM records WHERE outcome = 'refused' ORDER BY at DESC LIMIT ?",
            (limit,),
        )
        return [(str(row["at"]), str(row["reason"])) for row in rows]

    # -- discards (keep after a phone delete restores the archived file) -------------------------------------------

    def remember_discard(self, library_id: str, sha256: str, rel_path: str, record_id: str) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT INTO discards VALUES (?,?,?,?) ON CONFLICT(library_id, sha256) DO UPDATE SET"
                " rel_path=excluded.rel_path, record_id=excluded.record_id",
                (library_id, sha256, rel_path, record_id),
            )

    def discarded_path(self, library_id: str, sha256: str) -> str | None:
        rows = self._read(
            "SELECT rel_path FROM discards WHERE library_id = ? AND sha256 = ?",
            (library_id, sha256),
        )
        return str(rows[0]["rel_path"]) if rows else None

    def forget_discard(self, library_id: str, sha256: str) -> None:
        with self._transaction() as db:
            db.execute(
                "DELETE FROM discards WHERE library_id = ? AND sha256 = ?", (library_id, sha256)
            )

    # -- phone actions (RG-140) ------------------------------------------------------------------------------------

    def remember_prepare(
        self,
        record_id: str,
        device_id: str,
        library_id: str,
        sha256: str,
        action: str,
        seeds: int | None,
        revision: str,
        at: str,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO action_prepares (record_id, device_id, library_id, sha256,"
                " action, seeds, revision, at, options) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    record_id,
                    device_id,
                    library_id,
                    sha256,
                    action,
                    seeds,
                    revision,
                    at,
                    json.dumps(dict(options)) if options else None,
                ),
            )

    def prepared(self, record_id: str) -> sqlite3.Row | None:
        rows = self._read("SELECT * FROM action_prepares WHERE record_id = ?", (record_id,))
        return rows[0] if rows else None

    @staticmethod
    def prepare_options(row: sqlite3.Row) -> ActionInput:
        """The choice, text, changed settings and references a prepare was made with (none for slice-1 prepares)."""

        stored = json.loads(row["options"]) if row["options"] else {}
        settings = stored.get("settings") or {}
        recipe, variants = stored.get("recipe"), stored.get("variants")
        return ActionInput(
            str(stored.get("choice") or ""),
            str(stored.get("text") or ""),
            tuple(sorted(settings.items())),
            stored.get("settings_version"),
            (recipe[0], recipe[1]) if recipe else None,
            (variants[0], tuple(variants[1])) if variants else None,
            str(stored.get("suggestion") or ""),
            (batch[0], batch[1], batch[2]) if (batch := stored.get("batch")) else None,
            stored.get("drawing"),
        )

    @staticmethod
    def prepared_control(row: sqlite3.Row) -> dict[str, Any] | None:
        """The ``control_request`` a PHONE-CONTROL prepare was made with, without its step."""

        stored = json.loads(row["options"]) if row["options"] else {}
        return stored.get("control")

    def mark_prepare_admitted(
        self, record_id: str, confirm_id: str, receipt: Mapping[str, Any]
    ) -> None:
        """One admission per prepare (S8): a later confirm of the same prepare gets this receipt."""

        with self._transaction() as db:
            db.execute(
                "UPDATE action_prepares SET admitted_by = ?, receipt = ?"
                " WHERE record_id = ? AND admitted_by IS NULL",
                (confirm_id, json.dumps(dict(receipt)), record_id),
            )

    # -- pairing and devices ---------------------------------------------------------------------------------------

    def add_offer(
        self, offer_id: str, scopes: tuple[str, ...], label: str, expires_at: str, payload: str
    ) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT INTO offers VALUES (?,?,?,?,?,0,NULL)",
                (offer_id, json.dumps(list(scopes)), label, expires_at, payload),
            )

    def unsent_offers(self) -> list[tuple[str, str, str]]:
        """``(offer_id, payload, expires_at)`` of offers not yet delivered to the gateway."""

        rows = self._read("SELECT offer_id, payload, expires_at FROM offers WHERE sent = 0")
        return [(str(row["offer_id"]), str(row["payload"]), str(row["expires_at"])) for row in rows]

    def mark_offer_sent(self, offer_id: str, *, dead: bool = False) -> None:
        """Delivered (or, ``dead``, refused or expired: no device can ever be bound to it)."""

        with self._transaction() as db:
            db.execute(
                "UPDATE offers SET sent = 1, payload = '',"
                " device_id = CASE WHEN ? THEN '' ELSE device_id END WHERE offer_id = ?",
                (int(dead), offer_id),
            )

    def bind_device(self, device_id: str, offer_id: str, label: str, enrolled_at: str) -> bool:
        """Record an enrollment the gateway reported; only for an offer this PC issued, has not bound yet and had not
        expired when the phone enrolled. A device already recorded stays as it is."""

        with self._transaction() as db:
            existing = db.execute(
                "SELECT offer_id FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
            if existing is not None:
                return bool(existing["offer_id"] == offer_id)
            offer = db.execute(
                "SELECT scopes, label, device_id, expires_at FROM offers WHERE offer_id = ?",
                (offer_id,),
            ).fetchone()
            if offer is None or offer["device_id"] is not None:
                return False
            expires = parse_timestamp(str(offer["expires_at"]))
            if parse_timestamp(enrolled_at) > expires + ENROLL_GRACE:
                return False
            db.execute("UPDATE offers SET device_id = ? WHERE offer_id = ?", (device_id, offer_id))
            db.execute(
                "INSERT INTO devices VALUES (?,?,?,?,?,NULL,0)",
                (device_id, offer_id, offer["scopes"], label or str(offer["label"]), enrolled_at),
            )
            return True

    # Last-seen times have their own table, so an app from before PP-1 can still write ``devices``.
    _DEVICE_ROWS = (
        "SELECT devices.*, device_seen.last_seen_at FROM devices"
        " LEFT JOIN device_seen USING (device_id)"
    )

    def device(self, device_id: str) -> Device | None:
        rows = self._read(f"{self._DEVICE_ROWS} WHERE devices.device_id = ?", (device_id,))
        return self._device(rows[0]) if rows else None

    def devices(self) -> list[Device]:
        return [
            self._device(row)
            for row in self._read(f"{self._DEVICE_ROWS} ORDER BY devices.enrolled_at")
        ]

    def note_device_seen(self, device_id: str, at: str) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT INTO device_seen VALUES (?, ?)"
                " ON CONFLICT(device_id) DO UPDATE SET last_seen_at = excluded.last_seen_at",
                (device_id, at),
            )

    @staticmethod
    def _device(row: sqlite3.Row) -> Device:
        return Device(
            str(row["device_id"]),
            str(row["offer_id"]),
            tuple(json.loads(row["scopes"])),
            str(row["label"]),
            str(row["enrolled_at"]),
            None if row["revoked_at"] is None else str(row["revoked_at"]),
            bool(row["revocation_sent"]),
            str(row["last_seen_at"] or ""),
        )

    def set_device_queue(self, device_id: str, allowed: bool, at: str | None = None) -> bool:
        """Grant or withdraw one phone's queueing (D6 as amended 2026-11-26); its review scope is untouched. The
        gateway is owed the change (``unsent_queue_grants``)."""

        with self._transaction() as db:
            row = db.execute(
                "SELECT scopes FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
            if row is None:
                return False
            scopes = [scope for scope in json.loads(row["scopes"]) if scope != "queue"]
            if allowed:
                scopes.append("queue")
            db.execute(
                "UPDATE devices SET scopes = ? WHERE device_id = ?", (json.dumps(scopes), device_id)
            )
            db.execute(
                "INSERT INTO device_queue_grants VALUES (?, 1, ?, 0) ON CONFLICT(device_id) DO UPDATE SET"
                " seq = device_queue_grants.seq + 1, changed_at = excluded.changed_at, sent = 0",
                (device_id, at or utc_text(utc_now())),
            )
            return True

    def set_device_admin(self, device_id: str, allowed: bool, at: str) -> bool:
        """PHONE-UPDATE-TOGGLE: grant or withdraw one phone's update (``admin``) scope here, at once, and owe the
        gateway the change. Refused (``False``) for a revoked or unknown phone; its other scopes are untouched."""

        with self._transaction() as db:
            row = db.execute(
                "SELECT scopes FROM devices WHERE device_id = ? AND revoked_at IS NULL",
                (device_id,),
            ).fetchone()
            if row is None:
                return False
            scopes = [scope for scope in json.loads(row["scopes"]) if scope != "admin"]
            if allowed:
                scopes.append("admin")
            db.execute(
                "UPDATE devices SET scopes = ? WHERE device_id = ?", (json.dumps(scopes), device_id)
            )
            db.execute(
                "INSERT INTO device_grants VALUES (?, ?, 1, ?, 0) ON CONFLICT(device_id) DO UPDATE SET"
                " admin = excluded.admin, seq = device_grants.seq + 1, changed_at = excluded.changed_at,"
                " sent = 0",
                (device_id, int(bool(allowed)), at),
            )
            return True

    def unsent_grants(self) -> list[tuple[str, bool, int, str]]:
        """``(device_id, admin, seq, changed_at)`` of grant changes the gateway has not acknowledged; never one of a
        revoked phone (its revocation is what the gateway is owed)."""

        rows = self._read(
            "SELECT device_grants.* FROM device_grants JOIN devices USING (device_id)"
            " WHERE device_grants.sent = 0 AND devices.revoked_at IS NULL ORDER BY device_grants.changed_at"
        )
        return [
            (str(row["device_id"]), bool(row["admin"]), int(row["seq"]), str(row["changed_at"]))
            for row in rows
        ]

    def mark_grant_sent(self, device_id: str, seq: int) -> None:
        """The gateway answered change ``seq``; a newer change made meanwhile stays owed."""

        with self._transaction() as db:
            db.execute(
                "UPDATE device_grants SET sent = 1 WHERE device_id = ? AND seq = ?",
                (device_id, seq),
            )

    def unsent_queue_grants(self) -> list[tuple[str, bool, int, str]]:
        """``(device_id, queue, seq, changed_at)`` like ``unsent_grants``; ``queue`` is what this ledger holds now."""

        rows = self._read(
            "SELECT device_queue_grants.*, devices.scopes FROM device_queue_grants JOIN devices USING (device_id)"
            " WHERE device_queue_grants.sent = 0 AND devices.revoked_at IS NULL"
            " ORDER BY device_queue_grants.changed_at"
        )
        return [
            (
                str(row["device_id"]),
                "queue" in json.loads(row["scopes"]),
                int(row["seq"]),
                str(row["changed_at"]),
            )
            for row in rows
        ]

    def mark_queue_grant_sent(self, device_id: str, seq: int) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE device_queue_grants SET sent = 1 WHERE device_id = ? AND seq = ?",
                (device_id, seq),
            )

    def close_expired_offers(self, listed_at: datetime) -> int:
        """End every unused offer that had expired when the gateway was asked for its devices at ``listed_at``: the
        phone that used one in time was in that list, so none can be bound to it later. Returns how many ended."""

        with self._transaction() as db:
            ended = [
                (str(row["offer_id"]),)
                for row in db.execute(
                    "SELECT offer_id, expires_at FROM offers WHERE sent = 1 AND device_id IS NULL"
                )
                if parse_timestamp(str(row["expires_at"])) + OFFER_CLOSE_AFTER < listed_at
            ]
            db.executemany("UPDATE offers SET device_id = '' WHERE offer_id = ?", ended)
            return len(ended)

    def revoke_device(self, device_id: str, at: str) -> bool:
        with self._transaction() as db:
            cursor = db.execute(
                "UPDATE devices SET revoked_at = ? WHERE device_id = ? AND revoked_at IS NULL",
                (at, device_id),
            )
            return cursor.rowcount == 1

    def retain_active_devices(self, active: set[str], at: str) -> int:
        """The gateway lists every active device: one it no longer lists was revoked there (S11)."""

        with self._transaction() as db:
            known = [
                str(row["device_id"])
                for row in db.execute("SELECT device_id FROM devices WHERE revoked_at IS NULL")
            ]
            gone = [device_id for device_id in known if device_id not in active]
            db.executemany(
                "UPDATE devices SET revoked_at = ?, revocation_sent = 1 WHERE device_id = ?",
                [(at, device_id) for device_id in gone],
            )
            return len(gone)

    def unsent_revocations(self) -> list[tuple[str, str]]:
        rows = self._read(
            "SELECT device_id, revoked_at FROM devices WHERE revoked_at IS NOT NULL AND revocation_sent = 0"
        )
        return [(str(row["device_id"]), str(row["revoked_at"])) for row in rows]

    def mark_revocation_sent(self, device_id: str) -> None:
        with self._transaction() as db:
            db.execute("UPDATE devices SET revocation_sent = 1 WHERE device_id = ?", (device_id,))

    # -- Immich receipts -------------------------------------------------------------------------------------------

    def store_immich_receipt(
        self,
        record_id: str,
        library_id: str,
        sha256: str,
        status: str,
        asset_id: str,
        album: str,
        favorite: bool | None,
        error_code: str,
        at: str,
        *,
        lane_album: str = "",
    ) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT OR REPLACE INTO immich_lane_album VALUES (?, ?)", (record_id, lane_album)
            )
            db.execute(
                "INSERT INTO immich VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(record_id) DO UPDATE SET"
                " status=excluded.status, asset_id=excluded.asset_id, album=excluded.album,"
                " favorite=excluded.favorite, error_code=excluded.error_code, at=excluded.at",
                (
                    record_id,
                    library_id,
                    sha256,
                    status,
                    asset_id,
                    album,
                    None if favorite is None else int(favorite),
                    error_code,
                    at,
                ),
            )
        self._lanes_look_at(record_id)

    def immich_lane_album(self, record_id: str) -> str:
        rows = self._read("SELECT album FROM immich_lane_album WHERE record_id = ?", (record_id,))
        return str(rows[0]["album"]) if rows else ""

    def immich_receipt(self, record_id: str) -> sqlite3.Row | None:
        rows = self._read("SELECT * FROM immich WHERE record_id = ?", (record_id,))
        return rows[0] if rows else None
