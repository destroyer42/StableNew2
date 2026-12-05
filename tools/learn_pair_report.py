"""LEARN-PAIR P1a: how many clips join to their source picture and its txt2img prompt, and why the rest do not.

Read-only. It opens the job repository ``mode=ro``, reads the evidence file and the picture files for reading only, and
writes nothing except the report file named by ``--out``. The report holds counts, closed values and job ids; it never
contains prompt text. Run it from any checkout, pointing ``--app-root`` at the checkout the app runs from (recorded
picture paths are relative to it)::

    python -m tools.learn_pair_report --app-root C:/path/to/app --out C:/path/to/report.txt

Design: ``docs/work_packages/LEARN-PAIR_picture_to_clip_preference_design.md`` section 3.7 (P1a).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

#: Folders of the app being read that the report may never be written into.
PROTECTED_FOLDERS = ("state", "data", "output")


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
    except ValueError:
        return False
    return True


def refuse_output(out: Path, *, app_root: Path, database: Path, records: Path) -> str:
    """Why ``out`` may not be written ("" when it may): never the app's own state, data or output, or an input."""

    if out in (database, records) or out.suffix.lower() in (".sqlite3", ".db", ".jsonl", ".json"):
        return "the report path would overwrite an input or a data file"
    for name in PROTECTED_FOLDERS:
        if _inside(out, (app_root / name).resolve()):
            return f"the report path is inside the app's {name} folder"
    return ""


def build_report(
    database: Path, records: Path, app_root: Path, *, header: tuple[str, ...] = ()
) -> str:
    from src.learning.clip_pair_sources import RepositorySources
    from src.learning.clip_pair_summary import read_verdicts, render_report, summarize
    from src.learning.clip_pairs import join_clip
    from src.learning.decision_rates import read_current_decisions

    decisions = read_current_decisions(records)
    verdicts = read_verdicts(records)
    with RepositorySources(database, app_root=app_root, decisions=decisions) as sources:
        pairs = [
            join_clip(job_id, snapshot, sources) for job_id, snapshot in sources.clip_snapshots()
        ]
    return render_report(summarize(pairs, verdicts), header=header)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--app-root", type=Path, required=True, help="the checkout the app runs from"
    )
    parser.add_argument("--repository", type=Path, help="default <app-root>/state/jobs.sqlite3")
    parser.add_argument(
        "--records", type=Path, help="default <app-root>/data/learning/learning_records.jsonl"
    )
    parser.add_argument("--out", type=Path, required=True, help="the one file this command writes")
    args = parser.parse_args(argv)

    root = args.app_root.resolve()
    database = (args.repository or root / "state" / "jobs.sqlite3").resolve()
    records = (args.records or root / "data" / "learning" / "learning_records.jsonl").resolve()
    out = args.out.resolve()
    if not database.is_file():
        print(f"No job repository at {database}")
        return 1
    if reason := refuse_output(out, app_root=root, database=database, records=records):
        print(f"Refused: {reason}.")
        return 2
    text = build_report(database, records, root)
    from src.utils.atomic_io import atomic_write_text

    out.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(out, text)
    print(text, end="")
    print(f"Report written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
