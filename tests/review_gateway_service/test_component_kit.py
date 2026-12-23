"""PHONE-UX-03: the component kit under ``core/kit``: its modules, its caps, its one icon set, and the kit page that
draws it. What it looks and behaves like is in ``tests/phone_e2e/test_kit.py``."""

from __future__ import annotations

import re

from tests.review_gateway_service.conftest import GATEWAY_ROOT

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
KIT = STATIC / "core" / "kit"
COMPONENTS = {
    "button",
    "card",
    "chip",
    "decisionbar",
    "draw",
    "empty",
    "row",
    "segmented",
    "sheet",
    "snackbar",
    "status",
    "tile",
}
MEANINGS = [
    "open",
    "close",
    "back",
    "previous",
    "next",
    "info",
    "more",
    "select",
    "delete",
    "favorite",
    "keep",
    "undo",
    "retry",
    "warning",
    "done",
    "queue",
    "settings",
]


def read(name: str) -> str:
    return (KIT / name).read_text(encoding="utf-8")


def test_the_kit_is_one_small_module_a_component_and_one_stylesheet() -> None:
    assert {path.name for path in KIT.iterdir()} == {
        *(f"{name}.js" for name in COMPONENTS),
        "icons.js",
        "page.js",
        "kit.css",
    }
    for path in KIT.iterdir():
        assert path.read_text(encoding="utf-8").count("\n") <= 300, path.name
    assert "/core/kit/kit.css" in (STATIC / "index.html").read_text(encoding="utf-8")


def test_there_is_one_icon_for_each_meaning_and_no_two_are_drawn_alike() -> None:
    drawn = re.findall(r'^  (\w+): "([^"]+)",', read("icons.js"), re.MULTILINE)

    assert [name for name, _ in drawn] == MEANINGS
    assert len({path for _, path in drawn}) == len(MEANINGS)


def test_the_kit_page_draws_every_component() -> None:
    imported = set(re.findall(r'from "\./(\w+)\.js";', read("page.js")))

    assert imported == COMPONENTS | {"icons"}


def test_the_press_focus_and_motion_rules_are_written_once_from_the_tokens() -> None:
    sheet = read("kit.css")

    assert ":focus-visible" in sheet and ":active" in sheet
    assert "prefers-reduced-motion: reduce" in sheet
    # A kit rule names a motion token, never a time of its own; the reduced-motion rule alone cuts to one millisecond.
    assert set(re.findall(r"(?<![\w.-])(\d*\.?\d+m?s)\b", sheet)) <= {"1ms", "0.001s", "0s"}
    core = (STATIC / "core" / "core.css").read_text(encoding="utf-8")
    times = [int(value) for value in re.findall(r"--motion(?:-fast|-slow)?: (\d+)ms;", core)]
    assert len(times) == 3 and all(120 <= value <= 220 for value in times)
