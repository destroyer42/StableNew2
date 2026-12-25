"""PC-CATCH-UP: a rating set answered on the PC, against the real gateway app in process (no network, GPU or display)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from src.app import rating_desk
from src.app.rating_desk import DAILY, HERE, PHONE, SetAnswers
from src.video.video_eval_rating_task import RatingConflict, RatingSpec
from tests.app.test_review_gateway_ratings import PAIR_ANSWERS, Env
from tests.app.test_review_gateway_ratings_ranking import TASK, _register
from tools import rating_inbox


@pytest.fixture
def env(tmp_path: Path):
    environment = Env(tmp_path)
    yield environment
    environment.rig.close()


def _open(env: Env) -> list[str]:
    return [one.spec.task_id for one in rating_desk.open_sets(env.folder)]


def _answered(env: Env) -> SetAnswers:
    answers = rating_desk.begin(env.folder, "demo-pairs")
    for item_id, _clip, values in PAIR_ANSWERS:
        answers.give((item_id, ""), "motion_better", values["motion_better"])
    return answers


def test_only_a_set_the_phone_has_is_open_and_its_copies_name_nothing(env: Env) -> None:
    env.register_pairs()
    assert _open(env) == []  # not sent yet
    env.step()
    assert _open(env) == ["demo-pairs"]

    [one] = rating_desk.open_sets(env.folder)
    copies = rating_desk.item_copies(env.folder, one.spec, one.spec.items[0])
    assert list(copies) == ["", "A", "B"]
    assert copies["A"] is not None and copies["A"].read_bytes() == b"stripped:p01_A.mp4"
    assert not any(word in path.name for path in copies.values() if path for word in ("p01", "A."))

    (env.root / "p01_A.mp4").write_bytes(b"changed since")
    assert rating_desk.item_copies(env.folder, one.spec, one.spec.items[0])["A"] is None


def test_answers_from_the_pc_close_the_set_on_the_phone_at_the_next_step(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.phone()

    answers = _answered(env)
    assert answers.complete("p01") and answers.answered() == 2
    reveal = rating_desk.submit(env.folder, "demo-pairs", answers.payload())
    assert reveal[0]["title"] == "Wins per arm"
    assert [row["motion_better"] for row in env.rows()] == ["A", "B"]
    assert _open(env) == []

    env.step()  # no heartbeat has passed

    [only] = env.tasks()
    assert (only["state"], "PC" in only["note"]) == ("done", True)
    [found] = rating_inbox.sets(env.folder)
    assert found.state == "answered"  # it is read like a phone's answers, not passed over
    with pytest.raises(RatingConflict, match="already_rated"):
        rating_desk.submit(env.folder, "demo-pairs", answers.payload())


def test_a_set_answered_on_the_phone_is_gone_on_the_pc(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.phone()
    half = _answered(env)
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    env.step()

    assert _open(env) == []
    with pytest.raises(RatingConflict, match="already_rated"):
        rating_desk.submit(env.folder, "demo-pairs", half.payload())


def test_the_phone_is_refused_when_the_pc_was_first(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.phone()
    answers = rating_desk.begin(env.folder, "demo-pairs")
    for item_id in ("p01", "p02"):
        answers.give((item_id, ""), "motion_better", "tie")
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    rating_desk.submit(env.folder, "demo-pairs", answers.payload())
    env.step()

    assert [row["motion_better"] for row in env.rows()] == ["tie", "tie"]


def test_incomplete_answers_write_nothing_and_a_withdrawn_set_is_said(env: Env) -> None:
    path = env.register_pairs()
    env.step()
    with pytest.raises(RatingConflict, match="invalid_record"):
        rating_desk.submit(env.folder, "demo-pairs", _answered(env).payload()[:1])
    assert [row["motion_better"] for row in env.rows()] == ["", ""]
    path.unlink()
    with pytest.raises(RatingConflict, match="unknown_task"):
        rating_desk.begin(env.folder, "demo-pairs")


def test_the_follow_up_question_is_registered(env: Env) -> None:
    env.register_pairs(
        follow_up={
            "task_id": "demo-pick",
            "title": "Which runs next?",
            "options": [{"value": "x", "label": "X"}, {"value": "y", "label": "Y"}],
            "result": {"adapter": "answer_file", "path": "pick.txt"},
        }
    )
    env.step()
    rating_desk.submit(env.folder, "demo-pairs", _answered(env).payload())
    assert (env.folder / "demo-pick.json").is_file()
    env.step()
    assert _open(env) == ["demo-pick"]


def test_half_an_answer_comes_back_and_goes_once_it_is_sent(env: Env) -> None:
    env.register_pairs()
    env.step()
    answers = rating_desk.begin(env.folder, "demo-pairs")
    answers.give(("p01", ""), "motion_better", "B")
    answers.notes[("p02", "")] = "looked twice"
    rating_desk.keep_draft(env.folder, "demo-pairs", answers.draft())

    again = rating_desk.begin(env.folder, "demo-pairs")
    assert again.values[("p01", "")] == {"motion_better": "B"}
    assert again.notes[("p02", "")] == "looked twice" and again.answered() == 1

    again.give(("p02", ""), "motion_better", "A")
    rating_desk.submit(env.folder, "demo-pairs", again.payload())
    rating_desk.keep_draft(env.folder, "demo-pairs", again.draft())  # a late one
    assert not list((env.folder / "desk" / "drafts").glob("*.json"))

    odd = {"answers": [{"item_id": "p01", "clip_id": "", "values": {"motion_better": "Z"}}]}
    assert SetAnswers(again.spec, odd).payload() == []


def test_a_grid_keeps_the_phones_rules_for_rejected_pictures(env: Env) -> None:
    _register(env)
    env.step()
    answers = rating_desk.begin(env.folder, TASK)
    for clip in "ABC":
        answers.give(("s01", clip), "adherence", "met")
    answers.give(("s01", "D"), "adherence", "met")
    answers.give(("s01", "D"), "reject", "blocked")
    assert answers.values[("s01", "D")] == {"reject": "blocked"}
    answers.tap("s01", "rank", "D")  # a rejected picture has no place
    answers.tap("s01", "rank", "C")
    assert not answers.complete("s01")
    answers.tap("s01", "rank", "A")
    assert answers.values[("s01", "")] == {"rank": "C>A>B"} and answers.complete("s01")
    assert SetAnswers(answers.spec, answers.draft()).payload() == answers.payload()

    rating_desk.submit(env.folder, TASK, answers.payload())
    with (env.root / "ranking.csv").open(newline="", encoding="utf-8") as stream:
        [row] = list(csv.DictReader(stream))
    assert (row["rank_order"], row["rank_reject"]) == ("C>A>B", "D:blocked")

    for clip in "ABC":
        answers.give(("s01", clip), "reject", "bad")
    assert answers.values[("s01", "")] == {"rank": "none"} and answers.complete("s01")


def test_a_plain_ranking_takes_an_order_or_all_the_same() -> None:
    spec = RatingSpec(
        {
            "task_id": "demo-order",
            "kind": "ranking",
            "criteria": [{"criterion_id": "best", "label": "B", "type": "rank", "required": True}],
            "items": [
                {"item_id": "s1", "clips": [{"clip_id": c, "label": c, "path": c} for c in "ABC"]}
            ],
        },
        Path("."),
    )
    answers = SetAnswers(spec)
    answers.tap("s1", "best", "B")
    answers.tap("s1", "best", "A")
    assert answers.values[("s1", "")] == {"best": "B>A>C"}
    answers.tap("s1", "best", "A")
    assert answers.values[("s1", "")] == {} and not answers.complete("s1")
    answers.tie("s1", "best")
    assert SetAnswers(spec, answers.draft()).values[("s1", "")] == {"best": "tie"}
    answers.tie("s1", "best")
    assert not answers.complete("s1")


def test_where_a_set_is_answered(env: Env) -> None:
    data = json.loads(env.register_pairs().read_text(encoding="utf-8"))
    assert rating_desk._where(RatingSpec(data, env.root)) == HERE
    assert rating_desk._where(RatingSpec({**data, "partial": True}, env.root)) == DAILY
    assert rating_desk._where(RatingSpec({**data, "form": "setup"}, env.root)) == PHONE
