"""AUDIT-25: the weekly coverage report. Standard library only; it gates nothing.

``coverage_report.py --data-dir DIR --shards N --out-dir OUT`` checks that every shard left coverage data, combines the
data with ``python -m coverage``, and writes one table per top-level package under ``src/`` as Markdown (also printed, so
the workflow can append it to the job summary) and JSON. A shard with no data fails the run (exit 1) and no table is
written: a partial number is never reported as the total. Line coverage only; branch coverage is off.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

SHARD_FILE = "coverage-shard-{index}.data"
ROOT_PACKAGE = "(src root)"


def shard_problems(data_dir: Path, shards: int) -> list[str]:
    """One line per shard whose coverage data is missing, empty or holds no measured lines."""

    problems: list[str] = []
    for index in range(shards):
        path = data_dir / SHARD_FILE.format(index=index)
        if not path.is_file() or path.stat().st_size == 0:
            problems.append(f"shard {index}: no coverage data ({path.name})")
            continue
        try:
            with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as db:
                (rows,) = db.execute("select count(*) from line_bits").fetchone()
        except sqlite3.Error as exc:
            problems.append(f"shard {index}: unreadable coverage data ({exc})")
            continue
        if not rows:
            problems.append(f"shard {index}: coverage data holds no measured lines")
    return problems


def package_of(path: str) -> str | None:
    """The top-level package of a ``src/...`` path, ``(src root)`` for a module directly in src, None outside src."""

    parts = path.replace("\\", "/").lstrip("./").split("/")
    if not parts or parts[0] != "src" or len(parts) < 2:
        return None
    return parts[1] if len(parts) > 2 else ROOT_PACKAGE


def summarize(report: Mapping[str, object]) -> dict[str, dict[str, int | float]]:
    """Statements, covered and missing lines per package of a ``coverage json`` report, plus a ``TOTAL`` row."""

    rows: dict[str, dict[str, int | float]] = {}
    files = report.get("files", {})
    assert isinstance(files, Mapping)
    for path, data in files.items():
        package = package_of(path)
        if package is None:
            continue
        summary = data["summary"]
        row = rows.setdefault(package, {"files": 0, "statements": 0, "covered": 0, "missing": 0})
        row["files"] += 1
        row["statements"] += int(summary["num_statements"])
        row["covered"] += int(summary["covered_lines"])
        row["missing"] += int(summary["missing_lines"])
    total = {
        key: sum(int(r[key]) for r in rows.values())
        for key in ("files", "statements", "covered", "missing")
    }
    rows = dict(sorted(rows.items()))
    rows["TOTAL"] = total  # type: ignore[assignment]
    for row in rows.values():
        row["percent"] = (
            round(100.0 * row["covered"] / row["statements"], 2) if row["statements"] else 100.0
        )
    return rows


def render(rows: Mapping[str, Mapping[str, int | float]], shards: int) -> str:
    lines = [
        "## Weekly coverage report (line coverage, branch coverage off)",
        "",
        f"Combined from {shards} census shards. Informational: no threshold, no required check.",
        "",
        "| Package | Files | Statements | Covered | Missing | Coverage |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, row in rows.items():
        label = f"**{name}**" if name == "TOTAL" else f"`{name}`"
        lines.append(
            f"| {label} | {row['files']} | {row['statements']} | {row['covered']} | {row['missing']} | {row['percent']:.2f}% |"
        )
    return "\n".join(lines) + "\n"


def combine(data_dir: Path, shards: int, out_dir: Path, root: Path) -> dict:
    """Combine the shard data and return the ``coverage json`` report (paths relative to the repository root)."""

    combined = out_dir / "coverage-combined.data"
    report = out_dir / "coverage.json"
    inputs = [str(data_dir / SHARD_FILE.format(index=i)) for i in range(shards)]
    coverage = [sys.executable, "-m", "coverage"]
    for command in (
        [*coverage, "combine", f"--data-file={combined}", "--keep", *inputs],
        [*coverage, "json", f"--data-file={combined}", "-o", str(report), "-q"],
    ):
        done = subprocess.run(
            command, cwd=root, capture_output=True, text=True, errors="replace", check=False
        )
        if done.returncode != 0:
            raise RuntimeError(f"{' '.join(command[2:4])} failed:\n{done.stdout}\n{done.stderr}")
    return json.loads(report.read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--shards", type=int, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)

    problems = shard_problems(args.data_dir, args.shards)
    if problems:
        sys.stderr.write(
            "coverage_report: no report written, a partial number is never the total\n"
        )
        sys.stderr.write("".join(f"  {p}\n" for p in problems))
        return 1
    args.out_dir.mkdir(parents=True, exist_ok=True)
    try:
        rows = summarize(combine(args.data_dir, args.shards, args.out_dir, args.root))
    except RuntimeError as exc:
        sys.stderr.write(f"coverage_report: {exc}\n")
        return 1
    text = render(rows, args.shards)
    (args.out_dir / "coverage-report.md").write_text(text, encoding="utf-8")
    (args.out_dir / "coverage-report.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
