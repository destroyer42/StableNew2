"""CHAR-TRAIN-2B on the PC: the ``characters`` section, the list, the steps and the walkthrough, and the ``character_plan`` control."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.phone_control import characters
from src.app.phone_control.characters import characters_body, characters_section
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections import MAX_SECTION_BYTES, section_sources
from src.app.review_gateway_protocol import ControlRequest, encode_json
from src.characters.coaching import STEPS as WALK_STEPS
from src.characters.step_runs import STEPS, WAITING, StepRunStore
from src.generation_profiles.characters import HIDDEN_NAME, CharacterShelf
from src.generation_profiles.store import GenerationProfileStore
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.helpers.review_gateway_fakes import validate_def


@pytest.fixture(autouse=True)
def app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's own data folder (To Rate, face match) is a temporary one, never this PC's."""

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))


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
    assert [step["id"] for step in built] == ["set_up", "reference_sheet", "training_stills"]
    for step in one["steps"]:
        if step["available"]:
            continue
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
    assert ours.without == "character_coach"
    assert [s.feature for s in sources].count("character_coach") == 1
    assert ours.feature == "characters"


def test_an_older_gateway_gets_the_body_it_knows(shelf: CharacterShelf, tmp_path: Path) -> None:
    made(shelf, tmp_path)

    body = characters_body(shelf)

    assert set(body) == {"characters"}
    assert set(body["characters"][0]) == {"id", "name", "done", "total", "state", "steps"}


