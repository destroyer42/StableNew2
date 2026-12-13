"""Read-only hygiene report for the job repository: where the space is and what a prune could remove.

It writes nothing and deletes nothing: the database is opened read-only and the module has no delete code. It exists
to put numbers in front of the owner before any decision to externalize snapshots, backfill, or prune.

A job is a *prune candidate* only when every one of these holds: it is terminal (completed, failed or cancelled), it is
older than the age threshold, it has recorded generated images or videos and every one of them is confirmed missing,
no other job was compiled from it (replay lineage), and no Learning file mentions its id. Only images and videos count
as outputs; other recorded paths (a PromptPack, a manifest) are ignored, because the repository records every
path-like value in a result and a moved pack must not make a job look prunable. Queued and running jobs, jobs with no
recorded media, unresolvable relative paths and paths that could not be checked are never candidates. Not checked:
staged-curation groups and run folders (a candidate list is a starting point for review, not a delete list).
"""

from __future__ import annotations

import hashlib
import heapq
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

TERMINAL_STATUSES = ("completed", "failed", "cancelled")
_COLUMNS = (
    "njr_snapshot",
    "result_json",
    "execution_metadata",
    "randomizer_metadata",
    "error_envelope",
    "artifact_references",
    "payload_summary",
)
_JOB_ID_PATTERN = re.compile(r'"job_id"\s*:\s*"([^"]+)"')
_FROZEN_MARKER = '"frozen_experiment"'
# The by-reference marker of ``src.utils.experiment_snapshot_ref`` (LEARN-SNAPSHOT-914), copied because this report
# is loaded by path without the application; a test keeps the two equal.
STORAGE_KEY = "snapshot_storage"
STORAGE_JOB_REPOSITORY = "job_repository"
_BY_REFERENCE_MARKER = f'"{STORAGE_KEY}":"{STORAGE_JOB_REPOSITORY}"'
# The reference marker of ``src.queue.result_blocks`` (KEEP-SPACE), copied for the same reason and kept equal too.
_RESULT_BLOCK_MARKER = '"$stored_block_sha256"'
_TOP = 10


@dataclass(frozen=True)
class ReportOptions:
    older_than_days: int = 30
    output_root: Path | None = None
    learning_root: Path | None = None
    now: datetime | None = None
    result_json: bool = False
    progress: Callable[[str], None] | None = None


def open_read_only(path: str | Path) -> sqlite3.Connection:
    """A connection that cannot write, even by accident."""

    connection = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def _database_section(connection: sqlite3.Connection, path: Path | None) -> dict[str, Any]:
    page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
    pages = int(connection.execute("PRAGMA page_count").fetchone()[0])
    free = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
    return {
        "file_bytes": path.stat().st_size
        if path is not None and path.exists()
        else page_size * pages,
        "page_size": page_size,
        "page_count": pages,
        "free_pages": free,
        "reclaimable_by_vacuum_bytes": free * page_size,
    }


def _jobs_section(connection: sqlite3.Connection) -> dict[str, Any]:
    by_status = {
        str(row["status"]): int(row["n"])
        for row in connection.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")
    }
    first, last = connection.execute("SELECT MIN(created_at), MAX(created_at) FROM jobs").fetchone()
    by_month = {
        str(row[0]): int(row[1])
        for row in connection.execute(
            "SELECT SUBSTR(created_at, 1, 7) AS month, COUNT(*) FROM jobs GROUP BY month ORDER BY month"
        )
    }
    return {
        "total": sum(by_status.values()),
        "by_status": by_status,
        "created_first": first,
        "created_last": last,
        "by_month": by_month,
    }


def _column_bytes(connection: sqlite3.Connection) -> dict[str, int]:
    sums = ", ".join(f"COALESCE(SUM(LENGTH({column})), 0) AS {column}" for column in _COLUMNS)
    row = connection.execute(f"SELECT {sums} FROM jobs").fetchone()
    return {column: int(row[column]) for column in _COLUMNS}


