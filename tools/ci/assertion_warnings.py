"""Warn about a test added or changed by this change that has no real assertion. It never fails.

A real assertion is an ``assert`` that looks at something, ``raise AssertionError``, ``pytest.raises``, ``warns``,
``deprecated_call`` or ``fail``, a call whose name starts with ``assert``, ``expect``, ``check``, ``verify`` or
``require`` (mock and library asserts), or a call to a helper under ``tests/`` that holds one of these.

    python tools/ci/assertion_warnings.py [--base origin/main]
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import affected_tests  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ASSERT_NAME = re.compile(r"_*(assert|expect|check|verify|require)")
ASSERT_CALLS = frozenset({"raises", "warns", "deprecated_call", "fail"})

Function = ast.FunctionDef | ast.AsyncFunctionDef


class Module:
    """The functions of one file and where its imported names come from."""

    def __init__(self, tree: ast.Module, path: Path, root: Path) -> None:
        self.functions: dict[str, list[Function]] = {}
        for node in ast.walk(tree):
            if isinstance(node, Function):
                self.functions.setdefault(node.name, []).append(node)
        self.names: dict[str, tuple[Path, str]] = {}
        self.modules: dict[str, Path] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                parts = node.module.split(".") if node.module else []
                for alias in node.names:
                    name = alias.asname or alias.name
                    if submodule := _find(path, root, node.level, [*parts, alias.name]):
                        self.modules[name] = submodule
                    elif source := _find(path, root, node.level, parts):
                        self.names[name] = (source, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if source := _find(path, root, 0, alias.name.split(".")):
                        self.modules[alias.asname or alias.name] = source


def _find(importer: Path, root: Path, level: int, parts: Sequence[str]) -> Path | None:
    """The file under ``tests/`` an import names, else None."""

    if not parts:
        return None
    if level:
        bases = [importer.parents[level - 1]]
    else:
        bases = [importer.parent, root]
    for base in bases:
        path = base.joinpath(*parts).with_suffix(".py")
        if path.is_file() and path.is_relative_to(root / "tests"):
            return path
    return None


class Finder:
    """Whether a function asserts something, itself or through helpers."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.modules: dict[Path, Module | None] = {}

    def module(self, path: Path) -> Module | None:
        if path not in self.modules:
            tree = _parse(path.read_text(encoding="utf-8-sig"))
            self.modules[path] = Module(tree, path, self.root) if tree else None
        return self.modules[path]

    def asserts(self, function: Function, module: Module, seen: set[int] | None = None) -> bool:
        seen = set() if seen is None else seen
        seen.add(id(function))
        for node in ast.walk(function):
            if isinstance(node, ast.Assert):
                looked_at = (ast.Name, ast.Attribute, ast.Call)
                if any(isinstance(part, looked_at) for part in ast.walk(node.test)):
                    return True
            elif isinstance(node, ast.Raise) and node.exc is not None:
                raised = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
                if _dotted(raised) == "AssertionError":
                    return True
            elif isinstance(node, ast.Call):
                dotted = _dotted(node.func)
                last = dotted.rpartition(".")[2]
                if last in ASSERT_CALLS or ASSERT_NAME.match(last):
                    return True
                for helper, home in self.helpers(dotted, module):
                    if id(helper) not in seen and self.asserts(helper, home, seen):
                        return True
        return False

    def helpers(self, dotted: str, module: Module) -> Iterator[tuple[Function, Module]]:
        """The functions under ``tests/`` that a call to ``dotted`` can mean."""

        owner, _, name = dotted.rpartition(".")
        home: Module | None = module
        if owner in module.modules:
            home = self.module(module.modules[owner])
        elif not owner and name in module.names:
            path, name = module.names[name]
            home = self.module(path)
        elif owner not in ("", "self", "cls"):
            return
        if home:
            for function in home.functions.get(name, []):
                yield function, home


def _dotted(node: ast.expr) -> str:
    """``a.b.c`` for a name or attribute chain; a chain on anything else keeps its last parts."""

    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    parts.append(node.id if isinstance(node, ast.Name) else "?")
    return ".".join(reversed(parts))


def _parse(text: str) -> ast.Module | None:
    try:
        return ast.parse(text.lstrip("\ufeff"))
    except (SyntaxError, ValueError):
        return None


def test_functions(tree: ast.Module) -> Iterator[Function]:
    """The tests pytest would collect by name: module level and in classes."""

    pending: list[ast.stmt] = list(tree.body)
    while pending:
        node = pending.pop(0)
        if isinstance(node, ast.ClassDef):
            pending[:0] = node.body
        elif isinstance(node, Function) and node.name.startswith("test"):
            yield node


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, encoding="utf-8"
    ).stdout


def find_unasserted(base: str, *, root: Path = ROOT) -> list[tuple[str, int, str]]:
    """``(file, line, test)`` for each added or changed test without a real assertion."""

    root = root.resolve()
    fork = _git(root, "merge-base", base, "HEAD").strip()
    paths = [
        path
        for path in affected_tests.changed_files(fork, root=root)
        if path.startswith("tests/")
        and path.rsplit("/", 1)[-1].startswith("test_")
        and path.endswith(".py")
    ]
    existed = set(_git(root, "ls-tree", "-r", "--name-only", fork, "--", "tests").splitlines())
    # A test that only moved to another file is neither added nor changed.
    old: set[str] = set()
    for path in paths:
        if path in existed and (tree := _parse(_git(root, "show", f"{fork}:{path}"))):
            old.update(ast.dump(function) for function in test_functions(tree))
    finder = Finder(root)
    found = []
    for path in paths:
        file = root / path
        if not file.is_file() or not (tree := _parse(file.read_text(encoding="utf-8-sig"))):
            continue
        module = Module(tree, file, root)
        for function in test_functions(tree):
            if ast.dump(function) not in old and not finder.asserts(function, module):
                found.append((path, function.lineno, function.name))
    return found


def main(argv: Sequence[str] | None = None, *, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default=affected_tests.DEFAULT_BASE)
    args = parser.parse_args(argv)
    try:
        found = find_unasserted(args.base, root=root)
    except (OSError, UnicodeError, RecursionError, subprocess.CalledProcessError) as exc:
        print(f"WARNING: new tests were not checked for assertions: {exc}")
        return 0
    annotate = os.environ.get("GITHUB_ACTIONS") == "true"
    for path, line, name in found:
        message = f"{name} has no real assertion (AGENTS.md section 6)"
        if annotate:
            print(f"::warning file={path},line={line}::{message}")
        print(f"WARNING: {path}:{line}: {message}")
    print(f"assertion warnings: {len(found)} (information only, never fails)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
