"""Which phone browser test files one part of the ``phone-e2e`` CI matrix runs (CI-PHONE-E2E-TIME).

Whole files, split by ``census_weights`` (longest first) over the times in ``phone_e2e_timings.json``. Those times are
estimates read from job logs and only affect the balance: the files come from the folder, so a new one is run by exactly
one part with nothing to list. Prints one path per line. Standard library only.

PHONE-E2E-STEADY: the files in ``UNSTEADY`` are those that fail without a real phone fault. ``--without-unsteady``
leaves them out; ``validation_plan.py`` (``phone_unsteady``) says when, so they run nightly and on pull requests that
change the phone's own files. List a file only while it fails that way; the list is empty now.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import census_weights

ROOT = Path(__file__).resolve().parents[2]
FOLDER = "tests/phone_e2e"
TIMINGS = "tools/ci/phone_e2e_timings.json"
UNSTEADY: tuple[str, ...] = ()


def test_files(root: Path = ROOT) -> list[str]:
    """Every test file of the browser suite, by either of pytest's default name patterns."""

    folder = root / FOLDER
    found = {*folder.rglob("test_*.py"), *folder.rglob("*_test.py")}
    return sorted(path.relative_to(root).as_posix() for path in found)


def parts(count: int, root: Path = ROOT) -> list[list[str]]:
    timings = census_weights.load_timings(root / TIMINGS)
    return census_weights.weighted_partition(test_files(root), count, timings)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shards", type=int, required=True, help="how many parts there are")
    parser.add_argument("--shard", type=int, required=True, help="which one, from 0")
    parser.add_argument("--without-unsteady", action="store_true", help="leave UNSTEADY out")
    args = parser.parse_args(argv)
    if not 0 <= args.shard < args.shards:
        parser.error(f"--shard must be in 0..{args.shards - 1}")
    files = parts(args.shards)[args.shard]
    if args.without_unsteady:
        # Left out after the split, so that a file stays in the same part either way.
        files = [path for path in files if path not in UNSTEADY]
    if not files:
        # pytest with no file arguments would collect something else entirely.
        parser.error(f"part {args.shard} of {args.shards} has no test files")
    print("\n".join(files))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