def _frozen_snapshots(value: Any) -> Iterator[tuple[str, str, int]]:
    """Every embedded ``frozen_experiment`` body in a parsed NJR as ``(snapshot_sha256, experiment_id, snapshot_bytes)``.

    A block that carries its snapshot by hash (LEARN-SNAPSHOT-914) embeds no body and is not a copy.
    """

    if isinstance(value, dict):
        frozen = value.get("frozen_experiment")
        if (
            isinstance(frozen, dict)
            and frozen.get("snapshot_sha256")
            and frozen.get(STORAGE_KEY) != STORAGE_JOB_REPOSITORY
        ):
            snapshot = frozen.get("snapshot") or {}
            size = len(json.dumps(snapshot, sort_keys=True, separators=(",", ":")))
            yield str(frozen["snapshot_sha256"]), str(frozen.get("experiment_id") or ""), size
        for child in value.values():
            yield from _frozen_snapshots(child)
    elif isinstance(value, list):
        for child in value:
            yield from _frozen_snapshots(child)


def _duplicated_snapshots(connection: sqlite3.Connection) -> dict[str, Any]:
    groups: dict[str, dict[str, Any]] = {}
    jobs_with = 0
    for row in connection.execute(
        "SELECT job_id, njr_snapshot FROM jobs WHERE instr(njr_snapshot, ?) > 0", (_FROZEN_MARKER,)
    ):
        try:
            parsed = json.loads(row["njr_snapshot"])
        except (TypeError, ValueError):
            continue
        found = list(_frozen_snapshots(parsed))
        if not found:
            continue
        jobs_with += 1
        for digest, experiment_id, size in found:
            group = groups.setdefault(
                digest,
                {
                    "experiment_id": experiment_id,
                    "snapshot_bytes": size,
                    "jobs": set(),
                    "copies": 0,
                },
            )
            group["jobs"].add(str(row["job_id"]))
            group["copies"] += 1
    copies = sum(group["copies"] for group in groups.values())
    all_bytes = sum(group["copies"] * group["snapshot_bytes"] for group in groups.values())
    once_bytes = sum(group["snapshot_bytes"] for group in groups.values())
    top = sorted(
        groups.items(), key=lambda item: item[1]["copies"] * item[1]["snapshot_bytes"], reverse=True
    )[:_TOP]
    return {
        "jobs_with_frozen_snapshot": jobs_with,
        "distinct_snapshots": len(groups),
        "copies": copies,
        "bytes_all_copies": all_bytes,
        "bytes_if_stored_once": once_bytes,
        "estimated_saving_bytes": all_bytes - once_bytes,
        "largest": [
            {
                "snapshot_sha256": digest[:12],
                "experiment_id": group["experiment_id"],
                "jobs": len(group["jobs"]),
                "copies": group["copies"],
                "snapshot_bytes": group["snapshot_bytes"],
                "bytes_all_copies": group["copies"] * group["snapshot_bytes"],
            }
            for digest, group in top
        ],
    }


def _experiment_snapshots(connection: sqlite3.Connection) -> dict[str, Any]:
    """The bodies stored once by hash (LEARN-SNAPSHOT-914) and the jobs that refer to them; zero on an older file."""

    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'experiment_snapshots'"
    ).fetchone()
    rows = stored = 0
    if exists is not None:
        row = connection.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(LENGTH(snapshot_json)), 0) AS b FROM experiment_snapshots"
        ).fetchone()
        rows, stored = int(row["n"]), int(row["b"])
    by_reference = connection.execute(
        "SELECT COUNT(*) AS n FROM jobs WHERE instr(njr_snapshot, ?) > 0", (_BY_REFERENCE_MARKER,)
    ).fetchone()["n"]
    return {"rows": rows, "bytes": stored, "jobs_by_reference": int(by_reference)}


def _result_blocks(connection: sqlite3.Connection) -> dict[str, Any]:
    """The result records stored once by hash (KEEP-SPACE) and the rows that refer to them; zero on an older file."""

    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'result_blocks'"
    ).fetchone()
    rows = stored = 0
    if exists is not None:
        row = connection.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(LENGTH(block_json)), 0) AS b FROM result_blocks"
        ).fetchone()
        rows, stored = int(row["n"]), int(row["b"])
    by_reference = connection.execute(
        "SELECT COUNT(*) AS n FROM jobs WHERE instr(result_json, ?) > 0", (_RESULT_BLOCK_MARKER,)
    ).fetchone()["n"]
    return {"rows": rows, "bytes": stored, "jobs_by_reference": int(by_reference)}


