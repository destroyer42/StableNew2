"""Which test files may run beside others, and which must run alone (CI-CENSUS-XDIST).

``census_shards.py run-shard --workers N`` runs the files this module calls free in N processes at once and all other
files afterwards in one ordinary pytest process. A file runs alone when its own text, or the text of a ``tests`` module
it imports, matches a rule below: it uses the desktop UI, or something all workers share (a network port, the
single-instance lock, a fixed path, the checkout's own files), or it counts this process's threads. Ordinary process state (environment,
``sys.modules``, module globals) needs no rule: each worker is its own process and runs whole files.

The rules decide; ``ALONE`` only adds files whose reason no rule can see. A file that cannot be read or parsed runs
alone. Standard library only.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from pathlib import Path

#: Everything here is about widgets, focus and the event loop, also where a file reaches them through a fixture.
SCREEN_FOLDERS = ("tests/gui_v2/",)

#: reason -> what in a test file (or a test helper it imports) gives it away.
RULES: dict[str, re.Pattern[str]] = {
    "screen": re.compile(
        r"\btkinter\b|\btk_root\b|\btk_pump\b|\bbuild_v2_app|\bfrom src import gui\b|\bsrc\.app_factory\b"
    ),
    # The application's single-instance lock is one fixed port and one lock file for the whole machine.
    "single-instance lock": re.compile(
        r"\bSingleInstanceLock\(|\bsrc\.main\b|\bfrom src import main\b|\binstance_guard\b"
    ),
    # A fixed port, or a free port that is looked up, released and then used: another process can take it in between.
    "network port": re.compile(
        r"\.bind\(\s*\(|(?:HTTPServer|TCPServer|UDPServer|create_server)\(\s*\(\s*[^,()]+,\s*[1-9]"
    ),
    "fixed temporary path": re.compile(r"\bgettempdir\(|[\"']/(?:var/)?tmp/"),
    # An xdist worker has a thread of its own that receives work.
    "thread count": re.compile(r"\bactive_count\(\)"),
    # A probe file put into the source tree for a moment: tests that scan the tree beside it would see it.
    "writes into the checkout": re.compile(
        r"\b(\w+)\s*=\s*_?(?:REPO|PROJECT|ROOT)(?:_ROOT)?\s*/[^\n]*(?:\n[^\n]*){1,40}?"
        r"\b\1\.(?:write_text|write_bytes|unlink|mkdir|touch)\("
    ),
}

# Importing a widget class shows nothing: a window needs a Tk root, which a test makes itself (the rule above) or gets
# from a UI module that opens its own. ``src.main`` and ``src.app_factory`` do too; the rules above name them.
_UI_MODULE = re.compile(r"\bsrc\.gui(?:\.\w+)*")
_UI_IMPORT = re.compile(r"\bfrom (src\.gui(?:\.\w+)*) import (\([^)]*\)|[^\n]*)")
_OPENS_ROOT = re.compile(r"\bTk\(\)")

#: Files that must run alone for a reason no rule sees: path -> reason. A test checks that each one exists.
ALONE: dict[str, str] = {}


def _ui_modules(text: str) -> set[str]:
    """The ``src.gui`` modules a file names: imports, ``from package import module`` and patch targets in strings."""

    names = set(_UI_MODULE.findall(text))
    for package, imported in _UI_IMPORT.findall(text):
        names.update(f"{package}.{name}" for name in re.findall(r"\w+", imported))
    return names


def _imported_test_modules(tree: ast.AST, path: Path, root: Path) -> set[Path]:
    """The files of the ``tests`` modules this module imports, absolute or relative, at any depth of the file."""

    names: set[str] = set()
    package = path.relative_to(root).parent.parts
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                kept = package[: len(package) - node.level + 1]
                base = ".".join([*kept, *([base] if base else [])])
            names.add(base)
            names.update(f"{base}.{alias.name}" for alias in node.names)
    found: set[Path] = set()
    for name in names:
        if name == "tests" or name.startswith("tests."):
            stem = root.joinpath(*name.split("."))
            found.update(p for p in (stem.with_suffix(".py"), stem / "__init__.py") if p.is_file())
    return found


class Classifier:
    """Reads each file once; ``reason`` is ``None`` for a file that may run beside others."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._read: dict[Path, tuple[str | None, frozenset[Path]]] = {}
        self._ui: dict[Path, bool] = {}

    def _ui_files(self, text: str) -> frozenset[Path]:
        """The files behind the named UI modules; a name inside a module (``...module.Class``) means the module."""

        found: set[Path] = set()
        for name in _ui_modules(text):
            parts = name.split(".")
            while len(parts) > 1:
                stem = self.root.joinpath(*parts)
                options = (stem.with_suffix(".py"), stem / "__init__.py")
                path = next((p for p in options if p.is_file()), None)
                if path is not None:
                    found.add(path)
                    break
                parts.pop()
        return frozenset(found)

    def _opens_window(self, text: str) -> bool:
        for path in self._ui_files(text):
            if path not in self._ui:
                self._ui[path] = _OPENS_ROOT.search(path.read_text(encoding="utf-8")) is not None
            if self._ui[path]:
                return True
        return False

    def _own(self, path: Path) -> tuple[str | None, frozenset[Path]]:
        if path not in self._read:
            try:
                text = path.read_text(encoding="utf-8")
                imports = frozenset(_imported_test_modules(ast.parse(text), path, self.root))
                matched = next((why for why, rule in RULES.items() if rule.search(text)), None)
                if matched is None and self._opens_window(text):
                    matched = "screen"
                self._read[path] = (matched, imports)
            except (OSError, SyntaxError, ValueError):
                self._read[path] = ("unreadable", frozenset())
        return self._read[path]

    def reason(self, test: str) -> str | None:
        if test in ALONE:
            return ALONE[test]
        if test.startswith(SCREEN_FOLDERS):
            return "screen"
        todo = [self.root / test]
        seen: set[Path] = set()
        while todo:
            path = todo.pop()
            if path in seen:
                continue
            seen.add(path)
            why, imports = self._own(path)
            if why is not None:
                return why
            todo.extend(sorted(imports))
        return None


def split(files: Iterable[str], root: Path) -> tuple[list[str], dict[str, str]]:
    """``(free files in the given order, {file that runs alone: reason})``."""

    classifier = Classifier(root)
    free: list[str] = []
    alone: dict[str, str] = {}
    for file in files:
        why = classifier.reason(file)
        if why is None:
            free.append(file)
        else:
            alone[file] = why
    return free, alone
