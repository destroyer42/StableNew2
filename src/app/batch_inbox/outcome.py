"""IG-7: what a rated idle-GPU batch leaves for the capability ledger.

A batch that names a ``capability`` asks PASS, keep or fail for every output in its To Rate sitting. When the batch has
finished with every job completed, a small pending file keeps its job ids, peaks and sitting id. Once every verdict is
in, the pending file is handed to a :class:`BatchOutcomeSink`, once. The app never writes the ledger: the default sink
saves one outcome packet in the inbox folder, and ``python -m tools.qualification.system840 record-batch`` writes it
through the ledger's own writer for review and commit.

Only a rated, fully completed batch writes. This module has no Tk, network or GPU use.
"""

from __future__ import annotations

import json
import logging
import subprocess
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from src.app.batch_inbox.rating_sitting import ANSWER_FOLDER, VERDICT_CRITERION, VERDICTS
from src.app.batch_inbox.schema import BatchFile
from src.utils.atomic_io import atomic_write_json

logger = logging.getLogger(__name__)

OUTCOME_FOLDER = "outcomes"
PACKET_SCHEMA = "stablenew.batch-outcome.v1"
PENDING_SUFFIX = ".pending.json"
PACKET_SUFFIX = ".outcome.json"
RECORDED_SUFFIX = ".recorded.json"
#: Phone answers carry no rater name; the ledger's ratings name the owner.
RATED_BY = "owner"


class BatchOutcomeSink(Protocol):
    def record(
        self,
        batch_id: str,
        job_ids: Sequence[str],
        peaks: Mapping[str, Any],
        sitting_id: str,
        rated_by: str,
        verdict: str,
        supports: str,
        capability: str,
    ) -> bool:
        """Take one batch's outcome. ``False`` means it was already taken and nothing changed."""


class PacketSink:
    """One ``<batch>.outcome.json`` per batch, for the ledger command to read. ``peaks`` carries ``app_commit``."""

    def __init__(
        self, folder: Path, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self.folder = folder
        self._clock = clock

    def taken(self, batch_id: str) -> bool:
        return any(
            (self.folder / f"{batch_id}{suffix}").exists()
            for suffix in (PACKET_SUFFIX, RECORDED_SUFFIX)
        )

    def record(
        self,
        batch_id: str,
        job_ids: Sequence[str],
        peaks: Mapping[str, Any],
        sitting_id: str,
        rated_by: str,
        verdict: str,
        supports: str,
        capability: str,
    ) -> bool:
        if self.taken(batch_id):
            logger.info(
                "Inbox batch %s: its outcome is already recorded; nothing changed", batch_id
            )
            return False
        self.folder.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            self.folder / f"{batch_id}{PACKET_SUFFIX}",
            {
                "schema": PACKET_SCHEMA,
                "batch_id": batch_id,
                "job_ids": list(job_ids),
                "peaks": dict(peaks),
                "sitting_id": sitting_id,
                "rated_by": rated_by,
                "verdict": verdict,
                "rated_on": self._clock().astimezone().date().isoformat(),
                "supports": supports,
                "capability": capability,
            },
            indent=2,
        )
        return True


def overall_verdict(verdicts: Sequence[str]) -> str:
    """Any FAIL is FAIL, else any KEEP is KEEP, else PASS."""

    return "FAIL" if "FAIL" in verdicts else "KEEP" if "KEEP" in verdicts else "PASS"


