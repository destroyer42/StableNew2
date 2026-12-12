"""Read-only reliability report for the job repository: how often jobs finish, fail or are cancelled, and why.

It writes nothing and deletes nothing. The repository is several gigabytes, so whole rows never reach Python: the
few fields the report needs are pulled out of the JSON columns by SQLite.

A field that is missing, or is not the expected type, is ``unknown`` (never zero). A row whose JSON column cannot be
parsed is counted under ``malformed_rows`` and left out of every other figure.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

UNKNOWN = "unknown"
TERMINAL_STATUSES = ("completed", "failed", "cancelled")
_TOP_ERRORS = 10
_TOP_GROUPS = 15  # rows per breakdown table in the Markdown; the JSON keeps every group

_NJR = "$.normalized_job."
_CONFIG = _NJR + "workload.config."
# Where each field lives, per column. Within a field, the first path that holds a value wins: what the run recorded
# comes before what was asked for.
_PATHS: dict[str, tuple[str, ...]] = {
    "njr_snapshot": (
        _CONFIG + "video_workflow.backend_id",
        _NJR + "workload.backend_options.image.backend_id",
        _CONFIG + "video_workflow.workflow_id",
        _NJR + "stages[0].extra.workflow_id",
        _CONFIG + "model",
        _CONFIG + "model_name",
        _NJR + "stages[0].model",
        _CONFIG + "svd_native.model_id",
    ),
    "result_json": (
        "$.metadata.video_primary_backend_id",
        "$.metadata.image_backend_id",
        "$.variants[0].video_replay_manifest.workflow_id",
        "$.metadata.resource_peaks.peak_ram_mib",
        "$.metadata.resource_peaks.peak_vram_mib",
    ),
    "execution_metadata": ("$.return_to_queue_count", "$.last_control_action"),
    "error_envelope": ("$.error_type", "$.subsystem"),
}


def open_read_only(path: str | Path) -> sqlite3.Connection:
    """A connection that cannot write, even by accident."""

    connection = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def _query() -> str:
    """One row per job: the plain columns, and for each JSON column its wanted values as one JSON array.

    Extracting every path of a column in one call parses that column once. ``json_valid`` guards the call, because
    ``json_extract`` on broken text would abort the whole query.
    """

    selected = ["status", "created_at", "started_at", "completed_at"]
    for column, paths in _PATHS.items():
        arguments = ", ".join(f"'{path}'" for path in paths)
        selected.append(
            f"CASE WHEN json_valid({column}) THEN json_extract({column}, {arguments}) END AS {column}"
        )
        selected.append(
            f"({column} IS NOT NULL AND {column} <> '' AND NOT json_valid({column})) AS bad_{column}"
        )
    return f"SELECT {', '.join(selected)} FROM jobs WHERE created_at >= ?"


def _values(row: sqlite3.Row, column: str) -> list[Any]:
    text = row[column]
    return json.loads(text) if text else [None] * len(_PATHS[column])


def _name(*candidates: Any) -> str:
    for value in candidates:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return UNKNOWN


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _week(created_at: Any) -> str:
    """The Monday that starts the job's week."""

    try:
        day = date.fromisoformat(str(created_at)[:10])
    except ValueError:
        return UNKNOWN
    return (day - timedelta(days=day.weekday())).isoformat()


def _duration_seconds(started_at: Any, completed_at: Any) -> float | None:
    try:
        elapsed = datetime.fromisoformat(completed_at) - datetime.fromisoformat(started_at)
    except (TypeError, ValueError):
        return None
    seconds = elapsed.total_seconds()
    return seconds if seconds >= 0 else None


