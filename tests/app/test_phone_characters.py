"""CHAR-TRAIN-2B on the PC: the ``characters`` section, the list and six steps the phone shows, read only."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from src.app.phone_control import characters
from src.app.phone_control.characters import characters_body, characters_section
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import section_sources
from src.characters.step_runs import STEPS, WAITING, StepRunStore
from src.generation_profiles.characters import HIDDEN_NAME, CharacterShelf
from src.generation_profiles.store import GenerationProfileStore
from tests.helpers.review_gateway_fakes import validate_def


@pytest.fixture
def shelf(tmp_path: Path) -> CharacterShelf:
    return CharacterShelf(GenerationProfileStore(tmp_path / "store"))


def made(shelf: CharacterShelf, tmp_path: Path, name: str = "Character A", **changes: object):
    source = tmp_path / f"{name}.png"
    Image.new("RGB", (8, 8)).save(source)
    values: dict = {
        "trigger": "chr_a",
        "class_word": "woman",
        "build_phrase": "average build",
        "confirmed_adult": True,
        "confirmed_ai_generated": True,
        **changes,
    }
    return shelf.create(name, pictures=[source], **values)


def test_no_characters_is_an_empty_list_that_fits_the_schema(shelf: CharacterShelf) -> None:
    body = characters_body(shelf)

    assert body == {"characters": []}
    validate_def(body, "section_body_characters")


def test_a_new_character_is_one_of_six_with_every_step_said(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made(shelf, tmp_path)

    body = characters_body(shelf)

    validate_def(body, "section_body_characters")
    [one] = body["characters"]
    assert (one["name"], one["done"], one["total"]) == ("Character A", 1, 6)
    assert [step["id"] for step in one["steps"]] == [step.step_id for step in STEPS]
    assert one["steps"][0]["label"] == "Done"
    assert one["state"] == "Next: Reference sheet"


def test_a_character_still_in_set_up_says_so(shelf: CharacterShelf, tmp_path: Path) -> None:
    made(shelf, tmp_path, trigger="")

    [one] = characters_body(shelf)["characters"]

    assert (one["done"], one["state"]) == (0, "Set up")
    assert "trigger word" in one["steps"][0]["detail"]


def test_a_step_not_built_yet_says_not_available_and_why(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made(shelf, tmp_path)

    [one] = characters_body(shelf)["characters"]

    built = [step for step in one["steps"] if step["available"]]
    assert [step["id"] for step in built] == ["set_up"]
    for step in one["steps"][1:]:
        assert step["label"] == "Not available yet"
        assert step["reason"]


def test_a_step_waiting_for_the_owner_puts_the_character_in_waiting_for_you(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    character = made(shelf, tmp_path)
    runs = StepRunStore(shelf)
    run = runs.create(character.character_id, "training_stills")
    runs.update(character.character_id, "training_stills", run.run_id, state=WAITING)

    [one] = characters_body(shelf)["characters"]

    assert one["state"] == "Waiting for you"
    stills = one["steps"][2]
    assert stills["label"] == "Waiting for you"
    assert stills["available"] is True


def test_sfw_mode_hides_an_adult_character_as_the_pc_tab_does(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made(shelf, tmp_path, "Adult one")
    made(shelf, tmp_path, "Safe one", content="sfw")

    sfw = {one["name"]: one for one in characters_body(shelf, mode="sfw")["characters"]}
    nsfw = {one["name"]: one for one in characters_body(shelf, mode="nsfw")["characters"]}

    validate_def({"characters": list(sfw.values())}, "section_body_characters")
    assert set(sfw) == {HIDDEN_NAME, "Safe one"}
    assert sfw[HIDDEN_NAME]["steps"] == []
    assert len(sfw["Safe one"]["steps"]) == 6
    assert set(nsfw) == {"Adult one", "Safe one"}
    assert all(len(one["steps"]) == 6 for one in nsfw.values())
    assert "Adult one" not in str(sfw)


def test_reading_writes_nothing(shelf: CharacterShelf, tmp_path: Path) -> None:
    made(shelf, tmp_path)
    before = sorted(p.relative_to(tmp_path).as_posix() for p in (tmp_path / "store").rglob("*"))

    characters_body(shelf)
    characters_body(shelf)

    after = sorted(p.relative_to(tmp_path).as_posix() for p in (tmp_path / "store").rglob("*"))
    assert after == before


def test_the_section_is_named_and_carries_no_path_or_picture(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made(shelf, tmp_path)

    section = characters_section(shelf)

    assert section.name == "characters"
    text = str(section.body)
    assert str(tmp_path) not in text
    assert ".png" not in text


def test_only_a_gateway_that_lists_characters_gets_it() -> None:
    sources = section_sources(ControlContext(), lambda: [], handlers=())

    [ours] = [source for source in sources if source.feature == characters.FEATURE]
    assert ours.feature == "characters"
