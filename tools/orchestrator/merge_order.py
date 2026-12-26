"""Before a merge: which open pull requests changed a file that main has changed since their CI ran?

python tools/orchestrator/merge_order.py [<number> ...] [--repo owner/name]

A clean trial merge shows that the text combines, not that the code still works. For each pull request named
here, merge main into it and let CI pass again before merging. Read only, apart from fetching main.
Environment: STABLENEW_REPO, STABLENEW_GH_ACCOUNT, STABLENEW_WORKFLOW (default "StableNew CI").
(tools/ci/merge_age.py is different: it says, inside a CI run, how old that run's own test merge is.)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from collections.abc import Iterable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(command: Sequence[str], env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        command, cwd=ROOT, env=env, check=True, capture_output=True, encoding="utf-8"
    ).stdout


def overlap(pull_files: Iterable[str], main_files: Iterable[str]) -> list[str]:
    return sorted(set(pull_files) & set(main_files))


def gh_environment() -> dict[str, str]:
    env = dict(os.environ)
    account = env.get("STABLENEW_GH_ACCOUNT")
    if account:
        env["GH_TOKEN"] = _run(["gh", "auth", "token", "--user", account]).strip()
    return env


def main_files_since(moment: str, base: str) -> list[str]:
    """Files that commits which reached ``base`` after ``moment`` changed."""

    log = _run(
        ["git", "log", "--first-parent", "--diff-merges=first-parent", f"--since={moment}"]
        + ["--name-only", "--format=", base]
    )
    return [line for line in log.splitlines() if line]


def ci_started(runs: Sequence[dict[str, str]]) -> str | None:
    """The newest run's creation time: a rerun of its jobs keeps both that time and its old test merge."""

    return max((run["createdAt"] for run in runs), default=None)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("numbers", nargs="*", type=int, help="default: every open pull request")
    parser.add_argument("--repo", default=os.environ.get("STABLENEW_REPO"))
    parser.add_argument("--base", default="origin/main")
    args = parser.parse_args(argv)
    env = gh_environment()
    where = ["--repo", args.repo] if args.repo else []
    workflow = env.get("STABLENEW_WORKFLOW", "StableNew CI")
    _run(["git", "fetch", "-q", "origin", "main"])
    numbers = args.numbers or [
        item["number"]
        for item in json.loads(
            _run(["gh", "pr", "list", *where, "--limit", "100", "--json", "number"], env)
        )
    ]
    stale = 0
    for number in numbers:
        pull = json.loads(
            _run(["gh", "pr", "view", str(number), *where, "--json", "headRefOid"], env)
        )
        runs = json.loads(
            _run(
                ["gh", "run", "list", *where, "--workflow", workflow]
                + ["--commit", pull["headRefOid"], "--json", "createdAt"],
                env,
            )
        )
        started = ci_started(runs)
        if started is None:
            print(number, "NO CI RUN for its head")
            stale += 1
            continue
        files = _run(["gh", "pr", "diff", str(number), *where, "--name-only"], env).splitlines()
        both = overlap(files, main_files_since(started, args.base))
        if both:
            stale += 1
            print(number, "RERUN: main changed since its CI ran:", ", ".join(both))
        else:
            print(number, "ok")
    return 1 if stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