def _spread(values: list[float], unknown: int) -> dict[str, Any]:
    """Nearest-rank percentiles; ``None`` (not zero) when nothing was recorded."""

    ordered = sorted(values)

    def at(percent: int) -> float | None:
        if not ordered:
            return None
        return round(ordered[max(0, -(-len(ordered) * percent // 100) - 1)], 1)

    return {
        "recorded": len(ordered),
        "unknown": unknown,
        "p50": at(50),
        "p90": at(90),
        "p99": at(99),
        "max": at(100),
    }


def _rates(counts: Counter[str]) -> dict[str, Any]:
    """Counts by status and each outcome's share of the *finished* jobs (queued and running have no outcome yet)."""

    finished = sum(counts[status] for status in TERMINAL_STATUSES)
    return {
        "jobs": sum(counts.values()),
        "finished": finished,
        **{status: counts[status] for status in TERMINAL_STATUSES},
        **{
            f"{status}_rate": round(counts[status] / finished, 4) if finished else None
            for status in TERMINAL_STATUSES
        },
    }


def _groups(groups: dict[str, Counter[str]]) -> list[dict[str, Any]]:
    ordered = sorted(groups.items(), key=lambda item: (-sum(item[1].values()), item[0]))
    return [{"name": name, **_rates(counts)} for name, counts in ordered]


def build_report(connection: sqlite3.Connection, since: date) -> dict[str, Any]:
    """Every figure for jobs created on or after ``since``."""

    total: Counter[str] = Counter()
    weeks: dict[str, Counter[str]] = {}
    breakdowns: dict[str, dict[str, Counter[str]]] = {"backend": {}, "workflow": {}, "model": {}}
    errors: Counter[tuple[str, str]] = Counter()
    malformed_rows: Counter[str] = Counter()
    malformed_columns: Counter[str] = Counter()
    returned_jobs = returns = returns_unknown = 0
    last_actions: Counter[str] = Counter()
    durations: dict[str, list[float]] = {"completed": [], "failed": []}
    durations_unknown: Counter[str] = Counter()
    peaks: dict[str, list[float]] = {"ram": [], "vram": []}
    peaks_unknown: Counter[str] = Counter()

    for row in connection.execute(_query(), (since.isoformat(),)):
        status = str(row["status"])
        bad = [column for column in _PATHS if row[f"bad_{column}"]]
        if bad:
            malformed_rows[status] += 1
            malformed_columns.update(bad)
            continue
        (video_backend, image_backend, config_workflow, stage_workflow, *models) = _values(
            row, "njr_snapshot"
        )
        (ran_video, ran_image, ran_workflow, peak_ram, peak_vram) = _values(row, "result_json")
        (return_count, last_action) = _values(row, "execution_metadata")
        (error_type, subsystem) = _values(row, "error_envelope")

        total[status] += 1
        weeks.setdefault(_week(row["created_at"]), Counter())[status] += 1
        names = {
            "backend": _name(ran_video, ran_image, video_backend, image_backend),
            "workflow": _name(config_workflow, stage_workflow, ran_workflow),
            "model": _name(*models),
        }
        for kind, name in names.items():
            breakdowns[kind].setdefault(name, Counter())[status] += 1
        if status == "failed":
            errors[(_name(error_type), _name(subsystem))] += 1

        count = _number(return_count)
        if count is None:
            returns_unknown += 1
        elif count > 0:
            returned_jobs += 1
            returns += int(count)
            last_actions[_name(last_action)] += 1

        if status in durations:
            seconds = _duration_seconds(row["started_at"], row["completed_at"])
            if seconds is None:
                durations_unknown[status] += 1
            else:
                durations[status].append(seconds)

        if status in TERMINAL_STATUSES:
            for kind, raw in (("ram", peak_ram), ("vram", peak_vram)):
                value = _number(raw)
                if value is None:
                    peaks_unknown[kind] += 1
                else:
                    peaks[kind].append(value)

    return {
        "since": since.isoformat(),
        "totals": {**_rates(total), "queued": total["queued"], "running": total["running"]},
        "malformed_rows": {
            "rows": sum(malformed_rows.values()),
            "by_status": dict(malformed_rows),
            "by_column": dict(malformed_columns),
        },
        "weeks": [{"week": week, **_rates(weeks[week])} for week in sorted(weeks)],
        **{f"by_{kind}": _groups(groups) for kind, groups in breakdowns.items()},
        "error_codes": [
            {"code": code, "subsystem": sub, "jobs": count}
            for (code, sub), count in sorted(errors.items(), key=lambda item: (-item[1], item[0]))[
                :_TOP_ERRORS
            ]
        ],
        "returned_to_queue": {
            "jobs": returned_jobs,
            "returns": returns,
            "unknown": returns_unknown,
            "by_last_action": dict(last_actions),
        },
        "duration_seconds": {
            status: _spread(values, durations_unknown[status])
            for status, values in durations.items()
        },
        "peak_mib": {kind: _spread(values, peaks_unknown[kind]) for kind, values in peaks.items()},
    }


def _percent(value: float | None) -> str:
    return "-" if value is None else f"{value:.0%}"


def _cell(value: Any) -> str:
    if value is None:
        return UNKNOWN
    text = f"{value:,.1f}" if isinstance(value, float) else str(value)
    return text.replace("|", "\\|")


def _table(header: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    if not rows:
        return ["None."]
    return [
        "| " + " | ".join(header) + " |",
        "|" + " --- |" * len(header),
        *("| " + " | ".join(_cell(value) for value in row) + " |" for row in rows),
    ]


def _rate_table(label: str, key: str, items: Sequence[dict[str, Any]]) -> list[str]:
    return _table(
        (label, "jobs", "completed", "failed", "cancelled"),
        [
            (
                item[key],
                item["jobs"],
                *(
                    f"{item[status]} ({_percent(item[f'{status}_rate'])})"
                    for status in TERMINAL_STATUSES
                ),
            )
            for item in items
        ],
    )


def _spread_table(label: str, spreads: dict[str, dict[str, Any]]) -> list[str]:
    columns = ("recorded", "unknown", "p50", "p90", "p99", "max")
    return _table(
        (label, *columns),
        [(name, *(spread[column] for column in columns)) for name, spread in spreads.items()],
    )


def format_markdown(report: dict[str, Any]) -> str:
    totals, bad, returned = report["totals"], report["malformed_rows"], report["returned_to_queue"]
    lines = [
        f"# Reliability report: jobs created since {report['since']}",
        "",
        f"{totals['jobs']:,} jobs: {totals['completed']:,} completed, {totals['failed']:,} failed, "
        f"{totals['cancelled']:,} cancelled, {totals['queued']:,} queued, {totals['running']:,} running. "
        "Rates are shares of finished jobs.",
        f"Rows with malformed JSON, left out of every figure: {bad['rows']:,}"
        + (
            " (" + ", ".join(f"{name} {n:,}" for name, n in sorted(bad["by_status"].items())) + ")."
            if bad["rows"]
            else "."
        ),
        "",
        "## Jobs by week (week starting Monday)",
        "",
        *_rate_table("week", "week", report["weeks"]),
    ]
    for kind in ("backend", "workflow", "model"):
        items = report[f"by_{kind}"]
        lines += ["", f"## By {kind}", "", *_rate_table(kind, "name", items[:_TOP_GROUPS])]
        if len(items) > _TOP_GROUPS:
            lines.append(f"\n{len(items) - _TOP_GROUPS} smaller groups are in the JSON.")
    lines += [
        "",
        "## Most common error codes (failed jobs)",
        "",
        *_table(
            ("code", "subsystem", "jobs"),
            [(item["code"], item["subsystem"], item["jobs"]) for item in report["error_codes"]],
        ),
        "",
        "## Returned to the queue",
        "",
        f"{returned['jobs']:,} jobs, {returned['returns']:,} returns; unknown for {returned['unknown']:,} jobs.",
    ]
    if returned["by_last_action"]:
        lines.append(
            "Last control action of those jobs: "
            + ", ".join(f"{name} {n:,}" for name, n in sorted(returned["by_last_action"].items()))
            + "."
        )
    lines += [
        "",
        "## Duration in seconds (last start to finish)",
        "",
        *_spread_table("status", report["duration_seconds"]),
        "",
        "## Recorded peaks in MiB (whole machine, finished jobs)",
        "",
        *_spread_table("memory", report["peak_mib"]),
    ]
    return "\n".join(lines)


__all__ = ["build_report", "format_markdown", "open_read_only"]
