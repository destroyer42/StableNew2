"""CI-SPEED-3: which side lanes reach a module under ``tests/``, read from the imports of the checked-out tree.

Each lane starts from the files it runs (and the conftests pytest loads for them) and follows imports. A module name in a
string (a child process's ``-c`` code, a path handed to ``spec_from_file_location``) counts as an import too. Skipping a
lane that needed to run is the one serious failure, so whatever cannot be resolved answers "every lane": a file that does
not parse, a helper no test imports, one the root conftest, ``pytest_plugins``, the pytest settings or non-test code
names. A lane that reaches an import built from a ``tests.`` prefix runs for every helper. Standard library only.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterable, Sequence
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from affected_tests import module_names, names_in  # noqa: E402

#: Trees that are not tests; a helper one of their modules names has importers no lane graph describes.
CODE_TREES = ("src", "tools", "services", "scripts")
PYTEST_SETTINGS = ("pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini")
DYNAMIC_IMPORTS = frozenset(
    {"import_module", "__import__", "spec_from_file_location", "run_path", "run_module"}
)
#: A string that is the start of a ``tests`` module name or path, to be completed at run time.
TESTS_PREFIX = re.compile(r"^tests(?:[./\\]\w+)*[./\\]$")
#: How a string names a module: a dotted or path name under ``tests``, ``x.py``, or ``import x`` / ``from x`` in child
#: code. A bare word is no mention (a dict key such as ``"sizes"`` imports nothing) unless an import call takes it.
MENTION = re.compile(r"\btests(?:[./\\]\w+)+|\b\w+\.py\b|\b(?:import|from)\s+[\w.]+")


def _stem(path: str) -> str:
    return path.rsplit("/", 1)[-1].removesuffix(".py")


def _is_test(path: str) -> bool:
    return _stem(path).startswith("test_")


class _Graph:
    """``imports[a]`` is every ``tests`` module that module ``a`` imports or names."""

    def __init__(self, root: Path, changed: Iterable[str]) -> None:
        present = {p.relative_to(root).as_posix() for p in (root / "tests").rglob("*.py")}
        # A deleted or renamed module stays a node, so whoever still imports it is found.
        self.files = present | set(changed)
        by_name = {name: path for path in self.files for name in module_names(path)}
        by_suffix: dict[str, set[str]] = {}
        for name, path in by_name.items():
            parts = name.split(".")
            for start in range(1, len(parts)):
                by_suffix.setdefault(".".join(parts[start:]), set()).add(path)
        stems: dict[str, set[str]] = {}
        for path in self.files:
            if _stem(path) not in {"__init__", "conftest"}:
                stems.setdefault(_stem(path), set()).add(path)

        self.imports: dict[str, set[str]] = {}
        self.open: set[str] = set()  # builds a tests module name at run time
        self.plugins: set[str] = set()
        self.unreadable = False
        self._importers: dict[str, set[str]] | None = None
        for path in present:
            try:
                tree = ast.parse((root / path).read_text(encoding="utf-8-sig"))
            except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
                self.unreadable = True
                continue
            found: set[str] = set()
            strings: list[str] = []
            dynamic = False
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    strings.append(node.value)
                elif isinstance(node, ast.Call):
                    func = node.func
                    called = getattr(func, "attr", None) or getattr(func, "id", None)
                    if called in DYNAMIC_IMPORTS:
                        dynamic = dynamic or not all(
                            isinstance(arg, ast.Constant) for arg in node.args
                        )
                        for arg in node.args:
                            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                                found.update(self._resolve(arg.value, by_name, by_suffix))
                elif isinstance(node, ast.Assign) and any(
                    getattr(t, "id", "") == "pytest_plugins" for t in node.targets
                ):
                    try:
                        value = ast.literal_eval(node.value)
                    except ValueError:
                        self.unreadable = True
                        continue
                    for name in [value] if isinstance(value, str) else value:
                        self.plugins.update(self._resolve(name, by_name, by_suffix))
            if dynamic and any(TESTS_PREFIX.search(text) for text in strings):
                self.open.add(path)
            for name in names_in(tree, module_names(path)[0]):
                found.update(self._resolve(name, by_name, by_suffix))
            for text in strings:
                for match in MENTION.findall(text):
                    words = re.findall(r"\w+", match)
                    for word in words[:-1] if words[-1] == "py" else words:
                        if word not in {"tests", "import", "from"}:
                            found.update(stems.get(word, ()))
            found.discard(path)
            self.imports[path] = found

    @staticmethod
    def _resolve(
        name: str, by_name: dict[str, str], by_suffix: dict[str, set[str]]
    ) -> Iterable[str]:
        """The files an imported name loads, its parent packages' ``__init__`` included."""

        if name.split(".")[0] in CODE_TREES:
            return ()
        parts = name.split(".")
        found: set[str] = set()
        for end in range(1, len(parts) + 1):
            prefix = ".".join(parts[:end])
            if prefix in by_name:
                found.add(by_name[prefix])
            # A directory pytest put on ``sys.path`` makes its modules importable by the tail of their name.
            elif end == len(parts):
                found.update(by_suffix.get(prefix, ()))
        return found

    def reached(self, roots: Iterable[str]) -> set[str]:
        seen: set[str] = set()
        todo = list(roots)
        while todo:
            path = todo.pop()
            if path not in seen:
                seen.add(path)
                todo.extend(self.imports.get(path, ()))
        return seen

    def has_a_test_above(self, path: str) -> bool:
        """Some test or conftest imports ``path``, directly or through other modules."""

        if self._importers is None:
            self._importers = {}
            for importer, found in self.imports.items():
                for target in found:
                    self._importers.setdefault(target, set()).add(importer)
        seen = {path}
        todo = [path]
        while todo:
            for importer in self._importers.get(todo.pop(), set()) - seen:
                if _is_test(importer) or _stem(importer) == "conftest":
                    return True
                seen.add(importer)
                todo.append(importer)
        return False


