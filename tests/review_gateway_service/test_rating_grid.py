"""RG-RANK: a ranking of up to 12 pictures with per-picture answers, on the gateway. The PC stays the authority."""

from __future__ import annotations

import json

import pytest
from jsonschema import Draft202012Validator
from review_gateway.contract import Contract, ContractError

from tests.review_gateway_service import rating_samples as samples
from tests.review_gateway_service.conftest import SCHEMA_PATH, Rig
from tests.review_gateway_service.test_rating import answer, detail, listed, paired, pending, submit

TASK = "demo-grid"


@pytest.fixture(scope="module")
def contract() -> Contract:
    return Contract(SCHEMA_PATH)


def put(rig: Rig, item_id: str, clip_id: str = "", **values: str):
    return answer(rig, TASK, item_id, values, clip_id=clip_id)


def finish(rig: Rig) -> None:
    """Every item whole: s01 keeps A, C, B in that order, rejects D, E and F; s02 keeps all three."""

    assert put(rig, "s01", rank="C>A>B").status_code == 200
    for clip in "ABC":
        assert put(rig, "s01", clip, adherence="met").status_code == 200
    for clip in "DEF":
        assert put(rig, "s01", clip, reject="bad").status_code == 200
    assert put(rig, "s02", rank="B>A>C").status_code == 200


# --- the contract ------------------------------------------------------------------------------------------------------


def test_a_grid_task_of_twelve_pictures_is_part_of_the_contract(contract: Contract) -> None:
    task = samples.grid_task(counts=(12,))
    contract.validate("rating_task", task)
    Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))).validate(task)


def test_a_seventeenth_picture_a_seventh_checklist_line_and_a_long_line_are_refused(
    contract: Contract,
) -> None:
    seventeen = samples.grid_task(counts=(12,))
    seventeen["items"][0]["clips"].extend(
        {"clip_id": clip, "label": clip, "media": samples.media(clip.encode() * 12, "image/png")}
        for clip in "MNOPQ"
    )
    seven = samples.grid_task()
    seven["items"][0]["checklist"] = [f"line {n}" for n in range(7)]
    long = samples.grid_task()
    long["items"][0]["checklist"] = ["x" * 121]
    empty = samples.grid_task()
    empty["items"][0]["checklist"] = [""]
    for task in (seventeen, seven, long, empty):
        with pytest.raises(ContractError):
            contract.validate("rating_task", task)


def test_a_scope_other_than_item_or_clip_is_refused(contract: Contract) -> None:
    task = samples.grid_task()
    task["criteria"][1]["scope"] = "row"
    with pytest.raises(ContractError):
        contract.validate("rating_task", task)


def test_a_submission_may_carry_an_answer_for_every_picture_of_a_full_task(
    contract: Contract,
) -> None:
    answers = [
        {"item_id": f"s{n:02d}", "clip_id": clip, "values": {"anatomy": "yes"}, "notes": ""}
        for n in range(60)
        for clip in ("", *samples.LETTERS)
    ]
    assert len(answers) == 780
    page = samples.submission_page()
    page["submissions"][0]["answers"] = answers
    contract.validate("rating_submission_page", page)
    page["submissions"][0]["answers"] = [*answers, answers[0]]
    with pytest.raises(ContractError):
        contract.validate("rating_submission_page", page)


# --- publishing: the rules the schema cannot state ---------------------------------------------------------------------


def publish_status(rig: Rig, task: dict) -> int:
    return rig.sync.post("/sync/v1/rating-tasks", json=task).status_code


def test_a_grid_task_is_published_and_listed_by_its_items(rig: Rig) -> None:
    assert samples.publish(rig, samples.grid_task())["status"] == "ready"
    paired(rig)
    [task] = listed(rig)["tasks"]
    assert (task["kind"], task["answered"], task["total"]) == ("ranking", 0, 2)
    shown = detail(rig, TASK)
    assert shown["items"][0]["checklist"] == ["one subject", "red door", "no text"]
    assert [c.get("scope") for c in shown["criteria"]] == [None, "clip", "clip", "clip"]


