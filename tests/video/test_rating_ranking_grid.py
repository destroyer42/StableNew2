"""RG-RANK: a ranking sitting of up to 12 pictures with per-picture reject, anatomy and adherence answers.

Hermetic: temp folders and placeholder text only. The phone page and the gateway store have their own tests.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import pytest

from src.video.video_eval_rating_task import (
    OutcomeRefused,
    RatingConflict,
    RatingSpecError,
    apply_answers,
    is_rated,
    register_rating_task,
    sitting_outcome,
    validate_spec,
)

NOW = "2026-12-06T12:00:00Z"
LETTERS = "ABCDEFGHIJKL"


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def _criteria(*, adherence: bool = True, reject: bool = True, anatomy: bool = True) -> list[dict]:
    def clip(name: str, values: list[str]) -> dict:
        return {
            "criterion_id": name,
            "label": name,
            "type": "enum",
            "required": False,
            "scope": "clip",
            "options": [{"value": value, "label": value} for value in values],
        }

    found = [{"criterion_id": "rank", "label": "Best first", "type": "rank", "required": True}]
    if reject:
        found.append(clip("reject", ["bad", "blocked"]))
    if anatomy:
        found.append(clip("anatomy", ["yes"]))
    if adherence:
        found.append(clip("adherence", ["met", "partly", "missed"]))
    return found


def _item(root: Path, item_id: str, count: int, *, checklist: list[str] | None = None) -> dict:
    clips = []
    for letter in LETTERS[:count]:
        path = root / "results" / f"{item_id}_{letter}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"{item_id}{letter}".encode() * 4)
        clips.append(
            {"clip_id": letter, "label": letter, "path": f"results/{item_id}_{letter}.png"}
        )
    item: dict[str, Any] = {"item_id": item_id, "clips": clips}
    if checklist is not None:
        item["checklist"] = checklist
    return item


def _spec(root: Path, **changes: Any) -> dict:
    data = {
        "schema": "stablenew.rating-set.v1",
        "task_id": "grid-demo",
        "title": "Grid demo",
        "kind": "ranking",
        "created_at": NOW,
        "root": str(root),
        "criteria": _criteria(),
        "items": [
            _item(root, "s01", 4, checklist=["one subject", "red door"]),
            _item(root, "s02", 3),
        ],
        "result": {"adapter": "ranking_csv", "sheet": "ranking.csv"},
    }
    data.update(changes)
    return data


def _answer(item_id: str, clip_id: str = "", notes: str = "", **values: str) -> dict:
    return {"item_id": item_id, "clip_id": clip_id, "values": values, "notes": notes}


def _whole(**extra: list[dict]) -> list[dict]:
    """A complete, valid set of answers for ``_spec``: s01 rejects D, flags B; s02 keeps all."""

    return [
        _answer("s01", rank="C>A>B"),
        _answer("s01", "A", adherence="met"),
        _answer("s01", "B", adherence="partly", anatomy="yes"),
        _answer("s01", "C", adherence="missed"),
        _answer("s01", "D", reject="bad"),
        _answer("s02", rank="B>C>A"),
        _answer("s02", "C", anatomy="yes"),
    ]


# --- the validator ----------------------------------------------------------------------------------------------------


def test_a_ranking_takes_twelve_pictures_and_refuses_a_thirteenth(tmp_path: Path) -> None:
    twelve = _spec(
        tmp_path, items=[_item(tmp_path, "s01", 12)], criteria=_criteria(adherence=False)
    )
    spec = validate_spec(twelve)
    assert spec.clip_scoped and len(spec.units()) == 1 + 12

    thirteen = _item(tmp_path, "s01", 12)
    thirteen["clips"].append({"clip_id": "M", "label": "M", "path": thirteen["clips"][0]["path"]})
    with pytest.raises(RatingSpecError, match="up to 12"):
        validate_spec(_spec(tmp_path, items=[thirteen]))


def test_a_ranking_without_per_picture_criteria_takes_twelve_and_keeps_its_units(
    tmp_path: Path,
) -> None:
    plain = _spec(
        tmp_path,
        criteria=[{"criterion_id": "motion", "label": "Motion", "type": "rank", "required": True}],
        items=[_item(tmp_path, "s01", 12)],
    )
    spec = validate_spec(plain)
    assert not spec.clip_scoped and spec.units() == [("s01", "")]


@pytest.mark.parametrize("kind", ["pairs", "scores"])
def test_other_kinds_keep_their_limit_of_six_pictures(tmp_path: Path, kind: str) -> None:
    criteria = {
        "pairs": [{"criterion_id": "m", "label": "m", "type": "choice", "required": True}],
        "scores": [{"criterion_id": "m", "label": "m", "type": "score", "required": True}],
    }[kind]
    item = _item(tmp_path, "s01", 7)
    with pytest.raises(RatingSpecError, match="up to 6"):
        validate_spec(
            _spec(
                tmp_path,
                kind=kind,
                criteria=criteria,
                items=[item],
                result={"adapter": "answer_file", "path": "a.json"},
            )
        )


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda c: c.update(type="score"), "an enum"),
        (lambda c: c.update(required=True), "not required"),
        (lambda c: c.update(criterion_id="notes_flag"), "per-picture criteria are"),
        (lambda c: c.update(scope="row"), "scope is item or clip"),
        (lambda c: c.update(options=[{"value": "gone", "label": "Gone"}]), "offers bad, blocked"),
        (lambda c: c.update(options=[]), "offers bad, blocked"),
    ],
)
def test_a_per_picture_criterion_is_an_optional_enum_with_the_fixed_values(
    tmp_path: Path, change, message: str
) -> None:
    criteria = _criteria()
    change(criteria[1])  # reject
    with pytest.raises(RatingSpecError, match=message):
        validate_spec(_spec(tmp_path, criteria=criteria))


def test_a_per_picture_criterion_is_only_for_a_ranking_written_by_ranking_csv(
    tmp_path: Path,
) -> None:
    clip = _criteria()[1]
    with pytest.raises(RatingSpecError, match="only a ranking"):
        validate_spec(
            _spec(
                tmp_path,
                kind="scores",
                criteria=[
                    {"criterion_id": "s", "label": "s", "type": "score", "required": True},
                    clip,
                ],
                result={"adapter": "answer_file", "path": "a.json"},
            )
        )
    with pytest.raises(RatingSpecError, match="written by ranking_csv"):
        validate_spec(_spec(tmp_path, result={"adapter": "answer_file", "path": "a.json"}))


def test_a_clip_scoped_ranking_has_exactly_one_item_criterion_named_rank(tmp_path: Path) -> None:
    extra = {"criterion_id": "other", "label": "Other", "type": "rank", "required": True}
    with pytest.raises(RatingSpecError, match="'rank'"):
        validate_spec(_spec(tmp_path, criteria=[*_criteria(), extra]))
    renamed = _criteria()
    renamed[0]["criterion_id"] = "order"
    with pytest.raises(RatingSpecError, match="'rank'"):
        validate_spec(_spec(tmp_path, criteria=renamed))


def test_the_checklist_is_up_to_six_lines_of_120_characters_and_needs_adherence(
    tmp_path: Path,
) -> None:
    six = [f"line {n}" for n in range(6)]
    validate_spec(_spec(tmp_path, items=[_item(tmp_path, "s01", 3, checklist=six)]))
    for bad, message in [
        ([*six, "seventh"], "up to 6"),
        (["x" * 121], "120 characters"),
        ([], "at least one line"),
        (["C:\\Users\\someone\\file"], "PC path"),
    ]:
        with pytest.raises(RatingSpecError, match=message):
            validate_spec(_spec(tmp_path, items=[_item(tmp_path, "s01", 3, checklist=bad)]))
    with pytest.raises(RatingSpecError, match="adherence criterion"):
        validate_spec(
            _spec(
                tmp_path,
                criteria=_criteria(adherence=False),
                items=[_item(tmp_path, "s01", 3, checklist=["one"])],
            )
        )


def test_only_a_ranking_item_has_a_checklist(tmp_path: Path) -> None:
    item = _item(tmp_path, "s01", 3, checklist=["one"])
    with pytest.raises(RatingSpecError, match="only a ranking item"):
        validate_spec(
            _spec(
                tmp_path,
                kind="scores",
                criteria=[{"criterion_id": "s", "label": "s", "type": "score", "required": True}],
                items=[item],
                result={"adapter": "answer_file", "path": "a.json"},
            )
        )


def test_a_picture_cannot_be_named_none_in_a_clip_scoped_ranking(tmp_path: Path) -> None:
    item = _item(tmp_path, "s01", 2)
    item["clips"][0]["clip_id"] = "none"
    with pytest.raises(RatingSpecError, match="none"):
        validate_spec(_spec(tmp_path, items=[item], criteria=_criteria(adherence=False)))


# --- answers: the order is the pictures not rejected --------------------------------------------------------------


@pytest.mark.parametrize(
    "rank, rejects",
    [
        ("C>A>B>D", ()),  # nothing rejected: every picture once
        ("C>A>B", ("D",)),
        ("B", ("A", "C", "D")),  # a lone picture is its own id
        ("none", ("A", "B", "C", "D")),  # nothing left
    ],
)
def test_the_order_is_exactly_the_pictures_not_rejected(
    tmp_path: Path, rank: str, rejects: tuple[str, ...]
) -> None:
    spec = validate_spec(_spec(tmp_path, items=[_item(tmp_path, "s01", 4)]))
    answers = [_answer("s01", rank=rank)] + [_answer("s01", c, reject="bad") for c in rejects]
    apply_answers(spec, answers)
    [row] = _rows(tmp_path / "ranking.csv")
    assert row["rank_order"] == rank


@pytest.mark.parametrize(
    "rank, rejects",
    [
        ("C>A>B>D", ("D",)),  # a rejected picture is in the order
        ("C>A>B", ()),  # a kept picture is missing
        ("C>A>A>B", ("D",)),  # a duplicate
        ("C>A=B", ("D",)),  # a tie
        ("tie", ("D",)),
        ("none", ("D",)),  # none is only for no picture left
        ("none", ()),
        ("A", ("D",)),
        ("B", ("A", "B", "C", "D")),  # the lone id of a rejected picture
        ("A>B>C>D>E", ()),  # a picture that is not in the item
        ("C>A>B>", ("D",)),
        ("c>a>b", ("D",)),
        ("", ("D",)),
    ],
)
def test_a_wrong_order_is_refused_and_nothing_is_written(
    tmp_path: Path, rank: str, rejects: tuple[str, ...]
) -> None:
    spec = validate_spec(_spec(tmp_path, items=[_item(tmp_path, "s01", 4)]))
    answers = [_answer("s01", rank=rank)] + [_answer("s01", c, reject="bad") for c in rejects]
    with pytest.raises(RatingConflict) as caught:
        apply_answers(spec, answers)
    assert caught.value.reason == "invalid_record"
    assert not (tmp_path / "ranking.csv").exists()


@pytest.mark.parametrize(
    "mutate",
    [
        lambda a: a.pop(0),  # an item without its order
        lambda a: a.pop(1),  # a kept picture of a checklist item without its mark
        lambda a: a.append(
            _answer("s01", "D", reject="bad", adherence="met")
        ),  # marked and rejected
        lambda a: a.append(_answer("s01", "", reject="bad")),  # a picture criterion on the item
        lambda a: a.append(_answer("s02", "A", rank="A")),  # an order on a picture
        lambda a: a.append(_answer("s02", "Z", anatomy="yes")),  # a picture the item does not have
        lambda a: a.append(
            _answer("s02", "A", anatomy="no")
        ),  # a value the criterion does not offer
        lambda a: a.append(_answer("s02", "A", reject="gone")),
        lambda a: a.append(_answer("s02", "A", colour="red")),
        lambda a: a.append(_answer("s01", "A", anatomy="yes")),  # the same picture twice
    ],
)
def test_answers_that_are_not_whole_or_not_this_sittings_are_refused(
    tmp_path: Path, mutate
) -> None:
    spec = validate_spec(_spec(tmp_path))
    answers = [dict(a) for a in _whole()]
    answers = [a for a in answers if not (a["item_id"] == "s01" and a["clip_id"] == "D")]
    answers.append(_answer("s01", "D", reject="bad"))
    mutate(answers)
    with pytest.raises(RatingConflict) as caught:
        apply_answers(spec, answers)
    assert caught.value.reason == "invalid_record"
    assert not (tmp_path / "ranking.csv").exists()


def test_a_marked_checklist_is_not_asked_of_an_item_without_one(tmp_path: Path) -> None:
    spec = validate_spec(_spec(tmp_path))
    apply_answers(spec, _whole())  # s02 has no checklist and no marks
    assert [r["adherence"] for r in _rows(tmp_path / "ranking.csv")] == [
        "A:met|B:partly|C:missed",
        "",
    ]


# --- the sheet ---------------------------------------------------------------------------------------------------------


def test_the_sheet_has_one_row_per_item_with_the_per_picture_cells(tmp_path: Path) -> None:
    spec = validate_spec(_spec(tmp_path))

    apply_answers(spec, _whole())

    rows = _rows(tmp_path / "ranking.csv")
    assert list(rows[0]) == [
        "item_id",
        "rank_order",
        "rank_reject",
        "anatomy_flag",
        "adherence",
        "notes",
    ]
    assert rows[0] == {
        "item_id": "s01",
        "rank_order": "C>A>B",
        "rank_reject": "D:bad",
        "anatomy_flag": "B:yes",
        "adherence": "A:met|B:partly|C:missed",
        "notes": "",
    }
    assert rows[1] == {
        "item_id": "s02",
        "rank_order": "B>C>A",
        "rank_reject": "",
        "anatomy_flag": "C:yes",
        "adherence": "",
        "notes": "",
    }


def test_blocked_and_bad_are_both_written_in_picture_order(tmp_path: Path) -> None:
    spec = validate_spec(_spec(tmp_path, items=[_item(tmp_path, "s01", 4)]))
    apply_answers(
        spec,
        [
            _answer("s01", rank="C"),
            _answer("s01", "D", reject="blocked"),
            _answer("s01", "A", reject="bad"),
            _answer("s01", "B", reject="bad"),
        ],
    )
    assert _rows(tmp_path / "ranking.csv")[0]["rank_reject"] == "A:bad|B:bad|D:blocked"


def test_notes_on_the_item_and_its_pictures_are_kept_once(tmp_path: Path) -> None:
    spec = validate_spec(_spec(tmp_path, items=[_item(tmp_path, "s01", 3)]))
    answers = [
        _answer("s01", "", "soft focus", rank="C>A>B"),
        _answer("s01", "A", "left hand", anatomy="yes"),
    ]
    apply_answers(spec, answers)
    apply_answers(spec, answers)
    assert _rows(tmp_path / "ranking.csv")[0]["notes"] == "soft focus | left hand"


def test_the_same_answers_again_change_nothing(tmp_path: Path) -> None:
    spec = validate_spec(_spec(tmp_path))
    apply_answers(spec, _whole())
    before = (tmp_path / "ranking.csv").read_bytes()
    apply_answers(spec, _whole())
    assert (tmp_path / "ranking.csv").read_bytes() == before


@pytest.mark.parametrize(
    "unit, values",
    [
        (("s01", ""), {"rank": "A>C>B"}),  # another order
        (("s01", "D"), {"reject": "blocked"}),  # another reason
        (("s01", "B"), {"adherence": "met", "anatomy": "yes"}),  # another mark
    ],
)
def test_a_cell_that_already_differs_refuses_the_whole_submission(
    tmp_path: Path, unit: tuple[str, str], values: dict[str, str]
) -> None:
    spec = validate_spec(_spec(tmp_path))
    apply_answers(spec, _whole())
    before = (tmp_path / "ranking.csv").read_bytes()
    changed = [
        {**a, "values": values} if (a["item_id"], a["clip_id"]) == unit else a for a in _whole()
    ]
    # An answer for a second item in the same submission is not written either.
    changed = [
        {**a, "values": {"rank": "A>B>C"}} if a["item_id"] == "s02" and not a["clip_id"] else a
        for a in changed
    ]
    with pytest.raises(RatingConflict) as caught:
        apply_answers(spec, changed)
    assert caught.value.reason == "already_rated"
    assert (tmp_path / "ranking.csv").read_bytes() == before


def test_a_desk_made_cell_that_the_phone_leaves_empty_still_refuses(tmp_path: Path) -> None:
    spec = validate_spec(_spec(tmp_path, items=[_item(tmp_path, "s01", 3)]))
    (tmp_path / "ranking.csv").write_text(
        "item_id,rank_order,rank_reject,anatomy_flag,adherence,notes\ns01,,A:bad,,,\n",
        encoding="utf-8",
    )
    with pytest.raises(RatingConflict) as caught:
        apply_answers(spec, [_answer("s01", rank="A>B>C")])
    assert caught.value.reason == "already_rated"


def test_is_rated_when_every_item_has_its_order(tmp_path: Path) -> None:
    spec = validate_spec(_spec(tmp_path))
    assert not is_rated(spec)
    apply_answers(spec, _whole())
    assert is_rated(spec)


# --- the reveal --------------------------------------------------------------------------------------------------------


def test_the_reveal_puts_rejected_pictures_last_and_tied(tmp_path: Path) -> None:
    (tmp_path / "key.json").write_text(
        json.dumps(
            {
                "key": {
                    "s01": {"A": "x", "B": "y", "C": "z", "D": "w"},
                    "s02": {"A": "x", "B": "y", "C": "z"},
                }
            }
        ),
        encoding="utf-8",
    )
    data = _spec(
        tmp_path, result={"adapter": "ranking_csv", "sheet": "ranking.csv", "key": "key.json"}
    )
    spec = validate_spec(data)

    reveal = apply_answers(spec, _whole())

    # s01: C=1, A=2, B=3, D rejected alone in the last place (4). s02: B=1, C=2, A=3.
    means = dict(map(tuple, reveal[0]["rows"]))
    assert means == {"w": "4.00", "x": "2.50", "y": "2.00", "z": "1.50"}


def test_two_rejected_pictures_share_the_mean_of_the_last_places(tmp_path: Path) -> None:
    (tmp_path / "key.json").write_text(
        json.dumps({"key": {"s01": {"A": "x", "B": "y", "C": "z", "D": "w"}}}), encoding="utf-8"
    )
    data = _spec(
        tmp_path,
        items=[_item(tmp_path, "s01", 4)],
        criteria=_criteria(adherence=False),
        result={"adapter": "ranking_csv", "sheet": "ranking.csv", "key": "key.json"},
    )
    reveal = apply_answers(
        validate_spec(data),
        [
            _answer("s01", rank="B>A"),
            _answer("s01", "C", reject="bad"),
            _answer("s01", "D", reject="blocked"),
        ],
    )
    assert dict(map(tuple, reveal[0]["rows"])) == {
        "x": "2.00",
        "y": "1.00",
        "z": "3.50",
        "w": "3.50",
    }


def test_a_sitting_with_every_picture_rejected_ties_them_all(tmp_path: Path) -> None:
    (tmp_path / "key.json").write_text(
        json.dumps({"key": {"s01": {"A": "x", "B": "y"}}}), encoding="utf-8"
    )
    data = _spec(
        tmp_path,
        items=[_item(tmp_path, "s01", 2)],
        criteria=_criteria(adherence=False),
        result={"adapter": "ranking_csv", "sheet": "ranking.csv", "key": "key.json"},
    )
    reveal = apply_answers(
        validate_spec(data),
        [
            _answer("s01", rank="none"),
            _answer("s01", "A", reject="bad"),
            _answer("s01", "B", reject="bad"),
        ],
    )
    assert dict(map(tuple, reveal[0]["rows"])) == {"x": "1.50", "y": "1.50"}


# --- registration and outcome ------------------------------------------------------------------------------------------


def test_a_clip_scoped_sitting_registers_and_registering_it_again_is_a_no_op(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "registry"
    data = _spec(tmp_path)
    first = register_rating_task(data, folder)
    assert register_rating_task(data, folder) == first
    assert json.loads(first.read_text(encoding="utf-8"))["items"][0]["checklist"] == [
        "one subject",
        "red door",
    ]


def test_a_per_picture_sitting_has_no_outcome_row(tmp_path: Path) -> None:
    spec = validate_spec(_spec(tmp_path))
    apply_answers(spec, _whole())
    with pytest.raises(OutcomeRefused, match="per-picture"):
        sitting_outcome(spec)
