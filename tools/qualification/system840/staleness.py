"""Flag ledger rows whose evidence is older than the code or recipe they cover.

python -m tools.qualification.system840.staleness [--check] [--json]

A row covers its ``reachability.modules`` plus any path in an optional ``covers`` list.  Its evidence date is the
newest applicable canonical run, or failing that the newest applicable physical evidence; rows with neither claim
nothing a code change could invalidate.  A row is stale when a covered path was committed on a later day.  A flag
never changes a status: it says which rows deserve a new run.  Without ``--check`` the exit code is always 0.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from tools.qualification.system840 import ledger as ledger_mod

#: paths -> (commit date ``YYYY-MM-DD``, short SHA) of the newest commit touching any of them, or None.
LastChange = Callable[[Sequence[str]], "tuple[str, str] | None"]


@dataclass(frozen=True)
class Stale:
    capability: str
    status: str
    evidence_date: str
    code_date: str
    commit: str


def evidence_date(entry: ledger_mod.Entry) -> str | None:
    items = ledger_mod.applicable_physical(entry)
    runs = [e for e in items if ledger_mod.is_canonical_run(e)]
    # A month-only date ("2026-10") cannot show it is newer than anything within that month: count it as the 1st.
    dates = [f"{e['date']}-01" if len(e["date"]) == 7 else e["date"] for e in runs or items]
    return max(dates, default=None)


def covered_paths(entry: ledger_mod.Entry) -> list[str]:
    reach = entry.data.get("reachability") or {}
    return [*(reach.get("modules") or []), *(entry.data.get("covers") or [])]


def find_stale(ledger: ledger_mod.Ledger, last_change: LastChange) -> list[Stale]:
    found = []
    for entry in ledger:
        proven, paths = evidence_date(entry), covered_paths(entry)
        if proven is None or not paths:
            continue
        change = last_change(paths)
        if change and change[0] > proven:
            found.append(Stale(entry.id, entry.status.value, proven, change[0], change[1]))
    return found


def _git(repo_root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo_root, capture_output=True, text=True, check=True, timeout=60
    ).stdout.strip()


def git_last_change(repo_root: Path) -> LastChange:
    def last_change(paths: Sequence[str]) -> tuple[str, str] | None:
        line = _git(repo_root, "log", "-1", "--format=%cs %h", "--", *paths)
        if not line:
            return None
        day, sha = line.split()
        return day, sha

    return last_change


def main(argv: Sequence[str] | None = None, *, repo_root: Path = ledger_mod.REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(prog="qual840-staleness")
    parser.add_argument("--check", action="store_true", help="exit 1 when any row is stale")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if _git(repo_root, "rev-parse", "--is-shallow-repository") == "true":
            print("staleness not judged: this clone has no history (fetch-depth: 0 is needed)")
            return 0
        stale = find_stale(ledger_mod.load_ledger(), git_last_change(repo_root))
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"staleness not judged: git failed ({exc})")
        return 1 if args.check else 0
    if args.json:
        print(json.dumps([asdict(s) for s in stale], indent=2))
    else:
        print(f"{len(stale)} ledger row(s) have code newer than their evidence")
        for s in stale:
            print(
                f"  STALE {s.capability} [{s.status}]: evidence {s.evidence_date}, "
                f"code {s.code_date} ({s.commit})"
            )
    return 1 if args.check and stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
