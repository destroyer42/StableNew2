"""RG-RANK on the PC: a ranking with per-picture answers goes to the gateway and its submission comes back as cells.

Uses the rig of ``test_review_gateway_ratings`` (the real gateway app in process, no network, GPU or display).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from PIL import Image

from src.video.video_eval_rating_task import register_rating_task
from tests.app.test_review_gateway_ratings import NOW, Env

TASK = "demo-grid"


@pytest.fixture
def env(tmp_path: Path):
    environment = Env(tmp_path)
    yield environment
    environment.rig.close()


def _register(env: Env) -> Path:
    for letter in "ABCD":
        Image.new("RGB", (40, 30), "#224466").save(env.root / f"s01_{letter}.png")

    def clip(name: str, values: list[str]) -> dict:
        return {
            "criterion_id": name,
            "label": name,
            "type": "enum",
            "required": False,
            "scope": "clip",
            "options": [{"value": value, "label": value} for value in values],
        }

    return register_rating_task(
        {
            "schema": "stablenew.rating-set.v1",
            "task_id": TASK,
            "title": "Demo grid",
            "kind": "ranking",
            "created_at": NOW,
            "root": str(env.root),
            "criteria": [
                {"criterion_id": "rank", "label": "Best first", "type": "rank", "required": True},
                clip("reject", ["bad", "blocked"]),
                clip("adherence", ["met", "partly", "missed"]),
            ],
            "items": [
                {
                    "item_id": "s01",
                    "checklist": ["one subject", "red door"],
                    "clips": [{"clip_id": c, "label": c, "path": f"s01_{c}.png"} for c in "ABCD"],
                }
            ],
            "result": {"adapter": "ranking_csv", "sheet": "ranking.csv"},
        },
        env.folder,
    )


def test_the_checklist_and_scopes_reach_the_phone_and_the_answers_fill_ranking_csv(
    env: Env,
) -> None:
    _register(env)
    env.step()
    env.phone()

    shown = env.task(TASK)
    assert shown["items"][0]["checklist"] == ["one subject", "red door"]
    assert [c.get("scope") for c in shown["criteria"]] == [None, "clip", "clip"]
    assert "private-eval" not in json.dumps(shown) and ".png" not in json.dumps(shown)

    env.answer_and_submit(
        TASK,
        [
            ("s01", "", {"rank": "C>A>B"}),
            ("s01", "A", {"adherence": "met"}),
            ("s01", "B", {"adherence": "partly"}),
            ("s01", "C", {"adherence": "missed"}),
            ("s01", "D", {"reject": "blocked"}),
        ],
    )
    env.step()

    with (env.root / "ranking.csv").open(newline="", encoding="utf-8") as stream:
        [row] = list(csv.DictReader(stream))
    assert row == {
        "item_id": "s01",
        "rank_order": "C>A>B",
        "rank_reject": "D:blocked",
        "adherence": "A:met|B:partly|C:missed",
        "notes": "",
    }
    assert env.task(TASK)["state"] == "done"


def test_a_desk_cell_that_differs_refuses_the_phones_submission(env: Env) -> None:
    _register(env)
    env.step()
    env.phone()
    (env.root / "ranking.csv").write_text(
        "item_id,rank_order,rank_reject,adherence,notes\ns01,,D:bad,,\n", encoding="utf-8"
    )
    before = (env.root / "ranking.csv").read_bytes()
    env.answer_and_submit(
        TASK,
        [
            ("s01", "", {"rank": "C>A>B"}),
            ("s01", "A", {"adherence": "met"}),
            ("s01", "B", {"adherence": "met"}),
            ("s01", "C", {"adherence": "met"}),
            ("s01", "D", {"reject": "blocked"}),
        ],
    )
    env.step()

    assert env.task(TASK)["state"] == "refused"
    assert env.task(TASK)["reason_code"] == "already_rated"
    assert (env.root / "ranking.csv").read_bytes() == before
