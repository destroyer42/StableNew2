"""PHONE-UX-01 ratchet: the phone tests find elements by hook, not by wording.

A lookup by wording is ``get_by_text`` (or ``_label``, ``_placeholder``, ``_title``, ``_alt_text``), ``get_by_role``
with a name, ``has_text``/``has_not_text``, or a text selector. ``wording_lookups_baseline.json`` records how many each
file of ``tests/phone_e2e`` still has; a file it does not list has none. A count may only fall: when you convert
lookups to ``hook()``, lower that file's number here (or drop the line at zero).
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
PHONE_TESTS = HERE.parent / "phone_e2e"
BASELINE = HERE / "wording_lookups_baseline.json"
BY_WORDING = {
    "get_by_text",
    "get_by_label",
    "get_by_placeholder",
    "get_by_title",
    "get_by_alt_text",
}
TEXT_SELECTOR = re.compile(r"(?:^|[\s>])text=|:has-text\(|:text(?:-is|-matches)?\(")


def lookups(source: str) -> int:
    count = 0
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            given = {keyword.arg for keyword in node.keywords}
            if (
                name in BY_WORDING
                or (name == "get_by_role" and "name" in given)
                or given & {"has_text", "has_not_text"}
            ):
                count += 1
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            count += bool(TEXT_SELECTOR.search(node.value))
    return count


def test_the_counter_sees_each_kind_of_lookup_by_wording() -> None:
    source = """
page.get_by_text("Keep")
page.get_by_role("button", name="Keep", exact=True)
page.locator(".run", has_text="Batch")
page.locator("button:has-text('Keep')")
page.locator("text=Keep")
page.get_by_role("button")
page.locator("[data-hook='triage.keep']")
"""
    assert lookups(source) == 5


def test_no_phone_test_file_gains_a_lookup_by_wording() -> None:
    found = {
        path.name: count
        for path in sorted(PHONE_TESTS.glob("*.py"))
        if (count := lookups(path.read_text(encoding="utf-8")))
    }
    recorded = json.loads(BASELINE.read_text(encoding="utf-8"))
    changed = {
        name: f"{recorded.get(name, 0)} recorded, {found.get(name, 0)} now"
        for name in sorted(set(found) | set(recorded))
        if found.get(name, 0) != recorded.get(name, 0)
    }
    assert not changed, (
        "Lookups by wording in tests/phone_e2e differ from the baseline. A rise: find the element with hook() "
        f"instead. A fall: lower the number in {BASELINE.name}. {changed}"
    )
