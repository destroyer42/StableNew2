"""RECIPES-3 RC-4: the shared apply cases (``tests/data/clip_recipe_apply_cases.json``), read for the desktop's planner
test and the phone page's browser test, so one table decides both."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CASES_PATH = Path(__file__).resolve().parents[1] / "data" / "clip_recipe_apply_cases.json"


def _value(raw: Any) -> Any:
    if isinstance(raw, dict) and set(raw) == {"repeat", "times"}:
        return raw["repeat"] * raw["times"]
    return raw


def load_cases() -> list[dict[str, Any]]:
    table = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    cases = table["cases"]
    for case in cases:
        case["values"] = {key: _value(value) for key, value in case["values"].items()}
    return cases


def expected(case: dict[str, Any], surface: str) -> tuple[set[str], set[str]]:
    """``(recipe keys filled, recipe keys named as not applied)`` on ``surface``: ``desktop`` or ``phone``."""

    filled = set(case["both"]["filled"]) | set(case.get(surface, {}).get("filled", ()))
    skipped = set(case["both"]["skipped"]) | set(case.get(surface, {}).get("skipped", ()))
    return filled, skipped
