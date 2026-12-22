"""Read-only reliability report for the job repository: how often jobs finish, fail or are cancelled, and why.

It writes nothing and deletes nothing. The repository is several gigabytes, so whole rows never reach Python: the
few fields the report needs are pulled out of the JSON columns by SQLite.

A job without a workflow id (every picture job) is named by its enabled stages. A failure without an error code is grouped
by its message, rebuilt from a fixed list of words (see ``_message_group``) so prompt text cannot reach the report.
The code ``RuntimeError`` says nothing about the cause, so its failures are also split by that rebuilt message.

A field that is missing, or is not the expected type, is ``unknown`` (never zero). A row whose JSON column cannot be
parsed is counted under ``malformed_rows`` and left out of every other figure.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

UNKNOWN = "unknown"
TERMINAL_STATUSES = ("completed", "failed", "cancelled")
_TOP_ERRORS = 10
_GENERIC_CODE = "RuntimeError"
_TOP_GROUPS = 15  # rows per breakdown table in the Markdown; the JSON keeps every group

_MESSAGE_CHARS = 2000
_MESSAGE_WORDS = 20
# The only words a grouped message can contain: what errors are made of, nothing that describes a picture.
_VOCABULARY = frozenset(
    """
    a accept accepted active adetailer after alive all allotted already an and animate any api are argument
    arguments arrived as assert assertion assertionerror at attempt attempts attributeerror available backend bad
    base be because become been before being bind budget busy but by bytes call cancelled cannot capability capacity
    check checkpoint client clip closed code comfy comfyui complete completed config configuration configured
    connect connection connectionerror content control controlnet corrupt could create cuda cudnn data decode
    decoder defaultcpuallocator denied dependency detected device did diffusion directory disabled disk dispatch
    dispatched do does download during empty encoder endpoint enough entry error errors evidence exceeded exception
    execution exist exists exit exited expected extension fail failed failure fetch file filenotfounderror first
    flux for forge found free from generated generation gguf gib got gpu graph had has have history http identity
    image images img2img in incompatible incomplete index initialize input inputs install installed instead
    interrupted into invalid is it job json key keyerror killed kind klein launch layer limit load loaded loader
    loading local lora loras managed manifest mat match matches matrices mbps memory message metadata mib mismatch
    missing mode model models module multiplied must name needs negative network no node none nonetype not object of
    on one only open or oserror out outofmemory outofmemoryerror output outputs owned parameter path permission
    pipeline pixels png poisoned port preview process progress prompt queue queued read reading ready reason
    recovery refused refuses refusing register registered rejected relaunched required requirement requires response
    result retry return returned run runner running runtime runtimeerror safetensors sampler save saving scheduler
    schema sdxl selected server service setting settings shape shapes single size socket space stage start started
    startup state status still stopped supplies support supported svd system tensor tensors text than that the there
    this timed timeout timeouterror to too traceback transformer try txt2img type typeerror unable unavailable unet
    unexpected unknown unload unsupported unverified upscale usable use used vae valid validation value valueerror
    verified verify video vram wan was webui weights were when while will window with within without worker workflow
    workflows write written wrong
    """.split()
)
_QUOTED = re.compile(r""""[^"]*"|(?<!\w)'[^']*'(?!\w)|`[^`]*`|\{.*|\[[^\]]*\]?|<[^>]*>?""")
_PATH = re.compile(
    r"[\\/]|\.(?:safetensors|ckpt|pt|pth|gguf|png|jpe?g|webp|mp4|json|txt|yaml|py|log)$",
    re.IGNORECASE,
)
_HEX_ID = re.compile(r"(?=[a-f-]*\d)[a-f0-9-]{8,}", re.IGNORECASE)
_NUMBER = re.compile(r"[-+]?(?:0x[0-9a-f]+|\d+(?:[.,:]\d+)*)(?:s|ms|%|[kmg]i?b)?", re.IGNORECASE)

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
        _NJR + "stages",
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

    selected = [
        "status",
        "created_at",
        "started_at",
        "completed_at",
        f"CASE WHEN status = 'failed' THEN substr(error_message, 1, {_MESSAGE_CHARS}) END AS error_message",
    ]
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


