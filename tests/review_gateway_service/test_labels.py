"""PHONE-UX-01: the labels file parses, has no key twice, and holds every label the page's modules ask for."""

from __future__ import annotations

import re

import pytest

from tests.review_gateway_service.labels_file import (
    AREA_DIR,
    BEGIN,
    END,
    LABELS_JS,
    STATIC_DIR,
    areas,
    label,
    labels,
    parse,
)


def _asked_for(source: str) -> set[str]:
    """The keys a module names: each dotted string inside a ``t(...)`` call, and each ``LABELS.a.b`` path."""

    found = {match[len("LABELS.") :] for match in re.findall(r"\bLABELS(?:\.[a-z_]+)+", source)}
    for match in re.finditer(r"(?<![\w.])t\(", source):
        depth, end = 1, match.end()
        while end < len(source) and depth and not (depth == 1 and source[end] == "{"):
            depth += {"(": 1, ")": -1}.get(source[end], 0)
            end += 1
        found.update(re.findall(r'"([a-z]+(?:\.[a-z0-9_]+)+)"', source[match.end() : end]))
    return found


def test_the_labels_file_has_a_section_per_feature_and_no_key_twice() -> None:
    assert {"core", "inbox", "triage"} <= set(labels())
    with pytest.raises(ValueError, match="key twice: keep"):
        parse(f'x = {BEGIN} {{"triage": {{"keep": "a", "keep": "b"}}}} {END};')


def test_labels_js_joins_every_area_file_under_its_own_name() -> None:
    joined = re.search(r"export const LABELS = \{([^}]*)\};", LABELS_JS.read_text(encoding="utf-8"))
    assert joined is not None
    assert [name.strip() for name in joined[1].split(",")] == areas()
    assert sorted(areas()) == sorted(path.stem for path in AREA_DIR.glob("*.js"))
    for name in areas():
        source = (AREA_DIR / f"{name}.js").read_text(encoding="utf-8")
        assert source.count(BEGIN) == source.count(END) == 1
        assert isinstance(parse(source), dict)


def test_every_label_a_module_asks_for_is_in_the_file() -> None:
    asked = {
        (path.relative_to(STATIC_DIR).as_posix(), key)
        for path in STATIC_DIR.rglob("*.js")
        if path.name != "labels.js" and AREA_DIR not in path.parents
        for key in _asked_for(path.read_text(encoding="utf-8"))
    }
    missing = []
    for path, key in sorted(asked):
        node = labels()
        for part in key.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        if node is None:
            missing.append(f"{path}: {key}")
    assert len(asked) > 100
    assert missing == []


def test_a_label_is_filled_in_as_the_page_fills_it() -> None:
    assert label("inbox.review_all", n=3) == "Review all (3)"
