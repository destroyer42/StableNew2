"""Parse each file of this checkout once, for the CI tool tests that plan against the real tree.

``harness_policy`` and ``affected_tests`` read and parse the whole checkout on every call. The tests only read it, so
the parse of a file is shared between calls; names are still resolved against each call's own module table. Trees a
test writes (``tmp_path``) are never cached.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import affected_tests  # noqa: E402
import harness_policy  # noqa: E402
import nightly_policy  # noqa: E402


def _may_name_a_new_module(graph, path: str, known: frozenset[str]) -> bool:
    """A string only counts as a reference when its module exists, so a module the first parse did not know (the
    extra, not yet written one of a ``changed`` list) means a fresh parse of any file whose text holds its name."""

    new = graph.modules.keys() - known
    return any(name.rpartition(".")[2] in graph.text(path) for name in new)


@pytest.fixture(scope="module")
def shared_parses() -> Iterator[None]:
    imported_names, parse = affected_tests.imported_names, harness_policy._Graph._parse
    imports: dict[tuple, frozenset[str]] = {}
    lookups: dict[str, tuple[list[tuple[frozenset[str], str]], frozenset[str], bool]] = {}
    has_mark, marks = nightly_policy._has_mark, dict[Path, bool]()

    def cached_mark(path: Path) -> bool:
        if not path.is_relative_to(ROOT):
            return has_mark(path)
        if path not in marks:
            marks[path] = has_mark(path)
        return marks[path]

    def cached_names(path: Path, module: str, *, strict: bool = False) -> set[str]:
        if not path.is_relative_to(ROOT):
            return imported_names(path, module, strict=strict)
        key = (path, module, strict)
        if key not in imports:
            imports[key] = frozenset(imported_names(path, module, strict=strict))
        return set(imports[key])

    def cached_parse(graph, path: str) -> None:
        if graph.root != ROOT:
            return parse(graph, path)
        if path not in lookups or _may_name_a_new_module(graph, path, lookups[path][1]):
            asked: list[tuple[frozenset[str], str]] = []
            resolve = graph._resolve

            def recording(names: Iterable[str], importer: str) -> set[str]:
                asked.append((frozenset(names), importer))
                return resolve(asked[-1][0], importer)

            graph._resolve = recording
            try:
                parse(graph, path)
            finally:
                del graph._resolve
            lookups[path] = (asked, frozenset(graph.modules), path in graph.unreadable)
            return None
        (imported, referenced), _known, unreadable = lookups[path]
        graph._imports[path] = graph._resolve(*imported)
        # An exact name only: ``_parse`` drops a string that merely has a module as its parent.
        exact = frozenset(name for name in referenced[0] if name in graph.modules)
        graph._references[path] = graph._imports[path] | graph._resolve(exact, referenced[1])
        if unreadable:
            graph.unreadable.add(path)
        return None

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(affected_tests, "imported_names", cached_names)
        patch.setattr(harness_policy._Graph, "_parse", cached_parse)
        patch.setattr(nightly_policy, "_has_mark", cached_mark)
        yield
