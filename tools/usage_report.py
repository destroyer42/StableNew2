"""Sum the token usage Claude Code and Codex already log locally, for a time window.

Both hosts record per-request usage in their local session logs, so no API or MCP call is needed:

* Claude Code: ``~/.claude/projects/**/*.jsonl`` (including ``subagents/``), one ``usage`` object per model response.
* Codex: ``~/.codex/sessions/**/*.jsonl``, cumulative ``token_count`` events per session.

The report is tokens only. It never converts tokens to a price (cost is not logged and must not be estimated); compare it
with the model recommendation recorded at the start of a package.

    python tools/usage_report.py --since 2026-10-17T09:00 --until 2026-10-17T11:30
    python tools/usage_report.py --since 2026-10-17T09:00Z --until 2026-10-17T11:30Z --session codex:SESSION_ID --line
    python tools/usage_report.py --since-commit 30f96bf9 --line     # post-commit usage only
    python tools/usage_report.py --since 2026-10-17 --json
    python tools/usage_report.py --pr 1234              # write this session's figures into the pull request

``--pr`` fills the "Model / usage" section of a pull request (through ``gh``) from this session's own records
(``CLAUDE_CODE_SESSION_ID``, or ``--session``). The window starts where the session's previous ``--pr`` run for another
pull request ended, so a session with several pull requests is not counted twice. Work after the run is not counted
until it is run again.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_MATCH = "stablenew"
FIELDS = ("fresh_input", "cache_read", "cache_write", "output")
ATTRIBUTION_NOTE = (
    "Session/time-window usage only; a shared session is not an exact package total without "
    "an independently supported boundary. Missing host telemetry is unavailable, not zero."
)


@dataclass
class Usage:
    """Tokens for one (host, model). Legacy ``requests`` counts responses (Claude) or token events (Codex)."""

    requests: int = 0
    fresh_input: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0
    reasoning: int = 0  # reported separately by Codex; already counted inside ``output``
    sessions: set[str] = field(default_factory=set)

    def add(self, other: Usage) -> None:
        self.requests += other.requests
        for name in (*FIELDS, "reasoning"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.sessions |= other.sessions


Report = dict[tuple[str, str], Usage]


def parse_time(text: str) -> datetime:
    """ISO 8601 with or without zone; a value without a zone is read as local time."""
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.astimezone()


def _matches(cwd: object, match: str) -> bool:
    return not match or match.lower() in str(cwd or "").replace("\\", "/").lower()


def _json_lines(path: Path) -> Iterator[dict]:
    try:
        handle = path.open(encoding="utf-8", errors="replace")
    except OSError:
        return
    with handle:
        for line in handle:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                yield record


def _files(base: Path, only: frozenset[str] = frozenset()) -> list[Path]:
    """Event timestamps are authoritative; mtime cannot safely exclude a log.

    ``only`` keeps the logs whose path names one of these session ids (its own file and its subagents' folder).
    """
    if not base.is_dir():
        return []
    paths = sorted(base.rglob("*.jsonl"))
    return [p for p in paths if not only or any(i in p.as_posix() for i in only)]


def _timestamp(record: dict) -> datetime | None:
    stamp = record.get("timestamp")
    if not isinstance(stamp, str):
        return None
    try:
        return parse_time(stamp)
    except (ValueError, OverflowError):
        return None


def _tokens(usage: dict, names: tuple[str, ...]) -> tuple[int, ...] | None:
    if not any(name in usage for name in names):
        return None
    values = tuple(usage.get(name, 0) for name in names)
    if any(type(value) is not int or value < 0 for value in values):
        return None
    return values


def _selected(host: str, session: str, sessions: set[str] | None) -> bool:
    return not sessions or f"{host}:{session}" in sessions


def _model_name(value: object) -> str:
    return value if isinstance(value, str) and value.strip() else "unknown"


def claude_usage(
    base: Path,
    since: datetime,
    until: datetime,
    match: str,
    sessions: set[str] | None = None,
    only: frozenset[str] = frozenset(),
) -> Report:
    """Deduplicate streamed chunks within each session/log stream (largest output wins)."""
    report: Report = defaultdict(Usage)
    for path in _files(base, only):
        seen: dict[tuple[str, str], tuple[str, tuple[int, ...]]] = {}
        for record in _json_lines(path):
            message = record.get("message")
            usage = message.get("usage") if isinstance(message, dict) else None
            when = _timestamp(record)
            if (
                not isinstance(usage, dict)
                or when is None
                or not _matches(record.get("cwd"), match)
            ):
                continue
            model = _model_name(message.get("model"))
            if model.startswith("<"):  # synthetic placeholder responses carry no real usage
                continue
            if not since <= when < until:
                continue
            session = str(record.get("sessionId") or path.stem)
            if not _selected("claude", session, sessions):
                continue
            counts = _tokens(
                usage,
                (
                    "input_tokens",
                    "cache_read_input_tokens",
                    "cache_creation_input_tokens",
                    "output_tokens",
                ),
            )
            response_id = message.get("id") or record.get("uuid")
            if counts is None or not response_id:
                continue  # no supported identity for stream deduplication
            key = (session, str(response_id))
            previous = seen.get(key)
            if previous is None or counts[3] >= previous[1][3]:
                seen[key] = (model, counts)
        for (session, _), (model, counts) in seen.items():
            row = report[("Claude Code", model)]
            row.requests += 1
            for name, count in zip(FIELDS, counts, strict=True):
                setattr(row, name, getattr(row, name) + count)
            row.sessions.add(session)
    return dict(report)


def _codex_totals(usage: dict) -> tuple[int, ...] | None:
    if "input_tokens" not in usage or "output_tokens" not in usage:
        return None  # a partial snapshot cannot establish a cumulative baseline
    counts = _tokens(
        usage,
        (
            "input_tokens",
            "cached_input_tokens",
            "cache_write_input_tokens",
            "output_tokens",
            "reasoning_output_tokens",
        ),
    )
    if counts is None:
        return None
    inp, cached, written, out, reasoning = counts
    if cached > inp or reasoning > out:
        return None
    return inp - cached, cached, written, out, reasoning


def codex_usage(
    base: Path,
    since: datetime,
    until: datetime,
    match: str,
    sessions: set[str] | None = None,
    only: frozenset[str] = frozenset(),
) -> Report:
    """Attribute each cumulative-counter delta to its active context, including a pre-window baseline."""
    report: Report = defaultdict(Usage)
    for path in _files(base, only):
        cwd: object = None
        model = "unknown"
        session = path.stem
        previous = (0, 0, 0, 0, 0)
        for record in _json_lines(path):
            payload = record.get("payload") if isinstance(record.get("payload"), dict) else {}
            kind = record.get("type")
            if kind in ("session_meta", "turn_context"):
                cwd = payload.get("cwd") or cwd
                model = _model_name(payload.get("model"))
                if kind == "session_meta":
                    session = str(payload.get("id") or path.stem)
                continue
            info = payload.get("info") if payload.get("type") == "token_count" else None
            total = info.get("total_token_usage") if isinstance(info, dict) else None
            when = _timestamp(record)
            if not isinstance(total, dict) or when is None:
                continue
            totals = _codex_totals(total)
            if totals is None:
                continue
            if (
                since <= when < until
                and _matches(cwd, match)
                and _selected("codex", session, sessions)
            ):
                row = report[("Codex", model)]
                row.requests += 1  # token events, not model responses
                row.sessions.add(session)
                for name, end, start in zip((*FIELDS, "reasoning"), totals, previous, strict=True):
                    setattr(row, name, getattr(row, name) + max(end - start, 0))
            previous = totals
    return dict(report)


def combine(*reports: Report) -> Report:
    merged: Report = defaultdict(Usage)
    for report in reports:
        for key, usage in report.items():
            merged[key].add(usage)
    return dict(merged)


def human(value: int) -> str:
    for limit, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "k")):
        if value >= limit:
            return f"{value / limit:.1f}{suffix}"
    return str(value)


def _count_label(host: str, usage: Usage) -> str:
    return f"{usage.requests} " + ("token events" if host == "Codex" else "responses")


def render_table(report: Report) -> str:
    if not report:
        return "No usage found in the window (check --since/--until and --match)."
    rows = [
        (
            "host",
            "model",
            "responses/events",
            "fresh input",
            "cache read",
            "cache write",
            "output",
            "reasoning (in output)",
        )
    ]
    for (host, model), usage in sorted(report.items()):
        rows.append(
            (
                host,
                model,
                _count_label(host, usage),
                *(human(getattr(usage, name)) for name in (*FIELDS, "reasoning")),
            )
        )
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    )


def render_line(report: Report) -> str:
    """One line for a PR body: tokens only, explicit that cost is not reported."""
    if not report:
        return "usage unavailable (no host log entries in the window)"
    parts = []
    for (host, model), usage in sorted(report.items()):
        parts.append(
            f"{host} {model}: {_count_label(host, usage)}, fresh input {human(usage.fresh_input)}, cache read {human(usage.cache_read)}, "
            f"cache write {human(usage.cache_write)}, output {human(usage.output)}, reasoning {human(usage.reasoning)} (in output)"
        )
    return "; ".join(parts) + " (tokens from host session logs; cost not reported)"


def render_json(
    report: Report,
    since: datetime,
    until: datetime,
    *,
    match: str = DEFAULT_MATCH,
    sessions: set[str] | None = None,
) -> str:
    return json.dumps(
        {
            "since": since.isoformat(),
            "until": until.isoformat(),
            "match": match,
            "selected_sessions": sorted(sessions or ()),
            "attribution_note": ATTRIBUTION_NOTE,
            "rows": [
                {
                    "host": host,
                    "model": model,
                    "requests": usage.requests,
                    "request_unit": "token_events" if host == "Codex" else "responses",
                    "responses": None if host == "Codex" else usage.requests,
                    "token_events": usage.requests if host == "Codex" else None,
                    "sessions": sorted(usage.sessions),
                    **{name: getattr(usage, name) for name in (*FIELDS, "reasoning")},
                }
                for (host, model), usage in sorted(report.items())
            ],
        },
        indent=2,
    )


def commit_time(ref: str) -> datetime:
    result = subprocess.run(
        ["git", "show", "-s", "--format=%cI", ref], capture_output=True, text=True, check=False
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise SystemExit(f"cannot read the commit time of {ref!r}: {result.stderr.strip()}")
    return parse_time(result.stdout.strip())


def session_selector(text: str) -> str:
    host, separator, identity = text.partition(":")
    if host not in ("claude", "codex") or not separator or not identity:
        raise argparse.ArgumentTypeError("expected claude:SESSION_ID or codex:SESSION_ID")
    return text


USAGE_HEADING = "## Model / usage"
NO_IDS = "UNAVAILABLE: session ids are not published"  # the repository is public
_FOOTER = "\U0001f916"  # the "Generated with" line stays last


def _field_span(lines: list[str], label: str) -> tuple[int, int] | None:
    """The lines of ``- label: value``, including its indented continuation lines."""
    for start, line in enumerate(lines):
        if re.match(rf"\s*[-*]\s*{re.escape(label)}\s*:", line, re.IGNORECASE):
            end = start + 1
            while end < len(lines) and lines[end][:1] in (" ", "\t") and lines[end].strip():
                end += 1
            return start, end
    return None


def fill_body(body: str, values: dict[str, str]) -> str:
    """Return ``body`` with the usage fields filled in. Written sessions, model and repair lines are kept."""
    lines = body.replace("\r\n", "\n").rstrip("\n").split("\n")
    heading = next(
        (i for i, line in enumerate(lines) if line.strip().lower() == USAGE_HEADING.lower()), None
    )
    if heading is None:
        footer = next((i for i, line in enumerate(lines) if line.startswith(_FOOTER)), len(lines))
        lines[footer:footer] = ["", USAGE_HEADING, ""]
        heading = footer + 1
    end = next(
        (
            i
            for i in range(heading + 1, len(lines))
            if re.match(r"#{1,2}\s", lines[i]) or lines[i].startswith(_FOOTER)
        ),
        len(lines),
    )
    section = lines[heading + 1 : end]

    def current(label: str) -> str:
        span = _field_span(section, label)
        if span is None:
            return ""
        text = " ".join(section[span[0] : span[1]]).split(":", 1)[1].strip()
        return "" if text.startswith(("<", "`<")) else text

    kept = ("Sessions", "Model and effort", "Repair passes and result")
    wanted = {
        label: value
        for label, value in {"Sessions": NO_IDS, **values}.items()
        if label not in kept or not current(label)
    }
    for label, value in wanted.items():
        line = f"- {label}: {value}"
        span = _field_span(section, label)
        if span:
            section[span[0] : span[1]] = [line]
        else:
            last = max((i + 1 for i, text in enumerate(section) if text.strip()), default=0)
            section[last:last] = [line] if last else ["", line]
    if end < len(lines) and section and section[-1].strip():
        section.append("")
    lines[heading + 1 : end] = section
    return "\n".join(lines) + "\n"


def _gh(arguments: list[str], payload: str | None = None) -> str:
    result = subprocess.run(
        ["gh", "api", *arguments],
        input=payload,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"gh could not reach the pull request: {result.stderr.strip()[:300]}")
    return result.stdout


def _read_marks(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _window_start(marks: dict, sessions: set[str], pr: str) -> datetime:
    """This pull request's earlier start, else where the sessions' last other pull request ended."""
    own = [marks[s][pr]["since"] for s in sessions if pr in marks.get(s, {})]
    if own:
        return min(map(parse_time, own))
    ends = [mark["until"] for s in sessions for mark in marks.get(s, {}).values()]
    return max(map(parse_time, ends), default=datetime(1970, 1, 1, tzinfo=UTC))


def _window_end(marks: dict, sessions: set[str], pr: str, since: datetime) -> datetime:
    """Now, or where a later pull request of these sessions starts (a rerun must not take its tokens)."""
    later = [
        start
        for session in sessions
        for other, mark in marks.get(session, {}).items()
        if other != pr and (start := parse_time(mark["since"])) > since
    ]
    return min(later, default=datetime.now(UTC))


def _first_record(bases: tuple[Path, ...], only: frozenset[str], since: datetime) -> datetime:
    stamps = (
        when
        for base in bases
        for path in _files(base, only)
        for record in _json_lines(path)
        if (when := _timestamp(record)) and when >= since
    )
    return min(stamps, default=since)


def fill_pull_request(args: argparse.Namespace) -> int:
    sessions = set(args.session)
    if not sessions and os.environ.get("CLAUDE_CODE_SESSION_ID"):
        sessions = {f"claude:{os.environ['CLAUDE_CODE_SESSION_ID']}"}
    if not sessions:
        raise SystemExit("no session id: pass --session claude:ID or codex:ID")
    only = frozenset(s.partition(":")[2] for s in sessions)
    pr = str(args.pr)
    marks = _read_marks(args.marks)
    since = parse_time(args.since) if args.since else _window_start(marks, sessions, pr)
    until = _window_end(marks, sessions, pr, since)
    match = args.match or ""
    report = combine(
        claude_usage(args.claude_dir, since, until, match, sessions, only),
        codex_usage(args.codex_dir, since, until, match, sessions, only),
    )
    if not report:
        raise SystemExit("no usage found for these sessions; the pull request was not changed")
    since = _first_record((args.claude_dir, args.codex_dir), only, since)
    host, model = max(report, key=lambda key: report[key].output)
    effort = os.environ.get("CLAUDE_EFFORT", "") if host == "Claude Code" else ""
    window = f"{since.isoformat(timespec='seconds')} to {until.isoformat(timespec='seconds')}"
    values = {
        "Model and effort": f"{model} {effort}".strip(),
        "Repair passes and result": "not recorded",
        "Measurement window": window,
        "Measured tokens": render_line(report),
    }
    path = f"repos/{args.repo}/pulls/{pr}"
    body = json.loads(_gh([path])).get("body") or ""
    new_body = fill_body(body, values)
    if args.dry_run:
        print(new_body)
        return 0
    _gh(["-X", "PATCH", path, "--input", "-"], json.dumps({"body": new_body}))
    for session in sessions:
        marks.setdefault(session, {})[pr] = {
            "since": since.isoformat(),
            "until": until.isoformat(),
        }
    args.marks.parent.mkdir(parents=True, exist_ok=True)
    args.marks.write_text(json.dumps(marks), encoding="utf-8")
    print(f"pull request {pr}: {values['Measured tokens']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    start = parser.add_mutually_exclusive_group()
    start.add_argument(
        "--since", help="window start, ISO 8601 (a value without a zone is local time)"
    )
    start.add_argument(
        "--since-commit",
        metavar="REF",
        help="post-commit window start at committer time; excludes earlier package work",
    )
    end = parser.add_mutually_exclusive_group()
    end.add_argument("--until", help="window end, ISO 8601 (default: now)")
    end.add_argument(
        "--until-commit", metavar="REF", help="window end at the committer time of this commit"
    )
    parser.add_argument(
        "--match",
        help=(
            f"only sessions whose cwd contains this text (default {DEFAULT_MATCH!r}; '' for all "
            "sessions; --pr defaults to ''). Without --pr, --since or --since-commit is required"
        ),
    )
    parser.add_argument("--claude-dir", type=Path, default=Path.home() / ".claude" / "projects")
    parser.add_argument("--codex-dir", type=Path, default=Path.home() / ".codex" / "sessions")
    parser.add_argument(
        "--session",
        action="append",
        type=session_selector,
        default=[],
        metavar="HOST:ID",
        help="restrict to claude:ID or codex:ID (repeat for a union); cwd filter still applies",
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--line", action="store_true", help="print one line for the PR 'Model / usage' section"
    )
    output.add_argument("--json", action="store_true", help="print machine-readable JSON")
    output.add_argument(
        "--pr", type=int, help="write this session's figures into this pull request"
    )
    parser.add_argument("--repo", default="{owner}/{repo}", help="with --pr: owner/name")
    parser.add_argument("--dry-run", action="store_true", help="with --pr: print, do not write")
    parser.add_argument(
        "--marks",
        type=Path,
        default=Path.home() / ".claude" / "usage_report_marks.json",
        help="with --pr: local file of what each session already reported",
    )
    args = parser.parse_args(argv)
    if args.pr is not None:
        return fill_pull_request(args)
    if not (args.since or args.since_commit):
        parser.error("--since or --since-commit is required (except with --pr)")
    args.match = DEFAULT_MATCH if args.match is None else args.match

    since = parse_time(args.since) if args.since else commit_time(args.since_commit)
    until = (
        parse_time(args.until)
        if args.until
        else commit_time(args.until_commit)
        if args.until_commit
        else datetime.now(UTC)
    )
    if until <= since:
        raise SystemExit("the window must end after it starts")
    sessions = set(args.session)
    report = combine(
        claude_usage(args.claude_dir, since, until, args.match, sessions),
        codex_usage(args.codex_dir, since, until, args.match, sessions),
    )
    if args.json:
        print(render_json(report, since, until, match=args.match, sessions=sessions))
    elif args.line:
        print(render_line(report))
    else:
        print(
            f"Usage from {since.isoformat(timespec='minutes')} to {until.isoformat(timespec='minutes')}"
        )
        print(render_table(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
