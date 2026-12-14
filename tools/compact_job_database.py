"""Store the repeated records of old job results once, then compact the job database. StableNew must be closed.

Without --apply it is a dry run: it changes nothing in the database, writes the list of jobs it would change, and prints
the list's code. With --apply it needs that list and that code, makes a checked backup first, and deletes no job.

    python tools/compact_job_database.py --database state/jobs.sqlite3 --list compact-list.csv
    python tools/compact_job_database.py --database state/jobs.sqlite3 --list compact-list.csv --apply --code <code>

Run it with StableNew's own Python (.venv). The owner runs it; nothing in StableNew, its tests or CI runs it on a real
database. Design: docs/roadmap/research/job_database_trim.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BACKUP_DIR = Path(r"D:\StableNew-Backups")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--database", type=Path, required=True, help="the jobs.sqlite3 file")
    parser.add_argument(
        "--list",
        type=Path,
        required=True,
        dest="list_path",
        help="the job list: a dry run writes it, --apply reads it",
    )
    parser.add_argument("--apply", action="store_true", help="change the database as the list says")
    parser.add_argument("--code", help="with --apply: the code the dry run printed for the list")
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=DEFAULT_BACKUP_DIR,
        help=f"where the backup goes (default {DEFAULT_BACKUP_DIR})",
    )
    args = parser.parse_args(argv)
    if args.apply != bool(args.code):
        parser.error("--apply and --code go together")

    sys.path.insert(0, str(ROOT))
    from src.queue import job_database_compact

    try:
        if args.apply:
            job_database_compact.apply(args.database, args.list_path, args.code, args.backup_dir)
        else:
            job_database_compact.dry_run(args.database, args.list_path, args.backup_dir)
    except (job_database_compact.CompactionStopped, KeyboardInterrupt) as stop:
        print(f"STOPPED: {str(stop) or 'you interrupted it'}", file=sys.stderr)
        print(
            'Unless a line above says "Done.", the job database holds exactly the jobs it held before.',
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