# One run asks once; the caches are for the tests, which ask about the same checkout many times.
@lru_cache(maxsize=4)
def _graph(root: Path, gone: frozenset[str]) -> _Graph:
    return _Graph(root, gone)


@lru_cache(maxsize=4)
def _code_texts(root: Path) -> tuple[tuple[bool, str], ...]:
    sources = [root / name for name in PYTEST_SETTINGS]
    for tree in CODE_TREES:
        sources.extend((root / tree).rglob("*.py"))
    return tuple(
        (source.suffix == ".py", source.read_text(encoding="utf-8-sig", errors="replace"))
        for source in sources
        if source.is_file()
    )


@lru_cache(maxsize=4)
def _guarded_tests(root: Path, pattern: str) -> frozenset[str]:
    """The test files the FFmpeg lane runs, as ``ffmpeg_lane.lane_files`` picks them."""

    guard = re.compile(pattern)
    return frozenset(
        path.relative_to(root).as_posix()
        for path in (root / "tests").rglob("test_*.py")
        if guard.search(path.read_text(encoding="utf-8-sig", errors="replace"))
    )


def _named_outside_tests(paths: Sequence[str], root: Path) -> bool:
    """Non-test code or the pytest settings name one of ``paths`` (by path or dotted module name)."""

    spellings = [s for p in paths for s in (p, p.removesuffix(".py").replace("/", "."))]
    if not spellings:
        return False
    # Whole names only: ``tests.helpers.job`` must not match ``tests.helpers.job_helpers``.
    named = re.compile(r"(?<![\w./])(?:" + "|".join(map(re.escape, spellings)) + r")(?![\w])")
    return any(
        named.search(text) and (not is_python or _says(text, named))
        for is_python, text in _code_texts(root)
    )


def _says(source: str, named: re.Pattern[str]) -> bool:
    """A string or an import in ``source`` names it: a comment is not an importer."""

    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return True
    words = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)]
    words += names_in(tree, "")
    return any(isinstance(word, str) and named.search(word) for word in words)


def _conftests_for(paths: Iterable[str], files: set[str], *, below: str = "") -> set[str]:
    found: set[str] = set()
    for path in paths:
        parts = path.split("/")[:-1]
        for end in range(1, len(parts) + 1):
            candidate = "/".join([*parts[:end], "conftest.py"])
            if candidate in files and candidate.startswith(below):
                found.add(candidate)
    return found


def lanes_reaching(
    changed: Sequence[str],
    *,
    root: Path,
    windows_targets: Sequence[str],
    ffmpeg_guard: str,
    phone_tree: str,
) -> set[str] | None:
    """The side lanes that reach any of the changed ``tests/**.py`` modules, or ``None`` when it cannot be resolved."""

    graph = _graph(root, frozenset(p for p in changed if not (root / p).is_file()))
    if graph.unreadable:
        return None
    files = graph.files
    windows = {p for p in files if any(p == t or p.startswith(t + "/") for t in windows_targets)}
    ffmpeg = set(_guarded_tests(root, ffmpeg_guard))
    phone = {p for p in files if p.startswith(phone_tree)}
    closures = {
        # The browser lane runs with ``--confcutdir`` set to its own tree.
        "phone_e2e": graph.reached(phone | _conftests_for(phone, files, below=phone_tree)),
        "ffmpeg_lane": graph.reached(ffmpeg | _conftests_for(ffmpeg, files)),
        "windows": graph.reached(windows | _conftests_for(windows, files)),
    }
    everywhere = graph.reached({"tests/conftest.py"} & files | graph.plugins)
    helpers = [path for path in changed if not _is_test(path)]
    if any(path in everywhere or not graph.has_a_test_above(path) for path in helpers):
        return None
    if _named_outside_tests(helpers, root):
        return None
    return {
        lane
        for lane, seen in closures.items()
        if seen.intersection(changed) or (helpers and seen & graph.open)
    }
