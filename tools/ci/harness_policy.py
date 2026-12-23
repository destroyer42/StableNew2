"""Which harness tests a pull request may skip (TEST-OVERHAUL W1).

A *harness test* is an active test file that imports qualification or acceptance code (``HARNESS_TREES``), directly or
through a ``tests/`` helper. A pull request skips a harness test only when none of its changed files can reach it:

- a changed file is in the test's import closure (imports, ``conftest.py`` files above it, and module or path strings
  such as a ``-m`` worker, followed transitively; a deleted module still counts for the files that import it);
- a changed file is inside a ``tools/qualification/<name>/`` package the closure touches;
- a changed data file sits beside a module in the closure, or a file in the closure names the changed file.

A harness test that reads a whole source tree (``SOURCE_SCANS``) is also run by every change under that tree: what it
checks is in files it never imports.

Changes no graph describes (``run_all_reason``) skip nothing. A push to main and the scheduled runs skip nothing (see
``validation_plan.py``), and the shard artifacts list every skipped file as ``skipped_by_policy``. Standard library only.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import affected_tests  # noqa: E402

HARNESS_TREES = ("tools/qualification/", "tools/acceptance/")
#: Importers of harness code that test production behaviour: they always run.
ALWAYS_RUN = (
    "tests/integration/",
    "tests/tools/test_img_forge_100_acceptance_driver.py",
    "tests/video/test_wan22_experimental_workflow.py",
)
#: Skippable tests that read every file of these top folders, so any change under one of them runs the test
#: (``tests/tools/test_ci_harness_policy.py`` fails on a harness test that scans a tree and is not listed).
SOURCE_SCANS = {
    "tests/ai_assist/test_worker_pins.py": ("src", "tools", "config"),
    "tests/tools/test_ai_vl220_candidate.py": ("src",),
    "tests/tools/test_ai_vl220_invocation.py": ("src", "tools"),
    "tests/tools/test_gui_port_742.py": ("src",),
    "tests/tools/test_img115_harness.py": ("src",),
    "tests/tools/test_vid110_qualification.py": ("src",),
}
#: The trees whose changes the rule can follow. A change anywhere else skips nothing.
KNOWN_TREES = (*affected_tests.SOURCE_TREES, "config", "presets", "packs", "data", "docs")
#: A string constant that is a module path (``a.b.c``) or a repo path to one, and nothing else.
_REFERENCE = re.compile("(?:" + "|".join(affected_tests.SOURCE_TREES) + r")(?:[./\\]+\w+)+")
_IGNORED_DIRS = frozenset({"__pycache__", "node_modules"})


def run_all_reason(changed: Iterable[str]) -> str:
    """Why no harness test may be skipped for these (non-documentation) paths; empty when the graph can answer."""

    for path in changed:
        if affected_tests.is_covered(path):
            continue  # its tests are named, see ``unreached``
        top, slash, _ = path.partition("/")
        name = path.rpartition("/")[2]
        if (
            path in affected_tests.WHOLE_SUITE_FILES
            or name == "conftest.py"
            or (path.startswith("tools/ci/") and path.endswith(".py"))
            or not slash
            or top not in KNOWN_TREES
        ):
            return f"{path} is outside what the import graph describes"
    return ""


class _Graph:
    """Python files of the source trees and what each one refers to (parsed lazily, once)."""

    def __init__(self, root: Path, extra: Iterable[str]) -> None:
        self.root = root
        found = [
            path.relative_to(root)
            for tree in affected_tests.SOURCE_TREES
            for path in (root / tree).rglob("*.py")
        ]
        files = [
            relative.as_posix()
            for relative in found
            if not any(part in _IGNORED_DIRS or part.startswith(".") for part in relative.parts)
        ]
        self.modules: dict[str, str] = {}
        for path in sorted(files) + sorted(extra):  # ``extra`` keeps a deleted module resolvable
            for name in affected_tests.module_names(path):
                self.modules.setdefault(name, path)
        self._imports: dict[str, set[str]] = {}
        self._references: dict[str, set[str]] = {}
        self._texts: dict[str, str] = {}
        self.unreadable: set[str] = set()

    def text(self, path: str) -> str:
        if path not in self._texts:
            try:
                self._texts[path] = (self.root / path).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError):
                self._texts[path] = ""
        return self._texts[path]

    def _resolve(self, names: Iterable[str], importer: str) -> set[str]:
        """Files behind dotted names, parent packages included; a bare name may be a sibling on ``sys.path``."""

        package = importer.rpartition("/")[0].replace("/", ".")
        found: set[str] = set()
        for name in names:
            parts = name.split(".")
            for end in range(1, len(parts) + 1):
                head = ".".join(parts[:end])
                for candidate in (head, f"{package}.{head}"):
                    if candidate in self.modules:
                        found.add(self.modules[candidate])
        return found - {importer}

    def _parse(self, path: str) -> None:
        """Fill ``_imports`` and ``_references`` for one file.

        Application code (``src/``) is followed by imports only: its strings name whole programs such as ``src.main``.
        Elsewhere a string constant that is a module or file path counts too (``-m`` workers, files loaded by path).
        """

        try:
            tree = ast.parse(self.text(path))
        except (SyntaxError, ValueError):
            self.unreadable.add(
                path
            )  # an interpreter older than the tree, or a broken file: its edges are unknown
            tree = ast.Module(body=[], type_ignores=[])
        module = affected_tests.module_names(path)[0]
        self._imports[path] = self._resolve(affected_tests.names_in(tree, module), path)
        names = []
        if not path.startswith("src/"):
            names = [
                re.sub(r"[/\\]+", ".", node.value).removesuffix(".py")
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and _REFERENCE.fullmatch(node.value)
            ]
        exact = [name for name in names if name in self.modules]
        self._references[path] = self._imports[path] | self._resolve(exact, path)

    def imports(self, path: str) -> set[str]:
        if path not in self._imports:
            self._parse(path)
        return self._imports[path]

    def references(self, path: str) -> set[str]:
        if path not in self._references:
            self._parse(path)
        return self._references[path]

    def closure(self, test: str) -> set[str]:
        """Everything the test reaches. The root ``tests/conftest.py`` imports most of the application for every test,
        so it is left out; the ``conftest.py`` files below it belong to their tests."""

        folders = test.split("/")[:-1]
        conftests = ["/".join([*folders[: i + 1], "conftest.py"]) for i in range(1, len(folders))]
        pending = [test, *(path for path in conftests if (self.root / path).is_file())]
        seen = set(pending)
        while pending:
            for found in self.references(pending.pop()):
                if found not in seen and found != "tests/conftest.py":
                    seen.add(found)
                    pending.append(found)
        return seen

    def is_harness_test(self, test: str) -> bool:
        pending, seen = [test], {test}
        while pending:
            for found in self.imports(pending.pop()):
                if found.startswith(HARNESS_TREES):
                    return True
                if found.startswith("tests/") and found not in seen:
                    seen.add(found)
                    pending.append(found)
        return False


def _always_runs(test: str) -> bool:
    return any(
        test == entry or (entry.endswith("/") and test.startswith(entry)) for entry in ALWAYS_RUN
    )


def _qualification_package(path: str) -> str:
    parts = path.split("/")
    if len(parts) > 3 and parts[:2] == ["tools", "qualification"]:
        return "/".join(parts[:3]) + "/"
    return ""


def skippable(active: Iterable[str], *, root: Path = ROOT) -> list[str]:
    """Every harness test the policy is ever allowed to skip."""

    graph = _Graph(root, ())
    return sorted(t for t in active if not _always_runs(t) and graph.is_harness_test(t))


def skipped_tests(changed: Iterable[str], active: Iterable[str], *, root: Path = ROOT) -> list[str]:
    """The harness tests in ``active`` that a change of ``changed`` (non-documentation paths) cannot reach."""

    changed = sorted(changed)
    if not changed or run_all_reason(changed):
        return []
    graph = _Graph(root, ())
    harness = sorted(t for t in active if not _always_runs(t) and graph.is_harness_test(t))
    return unreached(changed, harness, root=root)


def unreached(changed: Iterable[str], tests: Sequence[str], *, root: Path = ROOT) -> list[str]:
    """The files of ``tests`` that no path in ``changed`` reaches; empty when the graph cannot tell."""

    changed = sorted(changed)
    if not changed:
        return []
    sources = [
        p for p in changed if p.endswith(".py") and p.split("/")[0] in affected_tests.SOURCE_TREES
    ]
    graph = _Graph(root, sources)
    closures = {test: graph.closure(test) for test in tests}
    reachable = set().union(*closures.values())
    touched = set(changed)
    covering = set().union(*(affected_tests.covering_tests(p, tests) for p in changed))
    tops = {p.partition("/")[0] for p in changed}
    packages = tuple(sorted({_qualification_package(p) for p in changed} - {""}))
    data_folders = {
        p.rpartition("/")[0]
        for p in changed
        if not p.endswith(".py") and not affected_tests.is_covered(p)
    }
    names = {p.rpartition("/")[2] for p in changed} - {"__init__.py"}
    modules = {name for name in names if name.endswith(".py")}
    # A data file may be named by any code that loads it. A module is imported, except where a harness or a test builds
    # its path, so only they are searched for a module's file name.
    naming = {
        path
        for path in reachable
        if any(
            name in graph.text(path)
            for name in (names - modules if path.startswith("src/") else names)
        )
    }

    def reached(closure: set[str]) -> bool:
        return bool(
            closure & touched
            or closure & naming
            or any(path.rpartition("/")[0] in data_folders for path in closure)
            or (packages and any(path.startswith(packages) for path in closure))
        )

    if graph.unreadable:
        return []  # an edge may be missing, so nothing is skipped
    return [
        test
        for test in tests
        if test not in covering
        and not reached(closures[test])
        and not tops.intersection(SOURCE_SCANS.get(test, ()))
    ]