@pytest.mark.parametrize(
    "change",
    [
        lambda t: t["criteria"][1].update(criterion_id="colour"),  # not a per-picture criterion
        lambda t: t["criteria"][1].update(required=True),
        lambda t: t["criteria"][1].update(type="score"),
        lambda t: t["criteria"][1].update(options=[{"value": "gone", "label": "Gone"}]),
        lambda t: t.update(kind="scores"),
        lambda t: t["criteria"].pop(0),  # no rank
        lambda t: t["criteria"].append(
            {"criterion_id": "second", "label": "Second", "type": "rank", "required": True}
        ),
        lambda t: t["items"][0].update(checklist=["one"]) or t["criteria"].pop(3),  # no adherence
        lambda t: t["items"][0]["clips"][0].update(clip_id="none"),
        lambda t: t["items"][0].update(clips=t["items"][0]["clips"][:1]),  # a ranking needs two
    ],
)
def test_a_task_that_breaks_the_per_picture_rules_is_refused(rig: Rig, change) -> None:
    task = samples.grid_task()
    change(task)
    assert publish_status(rig, task) == 422


def test_other_kinds_keep_six_pictures_and_a_plain_enum_keeps_two_options(rig: Rig) -> None:
    seven = samples.grid_task(counts=(7,))
    seven["kind"], seven["criteria"] = (
        "scores",
        [{"criterion_id": "s", "label": "S", "type": "score", "required": True}],
    )
    assert publish_status(rig, seven) == 422
    one_option = samples.score_task()
    one_option["criteria"][1]["options"] = one_option["criteria"][1]["options"][:1]
    assert publish_status(rig, one_option) == 422


def test_a_plain_ranking_of_twelve_pictures_is_published(rig: Rig) -> None:
    task = samples.grid_task(counts=(12,), checklist=False, adherence=False)
    task["criteria"] = [{"criterion_id": "motion", "label": "M", "type": "rank", "required": True}]
    assert samples.publish(rig, task)["status"] == "ready"


def test_a_grid_tasks_shape_cannot_change_once_answered(rig: Rig) -> None:
    samples.publish(rig, samples.grid_task())
    paired(rig)
    assert put(rig, "s02", rank="A>B>C").status_code == 200
    changed = samples.grid_task()
    changed["criteria"][1]["options"] = changed["criteria"][1]["options"][:1]
    assert publish_status(rig, changed) == 409
    assert (
        samples.publish(rig, samples.grid_task())["status"] == "ready"
    )  # the same task again is fine


# --- answers -----------------------------------------------------------------------------------------------------------


@pytest.fixture
def sitting(rig: Rig) -> Rig:
    samples.publish(rig, samples.grid_task())
    paired(rig)
    return rig


@pytest.mark.parametrize(
    "item, clip, values, accepted",
    [
        (
            "s01",
            "",
            {"rank": "C>A>B"},
            True,
        ),  # a part of the pictures: the rejects are checked at Submit
        ("s01", "", {"rank": "A"}, True),
        ("s01", "", {"rank": "none"}, True),
        ("s01", "", {"rank": "A>A"}, False),  # a duplicate
        ("s01", "", {"rank": "A=B"}, False),  # no ties
        ("s01", "", {"rank": "tie"}, False),
        ("s01", "", {"rank": "A>Z"}, False),
        ("s01", "", {"rank": "A>"}, False),
        ("s01", "", {"reject": "bad"}, False),  # a picture criterion on the item
        ("s01", "A", {"rank": "A"}, False),  # the order on a picture
        ("s01", "A", {"reject": "bad", "anatomy": "yes", "adherence": "met"}, True),
        ("s01", "A", {"reject": "maybe"}, False),
        ("s01", "A", {"anatomy": "no"}, False),
        ("s01", "A", {"adherence": "great"}, False),
        ("s01", "Z", {"anatomy": "yes"}, False),  # a picture the item does not have
        ("s09", "A", {"anatomy": "yes"}, False),
    ],
)
def test_answers_are_checked_for_their_unit_criterion_and_value(
    sitting: Rig, item: str, clip: str, values: dict, accepted: bool
) -> None:
    assert put(sitting, item, clip, **values).status_code == (200 if accepted else 422)


def test_progress_counts_whole_items_not_answers(sitting: Rig) -> None:
    put(sitting, "s02", rank="B>A>C")
    # s02 has no checklist, so its order is all it needs.
    assert detail(sitting, TASK)["answered"] == 1
    put(sitting, "s01", rank="C>A>B")
    put(sitting, "s01", "A", adherence="met")
    assert detail(sitting, TASK)["answered"] == 1  # B and C are not marked, D to F not left out
    put(sitting, "s01", "B", adherence="met")
    put(sitting, "s01", "C", adherence="met")
    shown = detail(sitting, TASK)
    assert (shown["answered"], shown["total"]) == (
        1,
        2,
    )  # D, E and F are neither ranked nor rejected
    for clip in "DEF":
        put(sitting, "s01", clip, reject="bad")
    assert detail(sitting, TASK)["answered"] == 2  # the order is now exactly A, B and C


