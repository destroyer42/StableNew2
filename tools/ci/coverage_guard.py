"""TEST-OVERHAUL W0: a change that edits or deletes tests may not silently stop exercising public entry points.

The public-entry manifest is generated, never committed: every public function and method of the modules the controller
surface ratchet governs (``controller_surface_baseline.json`` ceilings and module ceilings, plus every top-level
``src/controller`` module that ``check_controller_surface.py`` scans). An entry point is *exercised* when a line of its
body runs.

``run`` measures the old versions of the modified, renamed and deleted test files on a checkout of the base, and the new
versions (added files included) on this tree. Entry points the old ones exercised and the new ones do not are then
looked for in the unchanged tests that import their module. What is still unexercised fails the guard unless a commit of
the change says so, one line per module or entry point, with a reason::

    Coverage-Drop: src/controller/job_service.py::JobService.cancel_current -- removed with the retired panel
    Coverage-Drop: src/pipeline/executor.py -- module test moved to the nightly lane

Changes that only add tests, or touch no test, cost nothing: ``needed`` answers before anything is installed or run.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import affected_tests  # noqa: E402
import census_shards  # noqa: E402
import check_controller_surface  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CONFIRM_BATCH = 25
_DECLARED = re.compile(r"^Coverage-Drop:\s*(\S+)\s+(?:--\s*)?(\S.*)$", re.MULTILINE)


def manifest(root: Path = ROOT) -> dict[str, dict[str, list[tuple[int, int]]]]:
    """``{module: {public name: [(first body line, last line), ...]}}`` for the tree at ``root``."""

    baseline = root / check_controller_surface.DEFAULT_BASELINE
    _limit, ceilings, module_ceilings = check_controller_surface._load_baseline(baseline)
    controllers = (root / check_controller_surface.CONTROLLER_DIR).glob("*.py")
    modules = {*ceilings, *module_ceilings, *(p.relative_to(root).as_posix() for p in controllers)}
    return {
        module: entry_points((root / module).read_text(encoding="utf-8-sig"))
        for module in sorted(modules)
        if (root / module).is_file()
    }


def entry_points(source: str) -> dict[str, list[tuple[int, int]]]:
    """Public top-level functions and public methods of public classes that have a body to run."""

    found: dict[str, list[tuple[int, int]]] = {}

    def add(prefix: str, node: ast.stmt) -> None:
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or node.name.startswith(
            "_"
        ):
            return
        body = node.body
        first = body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
            body = body[1:]  # a docstring, or a bare ``...``
        # A one-line ``def f(): ...`` runs its line at import, so it cannot be measured.
        if body and body[0].lineno > node.lineno:
            span = (body[0].lineno, node.end_lineno or body[0].lineno)
            found.setdefault(prefix + node.name, []).append(span)

    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef):
            if not node.name.startswith("_"):
                for child in node.body:
                    add(node.name + ".", child)
        else:
            add("", node)
    return found


def exercised(entries: dict[str, dict[str, list[tuple[int, int]]]], report: dict) -> set[str]:
    """``module::name`` of the entry points a ``coverage json`` report shows running."""

    lines = {
        path.replace("\\", "/"): set(data["executed_lines"])
        for path, data in report["files"].items()
    }
    return {
        f"{module}::{name}"
        for module, names in entries.items()
        for name, spans in names.items()
        if any(
            line in lines.get(module, ())
            for first, last in spans
            for line in range(first, last + 1)
        )
    }


def measure(tree: Path, files: Sequence[str], work: Path, label: str) -> set[str]:
    """Run ``files`` of ``tree`` under coverage and return the entry points they exercise.

    Test failures are the census's business and do not stop the measurement; a run that leaves no coverage data does.
    """

    data, report, argsfile = (work / f"{label}.{kind}" for kind in ("coverage", "json", "args"))
    argsfile.write_text("\n".join(files) + "\n", encoding="utf-8")
    coverage = [sys.executable, "-m", "coverage"]
    ran = subprocess.run(
        [*coverage, "run", f"--data-file={data}", "--source=src", "-m", "pytest"]
        + ["-p", "no:cacheprovider", "-q", "--tb=short", "--timeout=300"]
        + [f"--basetemp={work / ('pytest-' + label)}", f"@{argsfile}"],
        cwd=tree,
        capture_output=True,
        text=True,
        errors="replace",
    )
    print(f"{label}: {len(files)} test file(s), pytest exit {ran.returncode}", flush=True)
    made = subprocess.run(
        [*coverage, "json", f"--data-file={data}", "-o", str(report), "-q"],
        cwd=tree,
        capture_output=True,
        text=True,
        errors="replace",
    )
    if made.returncode != 0 or not report.is_file():
        raise RuntimeError(
            f"{label}: no coverage data\n{ran.stdout[-3000:]}\n{ran.stderr[-3000:]}\n{made.stderr}"
        )
    return exercised(manifest(tree), json.loads(report.read_text(encoding="utf-8")))


def _git(root: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, **(env or {})},
    ).stdout


def _is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.startswith("tests/") and name.startswith("test_") and name.endswith(".py")


def changed_tests(base: str, head: str, *, root: Path = ROOT) -> tuple[list[str], list[str]]:
    """``(old versions to measure, new versions to measure)`` for the change ``base...head``."""

    before: list[str] = []
    after: list[str] = []
    fields = _git(root, "diff", "--name-status", "-M", "-z", f"{base}...{head}").split("\0")
    index = 0
    while index + 1 < len(fields):
        status = fields[index][0]
        old = fields[index + 1]
        new = fields[index + 2] if status in "RC" else old
        index += 3 if status in "RC" else 2
        if status in "MDRT" and _is_test(old):
            before.append(old)
        if status != "D" and _is_test(new):
            after.append(new)
    return before, after


def declared_drops(base: str, head: str, *, root: Path = ROOT) -> dict[str, str]:
    return dict(_DECLARED.findall(_git(root, "log", "--format=%B", f"{base}..{head}")))


def importers(modules: Iterable[str], *, root: Path = ROOT) -> list[str]:
    """Active tests that can reach ``modules``, the ones named after a module first."""

    stems = [Path(module).stem for module in modules]
    selected = affected_tests.select(modules, root=root)
    return sorted(selected, key=lambda test: (not any(s in test for s in stems), test))


def find_drops(
    before: set[str],
    after: set[str],
    existing: set[str],
    others: Callable[[list[str]], list[str]],
    measure_others: Callable[[list[str], int], set[str]],
) -> set[str]:
    """Entry points still in the tree that stop being exercised, checked against the unchanged tests."""

    lost = (before & existing) - after
    if not lost:
        return lost
    candidates = others(sorted({entry.split("::")[0] for entry in lost}))
    for number, start in enumerate(range(0, len(candidates), CONFIRM_BATCH)):
        lost = lost - measure_others(candidates[start : start + CONFIRM_BATCH], number)
        if not lost:
            break
    return lost


def render(before: set[str], lost: set[str], declared: dict[str, str]) -> tuple[str, bool]:
    """The report and whether the change passes."""

    reasons = {e: declared.get(e) or declared.get(e.split("::")[0]) for e in sorted(lost)}
    silent = [entry for entry, reason in reasons.items() if not reason]
    lines = [
        "### Coverage guard (test changes)",
        "",
        f"{len(before)} public entry points were exercised by the changed or deleted tests; "
        f"{len(lost)} are no longer exercised by any test that imports their module.",
    ]
    lines += [f"- declared: `{entry}` -- {reason}" for entry, reason in reasons.items() if reason]
    lines += [f"- NOT DECLARED: `{entry}`" for entry in silent]
    if silent:
        lines += [
            "",
            "Keep a test for each, or say so in a commit message: "
            "`Coverage-Drop: <module or module::name> -- <reason>`",
        ]
    lines += ["", "**Coverage guard:** " + ("FAIL" if silent else "PASS")]
    return "\n".join(lines) + "\n", not silent


def run(base: str, head: str, *, root: Path = ROOT, work: Path) -> int:
    before_files, after_files = changed_tests(base, head, root=root)
    if not before_files:
        print("coverage guard: no test file was modified or deleted")
        return 0
    work.mkdir(parents=True, exist_ok=True)
    work = work.resolve()
    base_tree = work / "base-tree"
    _git(
        root, "worktree", "add", "--detach", str(base_tree), base, env={"GIT_LFS_SKIP_SMUDGE": "1"}
    )
    try:
        active_before = set(census_shards.active_test_files(base_tree))
        old = [path for path in before_files if path in active_before]
        before = measure(base_tree, old, work, "before") if old else set()
    finally:
        _git(root, "worktree", "remove", "--force", str(base_tree))
    active = set(census_shards.active_test_files(root))
    new = [path for path in after_files if path in active]
    after = measure(root, new, work, "after") if new and before else set()
    existing = {f"{module}::{name}" for module, names in manifest(root).items() for name in names}
    lost = find_drops(
        before,
        after,
        existing,
        lambda modules: [test for test in importers(modules, root=root) if test not in set(new)],
        lambda files, number: measure(root, files, work, f"unchanged-{number}"),
    )
    report, passed = render(before, lost, declared_drops(base, head, root=root))
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(report)
    return 0 if passed else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("manifest", help="print the public-entry manifest of this tree")
    for name in ("needed", "run"):
        command = sub.add_parser(name)
        command.add_argument("--base", default=affected_tests.DEFAULT_BASE)
        command.add_argument("--head", default="HEAD")
        if name == "needed":
            command.add_argument("--github-output", type=Path, default=None)
        else:
            command.add_argument("--work", type=Path, default=None, help="scratch directory")
    args = parser.parse_args(argv)
    if args.command == "manifest":
        print(json.dumps({m: sorted(names) for m, names in manifest().items()}, indent=1))
        return 0
    if args.command == "needed":
        needed = "true" if changed_tests(args.base, args.head)[0] else "false"
        print(f"needed={needed}")
        if args.github_output:
            with args.github_output.open("a", encoding="utf-8") as handle:
                handle.write(f"needed={needed}\n")
        return 0
    if args.work:
        return run(args.base, args.head, work=args.work)
    with tempfile.TemporaryDirectory(prefix="coverage-guard-", ignore_cleanup_errors=True) as work:
        return run(args.base, args.head, work=Path(work))


if __name__ == "__main__":
    raise SystemExit(main())
