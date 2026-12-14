"""Keep proposed work from getting lost: check docs/roadmap/ROADMAP.md and print a digest of it.

    python tools/ci/roadmap_check.py                          # check; exit 1 and print each problem
    python tools/ci/roadmap_check.py --digest                 # what is merged but still listed, waits on Rob, is ready
    python tools/ci/roadmap_check.py --digest --ref origin/main --root <checkout>

The check fails when an id open on the merge base is neither open nor closed now, or when a package prompt and its row do
not match. ``--ref`` reads the roadmap from that commit instead of the working tree, so a stale checkout does not matter;
the session-start hook on the owner's PC uses it. Standard library only: ``tools/ci/ci_truth.py`` runs this too.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NamedTuple

ROADMAP = "docs/roadmap/ROADMAP.md"
FOLDER = "docs/roadmap/"
STATES = ("ready", "waits", "rob", "held")
OPEN_HEADER = ["Id", "Outcome", "State", "Waits on", "Detail"]
CLOSED_HEADER = ["Id", "How it closed"]
_ID = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+")
_LINK = re.compile(r"\]\(([^)#\s]+)")
_PROMPT = re.compile(r"^### ([A-Z0-9-]+)\. ", re.MULTILINE)
_RECONCILED = re.compile(r"^Reconciled with main at: ([0-9a-f]{7,40})$", re.MULTILINE)


class Row(NamedTuple):
    id: str
    outcome: str
    state: str
    waits: str
    detail: str


class Roadmap(NamedTuple):
    open: list[Row]
    closed: dict[str, str]
    reconciled: str | None
    problems: list[str]


def parse(text: str) -> Roadmap:
    """Read the tables. Anything that looks like a table but is malformed is a problem, never silently skipped."""

    rows: list[Row] = []
    closed: dict[str, str] = {}
    problems: list[str] = []
    header: list[str] | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.startswith("|"):
            header = None
            continue
        cells = [cell.strip() for cell in line.strip().split("|")[1:-1]]
        where = f"{ROADMAP} line {number}"
        if header is None:
            header = cells
            if cells not in (OPEN_HEADER, CLOSED_HEADER):
                problems.append(
                    f"{where}: a table needs the columns {OPEN_HEADER} or {CLOSED_HEADER}"
                )
        elif set("".join(cells)) <= set("-: "):
            continue
        elif len(cells) != len(header):
            problems.append(f"{where}: {len(cells)} cells, expected {len(header)}")
        elif not _ID.fullmatch(cells[0]):
            problems.append(f"{where}: `{cells[0]}` is not an id such as VIDEO-05A")
        elif cells[0] in closed or any(row.id == cells[0] for row in rows):
            problems.append(f"{where}: {cells[0]} is listed twice")
        elif header == CLOSED_HEADER:
            closed[cells[0]] = cells[1]
            if not cells[1]:
                problems.append(f"{where}: say how {cells[0]} closed (pull request or Rob's words)")
        elif header == OPEN_HEADER:
            row = Row(*cells)
            rows.append(row)
            if row.state not in STATES:
                problems.append(f"{where}: state `{row.state}` is not one of {', '.join(STATES)}")
            if not row.outcome:
                problems.append(f"{where}: {row.id} has no outcome")
            if row.state != "ready" and not row.waits:
                problems.append(f"{where}: {row.id} is `{row.state}`, so say what it waits on")
            if not _LINK.search(row.detail):
                problems.append(f"{where}: {row.id} needs a link to its prompt or research")
    reconciled = _RECONCILED.search(text)
    if reconciled is None:
        problems.append(f"{ROADMAP} needs one line `Reconciled with main at: <commit>`")
    return Roadmap(rows, closed, reconciled[1] if reconciled else None, problems)


def _git(root: Path, *args: str) -> str | None:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    return result.stdout.decode("utf-8", "replace") if result.returncode == 0 else None


def base_text(root: Path) -> str | None:
    """The roadmap on the merge base with main, or None when there is no such commit or file (a shallow CI job)."""

    for ref in ("origin/main", "main"):
        base = _git(root, "merge-base", "HEAD", ref)
        if base:
            return _git(root, "show", f"{base.strip()}:{ROADMAP}")
    return None


def problems(root: Path, base: str | None = None) -> list[str]:
    path = root / ROADMAP
    if not path.is_file():
        return [f"{ROADMAP} is missing: it holds every open piece of proposed work"]
    roadmap = parse(path.read_text(encoding="utf-8"))
    found = list(roadmap.problems)

    prompts: dict[str, str] = {}
    for file in sorted((root / FOLDER).glob("packages-*.md")):
        for name in _PROMPT.findall(file.read_text(encoding="utf-8")):
            if name in prompts:
                found.append(f"{name} has two prompts: {prompts[name]} and {file.name}")
            prompts[name] = file.name
    for row in roadmap.open:
        targets = _LINK.findall(row.detail)
        for target in targets:
            if "://" not in target and not (path.parent / target).resolve().is_file():
                found.append(f"{row.id} links to {target}, which does not exist")
        for target in targets:
            if target.startswith("packages-") and prompts.get(row.id) != target:
                found.append(f"{row.id} says its prompt is in {target}, but it is not there")
    open_ids = {row.id for row in roadmap.open}
    for name, file_name in prompts.items():
        if name not in open_ids:
            found.append(
                f"{FOLDER}{file_name} has a prompt for {name}, which has no open row: add the row or drop the prompt"
            )

    base = base_text(root) if base is None else base
    if base:
        for row in parse(base).open:
            if row.id not in open_ids and row.id not in roadmap.closed:
                found.append(
                    f"{row.id} was open on main and is gone: keep its row, or add it to Closed with the pull request or Rob's words"
                )
    return found


def merged_but_open(rows: Sequence[Row], subjects: Sequence[str]) -> list[str]:
    """``ID (#n)`` for every open id that a commit subject names. ``VIDEO-01 part B`` counts as VIDEO-01B."""

    hits = []
    for subject in subjects:
        text = re.sub(r"(?i)(-\d+) \(?part ([A-Z])\b\)?", lambda m: m[1] + m[2].upper(), subject)
        number = re.search(r"\(#\d+\)\s*$", subject)
        named = set(_ID.findall(text))
        hits += [
            f"{row.id} {number[0].strip() if number else ''}".strip()
            for row in rows
            if row.id in named
        ]
    return hits


def digest(roadmap: Roadmap, subjects: Sequence[str] | None) -> str:
    by_state: dict[str, list[str]] = {state: [] for state in STATES}
    for row in roadmap.open:
        by_state.setdefault(row.state, []).append(row.id)
    lines = [
        f"StableNew roadmap ({ROADMAP} on main): {len(roadmap.open)} open items; "
        + ", ".join(f"{len(ids)} {state}" for state, ids in by_state.items())
        + "."
    ]
    if subjects is None:
        lines.append("Could not read what has merged since it was last reconciled.")
    else:
        merged = merged_but_open(roadmap.open, subjects)
        lines.append(
            f"Commits on main since it was reconciled: {len(subjects)}. Named there but still open here: "
            + (", ".join(merged) + " (close them, or say what is left)." if merged else "none.")
        )
    lines.append("Waiting on Rob: " + (", ".join(by_state["rob"]) or "none") + ".")
    lines.append("Ready for a free slot: " + (", ".join(by_state["ready"]) or "none") + ".")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check or summarise docs/roadmap/ROADMAP.md")
    parser.add_argument(
        "--digest", action="store_true", help="print a short summary instead of checking"
    )
    parser.add_argument("--ref", help="with --digest: read the roadmap from this commit")
    parser.add_argument("--root", type=Path, help="the checkout (default: this file's)")
    args = parser.parse_args(argv)
    root: Path = args.root or Path(__file__).resolve().parents[2]
    if not args.digest:
        found = problems(root)
        for problem in found:
            print(f"roadmap: {problem}", file=sys.stderr)
        if not found:
            print("roadmap OK")
        return 1 if found else 0
    read: Callable[[], str | None] = (
        (lambda: _git(root, "show", f"{args.ref}:{ROADMAP}"))
        if args.ref
        else (
            lambda: (root / ROADMAP).read_text(encoding="utf-8")
            if (root / ROADMAP).is_file()
            else None
        )
    )
    text = read()
    if text is None:
        print(f"no {ROADMAP} at {args.ref or root}", file=sys.stderr)
        return 1
    roadmap = parse(text)
    log = _git(root, "log", "--format=%s", f"{roadmap.reconciled}..{args.ref or 'HEAD'}")
    print(digest(roadmap, None if log is None else log.splitlines()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
