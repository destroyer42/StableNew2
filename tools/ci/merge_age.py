"""One line for the job summary: how far a pull request's test merge is behind its base branch (PR-RUN-OLD-MAIN).

GitHub builds the test merge of a pull request late, so a run can fail on a fault the base branch has already fixed.
Information only: it always exits 0. Standard library only.

    python3 tools/ci/merge_age.py [--base origin/main]
"""

from __future__ import annotations

import argparse
import subprocess
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, encoding="utf-8"
    ).stdout.strip()


def line(base: str, *, root: Path = ROOT) -> str:
    """The sentence for the checked-out test merge; its first parent is the base commit it was built on."""

    name = base.removeprefix("origin/")
    try:
        if len(_git(root, "rev-list", "--parents", "-n", "1", "HEAD").split()) != 3:
            return "Test merge: the checked-out commit is not a merge, so its age is unknown."
        behind = int(_git(root, "rev-list", "--count", "--first-parent", f"HEAD^1..{base}"))
        built_on = _git(root, "rev-parse", "--short", "HEAD^1")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        return f"Test merge: its age is unknown ({type(exc).__name__})."
    if not behind:
        return f"Test merge: built on the newest {name} ({built_on})."
    return (
        f"Test merge: built on {name} at {built_on}, {behind} merge(s) behind its tip. "
        "Rerunning failed jobs keeps this old merge; only a new run can use a newer one."
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main")
    print(line(parser.parse_args(argv).base))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