def _learning_job_ids(root: Path | None) -> set[str]:
    """Job ids that any Learning record or saved session mentions (a textual scan; no schema assumptions)."""

    ids: set[str] = set()
    if root is None or not root.exists():
        return ids
    files = [root / "learning_records.jsonl", *sorted(root.glob("experiments/*/session.json"))]
    for file in files:
        if not file.is_file():
            continue
        with file.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                ids.update(_JOB_ID_PATTERN.findall(line))
    return ids


_MEDIA_SUFFIXES = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".bmp",
        ".gif",
        ".tif",
        ".tiff",
        ".mp4",
        ".webm",
        ".mov",
        ".mkv",
        ".avi",
    }
)


def _media_references(references: list[str]) -> list[str]:
    """Only generated images and videos count as outputs.

    The repository records every path-like value in a result as an "artifact reference", which includes source files
    such as a PromptPack. Treating those as outputs made jobs look prunable just because a pack had moved.
    """

    return [
        reference for reference in references if Path(reference).suffix.lower() in _MEDIA_SUFFIXES
    ]


def _candidate_paths(reference: str, output_root: Path | None) -> list[Path]:
    """Where a recorded path may live: as is if absolute, else under the output root or the folder above it.

    Relative paths are often recorded from the workspace root (``output/Pipeline/...``), so joining them onto an
    output root named ``output`` would double the folder; both readings are tried and one hit is enough.
    """

    path = Path(reference)
    if path.is_absolute():
        return [path]
    if output_root is None:
        return []
    candidates = [output_root / path, output_root.parent / path]
    return list(dict.fromkeys(candidates))


def _classify_paths(references: list[str], output_root: Path | None) -> str:
    """``no_outputs``, ``no_media_outputs``, ``unresolvable``, ``unchecked``, ``all_present``, ``partly_missing`` or
    ``all_missing``, judged on generated images and videos only."""

    if not references:
        return "no_outputs"
    media = _media_references(references)
    if not media:
        return "no_media_outputs"
    present = missing = 0
    for reference in media:
        candidates = _candidate_paths(reference, output_root)
        if not candidates:
            return "unresolvable"
        try:
            exists = any(candidate.exists() for candidate in candidates)
        except (OSError, ValueError):
            return "unchecked"
        present += exists
        missing += not exists
    if missing == 0:
        return "all_present"
    return "all_missing" if present == 0 else "partly_missing"


