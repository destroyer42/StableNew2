"""RECIPES-3 RC-4: the shared apply cases, run against the desktop's planner. The phone page runs the same table in
``tests/phone_e2e/test_recipe_apply_cases.py``; where a form differs by design the table says so."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.video.clip_recipe_apply import LABELS, ApplyContext, FormFacts, plan
from src.video.workflow_tasks import TASK_ANIMATE, TASK_CONTINUE
from tests.helpers.clip_recipe_cases import expected, load_cases
from tests.helpers.make_video_313 import RECOMMENDED_ID, make_app

CASES = load_cases()
_BY_LABEL = {label: key for key, label in LABELS.items()}


@pytest.fixture(scope="module")
def context(tmp_path_factory) -> ApplyContext:
    _app, controller, _service = make_app(tmp_path_factory.mktemp("records"))
    return ApplyContext(
        {record["workflow_id"]: record for record in controller.list_workflow_specs()}
    )


def _form(name: str) -> FormFacts:
    if name == "continue":
        return FormFacts(mode=TASK_CONTINUE, engine_id=RECOMMENDED_ID)
    # Again with changes is the Re-run form: "same as the clip" means the earlier clip's seed.
    return FormFacts(
        mode=TASK_ANIMATE, engine_id=RECOMMENDED_ID, rerun=name == "again", parent_seed=5
    )


def _key(label: str) -> str:
    return _BY_LABEL.get(label) or label.lower().replace(" ", "_")


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_the_planner_fills_and_names_what_the_table_says(case: dict[str, Any], context) -> None:
    recipe = SimpleNamespace(
        recipe_id="clip-abc123",
        revision=3,
        name=case["name"],
        target=case["target"],
        values=case["values"],
    )
    applied = plan(recipe, _form(case["form"]), context)
    filled, skipped = expected(case, "desktop")
    assert set(applied.recipe_keys) == filled, applied.summary()
    assert {_key(item.label) for item in applied.skipped} == skipped, applied.summary()
    for key, text in case.get("note", {}).items():
        assert any(text in item.note for item in applied.sets if item.recipe_key == key), (
            applied.details()
        )