def _picture_workflow(stages: Any) -> str | None:
    """``stages: txt2img + adetailer`` from the job's enabled stages, or ``None`` when none are recorded."""

    if not isinstance(stages, list):
        return None
    names = [
        stage["stage_type"]
        for stage in stages
        if isinstance(stage, dict)
        and stage.get("enabled", True)
        # A stage type is a short identifier; anything else is not printed.
        and re.fullmatch(r"[a-z0-9_]{1,32}", str(stage.get("stage_type")))
    ]
    return "stages: " + " + ".join(names) if names else None


def _message_group(message: Any) -> str:
    """The first line of an error message with paths, ids and numbers replaced, and every other unlisted word dropped.

    Messages can echo what was sent to the backend, so this keeps only the words in ``_VOCABULARY``: quoted and
    bracketed text goes, and each run of other words becomes one ``...``.
    """

    lines = message.strip().splitlines() if isinstance(message, str) else []
    if not lines:
        return "(no message)"
    words: list[str] = []
    for token in _QUOTED.sub(" ... ", lines[0]).split():
        token = token.strip(".,:;!?()'\"-=")
        if not token:
            parts = ["..."]
        elif _PATH.search(token):
            parts = ["<path>"]
        elif _HEX_ID.fullmatch(token):
            parts = ["<id>"]
        elif _NUMBER.fullmatch(token):
            parts = ["N"]
        else:
            # "Wan-Animate-2" or "error=timeout": judge each piece on its own.
            parts = [
                piece.lower()
                if piece.lower() in _VOCABULARY
                else "N"
                if _NUMBER.fullmatch(piece)
                else "..."
                for piece in re.split(r"[-_.,:;=()'\"!?]+", token)
                if piece
            ]
        for part in parts:
            if not (part == "..." and words and words[-1] == "..."):
                words.append(part)
    return " ".join(words[:_MESSAGE_WORDS]) or "..."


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
    errors: Counter[tuple[str, str, str]] = Counter()
    generic: Counter[tuple[str, str]] = Counter()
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
        (video_backend, image_backend, config_workflow, stage_workflow, *models, stages) = _values(
            row, "njr_snapshot"
        )
        (ran_video, ran_image, ran_workflow, peak_ram, peak_vram) = _values(row, "result_json")
        (return_count, last_action) = _values(row, "execution_metadata")
        (error_type, subsystem) = _values(row, "error_envelope")

        total[status] += 1
        weeks.setdefault(_week(row["created_at"]), Counter())[status] += 1
        names = {
            "backend": _name(ran_video, ran_image, video_backend, image_backend),
            "workflow": _name(
                config_workflow, stage_workflow, ran_workflow, _picture_workflow(stages)
            ),
            "model": _name(*models),
        }
        for kind, name in names.items():
            breakdowns[kind].setdefault(name, Counter())[status] += 1
        if status == "failed":
            code = _name(error_type)
            message = _message_group(row["error_message"]) if code == UNKNOWN else ""
            errors[(code, _name(subsystem), message)] += 1
            if code == _GENERIC_CODE:
                generic[(_name(subsystem), _message_group(row["error_message"]))] += 1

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
            {"code": code, "subsystem": sub, "message": message, "jobs": count}
            for (code, sub, message), count in sorted(
                errors.items(), key=lambda item: (-item[1], item[0])
            )[:_TOP_ERRORS]
        ],
        "runtime_errors": [
            {"subsystem": sub, "message": message, "jobs": count}
            for (sub, message), count in sorted(
                generic.items(), key=lambda item: (-item[1], item[0])
            )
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


def _runtime_error_table(items: Sequence[dict[str, Any]]) -> list[str]:
    """The largest message groups, then one row for the rest, so the rows add up to every such failure."""

    rows = [(item["subsystem"], item["message"], item["jobs"]) for item in items[:_TOP_GROUPS]]
    rest = items[_TOP_GROUPS:]
    if rest:
        label = f"{len(rest):,} smaller groups (in the JSON)"
        rows.append(("-", label, sum(item["jobs"] for item in rest)))
    return _table(("subsystem", "message", "jobs"), rows)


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
            ("code", "subsystem", "message (only when there is no code)", "jobs"),
            [
                (item["code"], item["subsystem"], item["message"], item["jobs"])
                for item in report["error_codes"]
            ],
        ),
        "",
        "## RuntimeError failures by message",
        "",
        *_runtime_error_table(report["runtime_errors"]),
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