def _prune_section(connection: sqlite3.Connection, options: ReportOptions) -> dict[str, Any]:
    now = options.now or datetime.now()
    cutoff = (now - timedelta(days=options.older_than_days)).isoformat()
    parents = {
        str(row[0])
        for row in connection.execute(
            "SELECT DISTINCT parent_job_id FROM jobs WHERE parent_job_id IS NOT NULL"
        )
    }
    learning_ids = _learning_job_ids(options.learning_root)
    marks = ",".join("?" for _ in TERMINAL_STATUSES)
    counts: Counter[str] = Counter()
    bytes_by_class: dict[str, Counter[str]] = {}
    candidates: list[dict[str, Any]] = []
    candidate_ids: list[str] = []
    missing_dirs: Counter[str] = Counter()
    samples: list[str] = []
    considered = 0
    for row in connection.execute(
        f"SELECT job_id, status, created_at, artifact_references, "
        f"LENGTH(njr_snapshot) AS snapshot_bytes, COALESCE(LENGTH(result_json), 0) AS result_bytes, "
        f"LENGTH(execution_metadata) AS execution_bytes "
        f"FROM jobs WHERE status IN ({marks}) AND created_at < ?",
        (*TERMINAL_STATUSES, cutoff),
    ):
        considered += 1
        job_id = str(row["job_id"])
        try:
            references = [str(item) for item in json.loads(row["artifact_references"] or "[]")]
        except (TypeError, ValueError):
            references = []
        outcome = _classify_paths(references, options.output_root)
        snapshot_bytes = int(row["snapshot_bytes"] or 0)
        result_bytes = int(row["result_bytes"] or 0)
        size = snapshot_bytes + result_bytes + int(row["execution_bytes"] or 0)
        if outcome == "all_missing":
            if job_id in parents:
                outcome = "protected_has_replay_children"
            elif job_id in learning_ids:
                outcome = "protected_in_learning_files"
            else:
                outcome = "candidate"
        counts[outcome] += 1
        sums = bytes_by_class.setdefault(outcome, Counter())
        sums["bytes"] += size
        sums["snapshot_bytes"] += snapshot_bytes
        sums["result_bytes"] += result_bytes
        if outcome in {"candidate", "protected_in_learning_files", "protected_has_replay_children"}:
            media = _media_references(references)
            missing_dirs.update(
                {
                    str(places[0].parent)
                    for reference in media
                    if (places := _candidate_paths(reference, options.output_root))
                }
            )
            if outcome == "candidate" and len(samples) < 5 and media:
                samples.append(media[0])
        if outcome == "candidate":
            candidate_ids.append(job_id)
            candidates.append(
                {
                    "job_id": job_id,
                    "status": str(row["status"]),
                    "created_at": str(row["created_at"]),
                    "bytes": size,
                }
            )
    candidates.sort(key=lambda item: item["bytes"], reverse=True)
    created = sorted(item["created_at"] for item in candidates)
    return {
        "criteria": {
            "older_than_days": options.older_than_days,
            "cutoff": cutoff,
            "output_root": str(options.output_root) if options.output_root else None,
            "learning_root": str(options.learning_root) if options.learning_root else None,
            "relative_paths_resolvable": options.output_root is not None,
            "learning_root_found": bool(options.learning_root and options.learning_root.is_dir()),
        },
        "terminal_jobs_older_than_cutoff": considered,
        "classes": {
            name: {
                "jobs": counts[name],
                "bytes": bytes_by_class[name]["bytes"],
                "snapshot_bytes": bytes_by_class[name]["snapshot_bytes"],
                "result_bytes": bytes_by_class[name]["result_bytes"],
            }
            for name in sorted(counts)
        },
        "missing_output_folders": [
            {"folder": folder, "jobs": count} for folder, count in missing_dirs.most_common(_TOP)
        ],
        "candidate_sample_paths": samples,
        "candidates": {
            "jobs": len(candidates),
            "bytes": sum(item["bytes"] for item in candidates),
            "oldest": created[0] if created else None,
            "newest": created[-1] if created else None,
            "largest": candidates[:_TOP],
        },
        "candidate_job_ids": candidate_ids,
    }


_MIN_BLOCK_BYTES = 2048
_MAX_DEPTH = 5
_PROGRESS_EVERY = 2000


def _compact(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _percentile(ordered: list[int], fraction: float) -> int:
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))] if ordered else 0


class _ResultWalk:
    """Accumulates key sizes and repeated blocks over every ``result_json`` row (one traversal per row)."""

    def __init__(self) -> None:
        self.sizes: Counter[str] = Counter()
        self.appears: Counter[str] = Counter()
        # digest -> [copies, block_bytes, path, first_job, within_row_copies, cross_row_copies, last_job]
        self.seen: dict[str, list[Any]] = {}

    def walk(
        self, value: Any, path: str, depth: int, job_id: str, *, count_repeats: bool = True
    ) -> None:
        """Size every top-level key and every block of 2 KB or more below it, and find repeated blocks.

        A block already seen elsewhere is counted as a copy and its children are sized but not counted as repeats
        again, so a repeated parent and its repeated children never both count: the repeat figures are
        outermost-first and do not overlap.
        """

        if isinstance(value, dict):
            children = [
                (f"{path}.{key}" if path else str(key), child) for key, child in value.items()
            ]
        elif isinstance(value, list):
            children = [(f"{path}[]", child) for child in value]
        else:
            return
        for child_path, child in children:
            if not isinstance(child, (dict, list)):
                if depth == 0:
                    self.sizes[child_path] += len(_compact(child))
                    self.appears[child_path] += 1
                elif isinstance(child, str) and len(child) >= _MIN_BLOCK_BYTES:
                    # A large string (a blob, a long log) is sized like a block, but cannot repeat as one.
                    self.sizes[child_path] += len(child) + 2
                    self.appears[child_path] += 1
                continue
            text = _compact(child)
            size = len(text)
            if depth == 0 or size >= _MIN_BLOCK_BYTES:
                self.sizes[child_path] += size
                self.appears[child_path] += 1
            if size < _MIN_BLOCK_BYTES:
                continue
            repeats_below = count_repeats
            if count_repeats:
                digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
                known = self.seen.get(digest)
                if known is not None:
                    known[0] += 1
                    if job_id == known[6]:
                        known[4] += 1
                    else:
                        known[5] += 1
                        known[6] = job_id
                    repeats_below = False
                else:
                    self.seen[digest] = [1, size, child_path, job_id, 0, 0, job_id]
            if depth + 1 < _MAX_DEPTH:
                self.walk(child, child_path, depth + 1, job_id, count_repeats=repeats_below)