def spoil_order_with_a_rejected_picture(rig: Rig) -> None:
    put(rig, "s01", rank="C>A>B>D")


def spoil_order_missing_a_kept_picture(rig: Rig) -> None:
    put(rig, "s01", rank="C>A")


def spoil_order_none_with_pictures_left(rig: Rig) -> None:
    put(rig, "s01", rank="none")


def spoil_a_mark_taken_away(rig: Rig) -> None:
    put(rig, "s01", "B")


def spoil_a_rejected_picture_with_a_mark(rig: Rig) -> None:
    put(rig, "s01", "D", reject="bad", adherence="met")


def spoil_a_ranked_picture_rejected(rig: Rig) -> None:
    put(rig, "s01", "A", reject="bad")


@pytest.mark.parametrize(
    "spoil",
    [
        spoil_order_with_a_rejected_picture,
        spoil_order_missing_a_kept_picture,
        spoil_order_none_with_pictures_left,
        spoil_a_mark_taken_away,
        spoil_a_rejected_picture_with_a_mark,
        spoil_a_ranked_picture_rejected,
    ],
)
def test_submit_waits_until_the_order_is_the_pictures_not_rejected_and_each_is_marked(
    sitting: Rig, spoil
) -> None:
    finish(sitting)
    spoil(sitting)
    response = submit(sitting, TASK)
    assert response.status_code == 422 and response.json()["error"] == "incomplete"
    assert pending(sitting) == []


def test_a_whole_sitting_is_submitted_with_every_answer(sitting: Rig) -> None:
    finish(sitting)
    put(sitting, "s01", "B", anatomy="yes", adherence="partly")
    assert submit(sitting, TASK).status_code == 200
    [request] = pending(sitting)
    answers = {(a["item_id"], a["clip_id"]): a["values"] for a in request["answers"]}
    assert answers[("s01", "")] == {"rank": "C>A>B"}
    assert answers[("s01", "B")] == {"anatomy": "yes", "adherence": "partly"}
    assert answers[("s01", "D")] == {"reject": "bad"}
    assert answers[("s02", "")] == {"rank": "B>A>C"}
    assert ("s02", "A") not in answers  # a picture left alone has no answer


def test_a_lone_kept_picture_and_an_empty_order_are_whole(sitting: Rig) -> None:
    put(sitting, "s02", "A", reject="blocked")
    put(sitting, "s02", "B", reject="bad")
    put(sitting, "s02", rank="C")
    put(sitting, "s01", rank="none")
    for clip in "ABCDEF":
        put(sitting, "s01", clip, reject="bad")
    assert detail(sitting, TASK)["answered"] == 2


def test_clearing_a_picture_removes_its_answer(sitting: Rig) -> None:
    put(sitting, "s02", "A", anatomy="yes")
    assert any(a["clip_id"] == "A" for a in detail(sitting, TASK)["answers"])
    assert put(sitting, "s02", "A").status_code == 200  # an empty answer clears it
    assert not any(a["clip_id"] == "A" for a in detail(sitting, TASK)["answers"])


def test_a_plain_ranking_keeps_its_rules_beside_a_grid_task(rig: Rig) -> None:
    samples.publish(rig, samples.ranking_task())
    paired(rig)
    for refused in ("A", "A>A", "A>B>C", "none"):
        assert answer(rig, "demo-ranking", "p01", {"motion": refused}).status_code == 422
    for accepted in ("B>A", "A=B", "tie"):
        assert answer(rig, "demo-ranking", "p01", {"motion": accepted}).status_code == 200


def test_a_ranking_still_stops_at_twelve_pictures_on_the_gateway(rig: Rig) -> None:
    task = samples.grid_task(counts=(12,))
    task["items"][0]["clips"].append(
        {"clip_id": "M", "label": "M", "media": samples.media(b"m" * 12, "image/png")}
    )
    reply = rig.sync.post("/sync/v1/rating-tasks", json=task)
    assert reply.status_code == 422 and "invalid_clips" in reply.text
