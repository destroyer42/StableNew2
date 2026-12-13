"""PHONE-UX-05: the phone tests take their sizes from ``tests/phone_e2e/sizes.py`` and set none of their own."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.phone_e2e import sizes

FOLDER = Path(__file__).resolve().parents[1] / "phone_e2e"
EVERY = {sizes.SMALL, sizes.PHONE, sizes.LARGE, *sizes.SIZES}
DIMENSIONS = {number for size in EVERY for number in size}


def number(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is int


def own_sizes(source: str) -> list[int]:
    """The lines that write a screen size down: a (width, height) pair, a viewport given in numbers, a device looked up
    by name, or a comparison (or a sum within one) with a width or height of the sizes file."""

    found = set()
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, (ast.Tuple, ast.List))
            and len(node.elts) == 2
            and all(map(number, node.elts))
        ):
            width, height = (element.value for element in node.elts)
            if 300 <= width <= 600 and 600 <= height <= 1100:
                found.add(node.lineno)
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "set_viewport_size":
            given = [
                value
                for part in ast.walk(node)
                if isinstance(part, ast.Dict)
                for value in part.values
            ]
            if any(map(number, given)):
                found.add(node.lineno)
        elif isinstance(node, ast.Subscript) and getattr(node.value, "attr", "") == "devices":
            if isinstance(node.slice, ast.Constant):
                found.add(node.lineno)
        elif isinstance(node, (ast.Compare, ast.BinOp)):
            sides = (
                [node.left, *node.comparators]
                if isinstance(node, ast.Compare)
                else [node.left, node.right]
            )
            if any(number(side) and side.value in DIMENSIONS for side in sides):
                found.add(node.lineno)
    return sorted(found)


def test_the_sizes_file_is_the_only_place_sizes_are_set() -> None:
    found = {
        path.name: lines
        for path in sorted(FOLDER.glob("*.py"))
        if path.name != "sizes.py" and (lines := own_sizes(path.read_text(encoding="utf-8")))
    }
    assert not found, f"take these from tests/phone_e2e/sizes.py: {found}"


@pytest.mark.parametrize(
    "line",
    [
        "SIZES = [(393, 851)]",
        'page.set_viewport_size({"width": 500, "height": height})',
        'playwright.devices["iPhone 13"]',
        f"assert width <= {sizes.PHONE[0]}",
        f"room = {sizes.PHONE[1]} - top",
    ],
)
def test_a_size_written_in_a_test_is_found(line: str) -> None:
    assert own_sizes(line) == [1]