def app_commit(repo_root: Path) -> str:
    """The commit the app runs from; ``unverified:`` when ``src`` or ``tools`` differ from it; empty without Git."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()

    try:
        head = git("rev-parse", "HEAD")
        changed = git("status", "--porcelain", "--untracked-files=no", "--", "src", "tools")
    except (OSError, subprocess.SubprocessError):
        logger.info("The app's commit could not be read; batch outcomes will name no run source")
        return ""
    return f"unverified:{head}" if changed else head


class BatchOutcomes:
    def __init__(
        self,
        folder: Path,
        rating_folder: Callable[[], Path | None],
        job_entry: Callable[[str], Any],
        *,
        commit: str = "",
        sink: BatchOutcomeSink | None = None,
    ) -> None:
        self.folder = folder
        self._rating_folder = rating_folder
        self._job_entry = job_entry
        self._commit = commit
        self._packets = PacketSink(folder)
        self._sink: BatchOutcomeSink = sink or self._packets

    def finished(self, batch: BatchFile, job_ids: Sequence[str], sitting_id: str | None) -> bool:
        """Remember a finished batch that waits for its rating. A batch with a job not completed leaves nothing."""

        if not batch.capability or sitting_id is None or self._packets.taken(batch.batch_id):
            return False
        entries = [self._job_entry(job_id) for job_id in job_ids]
        states = [getattr(entry, "status", None) for entry in entries]
        if any(str(getattr(state, "value", state)) != "completed" for state in states):
            logger.info(
                "Inbox batch %s did not complete every job; no outcome is kept", batch.batch_id
            )
            return False
        self.folder.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            self.folder / f"{batch.batch_id}{PENDING_SUFFIX}",
            {
                "batch_id": batch.batch_id,
                "job_ids": list(job_ids),
                "peaks": {**_peaks(entries), "app_commit": self._commit},
                "sitting_id": sitting_id,
                "supports": batch.supports,
                "capability": batch.capability,
            },
            indent=2,
        )
        return True

    def collect(self) -> list[str]:
        """Hand over every pending batch whose verdicts are all in; returns the batch ids handed over."""

        handed: list[str] = []
        for path in sorted(self.folder.glob(f"*{PENDING_SUFFIX}")):
            try:
                pending = json.loads(path.read_bytes())
                verdict = self._verdict(pending["sitting_id"])
                if verdict is None:
                    continue
                if self._sink.record(
                    pending["batch_id"],
                    pending["job_ids"],
                    pending["peaks"],
                    pending["sitting_id"],
                    RATED_BY,
                    verdict,
                    pending["supports"],
                    pending["capability"],
                ):
                    handed.append(pending["batch_id"])
                path.unlink()
            except (OSError, ValueError, KeyError, TypeError):
                logger.warning(
                    "A batch outcome could not be handed over: %s", path.name, exc_info=True
                )
        return handed

    def _verdict(self, sitting_id: str) -> str | None:
        """``None`` until every item of the sitting has a PASS, keep or fail."""

        folder = self._rating_folder()
        if folder is None:
            return None
        answers = folder / ANSWER_FOLDER / f"{sitting_id}.answers.json"
        if not answers.is_file():
            return None
        items = {
            item["item_id"]
            for item in json.loads((folder / f"{sitting_id}.json").read_bytes())["items"]
        }
        given = {
            answer["item_id"]: answer["values"].get(VERDICT_CRITERION)
            for answer in json.loads(answers.read_bytes())["answers"]
        }
        if not items or any(given.get(item) not in VERDICTS for item in items):
            return None
        return overall_verdict([given[item] for item in items])


def _peaks(entries: Sequence[Any]) -> dict[str, float]:
    """The highest reading of each figure over the batch's jobs (machine-wide, in MiB)."""

    found: dict[str, float] = {}
    for entry in entries:
        result = getattr(entry, "result", None)
        metadata = result.get("metadata") if isinstance(result, Mapping) else None
        peaks = metadata.get("resource_peaks") if isinstance(metadata, Mapping) else None
        if not isinstance(peaks, Mapping):
            continue
        for key in ("peak_vram_mib", "peak_ram_mib"):
            value = peaks.get(key)
            if isinstance(value, (int, float)):
                found[key] = max(float(value), found.get(key, 0.0))
    return found


__all__ = [
    "BatchOutcomeSink",
    "BatchOutcomes",
    "PacketSink",
    "app_commit",
    "overall_verdict",
]
