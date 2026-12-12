"""AUDIT-09: how often an AI suggestion is applied, by suggestion kind and prompt frame version.

Read-only: it reads the content-free AI event log and prints counts and percentages; it writes nothing and prints no
request id. ::

    python -m tools.ai_suggestion_report [--ai-root C:/path/to/ai_root]

Desktop rows count a suggestion once something happened to it (applied, undone, dismissed or expired); advice that has
nothing to apply records nothing. The phone can only report that values were queued, so its rows count every delivered
suggestion, and one that was ignored reads the same as one that could not be used.

PHONE-AI-RESULTS adds whether the pictures and clips made from a suggestion were kept or deleted, from the job
repository, the evidence file and the publish ledger (``--jobs``, ``--records``, ``--ledger``; default: this app's),
all read-only.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ai_look_report import share  # noqa: E402

_PHONE_PREFIX = "phone-"


def summarise(records: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str, str], dict[str, int]]:
    """``(surface, kind, frame_version)`` to counts of suggestions: ``total`` and one per user action."""

    delivered: dict[str, tuple[str, str]] = {}
    followed: dict[str, tuple[str, str]] = {}
    actions: dict[str, set[str]] = {}
    for record in records:
        request_id, kind = record.get("request_id"), record.get("kind")
        if not isinstance(request_id, str) or not isinstance(kind, str):
            continue
        version = record.get("frame_version")
        group = (kind, version if isinstance(version, str) else "unrecorded")
        action = record.get("user_action")
        if isinstance(action, str):
            followed.setdefault(request_id, group)
            actions.setdefault(request_id, set()).add(action)
        elif record.get("outcome") == "suggestion":
            delivered[request_id] = group

    counted = {
        request_id: group
        for request_id, group in followed.items()
        if not request_id.startswith(_PHONE_PREFIX)
    }
    counted.update(
        (request_id, group)
        for request_id, group in delivered.items()
        if request_id.startswith(_PHONE_PREFIX) and group[0] != "image_review"
    )
    rows: dict[tuple[str, str, str], dict[str, int]] = {}
    for request_id, (kind, version) in counted.items():
        surface = "phone" if request_id.startswith(_PHONE_PREFIX) else "desktop"
        row = rows.setdefault(
            (surface, kind, version),
            dict.fromkeys(("total", "applied", "undone", "dismissed", "expired"), 0),
        )
        row["total"] += 1
        for action in actions.get(request_id, ()):
            if action in row:
                row[action] += 1
    return rows


def lines(rows: Mapping[tuple[str, str, str], Mapping[str, int]]) -> list[str]:
    if not rows:
        return ["No suggestion follow-ups recorded yet."]
    text: list[str] = []
    for (surface, kind, version), row in sorted(rows.items()):
        text.append(f"{surface}  {kind}  {version}")
        text.append(f"  Applied: {share(row['applied'], row['total'])}")
        if surface == "desktop":
            text.append(
                f"  Undone after applying: {row['undone']}; dismissed: {row['dismissed']};"
                f" expired: {row['expired']}"
            )
    return text


def outcome_lines(
    records: Path | None, jobs: Path | None, ledger: Path | None, ai_root: Path | None
) -> list[str]:
    """Kept or deleted, for jobs made from a suggestion (PHONE-AI-RESULTS)."""

    from src.gui.controllers.keep_rates_loader import load_suggestion_outcomes
    from src.learning.learning_paths import get_learning_records_path
    from src.learning.suggestion_outcomes import report_lines
    from src.state.workspace_paths import workspace_paths

    database = jobs or workspace_paths.job_repository()
    if not database.is_file():
        return ["Kept or deleted: no job database found."]
    try:
        rows = load_suggestion_outcomes(
            records or get_learning_records_path(create_parent=False),
            database,
            ledger_path=ledger,
            ai_root=ai_root,
        )
    except (OSError, ValueError, sqlite3.Error):
        return ["Kept or deleted: a source could not be read."]
    return report_lines(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--ai-root", type=Path, default=None, help="AI assist root (default: this PC's)"
    )
    parser.add_argument("--records", type=Path, default=None, help="Learning evidence file")
    parser.add_argument("--jobs", type=Path, default=None, help="job repository")
    parser.add_argument("--ledger", type=Path, default=None, help="phone publish ledger")
    args = parser.parse_args(argv)

    from src.ai_assist.events import EventLog
    from src.ai_assist.paths import events_path, resolve_ai_root

    log = EventLog(events_path(resolve_ai_root(args.ai_root)))
    print("\n".join(lines(summarise(log.tail(sys.maxsize)))))
    print()
    print("\n".join(outcome_lines(args.records, args.jobs, args.ledger, args.ai_root)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