def _result_json_section(
    connection: sqlite3.Connection, progress: Callable[[str], None] | None = None
) -> dict[str, Any]:
    """Where the ``result_json`` bytes are: by status and source, by key, by row size, and repeated blocks."""

    by_status = {
        str(row[0]): {"rows": int(row[1]), "bytes": int(row[2])}
        for row in connection.execute(
            "SELECT status, COUNT(*), COALESCE(SUM(LENGTH(result_json)), 0) FROM jobs "
            "WHERE result_json IS NOT NULL GROUP BY status"
        )
    }
    by_source = {
        str(row[0]): {"rows": int(row[1]), "bytes": int(row[2])}
        for row in connection.execute(
            "SELECT source, COUNT(*), COALESCE(SUM(LENGTH(result_json)), 0) FROM jobs "
            "WHERE result_json IS NOT NULL GROUP BY source"
        )
    }
    total_rows = sum(item["rows"] for item in by_status.values())
    walker = _ResultWalk()
    row_sizes: list[int] = []
    largest: list[tuple[int, str, str, str]] = []
    frozen_blocks = unparsed = done = 0
    for row in connection.execute(
        "SELECT job_id, status, created_at, result_json FROM jobs WHERE result_json IS NOT NULL"
    ):
        text = row["result_json"]
        row_size = len(text)
        row_sizes.append(row_size)
        entry = (row_size, str(row["job_id"]), str(row["status"]), str(row["created_at"]))
        if len(largest) < _TOP:
            heapq.heappush(largest, entry)
        elif row_size > largest[0][0]:
            heapq.heapreplace(largest, entry)
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            unparsed += 1
            continue
        if _FROZEN_MARKER in text:
            frozen_blocks += sum(1 for _ in _frozen_snapshots(parsed))
        walker.walk(parsed, "", 0, str(row["job_id"]))
        done += 1
        if progress is not None and done % _PROGRESS_EVERY == 0:
            progress(f"result_json: {done:,} of {total_rows:,} rows")
    ordered = sorted(row_sizes)
    repeated = {digest: group for digest, group in walker.seen.items() if group[0] > 1}
    extra_bytes = sum((group[0] - 1) * group[1] for group in repeated.values())
    within_bytes = sum(group[4] * group[1] for group in repeated.values())
    cross_bytes = sum(group[5] * group[1] for group in repeated.values())
    top_repeated = sorted(repeated.values(), key=lambda g: (g[0] - 1) * g[1], reverse=True)[:_TOP]
    return {
        "rows": total_rows,
        "bytes": sum(row_sizes),
        "unparsed_rows": unparsed,
        "row_bytes": {
            "mean": int(sum(row_sizes) / len(row_sizes)) if row_sizes else 0,
            "median": _percentile(ordered, 0.5),
            "p90": _percentile(ordered, 0.9),
            "p99": _percentile(ordered, 0.99),
            "max": ordered[-1] if ordered else 0,
        },
        "by_status": by_status,
        "by_source": by_source,
        "by_key": [
            {"path": path, "bytes": size, "rows": walker.appears[path]}
            for path, size in walker.sizes.most_common(4 * _TOP)
        ],
        "frozen_snapshot_blocks": frozen_blocks,
        "repeated_blocks": {
            "min_block_bytes": _MIN_BLOCK_BYTES,
            "groups": len(repeated),
            "extra_copies": sum(group[0] - 1 for group in repeated.values()),
            "extra_bytes": extra_bytes,
            "within_row_extra_bytes": within_bytes,
            "cross_row_extra_bytes": cross_bytes,
            "largest": [
                {
                    "path": group[2],
                    "copies": group[0],
                    "block_bytes": group[1],
                    "extra_bytes": (group[0] - 1) * group[1],
                    "within_row_copies": group[4],
                    "cross_row_copies": group[5],
                    "first_job_id": group[3],
                }
                for group in top_repeated
            ],
        },
        "largest_rows": [
            {"job_id": job_id, "bytes": size, "status": status, "created_at": created}
            for size, job_id, status, created in sorted(largest, reverse=True)
        ],
    }


