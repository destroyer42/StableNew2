"""STORY-MIX-2 in a real browser: the Continue sheet's choice of kind, and what a motion-driven ask sends."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, label
from tests.phone_e2e.test_continue_clip import answer, asked, box, open_sheet, sheet_set
from tests.phone_e2e.test_movements import publish_motions


def kinds_set(*, motion: bool = True) -> dict:
    """The PC's prepare answer, with the kinds of take this clip can have."""

    found = sheet_set()
    choices = [{"id": "prompt", "label": "Prompt-driven"}]
    if motion:
        choices.append({"id": "motion", "label": "Motion-driven"})
    kind = {
        "key": "kind",
        "label": "Kind",
        "kind": "choice",
        "default": "prompt",
        "choices": choices,
    }
    extra = [kind]
    if motion:
        extra += [
            {"key": "driver_start", "label": "Start in the movement", "kind": "number", "min": 0},
            {
                "key": "driver_frames",
                "label": "Length",
                "kind": "choice",
                "default": "49",
                "choices": [{"id": "25", "label": "1.0 s"}, {"id": "49", "label": "2.0 s"}],
            },
        ]
    else:
        kind["help"] = "Motion-driven is not offered: this PC has no Motion Library."
    found["settings"] += extra
    return found


def kind_button(phone, number: int):
    """The sheet's choice of kind: 0 is prompt-driven, 1 is motion-driven."""

    return hook(phone, "clips.kind").locator("button").nth(number)


def movement(phone, number: int):
    return hook(phone, "clips.movements").locator("button").nth(number)


def test_a_motion_driven_ask_names_the_movement_the_start_and_the_length(phone, gateway) -> None:
    motions = publish_motions(gateway, 2)
    _clip, opened = open_sheet(phone, gateway)
    answer(gateway, opened, settings=kinds_set())

    expect(hook(phone, "clips.kind-lines")).to_contain_text(label("clips.line_prompt"))
    expect(hook(phone, "clips.kind-lines")).to_contain_text(label("clips.line_motion"))
    expect(kind_button(phone, 0)).to_have_attribute("aria-pressed", "true")
    expect(hook(phone, "clips.movements")).to_be_hidden()

    kind_button(phone, 1).click()
    expect(hook(phone, "clips.continue-extras")).to_be_hidden()
    hook(phone, "flow.check").click()
    expect(hook(phone, "clips.problem")).to_have_text(label("clips.choose_movement"))

    movement(phone, 1).click()
    hook(phone, "clips.movement-start").fill("0.5")
    hook(phone, "clips.movement-length").locator("button").nth(0).click()
    box(phone, "Motion").fill("she turns")
    hook(phone, "flow.check").click()

    assert asked(gateway, opened) == {
        "step": "prepare",
        "settings": {
            "kind": "motion",
            "motion_asset": "mlib_01",
            "motion_sha256": motions[1]["sha256"],
            "driver_start": 0.5,
            "driver_frames": "25",
            "motion": "she turns",
        },
        "settings_version": 1,
    }


def test_choosing_prompt_driven_again_asks_as_before(phone, gateway) -> None:
    publish_motions(gateway, 2)
    _clip, opened = open_sheet(phone, gateway)
    answer(gateway, opened, settings=kinds_set())

    kind_button(phone, 1).click()
    movement(phone, 0).click()
    kind_button(phone, 0).click()
    box(phone, "Motion").fill("she sits down")
    hook(phone, "flow.check").click()

    assert asked(gateway, opened)["settings"] == {"motion": "she sits down"}


def test_a_pc_that_cannot_follow_a_movement_says_why_and_offers_no_choice(phone, gateway) -> None:
    _clip, opened = open_sheet(phone, gateway)
    found = kinds_set(motion=False)
    answer(gateway, opened, settings=found)

    expect(hook(phone, "clips.kind-note")).to_have_text(found["settings"][-1]["help"])
    expect(hook(phone, "clips.kind")).to_be_hidden()


def test_an_older_pc_has_no_choice_of_kind(phone, gateway) -> None:
    _clip, opened = open_sheet(phone, gateway)
    answer(gateway, opened, settings=sheet_set())

    expect(box(phone, "Scene prompt")).to_be_visible()
    expect(hook(phone, "clips.kind")).to_be_hidden()
