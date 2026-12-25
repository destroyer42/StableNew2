"""Gateway state in SQLite: items, the outbox, pairing offers, devices, owed Immich uploads and the PC's status.

Everything here is a projection or a request (RG-100 invariants 2 and 4). It is WAL with ``synchronous=FULL`` (S9),
and retention only ever removes cached media for items whose latest decision the PC has answered, and never a kept
item's before Immich has it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import (
    catalog_sections,
    deferred,
    lane_policy,
    listing,
    rework_ends,
    stage_groups,
    upload_queue,
    upload_store,
)
from .contract import SCHEMA_VERSION, Contract, ContractError
from .errors import GatewayError
from .events import Events
from .media import MediaStore, MediaWriter
from .phone_contract import (
    EITHER_KIND_ACTIONS,
    PHONE_ACTIONS,
    PHONE_CONTROLS,
    VIDEO_ACTIONS,
    VIDEO_CONTROLS,
)
from .share import MAXIMUM_DEVICES, Share
from .wakeups import ANSWER_WAITERS, ANSWER_WAITERS_PER_DEVICE, OUTBOX_WAITERS, Wakeup

Clock = Callable[[], datetime]
_LOG = logging.getLogger("review_gateway")

OFFER_LIFETIME = timedelta(minutes=5)
DEFAULT_ATTEMPTS = 5
DISCARD_UNDO = timedelta(hours=48)
KEEP_AFTER_ANSWER = timedelta(days=14)
STALE_FILE_S = 24 * 3600
_SEEN_RESOLUTION = timedelta(hours=1)
#: PHONE-IDLE-EXPIRY: a phone not seen for longer than this must be paired again. The PC shows it from its own copy
#: (``PHONE_IDLE_LIMIT`` in the PC's ``review_gateway_store``).
PHONE_IDLE_LIMIT = timedelta(days=60)
#: A device row that is still paired; the parameter is ``_idle_cutoff``.
_PAIRED = "revoked_at IS NULL AND COALESCE(seen_at, enrolled_at) >= ?"
#: PHONE-UX-28: the length of the PC's pairing codes, and the characters they leave out with the look-alike they hold
#: instead (``PAIRING_ALPHABET`` in the PC's ``review_gateway_protocol``).
PAIRING_CODE_LENGTH = 9
MISREAD = {"Z": "2", "S": "5", "B": "8", "G": "6", "E": "F"}
#: The phone inbox's group key for a named batch (N5); every other group is an output run folder name.
BATCH_GROUP = "batch:"
#: CLIP-REVIEW CR-3: the run id that lists one group of clip variants, every member whatever its state (a looked-up
#: group, not an inbox group: the runs list never has it).
CLIP_GROUP = "clipgroup:"
#: PHONE-UX-20: one change that touches more lists than this is told as "some list".
NAMED_RUNS = 50
#: PHONE-FAST: not a group but every item still to be reviewed, across all groups (no run folder name looks like it).
#: ``all:<source>`` is the same within one review section.
STREAM = "all"
#: PHONE-UX-17A: the stream of pictures only, whatever their section. No section is called "pictures".
PICTURES_STREAM = "all:pictures"
#: PHONE-FAST review sections, in the order the phone lists them. An item without one counts as "other".
SOURCES = ("pipeline", "learning", "reprocess", "video", "testing", "phone", "other")
#: RG-140: not a quota (the owner set none, 2026-11-26). A technical bound on one phone's *unanswered* action requests,
#: far above a person's use (a whole 300-item batch fixed while the PC sleeps fits). It protects the outbox and the PC's
#: next sync from a phone stuck resending in a loop with fresh keys; answered requests never count.
MAX_PENDING_ACTIONS = 1000
#: RG-140 slice 1. The schema reserves the others for later slices; the PC refuses anything it does not implement.
SLICE_ONE_ACTIONS = frozenset({"fix_face", "fix_hands", "fix_both", "more_like_this"})
_VARIANT_NAMES = {"thumb_320": "thumb", "preview_1080": "preview", "mobile_video": "video"}
#: LAUNCH-UPDATE-2: how many of its own update requests an admin phone is shown.
ADMIN_HISTORY = 5

_TABLES = """
CREATE TABLE IF NOT EXISTS item (
    library_id TEXT NOT NULL, sha256 TEXT NOT NULL,
    run_id TEXT NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL, duration_s REAL,
    display TEXT NOT NULL, ready_at TEXT, purged_at TEXT, latest_record_id TEXT,
    batch_id TEXT, batch TEXT, parent_library_id TEXT, parent_sha256 TEXT,
    PRIMARY KEY (library_id, sha256)
);
CREATE INDEX IF NOT EXISTS item_run ON item (run_id, created_at, library_id);
CREATE TABLE IF NOT EXISTS item_media (
    library_id TEXT NOT NULL, sha256 TEXT NOT NULL, variant TEXT NOT NULL,
    digest TEXT NOT NULL, bytes INTEGER NOT NULL, content_type TEXT NOT NULL,
    PRIMARY KEY (library_id, sha256, variant)
);
CREATE INDEX IF NOT EXISTS item_media_digest ON item_media (digest);
CREATE TABLE IF NOT EXISTS outbox (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id TEXT NOT NULL UNIQUE, idempotency_key TEXT NOT NULL, device_id TEXT NOT NULL,
    library_id TEXT NOT NULL, sha256 TEXT NOT NULL, record TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','applied','refused','duplicate','superseded')),
    delivered_at TEXT, answered_at TEXT, acknowledgement TEXT,
    kind TEXT NOT NULL DEFAULT 'decision', created_at TEXT,
    UNIQUE (device_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox (status, seq);
CREATE INDEX IF NOT EXISTS outbox_item ON outbox (library_id, sha256);
CREATE TABLE IF NOT EXISTS offer (
    offer_id TEXT PRIMARY KEY, payload_sha256 TEXT NOT NULL,
    code_salt TEXT NOT NULL, code_sha256 TEXT NOT NULL, scopes TEXT NOT NULL, label TEXT,
    expires_at TEXT NOT NULL, max_attempts INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, used_at TEXT
);
CREATE TABLE IF NOT EXISTS device (
    device_id TEXT PRIMARY KEY, token_sha256 TEXT NOT NULL UNIQUE, offer_id TEXT NOT NULL,
    label TEXT, scopes TEXT NOT NULL, enrolled_at TEXT NOT NULL, seen_at TEXT, revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS pc_status (
    id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL, received_at TEXT NOT NULL
);
"""

_ITEMS_WITH_STATE = f"""
SELECT item.*, outbox.record, outbox.status, outbox.acknowledgement
FROM item LEFT JOIN outbox ON outbox.record_id = item.latest_record_id
WHERE item.ready_at IS NOT NULL AND item.purged_at IS NULL AND {lane_policy.NOT_DELETED}
"""
#: The items named by ``:keys``, a JSON list of ``[library_id, sha256]``.
_WANTED = (
    "(item.library_id, item.sha256) IN"
    " (SELECT json_extract(value, '$[0]'), json_extract(value, '$[1]') FROM json_each(:keys))"
)
#: A run's own order: oldest first.
_OLDEST_FIRST = " ORDER BY item.created_at, item.library_id, item.sha256"
#: For each ``[library_id, sha256, input_library_id, input_sha256]`` in ``:wanted``, the sha256 the input is held
#: under (``found``): the one the PC named when it is here, else the newest of that library id.
_DESK_INPUTS = """
SELECT library_id, sha256, input_library_id, found FROM (
    SELECT json_extract(wanted.value, '$[0]') AS library_id, json_extract(wanted.value, '$[1]') AS sha256,
        held.library_id AS input_library_id, held.sha256 AS found,
        ROW_NUMBER() OVER (
            PARTITION BY wanted.key
            ORDER BY held.sha256 = json_extract(wanted.value, '$[3]') DESC, held.ready_at DESC) AS n
    FROM json_each(:wanted) AS wanted
    JOIN item AS held ON held.library_id = json_extract(wanted.value, '$[2]')
        AND held.ready_at IS NOT NULL AND held.purged_at IS NULL
) WHERE n = 1
"""


@dataclass(frozen=True)
class Device:
    device_id: str
    label: str | None
    scopes: tuple[str, ...]
    #: When this phone was last given its cookie: at pairing, or at the last renewal (PHONE-UX-28).
    cookie_at: datetime


def utc_now() -> datetime:
    return datetime.now(UTC)


def stamp(moment: datetime) -> str:
    """Fixed-width UTC text, so SQL comparison and ordering follow time."""

    return moment.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value)


def new_device_id() -> str:
    """A random device id that never starts with ``-``.

    ``secrets.token_urlsafe`` can start with ``-`` (about 1 in 64), which the admin command ``revoke <id>`` would read
    as an option. Every id still matches the schema's ``^[A-Za-z0-9_-]{8,64}$``.
    """
    while True:
        candidate = secrets.token_urlsafe(12)
        if not candidate.startswith("-"):
            return candidate


def _idle_cutoff(now: datetime) -> str:
    """A phone last seen (or, never seen, paired) before this is expired. A clock moved back expires nothing."""

    return stamp(now - PHONE_IDLE_LIMIT)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_code(code: str) -> str:
    """The form the desktop hashes: uppercase, without the spaces and hyphens shown for reading.

    A look-alike the PC's codes leave out is read as the one they hold (PHONE-UX-28). An 8-character code comes from a
    PC app older than that, whose codes held both, so it is compared as typed. The length test can go once the PC app
    in use makes 9-character codes.
    """

    value = "".join(code.split()).replace("-", "").upper()
    if len(value) == PAIRING_CODE_LENGTH:
        value = value.translate(str.maketrans(MISREAD))
    return value


class Store:
    def __init__(
        self,
        database: Path,
        media: MediaStore,
        contract: Contract,
        clock: Clock = utc_now,
        *,
        undecided_days: int = 30,
        cache_warn_bytes: int = 20 * 1024**3,
    ) -> None:
        self.undecided_days = undecided_days
        self.cache_warn_bytes = cache_warn_bytes
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.media = media
        #: PHONE-UPLOAD: files from the phones, held for the PC and never shown to a phone.
        self.phone_files = upload_store.UploadFiles(media.blobs.parent / "uploads")
        self.contract = contract
        self.clock = clock
        #: PHONE-LATENCY: a phone record was added to the outbox; the PC's waiting outbox read answers at once.
        self.outbox_added = Wakeup(OUTBOX_WAITERS)
        #: PHONE-LATENCY: the PC answered a request (or the phone cancelled one); a phone's waiting read looks again.
        self.answer_places = Share(ANSWER_WAITERS_PER_DEVICE, ANSWER_WAITERS)
        self.answered = Wakeup(self.answer_places.bound)
        #: PHONE-UX-20: what has changed, for the phones' live update streams. Raised after the commit.
        self.events = Events()
        with self.connection() as db:
            db.executescript(_TABLES)
            db.execute(rework_ends.TABLE)
            _migrate(db)
            deferred.initialize(db)
            upload_queue.initialize(db)
            lane_policy.initialize(db)
            upload_store.initialize(db)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.database, timeout=10, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            # Per connection, not stored in the file: a decision is on disk before the phone is told so.
            db.execute("PRAGMA synchronous=FULL")
            yield db

    @contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        """A connection whose reads all see the gateway at one moment."""

        with self.connection() as db:
            db.execute("BEGIN")
            try:
                yield db
            finally:
                db.execute("COMMIT")

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    # --- publishing ---------------------------------------------------------------------------------------------

    def publish(self, manifest: dict[str, Any]) -> tuple[str, list[str]]:
        """Store a validated manifest. Returns ``(status, digests still to upload)``."""

        key = (manifest["item"]["library_id"], manifest["item"]["sha256"])
        media = manifest["media"]
        if media["original"]["sha256"] != key[1]:
            raise GatewayError(422, "item_digest_mismatch")
        with self.write() as db:
            row = db.execute(
                "SELECT purged_at, parent_library_id, parent_sha256 FROM item"
                " WHERE library_id = ? AND sha256 = ?",
                key,
            ).fetchone()
            if row is not None and row["purged_at"] is None and self._held_deleted(db, key):
                return "ready", []  # DELETE-OWN-LANE: the PC asks whether the lane has its copy
            if row is not None and row["purged_at"] is not None:
                if not lane_policy.revive(db, key):
                    return "purged", []
                # DELETE-OWN-LANE: a new copy, ready once its media is here.
                db.execute(
                    "UPDATE item SET purged_at = NULL, ready_at = NULL"
                    " WHERE library_id = ? AND sha256 = ?",
                    key,
                )
            before, left = _as_shown(db, key), _shown_in(db, [key])
            # A copy for the "Deleted" lane keeps what was known of its item.
            if row is None or not lane_policy.is_noted(db, key):
                self._describe(db, key, manifest, row)
            db.execute("DELETE FROM item_media WHERE library_id = ? AND sha256 = ?", key)
            missing: list[str] = []
            for variant, entry in media.items():
                digest, size = entry["sha256"], int(entry["bytes"])
                db.execute(
                    "INSERT INTO item_media VALUES (?, ?, ?, ?, ?, ?)",
                    (*key, variant, digest, size, entry["content_type"]),
                )
                stored = self.media.size(digest)
                if stored is None:
                    if digest not in missing:
                        missing.append(digest)
                elif stored != size:
                    raise GatewayError(422, "size_mismatch")
            if not missing:
                self._mark_ready(db, key)
            # The PC publishes an item again when nothing about it is new; that is no news to a phone.
            ready = db.execute(
                "SELECT ready_at FROM item WHERE library_id = ? AND sha256 = ?", key
            ).fetchone()["ready_at"]
            news = ready is not None and _as_shown(db, key) != before
            changed = left | _shown_in(db, [key]) if news else set()
        self.events.raised(*changed)
        return ("incomplete" if missing else "ready"), missing

    def _held_deleted(self, db: sqlite3.Connection, key: tuple[str, str]) -> bool:
        """Whether the "Deleted" lane lists the item and all its media is here."""

        if not lane_policy.is_deleted(db, key):
            return False
        digests = [
            row["digest"]
            for row in db.execute(
                "SELECT digest FROM item_media WHERE library_id = ? AND sha256 = ?", key
            )
        ]
        return bool(digests) and all(self.media.size(digest) is not None for digest in digests)

    def _describe(
        self,
        db: sqlite3.Connection,
        key: tuple[str, str],
        manifest: dict[str, Any],
        row: sqlite3.Row | None,
    ) -> None:
        """Store what the manifest says about the item beside its media. ``row``: what was held before."""

        display = dict(manifest.get("display", {}))
        if "seed" in display:
            display["seed"] = str(int(display["seed"]))  # beyond JavaScript's exact integers
        batch = manifest.get("batch")
        parent = manifest.get("parent") or {}
        made_from = manifest.get("input") or {}
        run_id = manifest["run_id"]
        batch_id = batch["batch_id"].lower() if batch else None
        batch_text = json.dumps(batch) if batch else None
        source = manifest.get("source")
        # A rework result sits beside its original: it joins the original's batch, or its run folder group, and
        # its review section.
        origin = db.execute(
            "SELECT run_id, batch_id, batch, source FROM item WHERE library_id = ? AND sha256 = ?",
            (
                parent.get("library_id") or (row["parent_library_id"] if row else None),
                parent.get("sha256") or (row["parent_sha256"] if row else None),
            ),
        ).fetchone()
        if origin is not None:
            run_id, batch_id, batch_text = origin["run_id"], origin["batch_id"], origin["batch"]
            source = origin["source"] or source
        db.execute(
            "INSERT INTO item (library_id, sha256, run_id, kind, created_at, duration_s, display,"
            " batch_id, batch, parent_library_id, parent_sha256, source)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (library_id, sha256) DO UPDATE SET"
            " run_id = excluded.run_id, kind = excluded.kind, created_at = excluded.created_at,"
            " duration_s = excluded.duration_s, display = excluded.display,"
            " batch_id = excluded.batch_id, batch = excluded.batch,"
            " parent_library_id = COALESCE(excluded.parent_library_id, parent_library_id),"
            " parent_sha256 = COALESCE(excluded.parent_sha256, parent_sha256),"
            " source = COALESCE(excluded.source, source)",
            (
                *key,
                run_id,
                manifest["kind"],
                stamp(_instant(manifest["created_at"])),
                manifest.get("duration_s"),
                json.dumps(display),
                batch_id,
                batch_text,
                parent.get("library_id"),
                parent.get("sha256"),
                source,
            ),
        )
        if made_from or manifest.get("input_missing"):
            db.execute(
                "UPDATE item SET input_library_id = ?, input_sha256 = ?, input_missing = ?"
                " WHERE library_id = ? AND sha256 = ?",
                (
                    made_from.get("library_id"),
                    made_from.get("sha256"),
                    0 if made_from else 1,
                    *key,
                ),
            )
        if info := manifest.get(
            "info"
        ):  # NAME-INFO; a PC that does not send it keeps what is there
            db.execute(
                "UPDATE item SET info = ? WHERE library_id = ? AND sha256 = ?",
                (json.dumps(info), *key),
            )
        if stage_group := manifest.get("stage_group"):  # REVIEW-LANES, likewise
            db.execute(
                "UPDATE item SET stage_group = ?, stage_group_id = ?"
                " WHERE library_id = ? AND sha256 = ?",
                (json.dumps(stage_group), stage_group["group"], *key),
            )
        if clip_group := manifest.get("clip_group"):  # CLIP-REVIEW CR-3, likewise
            db.execute(
                "UPDATE item SET clip_group = ?, clip_group_id = ?"
                " WHERE library_id = ? AND sha256 = ?",
                (json.dumps(clip_group), clip_group["group"], *key),
            )

    def _mark_ready(self, db: sqlite3.Connection, key: tuple[str, str]) -> None:
        db.execute(
            "UPDATE item SET ready_at = COALESCE(ready_at, ?) WHERE library_id = ? AND sha256 = ?",
            (stamp(self.clock()), *key),
        )

    def upload(self, digest: str) -> MediaWriter | None:
        """A writer for a declared digest, or ``None`` when it is already stored."""

        with self.connection() as db:
            row = db.execute(
                "SELECT item_media.bytes FROM item_media JOIN item USING (library_id, sha256)"
                " WHERE item_media.digest = ? AND item.purged_at IS NULL LIMIT 1",
                (digest,),
            ).fetchone()
        if row is None:
            raise GatewayError(409, "unknown_media")
        if self.media.size(digest) is not None:
            return None
        return self.media.writer(digest, row["bytes"])

    def stored(self, digest: str) -> None:
        """Show every item that was waiting only for ``digest``."""

        ready: list[tuple[str, str]] = []
        with self.write() as db:
            waiting = db.execute(
                "SELECT DISTINCT library_id, sha256 FROM item_media JOIN item USING (library_id, sha256)"
                " WHERE item_media.digest = ? AND item.purged_at IS NULL AND item.ready_at IS NULL",
                (digest,),
            ).fetchall()
            for item in waiting:
                key = (item["library_id"], item["sha256"])
                needed = db.execute(
                    "SELECT digest FROM item_media WHERE library_id = ? AND sha256 = ?", key
                ).fetchall()
                if all(self.media.size(row["digest"]) is not None for row in needed):
                    self._mark_ready(db, key)
                    ready.append(key)
            changed = _shown_in(db, ready)
        self.events.raised(*changed)

    def withdraw(self, library_ids: list[str]) -> int:
        """Stop showing items that should never have been published (PHONE-FAST). Returns how many.

        Not a decision: nothing is recorded in the outbox or sent to Immich, and an item with a decision or a request
        the PC has not refused stays as it is. A withdrawn item is purged, so publishing it again does nothing.
        """

        now = stamp(self.clock())
        marks = ",".join("?" * len(library_ids))
        with self.write() as db:
            keys = [
                (row["library_id"], row["sha256"])
                for row in db.execute(
                    f"SELECT library_id, sha256 FROM item WHERE library_id IN ({marks})"
                    " AND purged_at IS NULL AND NOT EXISTS ("
                    "   SELECT 1 FROM outbox WHERE outbox.library_id = item.library_id"
                    "   AND outbox.sha256 = item.sha256"
                    "   AND outbox.status NOT IN ('refused', 'superseded'))",
                    library_ids,
                )
            ]
            db.executemany(
                "UPDATE item SET purged_at = ? WHERE library_id = ? AND sha256 = ?",
                [(now, *key) for key in keys],
            )
            self._release(db, keys)
            changed = _shown_in(db, keys)
        self.events.raised(*changed)
        return len(keys)

    def end_reworks(self, jobs: list[dict[str, Any]]) -> int:
        """REWORK-FAILED-STUCK: rework jobs that failed or were cancelled. Returns how many were new."""

        with self.write() as db:
            count, keys = rework_ends.add(db, jobs, stamp(self.clock()))
            changed = _shown_in(db, keys)
        self.events.raised(*changed)
        return count

    def _release(self, db: sqlite3.Connection, purged: list[tuple[str, str]]) -> int:
        """Remove the cached files only the just purged items used, and stale unreferenced ones. Call under the
        write lock, so no publish can count on a file while it is being removed."""

        referenced = {
            row["digest"]
            for row in db.execute(
                "SELECT digest FROM item_media JOIN item USING (library_id, sha256)"
                " WHERE item.purged_at IS NULL"
            )
        }
        released = {
            row["digest"]
            for key in purged
            for row in db.execute(
                "SELECT digest FROM item_media WHERE library_id = ? AND sha256 = ?", key
            )
        } - referenced
        removed = self.media.delete(released)
        return removed + self.media.sweep(referenced, STALE_FILE_S, self.clock().timestamp())

    # --- the phone's view ---------------------------------------------------------------------------------------

    def label_sources(
        self,
        items: list[tuple[str, str]],
        groups: dict[str, dict[str, Any]] | None = None,
        clip_groups: dict[str, dict[str, Any]] | None = None,
    ) -> int:
        """Name the review sections of items published without one (PHONE-FAST). Returns how many it named.

        REVIEW-LANES: ``groups`` (by library id) names the stage group of items published without one; an item
        that already has one keeps it. CLIP-REVIEW CR-3: ``clip_groups`` puts a clip into the group a later clip
        joined, when it has none or is already in that group (its place and the group's size are refreshed); a clip
        in another group stays there."""

        with self.write() as db:
            named = db.executemany(
                # "phone" also replaces "other": what the PC filed for a phone before it had a section.
                "UPDATE item SET source = ?1 WHERE library_id = ?2"
                " AND (source IS NULL OR (?1 = 'phone' AND source = 'other'))",
                [(source, library_id) for library_id, source in items],
            ).rowcount
            staged = db.executemany(
                "UPDATE item SET stage_group = ?, stage_group_id = ?"
                " WHERE library_id = ? AND stage_group IS NULL",
                [
                    (json.dumps(group), group["group"], library_id)
                    for library_id, group in (groups or {}).items()
                ],
            ).rowcount
            clips = db.executemany(
                "UPDATE item SET clip_group = ?, clip_group_id = ?"
                " WHERE library_id = ? AND kind = 'video'"
                " AND (clip_group_id IS NULL OR clip_group_id = ?) AND clip_group IS NOT ?",
                [
                    (text := json.dumps(group), group["group"], library_id, group["group"], text)
                    for library_id, group in (clip_groups or {}).items()
                ],
            ).rowcount
            # A rework result belongs to its original's section, whatever folder the PC wrote it to.
            db.execute(
                "UPDATE item SET source = COALESCE((SELECT original.source FROM item AS original"
                " WHERE original.library_id = item.parent_library_id"
                " AND original.sha256 = item.parent_sha256), source)"
                " WHERE parent_library_id IS NOT NULL"
            )
        if max(named, staged, clips) > 0:  # the PC names the same items again on every pass
            self.events.raised("lists", "run")
        return named

    def sections(self, seen: dict[str, str], *, groups: bool = False) -> dict[str, Any]:
        """Each review section that holds anything: how many items are left to review, and how many arrived since
        the phone last opened it (``seen``, by section; a section never opened counts what is left to review).
        ``groups`` (REVIEW-LANES LANES-I) counts a job's stage versions of one picture once, as ``runs`` does."""

        with self.connection() as db:
            counts = listing.section_counts(db, seen, grouped=groups)
        return {
            "now": stamp(self.clock()),
            "sections": [{"id": name, **counts[name]} for name in SOURCES if name in counts],
        }

    def runs(self, source: str | None = None, *, groups: bool = False) -> list[dict[str, Any]]:
        """The inbox: one group per named batch (N5), and per output run folder for everything else.

        A group's ``run_id`` is what the phone opens: the run folder, or ``batch:<batch_id>``. Groups come newest
        activity first (their latest item), then by that key. ``source`` limits it to one review section.
        ``groups`` (REVIEW-LANES) counts a job's stage versions of one picture once, by its latest stage.
        """

        with self.connection() as db:
            return listing.runs(db, source, grouped=groups)[0]

    def runs_page(
        self, source: str | None, *, groups: bool, after: str | None, limit: int
    ) -> dict[str, Any]:
        """``runs`` a page at a time (PHONE-UX-22): ``runs``, ``next`` (``None`` at the end) and ``totals`` over the
        whole list."""

        with self.connection() as db:
            found, following, totals = listing.runs(
                db, source, grouped=groups, after=after, limit=limit
            )
        return {"runs": found, "next": following, "totals": totals}

    def group_name(self, run_id: str) -> str | None:
        """The batch name of a ``batch:<id>`` group (``None`` for a run folder or an unknown batch)."""

        batch_id = run_id.removeprefix(BATCH_GROUP)
        if batch_id == run_id:
            return None
        with self.connection() as db:
            row = db.execute(
                "SELECT batch FROM item WHERE batch_id = ? AND ready_at IS NOT NULL"
                " AND purged_at IS NULL ORDER BY created_at DESC LIMIT 1",
                (batch_id.lower(),),
            ).fetchone()
        return json.loads(row["batch"])["name"] if row is not None else None

    def run_items(self, run_id: str, *, groups: bool = False) -> list[dict[str, Any]]:
        """A run's items, or the review stream (``all``, ``all:<section>``). ``groups`` (REVIEW-LANES): a job's stage
        versions of one picture are one entry, and a result beside its original is one too (``stage_groups``)."""

        scope, value = _scope(run_id)
        with self.snapshot() as db:
            rows = db.execute(
                _ITEMS_WITH_STATE + f" AND {scope}" + _OLDEST_FIRST, {"scope": value}
            ).fetchall()
            items = self._items(db, rows)
        if groups:
            entries = stage_groups.group_items(items, rows)
            return _stream(entries, rows, stage_groups.is_todo) if _is_stream(run_id) else entries
        return _stream(items, rows) if _is_stream(run_id) else items

    def run_items_page(
        self, run_id: str, *, groups: bool, after: str | None, limit: int
    ) -> dict[str, Any]:
        """``run_items`` a page at a time (PHONE-UX-22): ``items`` in the same order, ``next`` (``None`` at the end)
        and ``totals`` (``all`` entries of the list, and how many of them are ``todo``)."""

        scope, value = _scope(run_id)
        with self.snapshot() as db:
            page = listing.entry_page(
                db,
                scope,
                value,
                grouped=groups,
                stream=_is_stream(run_id),
                after=after,
                limit=limit,
            )
            rows = db.execute(
                _ITEMS_WITH_STATE + f" AND {_WANTED}" + _OLDEST_FIRST,
                {"keys": json.dumps(page.members)},
            ).fetchall()
            items = self._items(db, rows)
        entries = stage_groups.group_items(items, rows) if groups else items
        found = {(entry["library_id"], entry["sha256"]): entry for entry in entries}
        return {
            "items": [found[key] for key in page.entries],
            "next": page.next,
            "totals": page.totals,
        }

    def _items(self, db: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
        """What the phone is told about each row, in the same order. A fixed number of queries, however many rows."""

        available = self._available(
            self._variants(db, [(row["library_id"], row["sha256"]) for row in rows])
        )
        reworked = _reworked(db)
        waiting = deferred.waiting_actions(db)
        originals = self._originals(db, rows, reworked, waiting)
        ended = rework_ends.by_item(db)
        items = []
        for row in rows:
            key = (row["library_id"], row["sha256"])
            state, decision, reason = _item_state(row, reworked)
            # A result still to be judged is shown beside what it was made from, or says that is not here.
            open_result = state in ("undecided", "refused")
            original = originals.get((row["library_id"], row["sha256"])) if open_result else None
            had_input = bool(row["input_library_id"] or row["input_missing"])
            items.append(
                {
                    "library_id": row["library_id"],
                    "sha256": row["sha256"],
                    "kind": row["kind"],
                    "created_at": row["created_at"],
                    "duration_s": row["duration_s"],
                    **_described(row),
                    "variants": sorted(available.get((row["library_id"], row["sha256"]), [])),
                    "state": state,
                    "decision": decision,
                    "reason_code": reason,
                    # PC-RATINGS-LEFT: a rating given on the PC after this replaces the decision's.
                    "decided_at": json.loads(row["record"]).get("created_at") if decision else None,
                    # RG-160: requests for this image still waiting for the PC.
                    "waiting": waiting.get((row["library_id"], row["sha256"]), []),
                    "compare": original,
                    "original_missing": open_result and had_input and original is None,
                    # REWORK-FAILED-STUCK: why a picture sent for rework is undecided again.
                    **({"rework_ended": ended[key]} if open_result and key in ended else {}),
                }
            )
        return items

    def phone_status(self, device_id: str = "") -> dict[str, Any]:
        """What every review phone shows: whether the PC is there, its queue and how large the cache is."""

        with self.connection() as db:
            status = db.execute(
                "SELECT payload, received_at FROM pc_status WHERE id = 1"
            ).fetchone()
            size = _cached_bytes(db)
            presence = deferred.presence(db)
            waiting = deferred.waiting_count(db, device_id)
        shown = json.loads(status["payload"]) if status else {}
        queue = shown.get("queue")
        notices = shown.get("notices") or []
        return {
            "now": stamp(self.clock()),
            "pc_seen_at": presence["pc_seen_at"],
            "image_backend_ready": presence["image_backend_ready"],
            "waiting": waiting,
            "pc": {**queue, "received_at": status["received_at"], "notices": notices}
            if queue
            else None,
            "cache": {
                "bytes": size,
                "warn_bytes": self.cache_warn_bytes,
                "over": bool(self.cache_warn_bytes) and size > self.cache_warn_bytes,
            },
        }

    def _available(self, variants: list[sqlite3.Row]) -> dict[tuple[str, str], list[str]]:
        available: dict[tuple[str, str], list[str]] = {}
        for entry in variants:
            if self.media.size(entry["digest"]) is not None:
                key = (entry["library_id"], entry["sha256"])
                name = _VARIANT_NAMES.get(entry["variant"], "original")
                available.setdefault(key, []).append(name)
        return available

    def _variants(self, db: sqlite3.Connection, keys: list[tuple[str, str]]) -> list[sqlite3.Row]:
        return db.execute(
            "SELECT library_id, sha256, variant, digest FROM item_media WHERE (library_id, sha256) IN"
            " (SELECT json_extract(value, '$[0]'), json_extract(value, '$[1]') FROM json_each(:keys))",
            {"keys": json.dumps(keys)},
        ).fetchall()

    def _originals(
        self,
        db: sqlite3.Connection,
        rows: list[sqlite3.Row],
        reworked: set[tuple[str, str]],
        waiting: dict[tuple[str, str], list[str]],
    ) -> dict[tuple[str, str], dict[str, Any] | None]:
        """By result: its original while that is still on the gateway and not deleted. A desk job's result has the
        image the job made it from (``desk``); the PC may name that by its file's digest when it was sent as other
        bytes (metadata paths removed), so the library id then finds it."""

        parents = {
            (row["library_id"], row["sha256"]): (row["parent_library_id"], row["parent_sha256"])
            for row in rows
            if row["parent_library_id"]
        }
        desk_rows = [
            [row[name] for name in ("library_id", "sha256", "input_library_id", "input_sha256")]
            for row in rows
            if row["input_library_id"] and not row["parent_library_id"]
        ]
        inputs = {
            (row["library_id"], row["sha256"]): (row["input_library_id"], row["found"])
            for row in db.execute(_DESK_INPUTS, {"wanted": json.dumps(desk_rows)})
        }
        wanted = list({*parents.values(), *inputs.values()})
        available = self._available(self._variants(db, wanted))
        present: dict[tuple[str, str], dict[str, Any]] = {}
        for row in db.execute(_ITEMS_WITH_STATE + f" AND {_WANTED}", {"keys": json.dumps(wanted)}):
            key = (row["library_id"], row["sha256"])
            state, decision, _reason = _item_state(row, reworked)
            if decision is not None and decision["verdict"] == "delete" and state != "refused":
                continue
            present[key] = {
                "library_id": row["library_id"],
                "sha256": row["sha256"],
                "kind": row["kind"],
                "created_at": row["created_at"],
                "duration_s": row["duration_s"],
                **_described(row),
                "variants": sorted(available.get(key, [])),
                "state": state,
                "decision": decision,
                # RG-160: "Keep rework" deletes it, so the phone warns first.
                "waiting": waiting.get(key, []),
            }
        found = {child: present.get(parent) for child, parent in parents.items()}
        for child, source in inputs.items():
            original = present.get(source)
            found[child] = {**original, "desk": True} if original else None
        return found

    def media_file(self, library_id: str, sha256: str, variant: str) -> tuple[Path, str]:
        with self.connection() as db:
            row = db.execute(
                "SELECT item_media.digest, item_media.content_type FROM item_media"
                " JOIN item USING (library_id, sha256) WHERE item_media.library_id = ?"
                " AND item_media.sha256 = ? AND item_media.variant = ?"
                " AND item.ready_at IS NOT NULL AND item.purged_at IS NULL",
                (library_id, sha256, variant),
            ).fetchone()
        if row is None or self.media.size(row["digest"]) is None:
            raise GatewayError(404, "not_found")
        return self.media.path(row["digest"]), row["content_type"]

    # --- decisions and the outbox -------------------------------------------------------------------------------

    def decide(
        self,
        device_id: str,
        target: dict[str, str],
        decision: dict[str, Any],
        idempotency_key: str,
    ) -> tuple[str, str]:
        """Record what the phone asked for. Returns ``(record_id, state)``."""

        record = {
            "record_id": str(uuid.uuid4()),
            "idempotency_key": idempotency_key,
            "device_id": device_id,
            "created_at": stamp(self.clock()),
            "target": target,
            "kind": "decision",
            "decision": decision,
        }
        try:
            self.contract.validate("outbox_record", record)
        except ContractError as error:
            raise GatewayError(422, "invalid_record") from error
        if decision["verdict"] == "hold":
            # LANE-FREE: a lane, and nothing that says how the item was judged.
            judged = ("favorite", "tags", "reasons", "note", "pair", "clip_review")
            if "lane" not in decision or any(decision.get(name) for name in judged):
                raise GatewayError(422, "invalid_record")
        elif decision["verdict"] == "delete":
            if decision["favorite"]:
                raise GatewayError(422, "favorite_with_delete")
            if "needs_fix" in decision.get("tags", []) or "lane" in decision:
                raise GatewayError(422, "invalid_record")
        elif decision.get("pair", {}).get("role") == "superseded":  # REVIEW-LANES: only a Delete
            raise GatewayError(422, "invalid_record")
        key = (target["library_id"], target["sha256"])
        with self.write() as db:
            # Checked again here: the request body may have arrived after a revocation (S11).
            if (
                db.execute(
                    "SELECT 1 FROM device WHERE device_id = ? AND revoked_at IS NULL", (device_id,)
                ).fetchone()
                is None
            ):
                raise GatewayError(401, "not_enrolled")
            previous = db.execute(
                "SELECT record_id, record, status FROM outbox"
                " WHERE device_id = ? AND idempotency_key = ?",
                (device_id, idempotency_key),
            ).fetchone()
            if previous is not None:
                sent = json.loads(previous["record"])  # a control or admin request names no target
                if sent.get("target") != target or sent.get("decision") != decision:
                    raise GatewayError(409, "idempotency_conflict")
                status = previous["status"]
                if status == "superseded":  # report what replaced it
                    status = db.execute(
                        "SELECT outbox.status FROM item JOIN outbox"
                        " ON outbox.record_id = item.latest_record_id"
                        " WHERE item.library_id = ? AND item.sha256 = ?",
                        key,
                    ).fetchone()["status"]
                return previous["record_id"], _state(status)
            item = db.execute(
                "SELECT latest_record_id FROM item WHERE library_id = ? AND sha256 = ?"
                " AND ready_at IS NOT NULL AND purged_at IS NULL",
                key,
            ).fetchone()
            if item is None:
                raise GatewayError(404, "unknown_item")
            if decision["verdict"] == "hold" and _decided(db, key):
                raise GatewayError(409, "already_decided")
            # A record the PC has never seen can simply be replaced by the newer choice.
            db.execute(
                "UPDATE outbox SET status = 'superseded' WHERE record_id = ?"
                " AND status = 'pending' AND delivered_at IS NULL",
                (item["latest_record_id"],),
            )
            db.execute(
                "INSERT INTO outbox (record_id, idempotency_key, device_id, library_id, sha256,"
                " record, status, kind, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'pending', 'decision', ?)",
                (
                    record["record_id"],
                    idempotency_key,
                    device_id,
                    *key,
                    json.dumps(record),
                    record["created_at"],
                ),
            )
            db.execute(
                "UPDATE item SET latest_record_id = ? WHERE library_id = ? AND sha256 = ?",
                (record["record_id"], *key),
            )
            changed = _shown_in(db, [key])
            if decision["verdict"] == "delete":
                deferred.cancel_for_delete(db, key, record["created_at"])
                changed.add("actions")
            elif decision["verdict"] == "keep":
                lane_policy.not_deleted(db, [key])  # restored: an ordinary item again, at once
            self._reconcile_upload(db, key)
        self.outbox_added.notify()
        self.events.raised(*changed)
        return record["record_id"], "pending"

    # --- action requests (RG-140) --------------------------------------------------------------------------------

    def request_action(
        self,
        device_id: str,
        target: dict[str, str],
        action_request: dict[str, Any],
        idempotency_key: str,
    ) -> tuple[str, str]:
        """Record a phone action request (prepare, confirm or RG-160's queue). Returns ``(record_id, state)``.

        It is only a request: it never becomes the item's decision and never touches Immich. The PC compiles,
        decides and answers it (invariants 2 and 4).
        """

        now = self.clock()
        record = {
            "record_id": str(uuid.uuid4()),
            "idempotency_key": idempotency_key,
            "device_id": device_id,
            "created_at": stamp(now),
            "target": target,
            "kind": "action_request",
            "action_request": action_request,
        }
        try:
            self.contract.validate("outbox_record", record)
        except ContractError as error:
            raise GatewayError(422, "invalid_record") from error
        if action_request["action"] not in PHONE_ACTIONS:
            raise GatewayError(422, "invalid_record")
        key = (target["library_id"], target["sha256"])

        def fits(item: sqlite3.Row) -> None:
            if action_request["action"] in EITHER_KIND_ACTIONS:
                if item["kind"] not in ("image", "video"):
                    raise GatewayError(422, "invalid_record")
            elif action_request["action"] in VIDEO_ACTIONS:
                if item["kind"] != "video":
                    raise GatewayError(422, "invalid_record")
            elif item["kind"] != "image":
                raise GatewayError(422, "not_an_image")

        return self._add_request(record, key, fits)

    def request_control(
        self, device_id: str, control_request: dict[str, Any], idempotency_key: str
    ) -> tuple[str, str]:
        """Record a PHONE-CONTROL request. Returns ``(record_id, state)``.

        Like an action it is only a request. It names what it is about by opaque id; only an item target is looked up
        here, so that it is kept while the request waits and cancelled when the item is deleted.
        """

        record = {
            "record_id": str(uuid.uuid4()),
            "idempotency_key": idempotency_key,
            "device_id": device_id,
            "created_at": stamp(self.clock()),
            "kind": "control_request",
            "control_request": control_request,
        }
        try:
            self.contract.validate("outbox_record", record)
        except ContractError as error:
            raise GatewayError(422, "invalid_record") from error
        control = control_request["control"]
        if control not in PHONE_CONTROLS or control == upload_store.CONTROL:
            raise GatewayError(422, "invalid_record")  # the gateway itself makes an upload's record
        item = control_request["target"].get("item")
        key = (item["library_id"], item["sha256"]) if item else ("", "")

        def fits(row: sqlite3.Row) -> None:
            if control_request["control"] in VIDEO_CONTROLS and row["kind"] != "video":
                raise GatewayError(422, "invalid_record")

        return self._add_request(record, key, fits if item else None)

    def _add_request(
        self,
        record: dict[str, Any],
        key: tuple[str, str],
        fits: Callable[[sqlite3.Row], None] | None,
    ) -> tuple[str, str]:
        """One new action or control request. ``fits`` checks the item it names (``None``: it names none)."""

        with self.write() as db:
            record_id, state, added = self.enter_request(db, record, key, fits)
        if added:
            self.request_entered()
        return record_id, state

    def request_entered(self) -> None:
        """After the commit of ``enter_request``: the PC's waiting read and the phones' streams look again."""

        self.outbox_added.notify()
        self.events.raised("actions")

    def enter_request(
        self,
        db: sqlite3.Connection,
        record: dict[str, Any],
        key: tuple[str, str],
        fits: Callable[[sqlite3.Row], None] | None,
    ) -> tuple[str, str, bool]:
        """``_add_request`` inside the caller's write: ``(record_id, state, whether it is new)``."""

        device_id, kind = record["device_id"], record["kind"]
        # Checked inside the write: the body may have arrived after a revocation or a re-pair (S11).
        device = db.execute(
            "SELECT scopes FROM device WHERE device_id = ? AND revoked_at IS NULL", (device_id,)
        ).fetchone()
        if device is None:
            raise GatewayError(401, "not_enrolled")
        if "queue" not in json.loads(device["scopes"]):
            raise GatewayError(403, "not_granted")
        previous = db.execute(
            "SELECT record_id, record, status, cancelled_at FROM outbox"
            " WHERE device_id = ? AND idempotency_key = ?",
            (device_id, record["idempotency_key"]),
        ).fetchone()
        if previous is not None:
            sent = json.loads(previous["record"])
            if any(sent.get(name) != record.get(name) for name in ("kind", "target", kind)):
                raise GatewayError(409, "idempotency_conflict")
            return previous["record_id"], _action_state(previous), False
        if fits is not None:
            item = db.execute(
                "SELECT kind FROM item WHERE library_id = ? AND sha256 = ?"
                " AND ready_at IS NOT NULL AND purged_at IS NULL",
                key,
            ).fetchone()
            if item is None:
                raise GatewayError(404, "unknown_item")
            fits(item)
        pending = db.execute(
            f"SELECT count(*) FROM outbox WHERE device_id = ? AND kind IN {deferred.REQUEST_KINDS}"
            " AND status = 'pending'",
            (device_id,),
        ).fetchone()[0]
        if pending >= MAX_PENDING_ACTIONS:
            raise GatewayError(429, "too_many_pending")
        db.execute(
            "INSERT INTO outbox (record_id, idempotency_key, device_id, library_id, sha256,"
            " record, status, kind, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (
                record["record_id"],
                record["idempotency_key"],
                device_id,
                *key,
                json.dumps(record),
                kind,
                record["created_at"],
            ),
        )
        return record["record_id"], "pending", True

    def action_record(self, device_id: str, record_id: str) -> dict[str, Any] | None:
        """One of this device's action or control requests with the PC's answer; ``None`` for anyone else's."""

        with self.connection() as db:
            row = db.execute(
                "SELECT record, status, acknowledgement, delivered_at, cancelled_at FROM outbox"
                f" WHERE record_id = ? AND device_id = ? AND kind IN {deferred.REQUEST_KINDS}",
                (record_id, device_id),
            ).fetchone()
        return _action_view(row) if row is not None else None

    def action_by_key(self, device_id: str, idempotency_key: str) -> dict[str, Any] | None:
        """This device's action or control request sent with ``idempotency_key``; ``None`` when none arrived."""

        with self.connection() as db:
            row = db.execute(
                "SELECT record, status, acknowledgement, delivered_at, cancelled_at FROM outbox"
                f" WHERE device_id = ? AND idempotency_key = ? AND kind IN {deferred.REQUEST_KINDS}",
                (device_id, idempotency_key),
            ).fetchone()
        return _action_view(row) if row is not None else None

    def item_actions(self, device_id: str, target: dict[str, str]) -> list[dict[str, Any]]:
        """This device's recent action requests for one item, newest first."""

        with self.connection() as db:
            rows = db.execute(
                "SELECT record, status, acknowledgement, delivered_at, cancelled_at FROM outbox"
                " WHERE device_id = ? AND library_id = ? AND sha256 = ? AND kind = 'action_request'"
                " ORDER BY seq DESC LIMIT 20",
                (device_id, target["library_id"], target["sha256"]),
            ).fetchall()
        return [_action_view(row) for row in rows]

    # --- requests that wait for the PC (RG-160) ----------------------------------------------------------------

    def cancel_action(self, device_id: str, record_id: str) -> str | None:
        """Cancel one of this device's requests (``deferred.cancel``); ``None`` for anyone else's."""

        with self.write() as db:
            cancelled = deferred.cancel(db, device_id, record_id, stamp(self.clock()))
            dropped = []
            if cancelled in ("cancelled", "cancel_sent"):
                dropped = upload_store.close_record(db, record_id, "cancelled")
        self.phone_files.delete(dropped)
        self.answered.notify()
        if cancelled is not None:
            self.events.raised("actions")
        return cancelled

    def deferred_requests(self, device_id: str) -> dict[str, Any]:
        """This device's waiting list, with whether the PC is there."""

        now = stamp(self.clock())
        with self.connection() as db:
            rows = deferred.listed(db, device_id, now)
            presence = deferred.presence(db)
        return {"now": now, **presence, "requests": [_action_view(row) for row in rows]}

    def set_choice_catalog(self, catalog: dict[str, Any]) -> None:
        with self.write() as db:
            previous, _received = deferred.catalog(db)
            deferred.set_catalog(db, catalog, stamp(self.clock()))
            current, _received = deferred.catalog(db)
        if _undated(previous) != _undated(current):
            self.events.raised("catalog/choices", "status")  # the backend's state is in it

    def set_catalog_section(self, section: dict[str, Any]) -> None:
        with self.write() as db:
            previous = catalog_sections.get(db, section["name"])
            catalog_sections.put(db, section, stamp(self.clock()))
            changed = previous is None or previous["revision"] != section["revision"]
            # REVIEW-LANES: a lane's upload rule may have changed, so held and owed uploads follow the new lists.
            if section["name"] == "review_lists" and changed:
                for key in lane_policy.unsettled(db):
                    self._reconcile_upload(db, key)
            moved = []
            if section["name"].partition("/")[0] == "lanes" and changed:
                moved = lane_policy.note_deleted(db, stamp(self.clock()))
            topics = _shown_in(db, moved)
        self.events.raised(*topics)
        if changed:
            name = section["name"]
            self.events.raised("queue" if name == "queue" else f"catalog/{name}")

    def catalog_section(self, name: str) -> dict[str, Any] | None:
        with self.connection() as db:
            return catalog_sections.get(db, name)

    def choice_catalog(self) -> dict[str, Any]:
        with self.connection() as db:
            catalog, received_at = deferred.catalog(db)
        return {"catalog": catalog, "received_at": received_at, "now": stamp(self.clock())}

    # --- remote update (LAUNCH-UPDATE-2) -----------------------------------------------------------------------

    def set_pc_status(self, status: dict[str, Any]) -> None:
        """Keep the latest validated ``pc_status``; it is only ever shown to admin phones."""

        with self.write() as db:
            row = db.execute("SELECT payload FROM pc_status WHERE id = 1").fetchone()
            db.execute(
                "INSERT INTO pc_status VALUES (1, ?, ?) ON CONFLICT (id) DO UPDATE SET"
                " payload = excluded.payload, received_at = excluded.received_at",
                (json.dumps(status), stamp(self.clock())),
            )
        if row is None or _undated(json.loads(row["payload"])) != _undated(status):
            self.events.raised("status")

    def admin_view(self, device_id: str) -> dict[str, Any]:
        """What an admin phone shows: the PC's last status and this phone's recent update requests."""

        with self.connection() as db:
            status = db.execute(
                "SELECT payload, received_at FROM pc_status WHERE id = 1"
            ).fetchone()
            rows = db.execute(
                "SELECT record, status, acknowledgement FROM outbox WHERE device_id = ?"
                " AND kind = 'admin_request' ORDER BY seq DESC LIMIT ?",
                (device_id, ADMIN_HISTORY),
            ).fetchall()
        return {
            "pc_status": json.loads(status["payload"]) if status else None,
            "received_at": status["received_at"] if status else None,
            "now": stamp(self.clock()),
            "requests": [_admin_view(row) for row in rows],
        }

    def admin_record(self, device_id: str, record_id: str) -> dict[str, Any] | None:
        """One of this device's update requests with the PC's answer; ``None`` for anyone else's."""

        with self.connection() as db:
            row = db.execute(
                "SELECT record, status, acknowledgement FROM outbox WHERE record_id = ?"
                " AND device_id = ? AND kind = 'admin_request'",
                (record_id, device_id),
            ).fetchone()
        return _admin_view(row) if row is not None else None

    def request_update(
        self, device_id: str, admin_request: dict[str, Any], idempotency_key: str
    ) -> tuple[str, str]:
        """Record an admin phone's update request. Returns ``(record_id, state)``.

        Only a request (invariant 4): the PC checks the grant against its own ledger, its own switch and its own
        fetch of origin, and answers. The gateway refuses early what the PC would refuse anyway: a phone without the
        ``admin`` grant, and a commit other than the ``origin/main`` the PC last reported (``status_changed``).
        """

        record = {
            "record_id": str(uuid.uuid4()),
            "idempotency_key": idempotency_key,
            "device_id": device_id,
            "created_at": stamp(self.clock()),
            "kind": "admin_request",
            "admin_request": admin_request,
        }
        try:
            self.contract.validate("outbox_record", record)
        except ContractError as error:
            raise GatewayError(422, "invalid_record") from error
        with self.write() as db:
            # Checked inside the write: the body may have arrived after a revocation (S11).
            device = db.execute(
                "SELECT scopes FROM device WHERE device_id = ? AND revoked_at IS NULL", (device_id,)
            ).fetchone()
            if device is None:
                raise GatewayError(401, "not_enrolled")
            if "admin" not in json.loads(device["scopes"]):
                raise GatewayError(403, "not_granted")
            previous = db.execute(
                "SELECT record_id, record, status FROM outbox"
                " WHERE device_id = ? AND idempotency_key = ?",
                (device_id, idempotency_key),
            ).fetchone()
            if previous is not None:
                if json.loads(previous["record"]).get("admin_request") != admin_request:
                    raise GatewayError(409, "idempotency_conflict")
                return previous["record_id"], _state(previous["status"])
            status = db.execute("SELECT payload FROM pc_status WHERE id = 1").fetchone()
            shown = json.loads(status["payload"])["checkout"] if status else {}
            if shown.get("origin_main_sha") != admin_request["expected_sha"]:
                raise GatewayError(409, "status_changed")
            waiting = db.execute(
                "SELECT record_id, delivered_at FROM outbox WHERE device_id = ?"
                " AND kind = 'admin_request' AND status = 'pending'",
                (device_id,),
            ).fetchall()
            if any(row["delivered_at"] is not None for row in waiting):
                raise GatewayError(409, "update_pending")  # the PC has it; its answer comes first
            # A request the PC has never seen is simply replaced by the newer one.
            db.executemany(
                "UPDATE outbox SET status = 'superseded' WHERE record_id = ?",
                [(row["record_id"],) for row in waiting],
            )
            db.execute(
                "INSERT INTO outbox (record_id, idempotency_key, device_id, library_id, sha256,"
                " record, status, kind, created_at)"
                " VALUES (?, ?, ?, '', '', ?, 'pending', 'admin_request', ?)",
                (
                    record["record_id"],
                    idempotency_key,
                    device_id,
                    json.dumps(record),
                    record["created_at"],
                ),
            )
        self.outbox_added.notify()
        self.events.raised("status", "actions")
        return record["record_id"], "pending"

    def outbox_undelivered(self) -> bool:
        """PHONE-LATENCY: whether a pending record has never been read by the PC (its waiting read answers now).

        A record the PC has read and not answered yet (a request waiting for its image backend, RG-160) does not
        count, so such a record never turns the wait into a busy loop; it is on every page the PC reads.
        """

        with self.connection() as db:
            found = db.execute(
                "SELECT 1 FROM outbox WHERE status = 'pending' AND delivered_at IS NULL LIMIT 1"
            ).fetchone()
        return found is not None

    def close_waiters(self) -> None:
        """PHONE-LATENCY: the service is stopping; held reads answer now (``open_waiters`` undoes it)."""

        self.outbox_added.close()
        self.answered.close()
        self.events.changed.close()

    def open_waiters(self) -> None:
        self.outbox_added.reopen()
        self.answered.reopen()
        self.events.changed.reopen()

    def outbox_page(self, after: int, limit: int, *, last_seen: bool = False) -> dict[str, Any]:
        """``last_seen`` adds ``last_seen_at`` to each device (PHONE-CORE PP-1). Only a PC that asks gets it: an
        older one refuses an unknown field, and with it the whole page."""

        with self.write() as db:
            now = self.clock()
            back = deferred.pc_seen(db, now, stamp(now))
            rows = db.execute(
                "SELECT seq, record FROM outbox WHERE status = 'pending' AND seq > ?"
                " ORDER BY seq LIMIT ?",
                (after, limit + 1),
            ).fetchall()
            page = rows[:limit]
            delivered = db.executemany(
                "UPDATE outbox SET delivered_at = ? WHERE seq = ? AND delivered_at IS NULL",
                [(stamp(self.clock()), row["seq"]) for row in page],
            ).rowcount
            devices = db.execute(
                "SELECT device_id, offer_id, label, enrolled_at, seen_at AS last_seen_at FROM device"
                # Expired phones are listed (the PC drops a phone that is missing) but never crowd out a paired one.
                " WHERE revoked_at IS NULL"
                " ORDER BY COALESCE(seen_at, enrolled_at) < ?, enrolled_at DESC LIMIT ?",
                (_idle_cutoff(now), MAXIMUM_DEVICES),
            ).fetchall()
        if back:
            self.events.raised("status")
        if delivered > 0:  # a waiting request now reads as sent to the PC
            self.events.raised("actions")
        return {
            "schema_version": SCHEMA_VERSION,
            "type": "outbox_page",
            "records": [json.loads(row["record"]) for row in page],
            "next_cursor": str(page[-1]["seq"]) if len(rows) > limit else None,
            "enrolled_devices": [
                {
                    key: row[key]
                    for key in row.keys()
                    if row[key] is not None and (last_seen or key != "last_seen_at")
                }
                for row in devices
            ],
        }

    def acknowledge(self, acknowledgement: dict[str, Any]) -> str:
        record_id = acknowledgement["record_id"].lower()
        with self.write() as db:
            row = db.execute(
                "SELECT library_id, sha256, status, kind, delivered_at, cancelled_at FROM outbox"
                " WHERE record_id = ?",
                (record_id,),
            ).fetchone()
            if row is None:
                raise GatewayError(404, "unknown_record")
            # RG-160: the PC had it before the phone cancelled and admitted it anyway; the phone must be told.
            too_late = (
                row["status"] == "superseded"
                and row["cancelled_at"] is not None
                and row["delivered_at"] is not None
                and acknowledgement["outcome"] != "refused"
            )
            if row["status"] != "pending" and not too_late:
                return "already_acknowledged"
            db.execute(
                "UPDATE outbox SET status = ?, answered_at = ?, acknowledgement = ?"
                " WHERE record_id = ?",
                (
                    acknowledgement["outcome"],
                    stamp(self.clock()),
                    json.dumps(acknowledgement),
                    record_id,
                ),
            )
            answered = "refused" if acknowledgement["outcome"] == "refused" else "applied"
            dropped = upload_store.close_record(db, record_id, answered)
            changed = {"actions"}
            if row["kind"] == "admin_request":  # it names no item
                changed.add("status")
            else:
                key = (row["library_id"], row["sha256"])
                self._reconcile_upload(db, key)
                if row["kind"] == "decision":
                    changed |= _shown_in(db, [key])
        self.phone_files.delete(dropped)
        self.answered.notify()
        self.events.raised(*changed)
        return "recorded"

    # --- Immich (D3) --------------------------------------------------------------------------------------------

    def _reconcile_upload(self, db: sqlite3.Connection, key: tuple[str, str]) -> None:
        upload_queue.reconcile(db, key, stamp(self.clock() + upload_queue.SETTLE))

    def immich_receipts(self, cursor: str) -> dict[str, Any]:
        with self.connection() as db:
            return upload_queue.receipt_page(db, cursor)

    # --- enrollment ---------------------------------------------------------------------------------------------

    def add_offer(self, offer: dict[str, Any]) -> None:
        offer_id = offer["offer_id"].lower()
        payload = _hash(json.dumps(offer, sort_keys=True))
        now = self.clock()
        with self.write() as db:
            row = db.execute(
                "SELECT payload_sha256 FROM offer WHERE offer_id = ?", (offer_id,)
            ).fetchone()
            if row is not None:
                if row["payload_sha256"] != payload:
                    raise GatewayError(409, "offer_conflict")
                return
            expires = _instant(offer["expires_at"])
            if expires <= now:
                raise GatewayError(422, "offer_expired")
            db.execute(
                "INSERT INTO offer (offer_id, payload_sha256, code_salt, code_sha256, scopes, label,"
                " expires_at, max_attempts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    offer_id,
                    payload,
                    offer["code_salt"],
                    offer["code_sha256"],
                    json.dumps(offer["scopes"]),
                    offer.get("device_label"),
                    stamp(min(expires, now + OFFER_LIFETIME)),
                    int(offer.get("max_attempts", DEFAULT_ATTEMPTS)),
                ),
            )

    def redeem(self, code: str, label: str | None) -> tuple[Device, str] | None:
        """Exchange a live single-use code for a new device and its secret token."""

        normalized = normalize_code(code)
        moment = self.clock()
        now = stamp(moment)
        with self.write() as db:
            live = db.execute(
                "SELECT * FROM offer WHERE used_at IS NULL AND expires_at > ?"
                " AND attempts < max_attempts",
                (now,),
            ).fetchall()
            match = None
            for offer in live:
                if hmac.compare_digest(
                    _hash(offer["code_salt"] + normalized), offer["code_sha256"]
                ):
                    match = offer
            if match is None:
                # The code does not say which offer it was meant for, so every live one is charged.
                db.executemany(
                    "UPDATE offer SET attempts = attempts + 1 WHERE offer_id = ?",
                    [(offer["offer_id"],) for offer in live],
                )
                return None
            active = db.execute(
                f"SELECT count(*) FROM device WHERE {_PAIRED}", (_idle_cutoff(moment),)
            ).fetchone()[0]
            if active >= MAXIMUM_DEVICES:
                raise GatewayError(403, "device_limit")
            token = secrets.token_urlsafe(32)
            device = Device(
                new_device_id(),
                match["label"] or label,
                tuple(json.loads(match["scopes"])),
                moment,
            )
            db.execute("UPDATE offer SET used_at = ? WHERE offer_id = ?", (now, match["offer_id"]))
            db.execute(
                "INSERT INTO device (device_id, token_sha256, offer_id, label, scopes, enrolled_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    device.device_id,
                    _hash(token),
                    match["offer_id"],
                    device.label,
                    match["scopes"],
                    now,
                ),
            )
        return device, token

    def authenticate(self, token: str) -> Device | None:
        """Read on every request, so a revocation applies to the next one (S11).

        An expired phone is refused before ``seen_at`` is touched, so asking again does not bring it back.
        """

        now = self.clock()
        with self.connection() as db:
            row = db.execute(
                "SELECT * FROM device WHERE token_sha256 = ? AND revoked_at IS NULL",
                (_hash(token),),
            ).fetchone()
            if row is None:
                return None
            if (row["seen_at"] or row["enrolled_at"]) < _idle_cutoff(now):
                raise GatewayError(401, "pairing_expired")
            if row["seen_at"] is None or now - _instant(row["seen_at"]) > _SEEN_RESOLUTION:
                db.execute(
                    "UPDATE device SET seen_at = ? WHERE device_id = ?",
                    (stamp(now), row["device_id"]),
                )
        return Device(
            row["device_id"],
            row["label"],
            tuple(json.loads(row["scopes"])),
            _instant(row["cookie_at"] or row["enrolled_at"]),
        )

    def renew_cookie(self, device_id: str, before: datetime) -> bool:
        """Claim the renewal of a cookie given before ``before``: one of several requests at once gets it.

        Checked again inside the write, so a phone revoked since it was authenticated gets nothing.
        """

        with self.write() as db:
            claimed = db.execute(
                "UPDATE device SET cookie_at = ? WHERE device_id = ? AND revoked_at IS NULL"
                " AND COALESCE(cookie_at, enrolled_at) < ?",
                (stamp(self.clock()), device_id, stamp(before)),
            )
        return claimed.rowcount == 1

    def revoke_device(self, device_id: str) -> bool:
        with self.write() as db:
            if (
                db.execute("SELECT 1 FROM device WHERE device_id = ?", (device_id,)).fetchone()
                is None
            ):
                return False
            db.execute(
                "UPDATE device SET revoked_at = COALESCE(revoked_at, ?) WHERE device_id = ?",
                (stamp(self.clock()), device_id),
            )
            dropped = upload_store.close_device(db, device_id)
        self.phone_files.delete(dropped)
        self.events.changed.notify()  # its live update streams look again, and end
        return True

    def set_device_grant(self, device_id: str, scope: str, allowed: bool, seq: int) -> str:
        """PHONE-UPDATE-TOGGLE: the PC's change of one phone's ``admin`` (update) or ``queue`` scope. Only a change
        newer than the last one applied to that scope counts (``stale`` otherwise), and a revoked phone gets nothing
        (``revoked``)."""

        column = {"admin": "grant_seq", "queue": "queue_seq"}[scope]
        with self.write() as db:
            row = db.execute(
                f"SELECT scopes, revoked_at, {column} FROM device WHERE device_id = ?", (device_id,)
            ).fetchone()
            if row is None:
                return "unknown_device"
            if row["revoked_at"] is not None:
                return "revoked"
            if seq <= int(row[column]):
                return "stale"
            scopes = [held for held in json.loads(row["scopes"]) if held != scope]
            if allowed:
                scopes.append(scope)
            db.execute(
                f"UPDATE device SET scopes = ?, {column} = ? WHERE device_id = ? AND revoked_at IS NULL",
                (json.dumps(scopes), seq, device_id),
            )
        self.events.changed.notify()  # open screens look again
        return "applied"

    def enrolled(self, device_id: str) -> bool:
        """Still paired: neither revoked nor expired."""

        with self.connection() as db:
            row = db.execute(
                f"SELECT 1 FROM device WHERE device_id = ? AND {_PAIRED}",
                (device_id, _idle_cutoff(self.clock())),
            ).fetchone()
        return row is not None

    def devices(self) -> list[dict[str, Any]]:
        with self.connection() as db:
            rows = db.execute(
                "SELECT device_id, label, scopes, enrolled_at, seen_at, revoked_at FROM device"
                " ORDER BY enrolled_at"
            ).fetchall()
        cutoff = _idle_cutoff(self.clock())
        return [
            {
                **dict(row),
                "scopes": json.loads(row["scopes"]),
                "expired": row["revoked_at"] is None
                and (row["seen_at"] or row["enrolled_at"]) < cutoff,
            }
            for row in rows
        ]

    def status(self) -> dict[str, int]:
        with self.connection() as db:
            counts = {
                "items": "SELECT count(*) FROM item WHERE purged_at IS NULL",
                "pending_records": "SELECT count(*) FROM outbox WHERE status = 'pending'",
            }
            result = {name: db.execute(query).fetchone()[0] for name, query in counts.items()}
            result["devices"] = db.execute(
                f"SELECT count(*) FROM device WHERE {_PAIRED}", (_idle_cutoff(self.clock()),)
            ).fetchone()[0]
            result.update(upload_queue.counts(db))
            result.update(upload_store.counts(db))
        result["media_bytes"] = sum(
            path.stat().st_size for path in self.media.blobs.glob("*/*") if path.is_file()
        )
        return result

    # --- retention (D4) -----------------------------------------------------------------------------------------

    def retention(self) -> dict[str, int]:
        """Drop cached media for items whose latest decision the PC answered long enough ago.

        Kept media also waits for Immich: nothing is purged while an upload is owed (RG-130). An item the PC's
        ``lanes`` section lists in a lane that is not done is not purged either (REVIEW-LANES retention pin), and
        once it leaves the lane its clock counts from the last time it was seen there.
        """

        now = self.clock()
        with self.write() as db:
            pins = lane_policy.pinned(db)
            lane_policy.note_pins(db, pins, stamp(now))
            rows = db.execute(
                "SELECT item.library_id, item.sha256, outbox.record, outbox.status,"
                " outbox.answered_at, owed.state AS upload, pin.seen_at AS pinned_at"
                " FROM item JOIN outbox ON outbox.record_id = item.latest_record_id"
                " LEFT JOIN immich_upload AS owed ON owed.library_id = item.library_id"
                "  AND owed.sha256 = item.sha256"
                " LEFT JOIN lane_pin AS pin ON pin.library_id = item.library_id"
                "  AND pin.sha256 = item.sha256"
                " WHERE item.purged_at IS NULL AND NOT EXISTS ("
                "   SELECT 1 FROM outbox AS other WHERE other.library_id = item.library_id"
                "   AND other.sha256 = item.sha256 AND other.status = 'pending')"
            ).fetchall()
            expired = []
            for row in rows:
                if (row["library_id"], row["sha256"]) in pins:
                    continue
                verdict = None
                if row["status"] != "refused":
                    verdict = json.loads(row["record"])["decision"]["verdict"]
                if verdict == "hold":
                    # LANE-FREE: still undecided, so it keeps the undecided clock (0: for ever), not an answer's.
                    seen = _instant(max(row["answered_at"], row["pinned_at"] or ""))
                    if not self.undecided_days or now - seen < timedelta(days=self.undecided_days):
                        continue
                if row["upload"] in ("queued", "failed") or (
                    verdict == "keep" and row["upload"] != "done"
                ):
                    continue
                discarded = verdict == "delete"
                window = DISCARD_UNDO if discarded else KEEP_AFTER_ANSWER
                since = max(row["answered_at"], row["pinned_at"] or "")
                if now - _instant(since) >= window:
                    expired.append((row["library_id"], row["sha256"]))
            expired += [key for key in self._stale_undecided(db, now) if key not in pins]
            left = lane_policy.left_deleted(db, now)
            expired += [key for key in left if key not in expired]
            # An original stays while a result made from it is still to be judged beside it.
            wanted = {
                library_id
                for row in db.execute(
                    "SELECT parent_library_id, input_library_id FROM item"
                    " WHERE purged_at IS NULL AND ready_at IS NOT NULL AND latest_record_id IS NULL"
                )
                for library_id in row
                if library_id
            }
            expired = [key for key in expired if key[0] not in wanted]
            db.executemany(
                "UPDATE item SET purged_at = ? WHERE library_id = ? AND sha256 = ?",
                [(stamp(now), *key) for key in expired],
            )
            lane_policy.forget_pins(db, expired)
            lane_policy.not_deleted(db, expired)
            size = _cached_bytes(db)
            # If this stops before the commit, the same items are simply purged again next time.
            removed = self._release(db, expired)
            changed = _shown_in(db, expired)
        self.events.raised(*changed)
        if self.cache_warn_bytes and size > self.cache_warn_bytes:
            _LOG.warning(
                "the media cache holds %d MB, over its %d MB warning level",
                size // 1_000_000,
                self.cache_warn_bytes // 1_000_000,
            )
        return {"items_purged": len(expired), "files_removed": removed}

    def _stale_undecided(self, db: sqlite3.Connection, now: datetime) -> list[tuple[str, str]]:
        """Items nobody has decided, older than ``undecided_days``, with no request waiting for the PC (PHONE-FAST).

        Any action request restarts the clock, so a rework's original outlives the wait for its result, and so does
        being seen in a lane (REVIEW-LANES: an item decided on the desktop can be in one).
        """

        if not self.undecided_days:
            return []
        before = stamp(now - timedelta(days=self.undecided_days))
        return [
            (row["library_id"], row["sha256"])
            for row in db.execute(
                "SELECT library_id, sha256 FROM item WHERE purged_at IS NULL"
                " AND latest_record_id IS NULL AND ready_at < ? AND NOT EXISTS ("
                "   SELECT 1 FROM outbox WHERE outbox.library_id = item.library_id"
                "   AND outbox.sha256 = item.sha256 AND (outbox.status = 'pending'"
                "   OR COALESCE(outbox.answered_at, outbox.created_at) >= ?)) AND NOT EXISTS ("
                "   SELECT 1 FROM lane_pin WHERE lane_pin.library_id = item.library_id"
                "   AND lane_pin.sha256 = item.sha256 AND lane_pin.seen_at >= ?)",
                (before, before, before),
            )
        ]


def _as_shown(db: sqlite3.Connection, key: tuple[str, str]) -> list[tuple[Any, ...]]:
    """Everything kept about one item, to tell whether publishing it again changed anything (PHONE-UX-20)."""

    return [
        tuple(row)
        for table in ("item", "item_media")
        for row in db.execute(
            f"SELECT * FROM {table} WHERE library_id = ? AND sha256 = ? ORDER BY 1, 2, 3", key
        )
    ]


def _shown_in(db: sqlite3.Connection, keys: list[tuple[str, str]]) -> set[str]:
    """The event topics of a change to these items: the review lists, and each list that holds one (PHONE-UX-20)."""

    topics = set()
    for key in keys:
        row = db.execute(
            "SELECT run_id, batch_id FROM item WHERE library_id = ? AND sha256 = ?", key
        ).fetchone()
        if row is not None:
            topics.add(f"run/{BATCH_GROUP + row['batch_id'] if row['batch_id'] else row['run_id']}")
    if len(topics) > NAMED_RUNS:
        topics = {"run"}
    return topics | {"lists"} if topics else topics


def _undated(message: dict[str, Any] | None) -> dict[str, Any] | None:
    """A PC message without when it was made, so that a repeat reads as one (PHONE-UX-20)."""

    if message is None:
        return None
    return {k: v for k, v in message.items() if k not in ("published_at", "models_as_of")}


def _decided(db: sqlite3.Connection, key: tuple[str, str]) -> bool:
    """Whether the decision in force (the newest not refused or replaced) is a Keep or a Delete."""

    row = db.execute(
        "SELECT record FROM outbox WHERE library_id = ? AND sha256 = ? AND kind = 'decision'"
        " AND status IN ('pending','applied','duplicate') ORDER BY seq DESC LIMIT 1",
        key,
    ).fetchone()
    return row is not None and json.loads(row["record"])["decision"]["verdict"] != "hold"


def _is_stream(run_id: str) -> bool:
    return run_id.partition(":")[0] == STREAM


def _scope(run_id: str) -> tuple[str, str]:
    """The items of a run or of the review stream, as a condition on ``item`` and the value of its ``:scope``."""

    batch_id = run_id.removeprefix(BATCH_GROUP)
    if run_id == STREAM:
        return ":scope = ''", ""
    if run_id == PICTURES_STREAM:
        return "item.kind = :scope", "image"
    if _is_stream(run_id):
        return f"{listing.SOURCE} = :scope", run_id.partition(":")[2]
    if batch_id != run_id:
        return "item.batch_id = :scope", batch_id.lower()
    if run_id.startswith(CLIP_GROUP):
        return "item.clip_group_id = :scope", run_id.removeprefix(CLIP_GROUP).lower()
    return "item.run_id = :scope AND item.batch_id IS NULL", run_id


def _todo(item: dict[str, Any]) -> bool:
    return item["state"] in ("undecided", "refused")


def _stream(
    items: list[dict[str, Any]],
    rows: list[sqlite3.Row],
    todo_of: Callable[[dict[str, Any]], bool] = _todo,
) -> list[dict[str, Any]]:
    """The items still to review, the group with the newest activity first, oldest first within a group."""

    groups = {(row["library_id"], row["sha256"]): row["batch_id"] or row["run_id"] for row in rows}
    latest: dict[str, str] = {}
    for row in rows:
        group = groups[(row["library_id"], row["sha256"])]
        latest[group] = max(latest.get(group, ""), row["created_at"])
    todo = [item for item in items if todo_of(item)]
    todo.sort(key=lambda item: (item["created_at"], item["library_id"]))
    todo.sort(
        key=lambda item: (
            latest[groups[(item["library_id"], item["sha256"])]],
            groups[(item["library_id"], item["sha256"])],
        ),
        reverse=True,
    )
    return todo


def _described(row: sqlite3.Row) -> dict[str, Any]:
    """An item's display text: what the PC said about it (``info`` is ``None`` for items published without it)."""

    return {
        "display": json.loads(row["display"]),
        "batch": json.loads(row["batch"]) if row["batch_id"] else None,
        "info": json.loads(row["info"]) if row["info"] else None,
        # CLIP-REVIEW CR-3: a clip's place in its group of variants (``None`` for an item published without one).
        "clip_group": json.loads(row["clip_group"]) if row["clip_group"] else None,
    }


def _cached_bytes(db: sqlite3.Connection) -> int:
    """The size of the media the items still use, from their manifests (shared files counted once)."""

    return db.execute(
        "SELECT COALESCE(SUM(bytes), 0) FROM (SELECT MAX(item_media.bytes) AS bytes FROM item_media"
        " JOIN item USING (library_id, sha256) WHERE item.purged_at IS NULL GROUP BY digest)"
    ).fetchone()[0]


def _migrate(db: sqlite3.Connection) -> None:
    """Add what RG-140 needs to an outbox made before it; every earlier record was a decision."""

    columns = {row[1] for row in db.execute("PRAGMA table_info(outbox)")}
    if "kind" not in columns:
        db.execute("ALTER TABLE outbox ADD COLUMN kind TEXT NOT NULL DEFAULT 'decision'")
        # Owner decision 2026-11-26 (RG-140 Q4): queueing is on by default, including phones paired before it
        # existed, so they need no new pairing. Runs once: only a database without the kind column gets here.
        for device_id, scopes in db.execute("SELECT device_id, scopes FROM device").fetchall():
            granted = json.loads(scopes)
            if "review" in granted and "queue" not in granted:
                db.execute(
                    "UPDATE device SET scopes = ? WHERE device_id = ?",
                    (json.dumps([*granted, "queue"]), device_id),
                )
    if "created_at" not in columns:
        db.execute("ALTER TABLE outbox ADD COLUMN created_at TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS outbox_device_kind ON outbox (device_id, kind, seq)")
    # PHONE-UX-28: when the phone was last given its cookie; none yet means when it was paired.
    device_columns = {row[1] for row in db.execute("PRAGMA table_info(device)")}
    if "cookie_at" not in device_columns:
        db.execute("ALTER TABLE device ADD COLUMN cookie_at TEXT")
    # PHONE-UPDATE-TOGGLE: the seq of the last update grant change the PC sent (0: none; the pairing's scopes hold).
    if "grant_seq" not in device_columns:
        db.execute("ALTER TABLE device ADD COLUMN grant_seq INTEGER NOT NULL DEFAULT 0")
    # PHONE-QUEUE-TOGGLE-GATEWAY: the same for queue grant changes.
    if "queue_seq" not in device_columns:
        db.execute("ALTER TABLE device ADD COLUMN queue_seq INTEGER NOT NULL DEFAULT 0")
    item_columns = {row[1] for row in db.execute("PRAGMA table_info(item)")}
    # NAME-INFO: what "More info" shows; items published before it have none.
    if "info" not in item_columns:
        db.execute("ALTER TABLE item ADD COLUMN info TEXT")
    # The batch an item was queued in (N5), for grouping the inbox; items published before it have none.
    for column in ("batch_id", "batch"):
        if column not in item_columns:
            db.execute(f"ALTER TABLE item ADD COLUMN {column} TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS item_batch ON item (batch_id, created_at, library_id)")
    # PHONE-FAST: the image a desk job made an item from, or that it cannot be found.
    if "input_missing" not in item_columns:
        db.execute("ALTER TABLE item ADD COLUMN input_missing INTEGER")
    # REVIEW-LANES: the item's place in its job's stage group (the manifest's ``stage_group``) and its group key.
    for column in ("stage_group", "stage_group_id"):
        if column not in item_columns:
            db.execute(f"ALTER TABLE item ADD COLUMN {column} TEXT")
    # CLIP-REVIEW CR-3: a clip's place in its group of variants (the manifest's ``clip_group``) and its group key.
    for column in ("clip_group", "clip_group_id"):
        if column not in item_columns:
            db.execute(f"ALTER TABLE item ADD COLUMN {column} TEXT")
    db.execute(
        "CREATE INDEX IF NOT EXISTS item_clip_group ON item (clip_group_id, created_at, library_id)"
    )
    # PHONE-FAST: the original a rework result was made from, the item's review section and its desk input.
    for column in (
        "parent_library_id",
        "parent_sha256",
        "source",
        "input_library_id",
        "input_sha256",
    ):
        if column not in item_columns:
            db.execute(f"ALTER TABLE item ADD COLUMN {column} TEXT")
    # PHONE-PICK-ALL: the pickers read a page of the newest items without sorting the whole history.
    db.execute(
        "CREATE INDEX IF NOT EXISTS item_newest ON item (created_at, library_id, sha256)"
        " WHERE ready_at IS NOT NULL AND purged_at IS NULL"
    )
    # PHONE-UX-22: a section's review stream, and the queued reworks the lists count as reviewed.
    db.execute("CREATE INDEX IF NOT EXISTS item_source ON item (COALESCE(source, 'other'))")
    # Covers the section counts, so they read no item row and none of its display text.
    db.execute("DROP INDEX IF EXISTS item_ready")  # before the counts read the kind
    db.execute(
        "CREATE INDEX IF NOT EXISTS item_ready_kind ON item"
        " (stage_group_id, library_id, sha256, ready_at, latest_record_id, source, stage_group, purged_at, kind)"
        " WHERE ready_at IS NOT NULL AND purged_at IS NULL"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS outbox_action ON outbox (library_id, sha256)"
        " WHERE kind = 'action_request'"
    )


def _action_view(row: sqlite3.Row) -> dict[str, Any]:
    record = json.loads(row["record"])
    answer = json.loads(row["acknowledgement"]) if row["acknowledgement"] else {}
    request = record[record["kind"]]
    params = request["params"]
    control = request.get("control")
    target = record.get("target") or request.get("target", {}).get("item") or {}
    return {
        "record_id": record["record_id"],
        "kind": record["kind"],
        "library_id": target.get("library_id"),
        "sha256": target.get("sha256"),
        # A control is listed under its own name, so a phone labels both kinds the same way.
        "action": control or request["action"],
        **({"control": control, "target": request["target"], "params": params} if control else {}),
        "settings_version": params.get("settings_version"),
        "recipe": params.get("recipe"),
        "variants": params.get("variants"),
        "assist": params.get("assist"),
        "step": params["step"],
        "choice": params.get("choice"),
        "text": params.get("text"),
        "count": params.get("count"),
        "settings": params.get("settings"),
        "created_at": record["created_at"],
        "state": _action_state(row),
        "delivered": row["delivered_at"] is not None,
        "too_late": row["cancelled_at"] is not None and row["status"] in ("applied", "duplicate"),
        "reason_code": answer.get("reason_code") if row["status"] == "refused" else None,
        "receipt": answer.get("receipt"),
    }


def _admin_view(row: sqlite3.Row) -> dict[str, Any]:
    record = json.loads(row["record"])
    answer = json.loads(row["acknowledgement"]) if row["acknowledgement"] else {}
    return {
        "record_id": record["record_id"],
        "expected_sha": record["admin_request"]["expected_sha"],
        "created_at": record["created_at"],
        "state": _state(row["status"]),
        "reason_code": answer.get("reason_code") if row["status"] == "refused" else None,
        "update": (answer.get("receipt") or {}).get("update"),
    }


def _state(status: str) -> str:
    return "applied" if status == "duplicate" else status


def _action_state(row: sqlite3.Row) -> str:
    if row["status"] == "superseded" and row["cancelled_at"] is not None:
        return "cancelled"
    return _state(row["status"])


def _reworked(db: sqlite3.Connection) -> set[tuple[str, str]]:
    """Items with a queued rework (``listing.REWORKED``)."""

    return {(row["library_id"], row["sha256"]) for row in db.execute(listing.REWORKED)}


def _item_state(
    row: sqlite3.Row, reworked: set[tuple[str, str]]
) -> tuple[str, dict[str, Any] | None, str | None]:
    """``_outcome``, except that an undecided item sent for rework counts as reviewed."""

    state, decision, reason = _outcome(row)
    if state in ("undecided", "refused") and (row["library_id"], row["sha256"]) in reworked:
        return "rework", decision, None
    return state, decision, reason


def _outcome(row: sqlite3.Row) -> tuple[str, dict[str, Any] | None, str | None]:
    """``(state, decision, refusal reason)`` of an item joined with its latest record."""

    if row["record"] is None:
        return "undecided", None, None
    decision = json.loads(row["record"])["decision"]
    answer = json.loads(row["acknowledgement"]) if row["acknowledgement"] else {}
    reason = answer.get("reason_code") if row["status"] == "refused" else None
    return _state(row["status"]), {"tags": [], **decision}, reason