def test_the_coached_body_adds_the_walkthrough_and_changes_nothing_else(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made(shelf, tmp_path)
    made(shelf, tmp_path, "Safe one", content="sfw")

    body = characters_body(shelf, coached=True, mode="sfw")

    validate_def(body, "section_body_characters")
    assert len(body["coach"]["steps"]) == len(WALK_STEPS) == 8
    assert {step["advice"] for step in body["coach"]["steps"]} == {""}
    walked = [one.pop("walk", None) for one in body["characters"]]
    assert [walk is None for walk in walked] == [
        one["name"] == HIDDEN_NAME for one in body["characters"]
    ]
    assert body["characters"] == characters_body(shelf, mode="sfw")["characters"]


def test_a_long_list_keeps_every_character_and_drops_walks_that_do_not_fit(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    for number in range(40):
        made(shelf, tmp_path, f"Character {number:02}")
    limit = MAX_SECTION_BYTES - 512

    body = characters_body(shelf, coached=True, limit=limit)

    validate_def(body, "section_body_characters")
    assert len(encode_json(body)) <= limit
    assert len(body["characters"]) == 40
    walks = ["walk" in one for one in body["characters"]]
    assert walks[0] and not walks[-1]


@pytest.mark.parametrize("ready", [False, True])
def test_the_pc_and_the_phone_say_the_same(tk_root: Any, tmp_path: Path, ready: bool) -> None:
    """One record, both screens: the same steps, states, checklists and next action."""

    from src.gui.views.character_training_frame import CharacterTrainingFrame

    shelf = CharacterShelf()
    character = (
        made(shelf, tmp_path, focus=("face", "hands"), use="video") if ready else shelf.create("A")
    )
    if ready:
        runs = StepRunStore(shelf)
        run = runs.create(character.character_id, "reference_sheet")
        runs.update(character.character_id, "reference_sheet", run.run_id, state=WAITING)
    body = characters_body(shelf, coached=True)
    [phone] = [one["walk"] for one in body["characters"]]
    frame = CharacterTrainingFrame(tk_root, shelf=shelf)
    try:
        frame.open_character(character.character_id)
        pc = frame.walk
        assert pc is not None
        assert (phone["current"], phone["place"]) == (pc.current, pc.place)
        assert phone["next"]["button"] is (frame.next_button is not None)
        assert phone["next"]["label"] in (
            [frame.next_button.cget("text")] if frame.next_button else frame.shown_texts()
        )
        for number, (words, here) in enumerate(
            zip(body["coach"]["steps"], phone["steps"], strict=True), start=1
        ):
            frame.show_step(number)
            shown = "\n".join(frame.shown_texts())
            assert words["title"] in shown
            assert here["label"] in shown
            assert here["note"] in shown
            for line in here["gate"]:
                assert f"{'✓' if line['ok'] else '○'} {line['text']}" in shown
            for sentence in words["coach"]:
                assert sentence in shown
    finally:
        frame.destroy()


# ------------------------------------------------------------------ character_plan


def _compile(shown: Any, *, mode: str = "nsfw", **params: Any) -> Any:
    values = {
        "character": shown.character_id,
        "revision": shown.revision,
        "focus": ["face", "body", "hands"],
        "use": "stills",
        **params,
    }
    context = ControlContext(
        app=SimpleNamespace(app_state=SimpleNamespace(content_visibility_mode=mode))
    )
    return characters.HANDLER.compile(
        context, ControlRequest(characters.CONTROL, "queue", {}, values), None, lambda: 1
    )


def test_the_phone_saves_what_is_trained_once_and_queues_nothing() -> None:
    shelf = CharacterShelf()
    character = shelf.create("Character A")

    action = _compile(character)

    assert action.records == () and "Hands" in action.lines[0]
    assert action.apply("receipt-1") == {"character": character.character_id, "revision": 2}
    assert shelf.latest(character.character_id).focus == ("face", "body", "hands")
    # The same request again after a lost answer finds what it saved.
    assert characters.HANDLER.done_before(ControlContext(), "receipt-1") == {
        "character": character.character_id,
        "revision": 2,
    }
    assert characters.HANDLER.done_before(ControlContext(), "receipt-2") is None


@pytest.mark.parametrize(
    "params, code",
    [
        ({"character": "gone"}, "choice_unavailable"),
        ({"mode": "sfw"}, "choice_unavailable"),
        ({"revision": 7}, "settings_stale"),
        ({"focus": ["face", "body"]}, "no_change"),
        ({"focus": ["body"]}, "setting_invalid"),
    ],
)
def test_a_plan_that_cannot_be_saved_is_refused(params: dict, code: str) -> None:
    shelf = CharacterShelf()
    character = shelf.create("Character A")

    with pytest.raises(ActionRefused) as refused:
        _compile(character, **params)

    assert refused.value.detail == code
    assert shelf.latest(character.character_id) == character


def test_a_save_on_the_pc_between_check_and_save_is_not_overwritten() -> None:
    shelf = CharacterShelf()
    character = shelf.create("Character A")
    action = _compile(character)
    shelf.save(character.character_id, expected_revision=1, notes="from the PC")

    with pytest.raises(ActionRefused) as refused:
        action.apply("receipt-1")

    assert refused.value.detail == "settings_stale"
    assert shelf.latest(character.character_id).notes == "from the PC"


def test_the_plan_goes_over_the_wire(tmp_path: Path) -> None:
    shelf = CharacterShelf()
    character = shelf.create("Character A")
    env = ControlEnv(tmp_path / "env", controls={characters.CONTROL: characters.HANDLER})
    env.pair()
    params = {
        "character": character.character_id,
        "revision": 1,
        "focus": ["face", "hands"],
        "use": "video",
    }
    try:
        prepared = env.control(characters.CONTROL, {}, **params)
        summary = _summary(env.answer(prepared))
        ack = env.answer(env.confirm_control(prepared, summary["revision"]))
        validate_def(ack, "acknowledgement")
        assert summary["job_count"] == 0 and env.submitted == []
    finally:
        env.close()

    assert ack["outcome"] == "applied"
    assert ack["receipt"]["result"][characters.CONTROL]["revision"] == 2
    saved = shelf.latest(character.character_id)
    assert (saved.focus, saved.use) == (("face", "hands"), "video")
