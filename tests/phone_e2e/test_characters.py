"""CHAR-TRAIN-2B and CTW-1 in a real browser: Characters under More.

- nothing is offered until the PC publishes its "characters" section (an older PC);
- the list says each character's steps done and state, and a character opens to its six steps;
- with a PC that sends the walkthrough: the step bar, the coach, the checklist and the next action, and what is
  trained is saved after a check;
- from an older PC a step not built yet says "Not available yet" with its reason, and nothing on the screen creates, edits or starts.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.characters_fixture import (
    characters_body,
    coached_body,
    making_body,
    pictures_body,
    set_body,
)
from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, wait_for


def publish_characters(gateway, body=None, name: str = "characters") -> None:
    body = body or characters_body()
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        f"/sync/v1/catalog-sections/{name}",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": name,
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def open_more(phone, gateway, *, published: bool = True, body=None) -> None:
    gateway.publish("one")
    if published:
        publish_characters(gateway, body)
    pair(phone, gateway, scopes=("review", "queue"))
    if published:
        wait_for(
            lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.characters'))"),
            what="the characters on the phone",
            page=phone,
        )
    hook(phone, "tabs.more").click()


def test_an_older_pc_has_no_characters_row(phone, gateway) -> None:
    open_more(phone, gateway, published=False)

    expect(hook(phone, "characters.row")).to_have_count(0)


def test_the_list_and_the_steps_are_read_only(phone, gateway) -> None:
    open_more(phone, gateway)
    hook(hook(phone, "core.more-pc"), "characters.row").click()

    expect(hook(phone, "characters.open.char-a")).to_contain_text("2 of 6")
    expect(hook(phone, "characters.open.char-a")).to_contain_text("Waiting for you")
    expect(hook(phone, "characters.open.char-b")).to_contain_text("1 of 6")

    hook(phone, "characters.open.char-a").click()
    steps = hook(phone, "characters.steps")
    expect(steps.locator("li")).to_have_count(6)
    expect(hook(phone, "characters.step.training_stills")).to_contain_text("41 of 100 rated")
    expect(hook(phone, "characters.step.training")).to_contain_text("Not available yet")
    expect(hook(phone, "characters.step.training")).to_contain_text("waits for a trainer")
    # Read only: the only buttons are Back and Close, none inside a step.
    expect(steps.locator("button")).to_have_count(0)
    expect(phone.locator("#characters-sheet button")).to_have_count(2)

    hook(phone, "characters.back").click()
    expect(hook(phone, "characters.list")).to_be_visible()


def controls(gateway, step: str, control: str = "character_plan") -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "control_request"
        and record["control_request"]["control"] == control
        and record["control_request"]["params"]["step"] == step
    ]


def test_the_walkthrough_shows_the_step_the_coach_the_checklist_and_what_is_next(
    phone, gateway
) -> None:
    open_more(phone, gateway, body=coached_body())
    hook(phone, "characters.row").click()
    expect(hook(phone, "characters.open.char-a")).to_have_text(
        "Character A · Step 5 of 8 · Rate in To Rate"
    )

    hook(phone, "characters.open.char-b").click()
    expect(hook(phone, "characters.bar").locator("li")).to_have_count(8)
    expect(hook(phone, "characters.step.title")).to_contain_text("2. The character")
    expect(hook(phone, "characters.coach")).to_have_text("About Reference.")
    expect(hook(phone, "characters.advice")).to_have_count(0)
    expect(hook(phone, "characters.gate").locator("li")).to_have_text(
        ["✓ Trigger word", "○ Build phrase (needed to go on)"]
    )
    # The set-up is the PC's: said in words, no button.
    expect(hook(phone, "characters.next")).to_contain_text("Finish the set-up")
    expect(hook(phone, "characters.next").locator("button")).to_have_count(0)

    hook(phone, "characters.bar.train").click()
    expect(hook(phone, "characters.step.state")).to_have_text("Not available yet")
    expect(phone.locator("#characters-sheet")).to_contain_text("Not built yet")

    hook(phone, "characters.back").click()
    hook(phone, "characters.open.char-a").click()
    hook(phone, "characters.rate").click()
    expect(phone.locator("#characters-sheet")).to_have_count(0)
    assert phone.evaluate("location.hash").startswith("#/rate")


def test_what_is_trained_is_checked_then_saved(phone, gateway) -> None:
    open_more(phone, gateway, body=coached_body())
    hook(phone, "characters.row").click()
    hook(phone, "characters.open.char-b").click()
    hook(phone, "characters.bar.type").click()
    expect(hook(phone, "characters.type.outfit")).to_be_disabled()
    expect(hook(phone, "characters.focus.face")).to_be_disabled()
    expect(hook(phone, "flow.check")).to_be_disabled()  # nothing changed yet
    hook(phone, "characters.focus.hands").check()
    hook(phone, "characters.use.video").check()
    hook(phone, "flow.check").click()

    (asked,) = wait_for(lambda: controls(gateway, "prepare"), what="the plan's check")
    request = asked["control_request"]
    assert request["target"] == {}
    assert request["params"] == {
        "step": "prepare",
        "character": "char-b",
        "revision": 3,
        "focus": ["face", "body", "hands"],
        "use": "video",
    }
    revision = "e" * 64
    gateway.acknowledge(
        asked["record_id"],
        receipt={
            "action_summary": {
                "expires_at": gateway.clock.stamp(minutes=30),
                "action": "character_plan",
                "revision": revision,
                "title": "What is trained",
                "lines": ["Character B: One character", "Nothing runs."],
                "job_count": 0,
                "queue_position": "none",
                "warnings": [],
            }
        },
    )
    hook(phone, "flow.go").click()
    (confirmed,) = wait_for(lambda: controls(gateway, "confirm"), what="the plan's save")
    assert confirmed["control_request"]["params"] == {
        "step": "confirm",
        "prepared_record": asked["record_id"],
        "summary_revision": revision,
    }
    body = coached_body()
    body["characters"][1]["walk"].update(revision=4, focus=["face", "body", "hands"], use="video")
    publish_characters(gateway, body)
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={"result": {"character_plan": {"character": "char-b", "revision": 4}}},
    )
    again = hook(phone, "characters.again")
    expect(again).to_be_visible()
    wait_for(
        lambda: phone.evaluate(
            "JSON.parse(localStorage.getItem('rg.section.characters')).body.characters[1].walk.revision"
        )
        == 4,
        what="the saved character on the phone",
        page=phone,
    )
    again.click()
    expect(hook(phone, "characters.focus.hands")).to_be_checked()
    expect(hook(phone, "characters.use.video")).to_be_checked()


def test_a_refused_plan_says_why_where_it_was_chosen(phone, gateway) -> None:
    open_more(phone, gateway, body=coached_body())
    hook(phone, "characters.row").click()
    hook(phone, "characters.open.char-b").click()
    hook(phone, "characters.bar.type").click()
    hook(phone, "characters.focus.hands").check()
    hook(phone, "flow.check").click()
    (asked,) = wait_for(lambda: controls(gateway, "prepare"), what="the plan's check")
    gateway.acknowledge(
        asked["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "settings_stale"},
    )

    expect(hook(phone, "characters.refused")).to_contain_text("settings changed on the PC")
    expect(hook(phone, "characters.choices")).to_be_visible()


def open_pictures(phone, gateway) -> None:
    publish_characters(gateway, pictures_body(), "character_pictures")
    open_more(phone, gateway, body=making_body())
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.character_pictures'))"),
        what="the picture plans on the phone",
        page=phone,
    )
    hook(phone, "characters.row").click()


def test_the_shown_rows_are_asked_for_and_a_refusal_says_why(phone, gateway) -> None:
    open_pictures(phone, gateway)
    hook(phone, "characters.open.char-b").click()
    expect(hook(phone, "characters.pictures.table")).to_contain_text("Close-up")
    expect(phone.locator("#characters-sheet")).to_contain_text("Out of memory")
    hook(phone, "characters.pictures.queue").click()

    (asked,) = wait_for(
        lambda: controls(gateway, "prepare", "character_pictures"), what="the batch's check"
    )
    assert asked["control_request"]["params"] == {
        "step": "prepare",
        "character": "char-b",
        "act": "queue",
        "run": "run-0001",
        "rows": ["r001", "r002", "r003"],
    }
    gateway.acknowledge(
        asked["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "settings_stale",
            "result": {"character_pictures": {"why": "The last batch is still in the queue."}},
        },
    )
    expect(hook(phone, "characters.refused")).to_contain_text(
        "The last batch is still in the queue."
    )


def test_the_lists_of_the_plan_are_sent_as_typed(phone, gateway) -> None:
    open_pictures(phone, gateway)
    hook(phone, "characters.open.char-b").click()
    hook(phone, "characters.pictures.made").select_option("50")
    hook(phone, "characters.pictures.settings").fill("a beach\n\n a station ")
    hook(phone, "characters.pictures.plan").click()
    (asked,) = wait_for(
        lambda: controls(gateway, "prepare", "character_pictures"), what="the plan's check"
    )
    params = asked["control_request"]["params"]
    assert (params["act"], params["made"]) == ("plan", 50)
    assert params["places"] == ["a beach", "a station"]
    assert params["outfits"] == ["a plain shirt", "a warm coat"]


def test_only_the_ticked_rows_are_left_out(phone, gateway) -> None:
    open_pictures(phone, gateway)
    hook(phone, "characters.open.char-b").click()
    rows = hook(phone, "characters.pictures.list.off")
    rows.locator("summary").click()
    rows.locator("input").nth(1).check()
    hook(phone, "characters.pictures.off").click()
    (asked,) = wait_for(
        lambda: controls(gateway, "prepare", "character_pictures"), what="the change's check"
    )
    params = asked["control_request"]["params"]
    assert (params["act"], params["rows"]) == ("off", ["r002"])


def test_rate_opens_the_characters_own_sitting(phone, gateway) -> None:
    open_pictures(phone, gateway)
    hook(phone, "characters.open.char-a").click()
    hook(phone, "characters.rate").click()

    assert phone.evaluate("location.hash") == "#/rate/char-pictures-1"


def test_a_pc_without_picture_plans_says_where_they_are_made(phone, gateway) -> None:
    open_more(phone, gateway, body=making_body())
    hook(phone, "characters.row").click()
    hook(phone, "characters.open.char-b").click()

    expect(hook(phone, "characters.next")).to_contain_text("Do this on the PC")
    expect(hook(phone, "characters.pictures.table")).to_have_count(0)
    expect(hook(phone, "characters.pictures.gaps")).to_have_count(0)


def open_set(phone, gateway) -> None:
    publish_characters(gateway, set_body(), "character_set")
    open_pictures(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.character_set'))"),
        what="the kept set on the phone",
        page=phone,
    )
    hook(phone, "characters.open.char-b").click()


def test_the_missing_pictures_are_asked_for_in_one_press(phone, gateway) -> None:
    open_set(phone, gateway)
    expect(hook(phone, "characters.pictures.gaps")).to_contain_text("Close-up")
    expect(phone.locator("#characters-sheet")).to_contain_text("You kept 48 of 50")
    expect(hook(phone, "characters.pictures.export.not_ready")).to_contain_text("not ready")
    hook(phone, "characters.pictures.missing").click()
    (asked,) = wait_for(
        lambda: controls(gateway, "prepare", "character_pictures"), what="the missing pictures"
    )
    params = asked["control_request"]["params"]
    assert (params["act"], params["rows"]) == ("missing", ["r006", "r007"])


def test_the_training_folder_is_asked_for(phone, gateway) -> None:
    open_set(phone, gateway)
    hook(phone, "characters.pictures.export").click()
    (asked,) = wait_for(
        lambda: controls(gateway, "prepare", "character_pictures"), what="the training folder"
    )
    params = asked["control_request"]["params"]
    assert params["act"] == "export" and "rows" not in params


def test_a_pc_that_does_not_send_the_set_shows_the_plan_only(phone, gateway) -> None:
    open_pictures(phone, gateway)
    hook(phone, "characters.open.char-b").click()
    expect(hook(phone, "characters.pictures.table")).to_have_count(1)
    expect(hook(phone, "characters.pictures.missing")).to_have_count(0)
