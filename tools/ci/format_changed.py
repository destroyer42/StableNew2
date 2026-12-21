"""Format only what a change touched (RUFF-FORMAT-NOISE).

    python tools/ci/format_changed.py            # format the Python files changed since the merge base with origin/main
    python tools/ci/format_changed.py --check    # list what would change; exit 1 if anything would (no writes)
    python tools/ci/format_changed.py --base HEAD~1

Never run ``ruff format`` on a folder or an old file: it rewrites lines the change did not touch and trips the ratchets.

* A new file, or a file the ruff ratchet already requires to be formatted (not in ``ruff_ratchet_baseline.json``
  ``format.files``), is formatted whole.
* A baselined (still unformatted) file is formatted only on the changed line ranges (``ruff format --range``, grown to whole statements because ruff only formats nodes the
  range fully covers), so the diff stays the size of the change and the file stays in the baseline.

Changes are the committed, staged, unstaged and untracked ones. Standard library plus the pinned ruff.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = Path(__file__).resolve().parent / "ruff_ratchet_baseline.json"
_HUNK = re.compile(r"^@@ -\S+ \+(?P<start>\d+)(?:,(?P<count>\d+))? @@")


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", check=False
    )
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def merge_base(root: Path, base: str) -> str:
    return _git(root, "merge-base", "HEAD", base).strip()


def parse_ranges(diff: str) -> dict[str, list[tuple[int, int]]]:
    """``{path: [(first_line, last_line), ...]}`` of added or changed lines in a ``git diff -U0``."""
    ranges: dict[str, list[tuple[int, int]]] = {}
    current: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else None
        elif current and (m := _HUNK.match(line)):
            start, count = int(m["start"]), int(m["count"] if m["count"] is not None else 1)
            if count:
                ranges.setdefault(current, []).append((start, start + count - 1))
    return ranges


def changed_files(root: Path, base: str) -> tuple[dict[str, list[tuple[int, int]]], set[str]]:
    """Existing changed ``.py`` files with their changed ranges, and the untracked (new, whole-file) ones."""
    mb = merge_base(root, base)
    ranges = parse_ranges(
        _git(root, "diff", "-U0", "--no-color", "--no-ext-diff", mb, "--", "*.py")
    )
    untracked = {
        p
        for p in _git(root, "ls-files", "--others", "--exclude-standard", "--", "*.py").splitlines()
        if p
    }
    ranges = {p: r for p, r in ranges.items() if (root / p).is_file()}
    return ranges, untracked


def _children(node: ast.AST) -> list[ast.stmt]:
    out: list[ast.stmt] = []
    for field in ("body", "orelse", "finalbody", "handlers", "cases"):
        out.extend(
            c
            for c in getattr(node, field, []) or []
            if isinstance(c, (ast.stmt, ast.excepthandler, ast.match_case))
        )
    return out


def _span(node: ast.AST) -> tuple[int, int]:
    decorators = getattr(node, "decorator_list", [])
    first = min([node.lineno, *(d.lineno for d in decorators)]) if hasattr(node, "lineno") else 0
    return first, getattr(node, "end_lineno", first)


def expand_hunk(tree: ast.AST, first: int, last: int) -> list[tuple[int, int]]:
    """Grow a changed range to whole statements: ruff's ``--range`` only formats nodes the range fully covers.

    A hunk inside a body descends to the innermost statements it touches; a hunk on a compound statement's header (or
    between its clauses) takes that whole statement.
    """
    spans: list[tuple[int, int]] = []

    def visit(parent: ast.AST) -> None:
        kids = [k for k in _children(parent) if _span(k)[0] <= last and _span(k)[1] >= first]
        if not kids:
            return
        covered = all(
            any(_span(k)[0] <= n <= _span(k)[1] for k in kids)
            for n in range(max(first, _span(kids[0])[0]), min(last, _span(kids[-1])[1]) + 1)
        )
        for kid in kids:
            inner = [c for c in _children(kid) if _span(c)[0] <= last and _span(c)[1] >= first]
            lo, hi = _span(kid)
            in_body = (
                bool(inner) and covered and all(_span(c)[0] > lo for c in inner) and first > lo
            )
            if inner and in_body and not isinstance(kid, (ast.Try, ast.If, ast.Match)):
                visit(kid)
            else:
                spans.append((lo, hi))

    visit(tree)
    return spans or [(first, last)]


def expanded_ranges(path: Path, hunks: list[tuple[int, int]]) -> list[tuple[int, int]]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return sorted(hunks)
    merged: list[tuple[int, int]] = []
    for lo, hi in sorted(r for h in hunks for r in expand_hunk(tree, *h)):
        if merged and lo <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    return merged


def load_unformatted(baseline: Path = BASELINE) -> set[str]:
    return set(json.loads(baseline.read_text(encoding="utf-8"))["format"]["files"])


def _ruff(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "ruff", *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def run(root: Path, base: str, check: bool, unformatted: set[str]) -> int:
    ranges, untracked = changed_files(root, base)
    whole = sorted({p for p in ranges if p not in unformatted} | untracked)
    partial = {p: r for p, r in sorted(ranges.items()) if p in unformatted and p not in untracked}
    status = 0
    if whole:
        done = _ruff(root, "format", *(["--check"] if check else []), *whole)
        if done.returncode:
            status = 1
            print((done.stdout + done.stderr).strip())
    for path, hunks in partial.items():
        # ruff reads the range end as line:1 (exclusive), hence last + 1. Bottom-up, so formatting one hunk never moves the line numbers of those still to do.
        for first, last in sorted(expanded_ranges(root / path, hunks), reverse=True):
            done = _ruff(
                root,
                "format",
                "--range",
                f"{first}-{last + 1}",
                *(["--check"] if check else []),
                path,
            )
            if done.returncode:
                status = 1
                print((done.stdout + done.stderr).strip())
                if check:
                    break
    if not whole and not partial:
        print("format_changed: no changed Python files")
    elif status == 0:
        print(f"format_changed: ok ({len(whole)} whole file(s), {len(partial)} range-formatted)")
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="write nothing; exit 1 if a changed file or range would change",
    )
    parser.add_argument(
        "--base",
        default="origin/main",
        help="ref to take the merge base with (default origin/main)",
    )
    args = parser.parse_args(argv)
    return run(ROOT, args.base, args.check, load_unformatted())


if __name__ == "__main__":
    raise SystemExit(main())
