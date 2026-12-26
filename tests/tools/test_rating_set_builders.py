"""RATING-SET-BUILDERS: no set maker registers around the shared checks."""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_DIRECT = "register_rating_task"
_UNWRITTEN = "app_made"
#: The registration itself, the shared checks, and the app's own features, which build one fixed kind of question from
#: the app's records. A study builder or a batch sitting does not belong here: it calls ``register_checked``.
#: The app features here are not experiments, so none of them writes a pass rule or a pilot note.
_MAY_REGISTER = {
    "src/video/video_eval_rating_task.py",
    "src/video/rating_set_rules.py",
    "src/app/phone_control/lane_ops.py",
    "src/app/phone_control/learning.py",
    "src/app/rating_desk.py",
    "src/characters/picture_step.py",
    "src/learning/daily_ten.py",
    "src/learning/fix_strength_rating.py",
}


def _uses_direct_registration(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.alias) and node.name == _DIRECT:
            return True
        if isinstance(node, ast.Attribute) and node.attr == _DIRECT:
            return True
    return False


def test_only_the_shared_checks_and_named_app_features_register_directly() -> None:
    found = {
        path.relative_to(REPO).as_posix()
        for top in ("src", "tools", "scripts")
        for path in (REPO / top).rglob("*.py")
        if _DIRECT in (text := path.read_text(encoding="utf-8-sig"))
        and _uses_direct_registration(text)
    }
    assert found - _MAY_REGISTER == set(), "register through rating_set_rules.register_checked"


def test_only_the_finished_batch_sitting_skips_the_pass_rule_and_pilot_note() -> None:
    """It goes through the shared checks, but the app makes it by itself."""

    found = {
        path.relative_to(REPO).as_posix()
        for top in ("src", "tools", "scripts")
        for path in (REPO / top).rglob("*.py")
        if f"{_UNWRITTEN}=True" in path.read_text(encoding="utf-8-sig")
    }
    assert found == {"src/app/batch_inbox/rating_sitting.py"}


def test_both_ways_of_reaching_the_registration_are_seen() -> None:
    assert _uses_direct_registration(f"from x import {_DIRECT} as other")
    assert _uses_direct_registration(f"import x\nx.{_DIRECT}({{}}, '.')")
    assert not _uses_direct_registration(f"'''{_DIRECT}'''")
