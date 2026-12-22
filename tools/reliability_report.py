"""Read-only reliability report from the job repository, printed as Markdown.

Jobs by week; completed, failed and cancelled rates by backend, workflow (picture jobs by
their stages) and model; the most common error codes (without one, the message's error words); jobs returned to the
queue; duration percentiles; and the recorded RAM and VRAM peaks. It never writes to the database and
needs only the standard library, so any Python 3.10+ works.

    python tools/reliability_report.py --database state/jobs.sqlite3 --since 2026-12-01 [--json report.json]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def _load_report_module() -> ModuleType:
    """Load the report by file path so ``src`` (whose packages import the whole application) is never imported."""

    path = REPOSITORY_ROOT / "src" / "queue" / "reliability_report.py"
    spec = importlib.util.spec_from_file_location("reliability_report", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--database", type=Path, required=True, help="the jobs.sqlite3 file")
    parser.add_argument(
        "--since",
        type=date.fromisoformat,
        required=True,
        help="count jobs created on or after this date (YYYY-MM-DD; stored times are compared as written)",
    )
    parser.add_argument("--json", type=Path, help="also write the full report here as JSON")
    args = parser.parse_args(argv)

    if not args.database.is_file():
        print(f"No such database: {args.database}", file=sys.stderr)
        return 2
    if args.json and args.json.resolve() == args.database.resolve():
        print("--json must not be the database file", file=sys.stderr)
        return 2
    report_module = _load_report_module()
    connection = report_module.open_read_only(args.database)
    try:
        report = report_module.build_report(connection, args.since)
    finally:
        connection.close()
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    text = report_module.format_markdown(report)
    # A redirected Windows console cannot encode every model name; replace rather than fail after the whole read.
    encoding = sys.stdout.encoding or "utf-8"
    print(text.encode(encoding, "replace").decode(encoding))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
