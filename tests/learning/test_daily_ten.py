"""LEARNING-DAILY-TEN: which ten are offered, when, and what an answer becomes."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from src.learning.daily_ten import (
    COUNT,
    DELETE,
    FAVOURITE,
    KEEP,
    RECENT,
    Candidate,
    asked_text,
    model_key,
    pick,
)
from src.learning.recommendation_engine import RecommendationEngine
from src.review.archive import archive_file
from src.review.review_evidence import file_sha256
from src.video.video_eval_rating_task import RatingConflict, load_rating_specs
from tests.learning.daily_ten_samples import Rig


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def _candidates(count: int, group: str = RECENT, model: str = "common") -> list[Candidate]:
    return [
        Candidate(Path(f"{group}{model}{n}.png"), group, f"{group}-{model}-{n}", model, "euler")
        for n in range(count)
    ]


def _ratings(rig: Rig) -> list[dict]:
    if not rig.records.is_file():
        return []
    rows = [json.loads(line) for line in rig.records.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["metadata"].get("record_kind") == "review_tab_feedback"]


# -- the pick rule ---------------------------------------------------------------------------------------------------


def test_the_pick_is_fixed_for_a_day_and_changes_with_the_day() -> None:
    pool = _candidates(60)
    first = pick(pool, {}, "2026-12-23")
    assert len(first) == COUNT
    assert pick(reversed(pool), {}, "2026-12-23") == first
    assert pick(pool, {}, "2026-12-24") != first


def test_a_few_places_go_to_keeps_favourites_and_deletes_and_most_to_recent_pictures() -> None:
    pool = [c for g in (RECENT, KEEP, FAVOURITE, DELETE) for c in _candidates(30, g)]
    groups = Counter(c.group for c in pick(pool, {}, "2026-12-23"))
    assert groups == {RECENT: 6, KEEP: 2, FAVOURITE: 1, DELETE: 1}


def test_the_least_rated_model_comes_first_without_taking_every_place() -> None:
    pool = _candidates(30, model="often") + _candidates(30, model="seldom")
    rated = {("often", "euler", ""): 6, ("seldom", "euler", ""): 0}
    models = Counter(c.model for c in pick(pool, rated, "2026-12-23"))
    assert models == {"seldom": 8, "often": 2}


def test_places_nobody_can_take_go_to_the_other_groups() -> None:
    assert len(pick(_candidates(30), {}, "2026-12-23")) == COUNT
    assert len(pick(_candidates(3) + _candidates(4, KEEP), {}, "2026-12-23")) == 7


def test_one_model_is_counted_once_whatever_its_name_was_written_like() -> None:
    names = ("Some Model.safetensors", "sdxl\\Some Model.safetensors [0a1b2c]", "some model")
    assert {model_key(name) for name in names} == {"some model"}


# -- when a set is offered -------------------------------------------------------------------------------------------


def test_one_set_a_day_and_none_while_the_last_one_is_unanswered(rig: Rig) -> None:
    rig.add(30)
    first = rig.daily.step(busy=False)
    assert first and len(rig.daily.view().items) == COUNT
    assert rig.daily.step(busy=False) == ""
    rig.tomorrow()
    assert rig.again().step(busy=False) == ""

    rig.daily.finish(first)
    second = rig.again().step(busy=False)
    assert second and second != first
    assert rig.daily.step(busy=False) == ""


def test_no_picture_is_offered_twice(rig: Rig) -> None:
    rig.add(25)
    seen: list[Path | None] = []
    for expected in (10, 10, 5, 0):
        task = rig.daily.step(busy=False)
        items = rig.daily.view().items
        assert len(items) == expected
        seen += [item.path for item in items]
        rig.daily.finish(task)
        rig.tomorrow()
    assert len(set(seen)) == 25


@pytest.mark.parametrize("why", ["busy", "off", "cancelled"])
def test_nothing_is_read_or_made_while_a_job_runs_or_the_switch_is_off(rig: Rig, why: str) -> None:
    rig.add(12)
    if why == "off":
        rig.daily.set_enabled(False)
    assert rig.daily.step(busy=why == "busy", cancelled=lambda: why == "cancelled") == ""
    assert not list(rig.folder.glob("*.json"))
    if why != "cancelled":
        assert rig.asked == []
    # The day is not used up.
    rig.daily.set_enabled(True)
    assert rig.daily.step(busy=False)


def test_the_switch_is_kept_over_a_restart(rig: Rig) -> None:
    assert rig.daily.enabled()
    rig.daily.set_enabled(False)
    assert not rig.again().enabled()


def test_a_missing_a_rated_and_an_unreadable_picture_are_not_offered(rig: Rig) -> None:
    gone, unknown, *left = rig.add(4)
    gone.unlink()
    unknown.write_bytes(b"not a picture")
    rig.daily.step(busy=False)
    assert {item.path for item in rig.daily.view().items} == set(left)


def test_a_deleted_picture_is_offered_from_the_archive(rig: Rig) -> None:
    [path] = rig.add(1)
    digest = file_sha256(path)
    rig.decide(path, "discard")
    archive_file(path, output_root=rig.output)
    assert not path.exists()
    rig.recent = []

    task = rig.daily.step(busy=False)
    [item] = rig.daily.view().items
    assert item.path is not None and file_sha256(item.path) == digest
    rig.daily.rate(task, item.item_id, {"overall": 2})
    assert _ratings(rig)[0]["metadata"]["artifact_sha256"] == digest


def test_a_set_that_lost_a_picture_before_the_phone_had_it_does_not_block_the_next(
    rig: Rig,
) -> None:
    rig.add(22)
    rig.daily.step(busy=False)
    lost = rig.daily.view().items[0].path
    assert lost is not None
    lost.unlink()
    rig.tomorrow()
    assert rig.daily.step(busy=False)


def test_a_damaged_state_file_offers_nothing_instead_of_starting_over(rig: Rig) -> None:
    rig.add(3)
    rig.daily.set_enabled(True)
    (rig.folder / "daily_ten" / "state.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        rig.daily.step(busy=False)
    assert not list(rig.folder.glob("*.json"))


# -- what an answer becomes ------------------------------------------------------------------------------------------


def test_a_rating_on_the_pc_is_an_owner_rating_and_only_answered_ones_count(rig: Rig) -> None:
    rig.add(12)
    task = rig.daily.step(busy=False)
    first, second, *_ = rig.daily.view().items
    rig.daily.rate(task, first.item_id, {"overall": 4, "hands": 2}, "soft  hands")
    with pytest.raises(RatingConflict):
        rig.daily.rate(task, first.item_id, {"overall": 1})
    with pytest.raises(RatingConflict):
        rig.daily.rate(task, second.item_id, {"hands": 3})  # no overall score

    [row] = _ratings(rig)
    marks = row["metadata"]
    assert marks["user_rating"] == 4
    assert (marks["rating_origin"], marks["rated_by"]) == ("daily_ten", "owner")
    assert [item.item_id for item in rig.daily.view().items if item.rated] == [first.item_id]

    rig.daily.finish(task)
    assert rig.daily.view().task_id == ""
    assert len(_ratings(rig)) == 1


def test_the_last_rating_closes_the_set(rig: Rig) -> None:
    rig.add(2)
    task = rig.daily.step(busy=False)
    for item in rig.daily.view().items:
        rig.daily.rate(task, item.item_id, {"overall": 3})
    assert rig.daily.view().items == ()


def test_the_stars_win_over_the_score_guessed_from_a_keep(rig: Rig) -> None:
    [path] = rig.add(1)
    rig.decide(path, "retain")

    def rows() -> list[dict]:
        return [json.loads(line) for line in rig.records.read_text(encoding="utf-8").splitlines()]

    assert len(RecommendationEngine._current_dispositions(rows())) == 1
    task = rig.daily.step(busy=False)
    [item] = rig.daily.view().items
    rig.daily.rate(task, item.item_id, {"overall": 1})
    kept = RecommendationEngine._current_dispositions(rows())
    assert [row["metadata"]["record_kind"] for row in kept if "user_rating" in row["metadata"]] in (
        [],
        ["review_tab_feedback"],
    )
    assert not any(row["metadata"].get("review_disposition") for row in kept)


def test_the_registered_set_is_partial_and_asks_the_learning_categories(rig: Rig) -> None:
    rig.add(3)
    rig.daily.step(busy=False)
    [(_path, spec, error)] = load_rating_specs(rig.folder)
    assert not error and spec is not None and spec.partial
    ids = [criterion["criterion_id"] for criterion in spec.criteria]
    assert ids == [name for name, _label in rig.daily.view().criteria]
    assert [c["criterion_id"] for c in spec.criteria if c["required"]] == ["overall"]


def _asked(rig: Rig) -> list[str]:
    rig.daily.step(busy=False)
    return [item.asked for item in rig.daily.view().items]


def test_each_picture_says_what_was_asked(rig: Rig) -> None:
    rig.add(1, prompt="a lighthouse at dusk <lora:secret_style:0.8>")
    assert _asked(rig) == ["Prompt: a lighthouse at dusk"]
    [(_path, spec, _error)] = load_rating_specs(rig.folder)
    assert spec is not None
    assert [item["context"] for item in spec.items] == ["Prompt: a lighthouse at dusk"]


def test_a_picture_with_a_face_pass_shows_its_own_prompt_not_the_words_for_the_face(
    rig: Rig,
) -> None:
    rig.add(1, prompt="a street market in the rain", face_words="detailed face")
    assert _asked(rig) == ["Prompt: a street market in the rain"]


def test_face_words_alone_are_not_shown_as_the_prompt(rig: Rig) -> None:
    rig.add(1, prompt="", face_words="detailed face")
    [text] = _asked(rig)
    assert "no recorded prompt" in text and "detailed face" not in text


def test_a_long_prompt_is_cut_at_a_word_and_a_folder_of_this_pc_is_left_out() -> None:
    text = asked_text("teapot " * 600)
    assert len(text) <= 2000 and text.endswith("teapot ...")
    assert asked_text("a cup C:/Users/me/cup.png on a table") == "Prompt: a cup on a table"


def test_known_prompts_are_picked_first() -> None:
    known = [Candidate(Path("p"), RECENT, f"k{n}", "common", prompt="a cup") for n in range(8)]
    unknown = [Candidate(Path("p"), RECENT, f"u{n}", "rare") for n in range(8)]
    found = pick([*unknown, *known], {}, "2026-12-25")
    assert sum(bool(candidate.prompt) for candidate in found) == 8 and len(found) == COUNT


@pytest.mark.parametrize("known", [True, False])
def test_prompt_match_is_asked_only_when_a_prompt_is_known(rig: Rig, known: bool) -> None:
    rig.add(2, prompt="")
    if known:
        rig.add(1)
    texts = _asked(rig)
    assert sum("no recorded prompt" in text for text in texts) == 2
    assert ("prompt_match" in dict(rig.daily.view().criteria)) is known


def test_a_set_made_before_prompts_were_kept_still_opens(rig: Rig) -> None:
    rig.add(2)
    task_id = rig.daily.step(busy=False)
    path = rig.folder / f"{task_id}.json"
    document = json.loads(path.read_bytes())
    for item in document["items"]:
        del item["context"]
    path.write_text(json.dumps(document), encoding="utf-8")
    view = rig.again().view()
    assert [item.asked for item in view.items] == ["", ""]
    rig.again().rate(task_id, view.items[0].item_id, {"overall": 4})
    assert rig.again().view().items[0].rated
