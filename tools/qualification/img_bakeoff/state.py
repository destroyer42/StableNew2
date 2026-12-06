"""``state.jsonl``: what happened to every job of one plan digest, as an append-only log (design section 12).

One JSON object per line, keyed by ``sha256(digest, checkpoint, prompt, seed)``; the last line of a key is its state. Statuses:

* ``pending``: planned, not started.
* ``running``: started and no outcome written. After a crash this is **state unknown** (the GPU may have finished the picture or
  not): the job is not run again, and the next run lists it, until the owner decides with ``--release-unknown``.
* ``done``: a picture was written. ``blocked``: a picture was written and looks like a flat "blocked" card (the owner's reject
  confirms it); it is a result, not a failure. ``refused``: the profile or backend refused it before dispatch (a finding, not
  retried). ``failed``: it ran and made no usable picture; ``--retry-missing`` runs it again into a new folder.

A torn last line (a crash during an append) is ignored; every other line is kept. Nothing here deletes or rewrites history.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PENDING, RUNNING, DONE, FAILED, REFUSED, BLOCKED = (
    "pending",
    "running",
    "done",
    "failed",
    "refused",
    "blocked",
)
STATUSES = (PENDING, RUNNING, DONE, FAILED, REFUSED, BLOCKED)
#: A job in one of these has an outcome that a plain run keeps.
SETTLED = frozenset({DONE, REFUSED, BLOCKED})
#: Statuses whose record names a picture on disk.
HAS_PICTURE = frozenset({DONE, BLOCKED})


def job_key(digest: str, checkpoint: str, prompt: str, seed: int) -> str:
    """The identity of one job under one plan: the digest, the checkpoint id, the prompt id and the seed number."""

    return hashlib.sha256(f"{digest}|{checkpoint}|{prompt}|{int(seed)}".encode()).hexdigest()


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class StateError(ValueError):
    """A state line that cannot be accepted (an unknown status, no key)."""


class StateFile:
    """The append-only log of one run folder. Reads are tolerant; writes append one line and flush it to disk."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    # ----------------------------------------------------------------------------------------------------- reading
    def lines(self) -> list[dict[str, Any]]:
        """Every readable line in order (a torn or non-object line is skipped)."""

        if not self.path.is_file():
            return []
        found: list[dict[str, Any]] = []
        for raw in self.path.read_text(encoding="utf-8").splitlines():
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict) and value.get("key") and value.get("status") in STATUSES:
                found.append(value)
        return found

    def latest(self) -> dict[str, dict[str, Any]]:
        """``key -> its last line``; earlier lines of the key are kept in the file and in ``history``."""

        current: dict[str, dict[str, Any]] = {}
        for line in self.lines():
            current[line["key"]] = line
        return current

    def history(self, key: str) -> list[dict[str, Any]]:
        return [line for line in self.lines() if line["key"] == key]

    def status(self, key: str) -> str:
        return self.latest().get(key, {}).get("status", PENDING)

    def unknown(self) -> list[dict[str, Any]]:
        """Jobs whose last line is ``running``: started, no outcome (a crash or a timeout). Not to be run again unasked."""

        return [line for line in self.latest().values() if line["status"] == RUNNING]

    def counts(self, keys: Iterable[str] | None = None) -> dict[str, int]:
        latest = self.latest()
        wanted = list(keys) if keys is not None else list(latest)
        tally = dict.fromkeys(STATUSES, 0)
        for key in wanted:
            tally[latest.get(key, {}).get("status", PENDING)] += 1
        return tally

    # ----------------------------------------------------------------------------------------------------- writing
    def append(self, key: str, status: str, **fields: Any) -> dict[str, Any]:
        if status not in STATUSES:
            raise StateError(f"unknown status {status!r}; the statuses are {', '.join(STATUSES)}")
        if not key:
            raise StateError("a state line needs the job key")
        record = {"key": key, "status": status, "at": now(), **fields}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, sort_keys=True, default=str) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return record

    def plan_jobs(self, jobs: Iterable[Mapping[str, Any]]) -> int:
        """Write a ``pending`` line for every job (``key`` plus its identifying fields) that has no line yet; returns how many."""

        known = self.latest()
        added = 0
        for job in jobs:
            if job["key"] not in known:
                self.append(job["key"], PENDING, **{k: v for k, v in job.items() if k != "key"})
                added += 1
        return added

    def release_unknown(self, note: str) -> list[str]:
        """The owner's decision for jobs left ``running``: they become ``failed`` (so ``--retry-missing`` may run them)."""

        released = []
        for line in self.unknown():
            fields = {k: v for k, v in line.items() if k not in ("key", "status", "at")}
            self.append(line["key"], FAILED, **{**fields, "error": note, "released_from": RUNNING})
            released.append(line["key"])
        return released


def runnable(status: str, *, retry: bool) -> bool:
    """Whether a run of this kind starts a job in ``status``: ``pending`` always, ``failed`` only on ``--retry-missing``."""

    return status == FAILED if retry else status == PENDING
