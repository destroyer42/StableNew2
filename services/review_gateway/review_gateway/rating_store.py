"""Rating tasks, the phone's answers and the submissions owed to the PC (RG-170).

A second projection and outbox beside the review one, with the same rules (RG-100 invariants 2 and 4): the PC publishes
a task and its media; the phone saves answers per item and submits them once; the submission stays pending until the PC
applies or refuses it. Nothing here knows which arm a clip came from. Rating media has its own directory, so review
retention never sees it and rating retention never touches review media.
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import deferred, movement_setup
from .contract import SCHEMA_VERSION
from .errors import GatewayError
from .media import MediaStore, MediaWriter
from .store import KEEP_AFTER_ANSWER, STALE_FILE_S, Store, stamp

WITHDRAWN_WINDOW = timedelta(hours=48)
#: A technical bound on the tasks listed at once, not a quota: far above a person's backlog.
MAXIMUM_TASKS = 200
SUBMISSION_PAGE = 20
#: TO-RATE-HISTORY: rows of one page of the phone's History, and how long a finished set stays under "Done".
HISTORY_PAGE = 30
DONE_SHOWN = timedelta(days=4)
_SCORES = frozenset("12345")
#: RG-RANK: the per-picture criteria of a ranking, and the values each may take (the PC's ``CLIP_CRITERIA``).
_CLIP_VALUES = {
    "reject": frozenset({"bad", "blocked"}),
    "anatomy": frozenset({"yes"}),
    "adherence": frozenset({"met", "partly", "missed"}),
}
#: Pictures per item: a ranking holds a screenful, every other kind the six it always had.
_MOST_CLIPS = {"ranking": 12}
_DEFAULT_MOST_CLIPS = 6
_MOST_OPTIONS = 8
#: LEARN-PHONE-PROBE: ``form: probe``, a choice sitting reviewing a compatibility probe: ``(pictures, options)``.
_PROBE_LIMITS = (16, 9)
_IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9_-]{16,128}")

_TABLES = """
CREATE TABLE IF NOT EXISTS rating_task (
    task_id TEXT PRIMARY KEY, manifest TEXT NOT NULL, shape TEXT NOT NULL,
    state TEXT NOT NULL, ready_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rating_media (
    task_id TEXT NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL, content_type TEXT NOT NULL,
    PRIMARY KEY (task_id, sha256)
);
CREATE INDEX IF NOT EXISTS rating_media_digest ON rating_media (sha256);
CREATE TABLE IF NOT EXISTS rating_answer (
    task_id TEXT NOT NULL, item_id TEXT NOT NULL, clip_id TEXT NOT NULL,
    answer_values TEXT NOT NULL, notes TEXT NOT NULL, device_id TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (task_id, item_id, clip_id)
);
CREATE TABLE IF NOT EXISTS rating_submission (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, submission_id TEXT NOT NULL UNIQUE, task_id TEXT NOT NULL,
    device_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, answers TEXT NOT NULL, created_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','applied','refused')),
    answered_at TEXT, acknowledgement TEXT,
    UNIQUE (device_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS rating_submission_task ON rating_submission (task_id, seq);
CREATE TABLE IF NOT EXISTS rating_archived (task_id TEXT PRIMARY KEY, archived_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rating_history (
    task_id TEXT PRIMARY KEY, sent_at TEXT NOT NULL, words TEXT NOT NULL, history_row TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS rating_history_sent ON rating_history (sent_at DESC, task_id);
"""


def _shape(manifest: dict[str, Any]) -> str:
    """What the saved answers depend on: a task id may be re-titled or re-encoded, never reshaped."""

    return json.dumps(
        [
            manifest["kind"],
            [
                [c["criterion_id"], c["type"], [o["value"] for o in c.get("options", [])]]
                # A per-picture criterion is part of the shape; an older task has none, so its shape is as it was.
                + (["clip"] if c.get("scope") == "clip" else [])
                for c in manifest["criteria"]
            ],
            [
                [item["item_id"], [clip["clip_id"] for clip in item.get("clips", [])]]
                + (["checklist"] if item.get("checklist") else [])
                for item in manifest["items"]
            ],
        ]
    )


def _media_of(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    entries = []
    for item in manifest["items"]:
        entries.extend(item[name] for name in ("reference", "reference_thumb") if name in item)
        for clip in item.get("clips", []):
            entries.extend(clip[name] for name in ("media", "thumb") if name in clip)
    return entries


def _clip_scoped(manifest: dict[str, Any]) -> bool:
    """A ranking whose pictures are also answered one by one (RG-RANK)."""

    return manifest["kind"] == "ranking" and any(
        c.get("scope") == "clip" for c in manifest["criteria"]
    )


def _check_manifest(manifest: dict[str, Any]) -> None:
    """The rules the schema cannot state: unique ids and a clip count that suits the kind."""

    kind = manifest["kind"]
    criteria = [c["criterion_id"] for c in manifest["criteria"]]
    items = [item["item_id"] for item in manifest["items"]]
    if len(set(criteria)) != len(criteria) or len(set(items)) != len(items):
        raise GatewayError(422, "duplicate_id")
    scoped = _clip_scoped(manifest)
    form = manifest.get("form")
    probe = form == "probe"
    if form is not None and kind != "choice":
        raise GatewayError(422, "invalid_criterion")
    most_clips, most_options = (
        _PROBE_LIMITS if probe else (_MOST_CLIPS.get(kind, _DEFAULT_MOST_CLIPS), _MOST_OPTIONS)
    )
    for item in manifest["items"]:
        clips = [clip["clip_id"] for clip in item.get("clips", [])]
        if len(set(clips)) != len(clips):
            raise GatewayError(422, "duplicate_id")
        wanted = {"pairs": len(clips) == 2, "scores": len(clips) >= 1, "ranking": len(clips) >= 2}
        if not wanted.get(kind, True) or len(clips) > most_clips:
            raise GatewayError(422, "invalid_clips")
        if "none" in clips and scoped:
            raise GatewayError(
                422, "invalid_clips"
            )  # ``none`` is how an order with no picture left is written
        if item.get("checklist") and not (
            scoped and "adherence" in criteria and len(item["checklist"]) <= 6
        ):
            raise GatewayError(422, "invalid_criterion")
    if form == movement_setup.FORM and (
        len(manifest["criteria"]) != 1
        or any(not item.get("reference") or item.get("clips") for item in manifest["items"])
    ):
        raise GatewayError(422, "invalid_criterion")  # one question a picture, and no clips
    if kind != "scores" and (
        manifest.get("partial") or any(item.get("rated") for item in manifest["items"])
    ):
        raise GatewayError(422, "invalid_criterion")
    types = {"pairs": "choice", "ranking": "rank"}
    for criterion in manifest["criteria"]:
        kind_of = criterion["type"]
        if kind_of == "enum" and "options" not in criterion:
            raise GatewayError(422, "invalid_criterion")
        if len(criterion.get("options", ())) > most_options:
            raise GatewayError(422, "invalid_criterion")
        if criterion.get("scope") == "clip":
            allowed = _CLIP_VALUES.get(criterion["criterion_id"])
            values = {o["value"] for o in criterion.get("options", [])}
            if kind != "ranking" or kind_of != "enum" or criterion["required"] or not allowed:
                raise GatewayError(422, "invalid_criterion")
            if not values or not values <= allowed:
                raise GatewayError(422, "invalid_criterion")
            continue
        if kind_of == "enum" and len(criterion["options"]) < 2:
            raise GatewayError(
                422, "invalid_criterion"
            )  # only a per-picture criterion may offer one value
        if kind in types and kind_of != types[kind]:
            raise GatewayError(422, "invalid_criterion")
        if kind == "scores" and kind_of not in ("score", "enum"):
            raise GatewayError(422, "invalid_criterion")
        if kind == "choice" and kind_of != ("setup" if form == "setup" else "enum"):
            raise GatewayError(422, "invalid_criterion")
    if scoped:
        item_level = [c for c in manifest["criteria"] if c.get("scope") != "clip"]
        if [c["criterion_id"] for c in item_level] != ["rank"] or not item_level[0]["required"]:
            raise GatewayError(422, "invalid_criterion")


def _kept_order(value: str, kept: list[str]) -> bool:
    """The item's order is exactly the pictures not rejected, best first: ``none`` for none, an id for one."""

    if not kept:
        return value == "none"
    return sorted(value.split(">")) == sorted(kept)


def _valid_value(
    criterion: dict[str, Any], value: Any, clips: list[str], *, scoped: bool = False
) -> bool:
    if not isinstance(value, str):
        return False
    kind = criterion["type"]
    if kind == "score":
        return value in _SCORES
    if kind == "enum":
        return value in {option["value"] for option in criterion["options"]}
    if kind == "choice":
        return value == "tie" or value in clips
    if scoped:
        # A clip-scoped order leaves rejected pictures out, so it is only checked for shape here (each picture at most
        # once, best first); that it is exactly the kept ones is checked when the answers are submitted.
        parts = value.split(">")
        return value == "none" or (len(set(parts)) == len(parts) and set(parts) <= set(clips))
    # rank: every clip exactly once, best first, ">" between places and "=" within one.
    return value == "tie" or sorted(re.split(r"[>=]", value)) == sorted(clips)


def _check_setup_count(given: dict[tuple[str, str], dict[str, Any]]) -> None:
    """MOVE-B2: a pilot takes a set number of setups over all its pictures."""

    count = sum(
        movement_setup.check_answer(v) for values in given.values() for v in values.values()
    )
    low, high = movement_setup.MIN_SETUPS, movement_setup.MAX_SETUPS
    if not low <= count <= high:
        reason = f"choose {low} to {high} setups; you have {count}"
        raise GatewayError(422, "setup_count", reason)


def _units(manifest: dict[str, Any]) -> list[tuple[str, str]]:
    """What is answered: each clip of a score sheet, otherwise each item; a clip-scoped ranking also each clip."""

    if manifest["kind"] == "scores":
        return [
            (item["item_id"], clip["clip_id"])
            for item in manifest["items"]
            for clip in item["clips"]
        ]
    found = [(item["item_id"], "") for item in manifest["items"]]
    if _clip_scoped(manifest):
        found += [
            (item["item_id"], clip["clip_id"])
            for item in manifest["items"]
            for clip in item["clips"]
        ]
    return found


def _item_done(item: dict[str, Any], given: dict[tuple[str, str], dict[str, Any]]) -> bool:
    """A clip-scoped item is whole: its order is the pictures not rejected, and every one of those that has a
    checklist to meet has its mark (a rejected one has none)."""

    item_id = item["item_id"]
    rank = given.get((item_id, ""), {}).get("rank")
    clips = [clip["clip_id"] for clip in item["clips"]]
    rejected = {c for c in clips if given.get((item_id, c), {}).get("reject")}
    if not isinstance(rank, str) or not _kept_order(rank, [c for c in clips if c not in rejected]):
        return False
    for clip in clips:
        marked = "adherence" in given.get((item_id, clip), {})
        if clip in rejected and marked:
            return False
        if clip not in rejected and item.get("checklist") and not marked:
            return False
    return True


def _progress(
    manifest: dict[str, Any], given: dict[tuple[str, str], dict[str, Any]]
) -> tuple[int, int]:
    """``(answered, total)``: units with every required answer, or the whole items of a clip-scoped ranking."""

    if _clip_scoped(manifest):
        return sum(_item_done(item, given) for item in manifest["items"]), len(manifest["items"])
    required = [c["criterion_id"] for c in manifest["criteria"] if c["required"]]
    units = _units(manifest)
    on_pc = {item["item_id"] for item in manifest["items"] if item.get("rated")}
    answered = sum(
        unit[0] in on_pc or all(criterion in given.get(unit, {}) for criterion in required)
        for unit in units
    )
    return answered, len(units)


class RatingStore:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.contract = store.contract
        self.media = MediaStore(store.media.blobs.parent / "rating")
        with store.connection() as db:
            db.executescript(_TABLES)

    def _now(self) -> str:
        return stamp(self.store.clock())

    # --- publishing (sync side) ---------------------------------------------------------------------------------

    def publish(self, manifest: dict[str, Any]) -> tuple[str, list[str]]:
        """Store a validated task. Returns ``(status, digests still to upload)``."""

        _check_manifest(manifest)
        task_id, shape, now = manifest["task_id"], _shape(manifest), self._now()
        with self.store.write() as db:
            listed = "SELECT shape, state, ready_at FROM rating_task WHERE task_id = ?"
            row = db.execute(listed, (task_id,)).fetchone()
            if row is not None and row["shape"] != shape:
                used = db.execute(
                    "SELECT 1 FROM rating_answer WHERE task_id = ? UNION ALL"
                    " SELECT 1 FROM rating_submission WHERE task_id = ? LIMIT 1",
                    (task_id, task_id),
                ).fetchone()
                if used is not None:
                    raise GatewayError(409, "task_conflict")
            db.execute(
                "INSERT INTO rating_task (task_id, manifest, shape, state, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (task_id) DO UPDATE SET"
                " manifest = excluded.manifest, shape = excluded.shape,"
                " updated_at = CASE WHEN state = excluded.state THEN updated_at"
                " ELSE excluded.updated_at END, state = excluded.state",
                (task_id, json.dumps(manifest), shape, manifest["state"], now, now),
            )
            db.execute("DELETE FROM rating_media WHERE task_id = ?", (task_id,))
            missing: list[str] = []
            for entry in _media_of(manifest):
                digest, size = entry["sha256"], int(entry["bytes"])
                db.execute(
                    "INSERT OR IGNORE INTO rating_media VALUES (?, ?, ?, ?)",
                    (task_id, digest, size, entry["content_type"]),
                )
                stored = self.media.size(digest)
                if stored is None:
                    if digest not in missing:
                        missing.append(digest)
                elif stored != size:
                    raise GatewayError(422, "size_mismatch")
            if manifest["state"] != "open":
                missing = []  # a finished or withdrawn task asks for no bytes
            if not missing:
                db.execute(
                    "UPDATE rating_task SET ready_at = COALESCE(ready_at, ?) WHERE task_id = ?",
                    (now, task_id),
                )
            current = db.execute(listed, (task_id,)).fetchone()
        if current["ready_at"] is not None and (row is None or tuple(row) != tuple(current)):
            self.store.events.raised("lists")  # PHONE-UX-20: Home shows the open tasks
        return ("incomplete" if missing else "ready"), missing

    def upload(self, digest: str) -> MediaWriter | None:
        """A writer for a declared digest, or ``None`` when it is already stored."""

        with self.store.connection() as db:
            row = db.execute(
                "SELECT bytes FROM rating_media WHERE sha256 = ? LIMIT 1", (digest,)
            ).fetchone()
        if row is None:
            raise GatewayError(409, "unknown_media")
        if self.media.size(digest) is not None:
            return None
        return self.media.writer(digest, row["bytes"])

    def pending_submissions(self) -> dict[str, Any]:
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT * FROM rating_submission WHERE status = 'pending' ORDER BY seq LIMIT ?",
                (SUBMISSION_PAGE,),
            ).fetchall()
            total = db.execute(
                "SELECT count(*) FROM rating_submission WHERE status = 'pending'"
            ).fetchone()[0]
        return {
            "schema_version": SCHEMA_VERSION,
            "type": "rating_submission_page",
            "submissions": [
                {
                    "submission_id": row["submission_id"],
                    "task_id": row["task_id"],
                    "device_id": row["device_id"],
                    "created_at": row["created_at"],
                    "answers": json.loads(row["answers"]),
                }
                for row in rows
            ],
            "pending_total": total,  # RATING-LOOP-2: a page holds at most SUBMISSION_PAGE of them
        }

    def acknowledge(self, acknowledgement: dict[str, Any]) -> str:
        submission_id = acknowledgement["submission_id"].lower()
        with self.store.write() as db:
            row = db.execute(
                "SELECT status FROM rating_submission WHERE submission_id = ?", (submission_id,)
            ).fetchone()
            if row is None:
                raise GatewayError(404, "unknown_record")
            if row["status"] != "pending":
                return "already_acknowledged"
            db.execute(
                "UPDATE rating_submission SET status = ?, answered_at = ?, acknowledgement = ?"
                " WHERE submission_id = ?",
                (
                    acknowledgement["outcome"],
                    self._now(),
                    json.dumps(acknowledgement),
                    submission_id,
                ),
            )
        self.store.events.raised("lists")  # an open To Rate list and Home are read again
        return "recorded"

    # --- the phone's view ---------------------------------------------------------------------------------------

    def _latest(self, db: sqlite3.Connection, task_id: str) -> sqlite3.Row | None:
        return db.execute(
            "SELECT * FROM rating_submission WHERE task_id = ? ORDER BY seq DESC LIMIT 1",
            (task_id,),
        ).fetchone()

    def _answers(self, db: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
        rows = db.execute(
            "SELECT * FROM rating_answer WHERE task_id = ? ORDER BY item_id, clip_id", (task_id,)
        ).fetchall()
        return [
            {
                "item_id": row["item_id"],
                "clip_id": row["clip_id"],
                "values": json.loads(row["answer_values"]),
                "notes": row["notes"],
            }
            for row in rows
        ]

    def _summary(self, db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        manifest = json.loads(row["manifest"])
        answers = self._answers(db, row["task_id"])
        given = {(a["item_id"], a["clip_id"]): a["values"] for a in answers}
        answered, total = _progress(manifest, given)
        latest = self._latest(db, row["task_id"])
        status = latest["status"] if latest is not None else None
        if row["state"] == "done" or status == "applied":
            state = "done"
        elif status == "pending":
            state = "submitted"
        elif status == "refused":
            state = "refused"
        else:
            state = "partly" if answers else "open"
        summary = {
            "task_id": row["task_id"],
            "title": manifest["title"],
            "kind": manifest["kind"],
            "state": state,
            # RATING-LOOP-2: only the PC's own "applied" says it has this phone's ratings. ``done`` alone does not (the
            # set may have been rated on the PC), nor does a submission the PC read but could not write.
            "received": status == "applied",
            "answered": answered,
            "total": total,
            "created_at": manifest["created_at"],
        }
        if state == "done":
            finished = latest["answered_at"] if status == "applied" else row["updated_at"]
            age = self.store.clock() - datetime.fromisoformat(finished)
            summary["recent"] = age < DONE_SHOWN
        if "note" in manifest:
            summary["note"] = manifest["note"]
        if latest is not None and latest["acknowledgement"]:
            answer = json.loads(latest["acknowledgement"])
            if state == "refused":
                summary["reason_code"] = answer.get("reason_code")
            if "reveal" in answer:
                summary["reveal"] = answer["reveal"]
        return summary

    def _visible(self, db: sqlite3.Connection, task_id: str) -> sqlite3.Row:
        row = db.execute(
            "SELECT * FROM rating_task WHERE task_id = ? AND ready_at IS NOT NULL"
            " AND state <> 'withdrawn'",
            (task_id,),
        ).fetchone()
        if row is None:
            raise GatewayError(404, "not_found")
        return row

    def tasks(self) -> dict[str, Any]:
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT * FROM rating_task WHERE ready_at IS NOT NULL AND state <> 'withdrawn'"
                # Finished sets last, so that they never push an open one off the list.
                " ORDER BY state = 'done' OR EXISTS (SELECT 1 FROM rating_submission AS sent"
                " WHERE sent.task_id = rating_task.task_id AND sent.status = 'applied'),"
                " created_at DESC, task_id LIMIT ?",
                (MAXIMUM_TASKS,),
            ).fetchall()
            archived = {row["task_id"] for row in db.execute("SELECT task_id FROM rating_archived")}
            tasks = [self._summary(db, row) for row in rows]
            outlook = deferred.rating_outlook(db, self.store.clock())
        # Only a finished set can be put away: one that was opened again is on the list whatever was asked before.
        tasks = [t for t in tasks if t["state"] != "done" or t["task_id"] not in archived]
        for task in tasks:
            task.pop("reveal", None)  # shown inside the task only
        waiting = sum(task["state"] in ("open", "partly", "refused") for task in tasks)
        found = {"tasks": tasks, "waiting": waiting}
        return {**found, "outlook": outlook} if outlook else found

    def archive(self, task_id: str, archived: bool) -> None:
        """TO-RATE-HISTORY: take a finished set off the phone's list, or put it back. History keeps it either way."""

        with self.store.write() as db:
            row = self._visible(db, task_id)
            if archived and self._summary(db, row)["state"] != "done":
                raise GatewayError(409, "not_finished")
            if archived:
                db.execute(
                    "INSERT OR IGNORE INTO rating_archived VALUES (?, ?)", (task_id, self._now())
                )
            else:
                db.execute("DELETE FROM rating_archived WHERE task_id = ?", (task_id,))
        self.store.events.raised("lists")

    def add_history(self, rows: list[dict[str, Any]]) -> int:
        """Keep the PC's rows; ``retention`` never touches them. Returns how many are held."""

        with self.store.write() as db:
            db.executemany(
                "INSERT INTO rating_history VALUES (?, ?, ?, ?) ON CONFLICT (task_id) DO UPDATE SET"
                " sent_at = excluded.sent_at, words = excluded.words, history_row = excluded.history_row",
                [
                    (
                        row["task_id"],
                        row["sent_at"],
                        f"{row['title']} {row['task_id']} {row['outcome']}".casefold(),
                        json.dumps(row),
                    )
                    for row in rows
                ],
            )
            return db.execute("SELECT count(*) FROM rating_history").fetchone()[0]

    def history(self, words: str, offset: int) -> dict[str, Any]:
        """One page, newest first, of the sets whose title, id or outcome holds every word."""

        wanted = words.casefold().split()
        where = " AND ".join(["instr(words, ?) > 0"] * len(wanted)) or "1"
        with self.store.connection() as db:
            total = db.execute(
                f"SELECT count(*) FROM rating_history WHERE {where}", wanted
            ).fetchone()[0]
            found = db.execute(
                f"SELECT history_row FROM rating_history WHERE {where}"
                " ORDER BY sent_at DESC, task_id LIMIT ? OFFSET ?",
                (*wanted, HISTORY_PAGE, offset),
            ).fetchall()
        return {"rows": [json.loads(row["history_row"]) for row in found], "total": total}

    def set_outlook(self, body: dict[str, Any]) -> None:
        kept = {k: v for k, v in body.items() if k not in ("schema_version", "type")}
        with self.store.write() as db:
            deferred.set_rating_outlook(db, kept, stamp(self.store.clock()))

    def task(self, task_id: str) -> dict[str, Any]:
        with self.store.connection() as db:
            row = self._visible(db, task_id)
            manifest = json.loads(row["manifest"])
            shown = {
                **self._summary(db, row),
                "instructions": manifest.get("instructions", ""),
                "criteria": manifest["criteria"],
                "items": manifest["items"],
                "answers": self._answers(db, task_id),
                **{name: manifest[name] for name in ("form", "partial") if name in manifest},
            }
        return shown

    def _editable(self, db: sqlite3.Connection, task_id: str) -> dict[str, Any]:
        row = self._visible(db, task_id)
        latest = self._latest(db, task_id)
        if row["state"] != "open" or (latest is not None and latest["status"] != "refused"):
            raise GatewayError(409, "already_submitted")
        return json.loads(row["manifest"])

    def _require_device(self, db: sqlite3.Connection, device_id: str) -> None:
        # Checked inside the write: the body may have arrived after a revocation (S11).
        if (
            db.execute(
                "SELECT 1 FROM device WHERE device_id = ? AND revoked_at IS NULL", (device_id,)
            ).fetchone()
            is None
        ):
            raise GatewayError(401, "not_enrolled")

    def save_answer(self, device_id: str, task_id: str, answer: dict[str, Any]) -> None:
        """Replace one item's (or one clip's) answers; an empty answer clears it."""

        item_id, clip_id = answer["item_id"], answer["clip_id"]
        values, notes = answer["values"], answer.get("notes", "")
        with self.store.write() as db:
            self._require_device(db, device_id)
            manifest = self._editable(db, task_id)
            item = next((i for i in manifest["items"] if i["item_id"] == item_id), None)
            if item is None or (item_id, clip_id) not in _units(manifest):
                raise GatewayError(422, "invalid_answer")
            clips = [clip["clip_id"] for clip in item.get("clips", [])]
            criteria = {c["criterion_id"]: c for c in manifest["criteria"]}
            scoped = _clip_scoped(manifest)
            for name, value in values.items():
                criterion = criteria.get(name)
                # A clip-scoped ranking asks its per-picture criteria of a picture and its order of the item.
                if criterion is None or (
                    scoped and (criterion.get("scope") == "clip") != bool(clip_id)
                ):
                    raise GatewayError(422, "invalid_answer")
                if criterion["type"] == movement_setup.FORM:
                    try:
                        movement_setup.check_answer(value)
                    except movement_setup.SetupError as error:
                        raise GatewayError(422, "invalid_setup", str(error)) from None
                elif not _valid_value(criterion, value, clips, scoped=scoped):
                    raise GatewayError(422, "invalid_answer")
            if not values and not notes:
                db.execute(
                    "DELETE FROM rating_answer WHERE task_id = ? AND item_id = ? AND clip_id = ?",
                    (task_id, item_id, clip_id),
                )
                return
            db.execute(
                "INSERT INTO rating_answer VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (task_id, item_id, clip_id) DO UPDATE SET"
                " answer_values = excluded.answer_values, notes = excluded.notes,"
                " device_id = excluded.device_id, updated_at = excluded.updated_at",
                (task_id, item_id, clip_id, json.dumps(values), notes, device_id, self._now()),
            )

    def submit(self, device_id: str, task_id: str, idempotency_key: str) -> tuple[str, str]:
        """Freeze the answers into one request for the PC. Returns ``(submission_id, state)``."""

        if not _IDEMPOTENCY_KEY.fullmatch(idempotency_key):
            raise GatewayError(422, "invalid_record")
        with self.store.write() as db:
            self._require_device(db, device_id)
            previous = db.execute(
                "SELECT submission_id, task_id, status FROM rating_submission"
                " WHERE device_id = ? AND idempotency_key = ?",
                (device_id, idempotency_key),
            ).fetchone()
            if previous is not None:
                if previous["task_id"] != task_id:
                    raise GatewayError(409, "idempotency_conflict")
                state = "submitted" if previous["status"] == "pending" else previous["status"]
                return previous["submission_id"], state
            manifest = self._editable(db, task_id)
            answers = self._answers(db, task_id)
            given = {(a["item_id"], a["clip_id"]): a["values"] for a in answers}
            answered, total = _progress(manifest, given)
            enough = answered == total
            if manifest.get(
                "partial"
            ):  # LEARNING-DAILY-TEN: one whole answer from the phone will do
                needed = [c["criterion_id"] for c in manifest["criteria"] if c["required"]]
                enough = any(all(name in values for name in needed) for values in given.values())
            if not answers or not enough:
                raise GatewayError(422, "incomplete")
            if manifest.get("form") == movement_setup.FORM:
                _check_setup_count(given)
            submission_id = str(uuid.uuid4())
            record = {
                "submission_id": submission_id,
                "task_id": task_id,
                "device_id": device_id,
                "created_at": self._now(),
                "answers": answers,
            }
            self.contract.validate("rating_submission", record)
            db.execute(
                "INSERT INTO rating_submission (submission_id, task_id, device_id,"
                " idempotency_key, answers, created_at, status)"
                " VALUES (?, ?, ?, ?, ?, ?, 'pending')",
                (
                    submission_id,
                    task_id,
                    device_id,
                    idempotency_key,
                    json.dumps(answers),
                    record["created_at"],
                ),
            )
        return submission_id, "submitted"

    def media_file(self, task_id: str, digest: str) -> tuple[Path, str]:
        with self.store.connection() as db:
            self._visible(db, task_id)
            row = db.execute(
                "SELECT content_type FROM rating_media WHERE task_id = ? AND sha256 = ?",
                (task_id, digest),
            ).fetchone()
        if row is None or self.media.size(digest) is None:
            raise GatewayError(404, "not_found")
        return self.media.path(digest), row["content_type"]

    # --- retention (D4's windows) -------------------------------------------------------------------------------

    def retention(self) -> dict[str, int]:
        """Drop tasks finished 14 days ago or withdrawn 48 hours ago. A task owed to the PC always stays."""

        now: datetime = self.store.clock()
        with self.store.write() as db:
            expired = []
            for row in db.execute("SELECT task_id, state, updated_at FROM rating_task").fetchall():
                latest = self._latest(db, row["task_id"])
                if latest is not None and latest["status"] == "pending":
                    continue
                if row["state"] == "withdrawn":
                    since, window = row["updated_at"], WITHDRAWN_WINDOW
                elif latest is not None and latest["status"] == "applied":
                    since, window = latest["answered_at"], KEEP_AFTER_ANSWER
                elif row["state"] == "done":
                    since, window = row["updated_at"], KEEP_AFTER_ANSWER
                else:
                    continue
                if now - datetime.fromisoformat(since) >= window:
                    expired.append((row["task_id"],))
            for table in (
                "rating_task",
                "rating_media",
                "rating_answer",
                "rating_submission",
                "rating_archived",
            ):
                db.executemany(f"DELETE FROM {table} WHERE task_id = ?", expired)
            referenced = {row["sha256"] for row in db.execute("SELECT sha256 FROM rating_media")}
            # Under the write lock, so no publish can count on a file while it is being removed.
            removed = self.media.sweep(referenced, STALE_FILE_S, now.timestamp())
        return {"rating_tasks_purged": len(expired), "rating_files_removed": removed}
