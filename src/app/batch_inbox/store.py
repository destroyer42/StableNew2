"""The inbox folders and the one record per batch.

``incoming\\`` holds what writers hand over, ``state\\`` the batches taken (``<id>.batch.json`` plus its record
``<id>.state.json``), ``rejected\\`` refused files with ``<id>.reason.json``, and ``done\\`` finished batch files. A
record stays in ``state\\`` after its batch is done, so a re-sent file is still recognised.

The queue and its jobs stay the repository's. A record says only what was received and whether the batch is finished.
One caller at a time: the app's own inbox service (slice IG-3), which also marks a batch "needs your OK" or stalled.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from src.app.batch_inbox.reasons import BatchRejected, RejectReason
from src.app.batch_inbox.schema import BATCH_SUFFIX, MAX_FILE_BYTES, BatchFile
from src.app.batch_inbox.validator import check_batch_id, parse_batch_bytes
from src.utils.atomic_io import atomic_replace, atomic_write_json

STATE_SCHEMA = "stablenew.batch-inbox.state.v1"
REJECTED_SCHEMA = "stablenew.batch-inbox.rejected.v1"
STATUS_RECEIVED = "received"
STATUS_DONE = "done"
#: Planning raised warnings the batch did not accept (OD-5): nothing is admitted until the owner accepts them.
STATUS_NEEDS_OK = "needs_ok"
#: Planning failed after some of the batch's jobs were already queued: the rest waits for the owner (slice IG-3).
STATUS_STALLED = "stalled"
#: The owner cancelled the batch (IG-4): its waiting jobs were removed and no further intent is admitted.
STATUS_CANCELLED = "cancelled"
_RECORD_SUFFIX = ".state.json"
_REASON_SUFFIX = ".reason.json"
#: A claimed file whose name was not a batch id. Not a valid id itself, so its content can never match it.
UNNAMED = "_unnamed"
CLAIM_SUFFIX = ".claim"


def default_inbox_root() -> Path:
    """``%LOCALAPPDATA%\\StableNew\\batch-inbox``; per-user data, never the repository."""

    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute():
        raise OSError("Windows local application data is unavailable")
    return local / "StableNew" / "batch-inbox"


@dataclass(frozen=True)
class BatchRecord:
    batch_id: str
    digest: str
    status: str
    received_at: str
    label: str
    reason: str
    created_by: str
    intent_count: int
    #: Why the batch waits (``needs_ok``: the codes; ``stalled``: the failure). Empty otherwise.
    detail: str = ""
    #: Warning codes the owner accepted for this batch (OD-5), beside the file's own ``accepted_warnings``.
    approved_warnings: tuple[str, ...] = ()


def read_bounded(path: Path) -> bytes:
    """At most one byte past the limit, so an oversize file is seen without being loaded."""

    with path.open("rb") as stream:
        return stream.read(MAX_FILE_BYTES + 1)


class InboxStore:
    def __init__(
        self, root: str | os.PathLike[str], *, clock: Callable[[], datetime] | None = None
    ) -> None:
        self.root = Path(root)
        self.incoming = self.root / "incoming"
        self.state = self.root / "state"
        self.rejected = self.root / "rejected"
        self.done = self.root / "done"
        self._clock = clock or (lambda: datetime.now(UTC))

    def ensure(self) -> None:
        for folder in (self.incoming, self.state, self.rejected, self.done):
            folder.mkdir(parents=True, exist_ok=True)

    def _now(self) -> str:
        return self._clock().isoformat(timespec="seconds")

    # -- records ---------------------------------------------------------------------------------

    def _record_path(self, batch_id: str) -> Path:
        return self.state / f"{check_batch_id(batch_id)}{_RECORD_SUFFIX}"

    def batch_path(self, batch_id: str) -> Path:
        return self.state / f"{check_batch_id(batch_id)}{BATCH_SUFFIX}"

    def done_path(self, batch_id: str) -> Path:
        return self.done / f"{check_batch_id(batch_id)}{BATCH_SUFFIX}"

    def record(self, batch_id: str) -> BatchRecord | None:
        """``None`` when the batch is unknown; ``BatchRejected`` when its record cannot be trusted."""

        path = self._record_path(batch_id)
        try:
            data = read_bounded(path)
        except FileNotFoundError:
            return None
        try:
            payload = json.loads(data.decode("utf-8"))
            if payload.pop("schema") != STATE_SCHEMA or payload["batch_id"] != batch_id:
                raise ValueError("not this batch's record")
            payload["approved_warnings"] = tuple(
                str(code) for code in payload.get("approved_warnings") or ()
            )
            return BatchRecord(**payload)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise BatchRejected(
                RejectReason.STATE_RECORD_UNREADABLE, f"the record of {batch_id} is unreadable"
            ) from exc

    def records(self) -> tuple[list[BatchRecord], list[str]]:
        """Every readable record, oldest first, and the ids whose records are unreadable."""

        found: list[BatchRecord] = []
        unreadable: list[str] = []
        for path in self.state.glob(f"*{_RECORD_SUFFIX}"):
            batch_id = path.name[: -len(_RECORD_SUFFIX)]
            try:
                record = self.record(batch_id)
            except BatchRejected:
                unreadable.append(batch_id)
                continue
            if record is not None:
                found.append(record)
        return sorted(found, key=lambda item: (item.received_at, item.batch_id)), sorted(unreadable)

    def _write_record(self, record: BatchRecord) -> None:
        atomic_write_json(
            self._record_path(record.batch_id),
            {"schema": STATE_SCHEMA, **asdict(record)},
            indent=2,
        )

    # -- moves -----------------------------------------------------------------------------------

    def accept(self, batch: BatchFile, claimed: Path) -> BatchRecord:
        """Record first, then name the file: a crash between leaves a claim that the next scan puts in place."""

        record = BatchRecord(
            batch_id=batch.batch_id,
            digest=batch.digest,
            status=STATUS_RECEIVED,
            received_at=self._now(),
            label=batch.label,
            reason=batch.reason,
            created_by=batch.created_by,
            intent_count=len(batch.intents),
        )
        self._write_record(record)
        atomic_replace(claimed, self.batch_path(batch.batch_id))
        return record

    def settle_duplicate(self, record: BatchRecord, claimed: Path) -> None:
        """The same batch again: drop the copy, unless it is the only one left."""

        kept = self.batch_path(record.batch_id)
        if kept.exists() or self.done_path(record.batch_id).exists():
            claimed.unlink()
        else:
            atomic_replace(claimed, kept)

    def reject(
        self,
        source: Path,
        name: str,
        rejection: BatchRejected,
    ) -> Path:
        """Move ``source`` to ``rejected\\`` with its reason. Earlier rejections of the same id are kept."""

        self.rejected.mkdir(parents=True, exist_ok=True)
        stem = name
        if any(
            os.path.lexists(self.rejected / f"{stem}{suffix}")
            for suffix in (BATCH_SUFFIX, _REASON_SUFFIX)
        ):
            stem = f"{name}~{uuid.uuid4().hex[:8]}"  # "~" is in no batch id
        atomic_write_json(
            self.rejected / f"{stem}{_REASON_SUFFIX}",
            {
                "schema": REJECTED_SCHEMA,
                "batch_id": "" if name == UNNAMED else name,
                "reason": rejection.reason.value,
                "detail": rejection.detail,
                "intent_index": rejection.intent_index,
                "rejected_at": self._now(),
            },
            indent=2,
        )
        target = self.rejected / f"{stem}{BATCH_SUFFIX}"
        atomic_replace(source, target)
        return target

    def reject_accepted(self, batch_id: str, rejection: BatchRejected) -> None:
        """Refuse a batch already taken (planning found ``model_missing``): the writer may fix it and send it again."""

        source = self.batch_path(batch_id)
        if source.exists():
            self.reject(source, batch_id, rejection)
        self._record_path(batch_id).unlink(missing_ok=True)

    def mark_done(self, batch_id: str) -> BatchRecord:
        record = self.record(batch_id)
        if record is None:
            raise KeyError(batch_id)
        finished = replace(record, status=STATUS_DONE)
        self._write_record(finished)
        source = self.batch_path(batch_id)
        if source.exists():
            self.done.mkdir(parents=True, exist_ok=True)
            atomic_replace(source, self.done_path(batch_id))
        return finished

    def _update(self, batch_id: str, **changes: object) -> BatchRecord:
        record = self.record(batch_id)
        if record is None:
            raise KeyError(batch_id)
        updated = replace(record, **changes)  # type: ignore[arg-type]
        self._write_record(updated)
        return updated

    def needs_ok(self, batch_id: str, codes: Iterable[str]) -> BatchRecord:
        """Hold the batch until the owner accepts ``codes``; nothing of it is admitted meanwhile."""

        return self._update(batch_id, status=STATUS_NEEDS_OK, detail=", ".join(sorted(set(codes))))

    def approve_warnings(self, batch_id: str, codes: Iterable[str]) -> BatchRecord:
        """The owner accepted ``codes`` for this batch: it is received again and planned with them allowed."""

        record = self.record(batch_id)
        if record is None:
            raise KeyError(batch_id)
        approved = tuple(sorted({*record.approved_warnings, *codes}))
        return self._update(batch_id, status=STATUS_RECEIVED, detail="", approved_warnings=approved)

    def cancel(self, batch_id: str) -> BatchRecord:
        """The owner cancelled the batch: nothing more is admitted. The record stays so the Queue panel can show it."""

        return self._update(batch_id, status=STATUS_CANCELLED, detail="cancelled")

    def stall(self, batch_id: str, detail: str) -> BatchRecord:
        """Stop admitting a batch whose jobs are partly queued; those jobs run, the rest waits for the owner."""

        return self._update(batch_id, status=STATUS_STALLED, detail=detail)

    def load_batch(
        self, batch_id: str, *, source_roots: Iterable[str | os.PathLike[str]]
    ) -> BatchFile:
        """Re-read a received batch, checking it again and that it is still the file that was recorded."""

        record = self.record(batch_id)
        if record is None:
            raise KeyError(batch_id)
        batch = parse_batch_bytes(
            read_bounded(self.batch_path(batch_id)), source_roots=source_roots
        )
        if batch.batch_id != batch_id or batch.digest != record.digest:
            raise BatchRejected(
                RejectReason.BATCH_CONFLICT, f"the stored file of {batch_id} has changed"
            )
        return batch
