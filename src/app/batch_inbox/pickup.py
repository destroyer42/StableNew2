"""Take each batch file from ``incoming\\`` once, check it, and file it as received, duplicate or rejected.

Taking a file is one rename into ``state\\`` under a claim name, before it is read, so a file is never handled twice
and a writer cannot change it afterwards by writing to the same name. A claim left by a crash is finished first.
Writers hand over by ``os.replace`` of ``<id>.batch.json.tmp`` to ``<id>.batch.json``; nothing else is read.
"""

from __future__ import annotations

import logging
import os
import stat
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from src.app.batch_inbox.reasons import BatchRejected, RejectReason, printable
from src.app.batch_inbox.schema import BATCH_SUFFIX, BatchFile
from src.app.batch_inbox.store import CLAIM_SUFFIX, UNNAMED, InboxStore, read_bounded
from src.app.batch_inbox.validator import check_batch_id, content_digest, parse_batch_bytes

logger = logging.getLogger(__name__)


class PickupResult(StrEnum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    REJECTED = "rejected"


@dataclass(frozen=True)
class PickupOutcome:
    batch_id: str
    result: PickupResult
    reason: RejectReason | None = None
    detail: str = ""


class InboxPickup:
    def __init__(
        self, store: InboxStore, *, source_roots: Iterable[str | os.PathLike[str]]
    ) -> None:
        self.store = store
        self.source_roots = tuple(source_roots)

    def scan(self) -> list[PickupOutcome]:
        """One pass. A file that cannot be moved or read now stays for the next pass."""

        self.store.ensure()
        outcomes: list[PickupOutcome] = []
        for claim in sorted(self.store.state.glob(f"*{CLAIM_SUFFIX}")):
            self._ingest(claim, outcomes)
        for entry in self._waiting():
            taken = self._claim(entry)
            if taken is not None:
                self._ingest(taken, outcomes)
        return outcomes

    def _waiting(self) -> list[Path]:
        """Batch files in arrival order. Real folders are left alone; links are taken so they can be refused."""

        found: list[tuple[int, str, Path]] = []
        for path in self.store.incoming.iterdir():
            if not path.name.endswith(BATCH_SUFFIX):
                continue
            try:
                info = path.lstat()
            except OSError:
                continue
            if stat.S_ISDIR(info.st_mode) and not os.path.isjunction(path):
                continue
            found.append((info.st_mtime_ns, path.name, path))
        return [path for _, _, path in sorted(found)]

    def _claim(self, entry: Path) -> Path | None:
        stem = entry.name[: -len(BATCH_SUFFIX)]
        try:
            check_batch_id(stem)
        except BatchRejected:
            stem = UNNAMED
        claim = self.store.state / f"{stem}.{uuid.uuid4().hex[:12]}{CLAIM_SUFFIX}"
        try:
            os.rename(entry, claim)
        except OSError as exc:
            logger.warning("Batch inbox: cannot take %s yet: %s", printable(entry.name), exc)
            return None
        return claim

    def _ingest(self, claim: Path, outcomes: list[PickupOutcome]) -> None:
        name = claim.name[: -len(CLAIM_SUFFIX)].rpartition(".")[0] or UNNAMED
        try:
            outcomes.append(self._settle(claim, name))
        except OSError as exc:
            logger.warning("Batch inbox: %s is left for the next scan: %s", name, exc)

    def _settle(self, claim: Path, name: str) -> PickupOutcome:
        try:
            data = self._read(claim)
            record = None if name == UNNAMED else self.store.record(name)
            # Identity before judgement: the same file again is a no-op even if its sources have gone since.
            if record is not None and content_digest(data) == record.digest:
                self.store.settle_duplicate(record, claim)
                return PickupOutcome(name, PickupResult.DUPLICATE)
            batch = self._parse(data, name)
            if record is not None:
                raise BatchRejected(
                    RejectReason.BATCH_CONFLICT,
                    f"{name} was already received with different content",
                )
            self.store.accept(batch, claim)
            logger.info("Batch inbox: received %s (%d intents)", name, len(batch.intents))
            return PickupOutcome(name, PickupResult.ACCEPTED)
        except BatchRejected as rejection:
            self.store.reject(claim, name, rejection)
            logger.warning("Batch inbox: rejected %s: %s", name, rejection)
            return PickupOutcome(name, PickupResult.REJECTED, rejection.reason, rejection.detail)

    def _read(self, claim: Path) -> bytes:
        info = claim.lstat()
        if not stat.S_ISREG(info.st_mode) or os.path.islink(claim):
            raise BatchRejected(RejectReason.NOT_A_REGULAR_FILE, "a batch is a plain file")
        return read_bounded(claim)

    def _parse(self, data: bytes, name: str) -> BatchFile:
        try:
            batch = parse_batch_bytes(data, source_roots=self.source_roots)
        except (BatchRejected, OSError):
            raise
        except Exception as exc:
            # A file that breaks the validator is refused, not retried on every scan.
            logger.exception("Batch inbox: the validator failed on %s", name)
            raise BatchRejected(RejectReason.VALIDATION_FAILED, type(exc).__name__) from exc
        if batch.batch_id != name:
            raise BatchRejected(
                RejectReason.BATCH_ID_MISMATCH, f"the file must be named <batch_id>{BATCH_SUFFIX}"
            )
        return batch
