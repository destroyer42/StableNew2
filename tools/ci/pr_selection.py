"""Which test files a pull request runs: the always-run list plus the files its changes can affect (CI-PR-AFFECTED).

``always_run.json`` guards the user's data on every pull request (queue, saved data, ratings, phone access, contracts).
``affected_tests.select`` adds what the change reaches. main, the nightly run and manual runs never come here.

Everything runs when the selection cannot be trusted: a changed path no rule describes, a selector error, an unreadable
list, an empty selection, or a selection too large to be worth splitting off. Standard library only (it runs in the
plan step, before any dependency is installed).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import affected_tests  # noqa: E402
import census_shards  # noqa: E402

LIST_PATH = "tools/ci/always_run.json"
FULL = "full"
AFFECTED = "affected"
#: The jobs of a full run; ``tree_evidence`` accepts a tree only when all of them passed.
FULL_SHARDS = 5
MIN_SHARDS = 2
#: Recorded test seconds one pull request job is given (a full shard holds about as much).
SHARD_SECONDS = 1100
#: Ratchet numbers that the ``required`` job checks on every pull request; no test selection depends on them.
BASELINE = re.compile(r"tools/ci/[^/]+_baseline\.json")
#: Non-Python files whose tests are known without a file name: the phone lane's own data, and the gateway service,
#: whose whole test folder is on the always-run list.
DESCRIBED_TREES = (
    "tests/phone_e2e/",
    "tests/review_gateway_service/",
    "services/review_gateway/",
)
#: What the import graph follows. A path outside it with a rule in ``affected_tests.COVERED_BY`` needs no graph.
SOURCE_PREFIXES = tuple(f"{tree}/" for tree in affected_tests.SOURCE_TREES)
#: Data files whose reader does not spell the full name. The ``required`` job checks the budget itself (``ci_truth``).
KNOWN_READERS = {"docs/doc_budget.json": "tests/tools/test_doc_budget.py"}
#: What a missing, unreadable or malformed input raises (``ValueError`` covers JSON, text and timing files).
BAD_INPUT = (
    OSError,
    SyntaxError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    subprocess.SubprocessError,
)


@dataclass(frozen=True)
class Selection:
    scope: str
    #: Why these tests, or why everything.
    reason: str
    #: The files to run; empty for a full run (every active file).
    files: tuple[str, ...] = ()
    shards: int = FULL_SHARDS
    always_count: int = 0
    affected_count: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "scope": self.scope,
            "reason": self.reason,
            "shards": self.shards,
            "always_run_count": self.always_count,
            "affected_count": self.affected_count,
            "files": list(self.files),
        }


def full(reason: str) -> Selection:
    return Selection(FULL, reason)


def always_run_files(root: Path, active: Collection[str]) -> list[str]:
    """The always-run list for this checkout: every active file of its folders and each named file.

    Raises ``ValueError`` when the list is empty or names something that is not there: a silently shorter list would
    drop the protection it exists for.
    """

    data = json.loads((root / LIST_PATH).read_text(encoding="utf-8"))
    folders, groups = data["folders"], data["groups"]
    if not folders or not groups or not all(groups.values()):
        raise ValueError(f"{LIST_PATH} has an empty section")
    chosen: set[str] = set()
    for folder in folders:
        inside = {path for path in active if path.startswith(folder + "/")}
        if not inside:
            raise ValueError(f"{LIST_PATH}: no active test under {folder}")
        chosen |= inside
    named = {path for files in groups.values() for path in files}
    gone = sorted(named - set(active))
    if gone:
        raise ValueError(f"{LIST_PATH} names files that are not active tests: {gone[:5]}")
    return sorted(chosen | named)


def _data_tests(path: str, tests: set[str], root: Path) -> set[str]:
    """The tests that read a data file, found by its name; empty when that is not certain."""

    if path in KNOWN_READERS:
        return {KNOWN_READERS[path]} & tests
    if not path.startswith("tests/data/"):
        # Knows only unique, specific names.
        return affected_tests._naming([path], tests, root=root)
    name = Path(path).name
    readers = {
        file.relative_to(root).as_posix()
        for file in (root / "tests").rglob("*.py")
        if name in file.read_text(encoding="utf-8-sig", errors="replace")
    }
    # A helper that names the file may serve any test.
    return readers if readers <= tests else set()


def _data_readers(changed: Sequence[str], tests: set[str], root: Path) -> tuple[set[str], str]:
    """The tests that read the changed data and script files, and the first file nobody is known to read."""

    found: set[str] = set()
    for path in changed:
        covering = affected_tests.covering_tests(path, tests, strict=True)
        if covering:
            found |= covering
            continue
        if path.endswith(".py") or path.startswith(DESCRIBED_TREES) or BASELINE.fullmatch(path):
            continue
        readers = _data_tests(path, tests, root)
        if not readers:
            return found, path
        found |= readers
    return found, ""


def choose(changed: Sequence[str], *, root: Path, active: Sequence[str] | None = None) -> Selection:
    """The tests for a pull request whose non-documentation paths are ``changed``. Bad input means everything."""

    try:
        tests = sorted(census_shards.active_test_files(root) if active is None else active)
        always = set(always_run_files(root, tests))
        affected, unknown = _data_readers(changed, set(tests), root)
        if unknown:
            return full(f"no rule says which tests {unknown} can affect")
        affected |= affected_tests._naming(changed, set(tests), root=root)
        mapped = [
            path
            for path in changed
            if not BASELINE.fullmatch(path)
            and (path.startswith(SOURCE_PREFIXES) or not affected_tests.is_covered(path))
        ]
        if mapped or not changed:
            # Falls back for unknown trees, root files, conftest files, dependencies and the rest of tools/ci.
            shadow = affected_tests.shadow_selection(
                mapped, event="pull_request", root=root, active=tests
            )
            if shadow["fallback_reason"]:
                return full(str(shadow["fallback_reason"]))
            affected |= set(shadow["selected_files"])  # type: ignore[call-overload]
        # The local command only names its slow source-wide tests; here nobody would run them.
        affected |= set(affected_tests.source_wide_triggers(changed, tests))
        affected -= set(affected_tests.HOSTED_RUNNER_SKIPS)
        chosen = sorted(affected | always)
        seconds = affected_tests.estimated_seconds(chosen, root=root)
    except BAD_INPUT as exc:
        return full(f"the selection could not be computed ({type(exc).__name__}: {exc})")
    shards = max(MIN_SHARDS, -(-int(seconds) // SHARD_SECONDS))
    if shards >= FULL_SHARDS:
        return full(f"the change reaches {len(chosen)} test files, about as much as everything")
    return Selection(
        AFFECTED,
        "the always-run list and the tests this change can affect",
        tuple(chosen),
        shards,
        len(always),
        len(affected - always),
    )


def read_plan(plan_path: Path) -> Selection:
    """The ``tests`` record of a validation plan. Raises ``ValueError`` on anything but a complete record."""

    try:
        record = json.loads(plan_path.read_text(encoding="utf-8"))["tests"]
        selection = Selection(
            record["scope"],
            record["reason"],
            tuple(census_shards.normalize_path(path) for path in record["files"]),
            int(record["shards"]),
            record["always_run_count"],
            record["affected_count"],
        )
    except BAD_INPUT as exc:
        raise ValueError(f"no usable test selection in {plan_path}: {exc!r}") from exc
    if selection.scope == FULL:
        if selection.files or selection.shards != FULL_SHARDS:
            raise ValueError("a full plan must name no files and use every shard")
    elif selection.scope != AFFECTED or not selection.files:
        raise ValueError(f"unknown or empty test selection (scope {selection.scope!r})")
    elif not MIN_SHARDS <= selection.shards < FULL_SHARDS:
        raise ValueError(f"a selection cannot use {selection.shards} shards")
    return selection


def selection_problems(
    selection: Selection,
    changed: Sequence[str],
    *,
    event: str,
    root: Path,
    active: Collection[str],
) -> list[str]:
    """Why the verdict must refuse a selection. It checks the plan step's work instead of trusting it."""

    if selection.scope == FULL:
        return []
    problems = []
    if event != "pull_request":
        problems.append(f"a {event or 'unknown'} run must run every test, not a selection")
    chosen = set(selection.files)
    try:
        missing = sorted(set(always_run_files(root, active)) - chosen)
    except BAD_INPUT as exc:
        return [*problems, f"the always-run list is unusable: {exc}"]
    if missing:
        problems.append(f"always-run files are missing from the selection: {missing[:5]}")
    edited = (set(changed) & set(active)) - chosen - set(affected_tests.HOSTED_RUNNER_SKIPS)
    if edited:
        problems.append(f"changed test files are missing from the selection: {sorted(edited)[:5]}")
    return problems