def build_report(
    connection: sqlite3.Connection,
    options: ReportOptions | None = None,
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    options = options or ReportOptions()
    report = {
        "database": _database_section(connection, path),
        "jobs": _jobs_section(connection),
        "column_bytes": _column_bytes(connection),
        "result_blocks": _result_blocks(connection),
        "duplicated_snapshots": _duplicated_snapshots(connection),
        "experiment_snapshots": _experiment_snapshots(connection),
        "prune": _prune_section(connection, options),
    }
    if options.result_json:
        report["result_json"] = _result_json_section(connection, options.progress)
    return report


def _mb(value: int | float) -> str:
    if value and abs(value) < 1_000_000:
        return f"{value / 1_000:,.1f} KB"
    return f"{value / 1_000_000:,.1f} MB"


def format_report(report: dict[str, Any]) -> str:
    db, jobs, columns = report["database"], report["jobs"], report["column_bytes"]
    dup, prune = report["duplicated_snapshots"], report["prune"]
    blocks = report["result_blocks"]
    lines = [
        "Job repository hygiene report (read-only; nothing was changed)",
        "",
        f"Database: {_mb(db['file_bytes'])}; {_mb(db['reclaimable_by_vacuum_bytes'])} free inside it (VACUUM would reclaim that)",
        f"Jobs: {jobs['total']:,} ("
        + ", ".join(f"{name} {count:,}" for name, count in sorted(jobs["by_status"].items()))
        + ")",
        f"Created: {jobs['created_first']} to {jobs['created_last']}; by month: "
        + ", ".join(f"{month} {count:,}" for month, count in jobs["by_month"].items()),
        "",
        "Bytes by column:",
        *(
            f"  {name:<20} {_mb(size):>12}"
            for name, size in sorted(columns.items(), key=lambda kv: -kv[1])
        ),
        f"  result records stored once by hash, outside those columns: {blocks['rows']:,}, {_mb(blocks['bytes'])}; "
        f"jobs referring by hash: {blocks['jobs_by_reference']:,}",
        "",
        "Duplicated Learning snapshots (what externalizing by hash would save):",
        f"  jobs carrying a frozen snapshot: {dup['jobs_with_frozen_snapshot']:,}; distinct snapshots: {dup['distinct_snapshots']:,}; copies stored: {dup['copies']:,}",
        f"  stored today {_mb(dup['bytes_all_copies'])}; stored once {_mb(dup['bytes_if_stored_once'])}; estimated saving {_mb(dup['estimated_saving_bytes'])}",
    ]
    for item in dup["largest"][:5]:
        lines.append(
            f"    {item['snapshot_sha256']}  {item['jobs']:,} jobs x {item['copies'] // max(1, item['jobs'])} copies  "
            f"{_mb(item['bytes_all_copies'])}  ({item['experiment_id']})"
        )
    stored = report["experiment_snapshots"]
    lines.append(
        f"  stored once by hash (LEARN-SNAPSHOT-914): {stored['rows']:,} snapshot(s), {_mb(stored['bytes'])}; "
        f"jobs referring by hash: {stored['jobs_by_reference']:,}"
    )
    criteria = prune["criteria"]
    lines += [
        "",
        f"Prune dry run: terminal jobs older than {criteria['older_than_days']} days: {prune['terminal_jobs_older_than_cutoff']:,}",
    ]
    if not criteria["relative_paths_resolvable"]:
        lines.append(
            "  (no --output-root given: jobs with relative output paths are 'unresolvable' and never candidates)"
        )
    if not criteria["learning_root_found"]:
        lines.append(
            f"  WARNING: Learning folder not found ({criteria['learning_root']}): jobs it mentions are NOT protected; "
            "pass --learning-root"
        )
    for name, info in prune["classes"].items():
        lines.append(
            f"  {name:<32} {info['jobs']:>8,} jobs  {_mb(info['bytes']):>12}"
            f"  (snapshot {_mb(info['snapshot_bytes'])}, result {_mb(info['result_bytes'])})"
        )
    cand = prune["candidates"]
    lines.append(
        f"  => candidates: {cand['jobs']:,} jobs, {_mb(cand['bytes'])} of snapshot/result/metadata text"
    )
    if cand["jobs"]:
        lines.append(f"     created between {cand['oldest']} and {cand['newest']}")
    if prune["missing_output_folders"]:
        lines.append("  Folders whose recorded outputs are missing (jobs per folder):")
        lines.extend(
            f"    {item['jobs']:>7,}  {item['folder']}" for item in prune["missing_output_folders"]
        )
    if prune["candidate_sample_paths"]:
        lines.append("  Sample missing paths:")
        lines.extend(f"    {path}" for path in prune["candidate_sample_paths"])
    if "result_json" in report:
        lines += _format_result_json(report["result_json"])
    lines += [
        "",
        "Not checked: staged-curation groups and run folders. Nothing here deletes anything;",
        "use --candidates-csv to keep the list for the delete decision.",
    ]
    return "\n".join(lines)


def _format_result_json(section: dict[str, Any]) -> list[str]:
    stats = section["row_bytes"]
    lines = [
        "",
        f"result_json: {section['rows']:,} rows, {_mb(section['bytes'])}"
        + (f" ({section['unparsed_rows']:,} unparsable)" if section["unparsed_rows"] else ""),
        f"  row size: mean {_mb(stats['mean'])}, median {_mb(stats['median'])}, p90 {_mb(stats['p90'])}, "
        f"p99 {_mb(stats['p99'])}, max {_mb(stats['max'])}",
        "  by status:  "
        + ", ".join(
            f"{name} {_mb(item['bytes'])}" for name, item in sorted(section["by_status"].items())
        ),
        "  by source:  "
        + ", ".join(
            f"{name} {_mb(item['bytes'])}" for name, item in sorted(section["by_source"].items())
        ),
        "  biggest keys (bytes, rows containing it):",
    ]
    lines.extend(
        f"    {_mb(item['bytes']):>12}  {item['rows']:>7,}  {item['path']}"
        for item in section["by_key"]
    )
    repeated = section["repeated_blocks"]
    lines += [
        f"  Frozen experiment snapshots inside result_json: {section['frozen_snapshot_blocks']:,}",
        f"  Repeated blocks of {repeated['min_block_bytes']:,}+ bytes (outermost; no double counting): "
        f"{repeated['groups']:,} distinct, {repeated['extra_copies']:,} extra copies, "
        f"{_mb(repeated['extra_bytes'])} would be saved by storing each once",
        f"    of which repeated inside the same row: {_mb(repeated['within_row_extra_bytes'])}; "
        f"repeated across rows: {_mb(repeated['cross_row_extra_bytes'])}",
    ]
    lines.extend(
        f"    {item['copies']:>6,} x {_mb(item['block_bytes']):>9}  {item['path']}  "
        f"(within-row {item['within_row_copies']:,}, cross-row {item['cross_row_copies']:,}; first in {item['first_job_id']})"
        for item in repeated["largest"]
    )
    lines.append("  Largest rows:")
    lines.extend(
        f"    {_mb(item['bytes']):>12}  {item['job_id']}  {item['status']}  {item['created_at']}"
        for item in section["largest_rows"][:5]
    )
    return lines


def candidates_csv(report: dict[str, Any]) -> str:
    return "job_id\n" + "\n".join(report["prune"]["candidate_job_ids"]) + "\n"


__all__ = [
    "ReportOptions",
    "build_report",
    "candidates_csv",
    "format_report",
    "open_read_only",
]
