"""Which tests of one-off tools a run leaves to the nightly run (TEST-TOOLS-NIGHTLY).

A test file opts in with a module-level ``pytestmark = pytest.mark.tool_nightly``: it covers a qualification,
experiment or report script, or the CI tooling, not the shipped app. The nightly and manual runs run every marked file.
A push to main runs none. A pull request runs those its change can reach:

- the test, a helper or the tool is changed, or the test names a changed file (``harness_policy.unreached``);
- the test reads a whole source tree that the change is in (``affected_tests.source_wide_triggers``);
- for the CI tooling's tests (``test_ci_*``), anything under ``tools/ci/`` or ``.github/`` changed;
- the dependencies, the pytest settings or the root ``conftest.py`` changed: every marked file runs.

A left-out file is listed as ``left_to_nightly`` by every shard and counted in the run summary, never as passed.
Standard library only.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import affected_tests  # noqa: E402
import harness_policy  # noqa: E402
import pr_selection  # noqa: E402

MARK = "tool_nightly"
CI_TEST_PREFIX = "tests/tools/test_ci_"
#: Events on which a marked file may be left out; every other event runs all of them.
PUSH, PULL_REQUEST = "push", "pull_request"


def _has_mark(path: Path) -> bool:
    text = path.read_text(encoding="utf-8-sig")
    if MARK not in text:
        return False
    return any(
        isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets)
        and any(isinstance(n, ast.Attribute) and n.attr == MARK for n in ast.walk(node.value))
        for node in ast.parse(text).body
    )


def marked(active: Iterable[str], *, root: Path = ROOT) -> list[str]:
    return sorted(path for path in active if _has_mark(root / path))


def _touches_ci(path: str) -> bool:
    """A change to the CI tooling; its ratchet numbers are checked by the ``required`` job itself."""

    if pr_selection.BASELINE.fullmatch(path):
        return False
    return path.startswith(("tools/ci/", ".github/"))


def left_out(
    changed: Sequence[str], active: Iterable[str], *, event: str, root: Path = ROOT
) -> list[str]:
    """The marked files this run leaves to the nightly run; ``changed`` are the non-documentation paths."""

    if event not in (PUSH, PULL_REQUEST):
        return []
    tests = marked(active, root=root)
    if event == PUSH:
        return tests
    if set(changed) & set(affected_tests.WHOLE_SUITE_FILES):
        return []
    out = set(harness_policy.unreached(changed, tests, root=root))
    out -= set(affected_tests.source_wide_triggers(changed, tests))
    if any(_touches_ci(path) for path in changed):
        out = {test for test in out if not test.startswith(CI_TEST_PREFIX)}
    return sorted(out)


def refused(names: Iterable[str], active: Sequence[str], *, root: Path = ROOT) -> list[str]:
    """Names a plan may not leave out: unmarked files and files on the always-run list."""

    allowed = set(marked(active, root=root)) - set(pr_selection.always_run_files(root, active))
    return sorted(set(names) - allowed)
