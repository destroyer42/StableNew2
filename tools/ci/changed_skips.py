"""A skip added by a changed test file is reported before the full run adds it up (``skip_baseline.json``).

The ceilings count the whole hosted census, which a pull request's selected tests never reach. So this runs the changed
test files of the change and their versions at the fork point, and fails when a group's count rose by more than the
change raised that group's ceiling (tool tests: its ``tool_ceiling``). It also fails when a group has no ``note``, or
when a raised limit keeps the old one: each group states its own reason, so two changes to different groups do not
clash. A pull request job runs it on the hosted runner; the local gate runs it with
``--local``, where FFmpeg and Windows skips differ from the hosted runner and only warn.

    python tools/ci/changed_skips.py [--base origin/main] [--local]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import affected_tests  # noqa: E402
import census_shards  # noqa: E402
import skip_ceiling  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = f"tools/ci/{skip_ceiling.BASELINE.name}"
#: Groups this PC cannot count the way the hosted Linux runner does.
PC_DIFFERS = (skip_ceiling.FFMPEG_GROUP, "windows only")

Reasons = list[tuple[str, int]]
#: Counted per kind of test, see ``skip_ceiling.reasons_by_kind``.
Kinds = dict[str, Reasons]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, encoding="utf-8"
    ).stdout


def changed_test_files(fork: str, *, root: Path = ROOT) -> tuple[list[str], list[str]]:
    """``(at the fork, now)``: the test files that differ, deleted ones only in the first list."""

    paths = [
        path
        for path in affected_tests.changed_files(fork, root=root)
        if path.startswith("tests/")
        and path.rsplit("/", 1)[-1].startswith("test_")
        and path.endswith(".py")
    ]
    existed = set(_git(root, "ls-tree", "-r", "--name-only", fork, "--", "tests").splitlines())
    active = set(census_shards.active_test_files(root))
    return [p for p in paths if p in existed], [p for p in paths if p in active]


def run_skips(tree: Path, files: Sequence[str], work: Path, label: str) -> Kinds:
    """The skips per kind of ``files`` in ``tree``, run as the hosted census would."""

    argsfile, xml = work / f"{label}.args", work / f"{label}.xml"
    argsfile.write_text("\n".join(files) + "\n", encoding="utf-8")
    ran = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            *census_shards.pytest_args(),
            "-p",
            "no:cacheprovider",
            "--continue-on-collection-errors",
        ]
        + [f"--basetemp={work / ('pytest-' + label)}", f"--junitxml={xml}", f"@{argsfile}"],
        cwd=tree,
        env={**os.environ, affected_tests.CI_PARITY_ENV: "1", "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        errors="replace",
    )
    # Failures are the test run's business; a run that did not finish must not count as "no skips".
    if ran.returncode not in (0, 1, 5) or not xml.is_file():
        raise RuntimeError(f"{label}: pytest did not finish\n{ran.stdout[-3000:]}\n{ran.stderr}")
    return skip_ceiling.reasons_by_kind(xml, tree)


def name_line(text: str, name: str) -> int:
    """The line of ``skip_baseline.json`` that names group ``name`` (0 if none)."""

    lines = enumerate(text.splitlines(), 1)
    return next((i for i, line in lines if f'"name": "{name}"' in line), 0)


def ceiling_line(text: str, name: str, key: str = skip_ceiling.APP_KEY) -> int:
    """The line of ``skip_baseline.json`` that holds the ``key`` of group ``name`` (the group list's end if none)."""

    lines = text.splitlines()
    named = name_line(text, name) - 1
    if named < 0:
        return len(lines)
    return next((i + 1 for i in range(named, len(lines)) if f'"{key}"' in lines[i]), named + 1)


def note_problems(
    base_groups: Sequence[dict], groups: Sequence[dict], baseline_text: str
) -> list[str]:
    """A sentence per group without a ``note``, or with a raised limit and the note it had before."""

    old = {g["name"]: g for g in base_groups}
    found = []
    for group in groups:
        name, note = group["name"], str(group.get("note") or "").strip()
        where = f"the group that starts on line {name_line(baseline_text, name)} of {BASELINE_PATH}"
        if not note:
            found.append(f"skip ceiling: group '{name}' has no note: add one to {where}.")
            continue
        was = old.get(name)
        if was is None or note != str(was.get("note") or "").strip():
            continue
        raised = [
            f"{key} {was.get(key, 0)} -> {group.get(key, 0)}"
            for key in (skip_ceiling.APP_KEY, skip_ceiling.TOOL_KEY)
            if int(group.get(key, 0)) > int(was.get(key, 0))
        ]
        if raised:
            found.append(
                f"skip ceiling: group '{name}' raises {' and '.join(raised)} with an unchanged note: "
                f"say why in the note of {where}."
            )
    return found


def problems(
    before: Reasons,
    after: Reasons,
    groups: Sequence[skip_ceiling.Group],
    base_ceilings: dict[str, int],
    baseline_text: str,
    key: str = skip_ceiling.APP_KEY,
) -> dict[str, str]:
    """``{group: sentence}`` for every group whose skips rose by more than its ceiling did."""

    old, new = skip_ceiling.counts(before, groups), skip_ceiling.counts(after, groups)
    ceilings = {g.name: g.ceiling for g in groups}
    found = {}
    for name, count in new.items():
        added = count - old[name]
        ceiling = ceilings.get(name, 0)
        raised = max(ceiling - base_ceilings.get(name, ceiling), 0)
        if added <= raised:
            continue
        where = f"line {ceiling_line(baseline_text, name, key)} of {BASELINE_PATH}"
        change = (
            f'set "{key}": {ceiling + added - raised} on {where}'
            if name in ceilings
            else f"add a group for the reason before {where}"
        )
        found[name] = (
            f"skip ceiling: the changed test files add {added} skips in group '{name}' "
            f"({old[name]} -> {count}) and this change raises its {key} by {raised}: "
            f"if the skips are intended, {change}, and say why in that group's note."
        )
    return found


def check(
    base: str,
    *,
    root: Path = ROOT,
    work: Path,
    local: bool = False,
    run: Callable[[Path, Sequence[str], Path, str], Kinds] = run_skips,
) -> int:
    fork = _git(root, "merge-base", base, "HEAD").strip()
    before_files, after_files = changed_test_files(fork, root=root)
    text = (root / BASELINE_PATH).read_text(encoding="utf-8")
    base_groups = json.loads(_git(root, "show", f"{fork}:{BASELINE_PATH}"))["groups"]
    unexplained = note_problems(base_groups, json.loads(text)["groups"], text)
    for sentence in unexplained:
        print(sentence)
    after = run(root, after_files, work, "after") if after_files else {}
    if not any(after.values()):
        print("changed skips: the changed test files skip nothing that can be counted here")
        return 1 if unexplained else 0
    before: Kinds = {}
    if before_files:
        tree = work / "base-tree"
        _git(root, "worktree", "add", "-q", "--detach", str(tree), fork)
        try:
            before = run(tree, before_files, work, "before")
        finally:
            _git(root, "worktree", "remove", "--force", str(tree))
    found = []
    for key, reasons in after.items():
        base_ceilings = {g["name"]: int(g.get(key, 0)) for g in base_groups}
        groups = skip_ceiling.load(root / BASELINE_PATH, key)
        found += problems(before.get(key, []), reasons, groups, base_ceilings, text, key).items()
    failed = bool(unexplained)
    for name, sentence in found:
        if local and name in PC_DIFFERS:
            print(
                f"WARNING (this PC counts '{name}' skips differently from the hosted runner, "
                f"so this does not fail here): {sentence}"
            )
        else:
            failed = True
            print(sentence)
    if local:
        print(
            "changed skips: FFmpeg and Windows-only skips cannot be counted reliably on this PC; "
            "the pull request run counts them"
        )
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default=affected_tests.DEFAULT_BASE)
    parser.add_argument("--local", action="store_true", help="this is not the hosted runner")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="changed-skips-", ignore_cleanup_errors=True) as work:
        return check(args.base, work=Path(work), local=args.local)


if __name__ == "__main__":
    raise SystemExit(main())
