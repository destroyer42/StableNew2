"""PHONE-HELPERS in a real browser at 375 x 812: the Helpers choice on "Make a clip" and "Again with changes", what it
sends, when it is hidden, and the PC's reason for a refusal. The PC is stood in through the real sync API."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, SCHEMA_VERSION, hook, open_action, pair, png, sha, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_clip_lab import FULL, LTX, TICK, engine, latest
from tests.phone_e2e.test_continue_clip import actions

TAKES = f"{FULL} 1.1.0"
CATALOG = {
    "slots": 2,
    "minimum": 0.2,
    "maximum": 1.0,
    "combined_maximum": 1.5,
    "step": 0.1,
    "helpers": [
        {"id": "helper-a", "label": "Helper A", "default": 0.9, "halves": ["high", "low"]},
        {"id": "helper-b", "label": "Helper B", "default": 0.6, "halves": ["high", "low"]},
        {"id": "helper-low", "label": "Helper low only", "default": 0.5, "halves": ["low"]},
    ],
    "workflows": [TAKES],
}


@pytest.fixture(autouse=True)
def _narrow_phone(phone) -> None:
    phone.set_viewport_size(viewport(PHONE))


def publish_engines(
    gateway, *, helpers: bool = True, vary: bool = True, default: bool = False
) -> None:
    full = engine(FULL, "A14B full picture", recommended=True)
    ltx = engine(LTX, "LTX-2.5", approved=False, experimental=True, attest=TICK)
    body: dict[str, Any] = {"engines": [full, ltx]}
    if helpers:
        full["helpers"], ltx["helpers"] = True, False
        body["helper_loras"] = CATALOG
        if vary:  # a PC that can vary them says so on the engines that take them
            full["supports"] = [*full["supports"], "vary_helpers"]
        if default:  # a PC whose new clips start with its first helpers
            full["supports"] = [*full["supports"], "default_helpers"]
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "engines",
        "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/engines", json=section)
    assert response.status_code == 200, response.text


def publish_clip(gateway, info: dict[str, Any]) -> None:
    blobs = {
        "thumb_320": png(32, 48, (60, 90, 200)),
        "mobile_video": b"mobile-helpers" * 16,
        "original": b"original-helpers" * 16,
    }
    types = {"thumb_320": "image/png", "mobile_video": "video/mp4", "original": "video/mp4"}
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "type": "item_manifest",
        "item": {"library_id": "lib-helpers_", "sha256": sha(blobs["original"])},
        "kind": "video",
        "duration_s": 5.0,
        "run_id": RUN,
        "created_at": gateway.clock.stamp(),
        "media": {
            name: {"sha256": sha(data), "bytes": len(data), "content_type": types[name]}
            for name, data in blobs.items()
        },
        "display": {"model": "wan", "prompt_excerpt": "a lighthouse", "seed": 7},
        "source": "pipeline",
        "info": info,
    }
    response = gateway.sync.post("/sync/v1/items", json=manifest)
    assert response.status_code == 200, response.text
    by_digest = {sha(data): data for data in blobs.values()}
    for digest in response.json()["missing"]:
        uploaded = gateway.sync.put(f"/sync/v1/media/{digest}", content=by_digest[digest])
        assert uploaded.status_code in (200, 201), uploaded.text


def reviewing(phone, gateway, count: int = 1) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.engines') !== null"),
        what="the engines list on the phone",
        page=phone,
    )
    phone.get_by_role("button", name=f"Review all ({count})").click()


def make_sheet(phone, gateway, *, helpers: bool = True, vary: bool = True) -> None:
    gateway.publish("one")
    publish_engines(gateway, helpers=helpers, vary=vary)
    reviewing(phone, gateway)
    open_action(phone, "Make clip")
    expect(phone.get_by_role("heading", name="Make a clip")).to_be_visible()


def again_sheet(phone, gateway, info: dict[str, Any]) -> None:
    publish_clip(gateway, info)
    publish_engines(gateway)
    reviewing(phone, gateway)
    open_action(phone, "Again with changes")
    expect(phone.get_by_role("heading", name="Again with changes")).to_be_visible()


def pick(phone, number: int, value: str) -> None:
    phone.get_by_label(f"Helper {number}", exact=True).select_option(value)


def strength(phone, number: int, half: str):
    return phone.get_by_label(f"Helper {number} {half} strength", exact=True)


def asked(phone, gateway) -> dict[str, Any]:
    hook(phone, "flow.check").click()
    return latest(gateway, "prepare")["action_request"]["params"]


def fits(phone) -> None:
    assert phone.evaluate("document.documentElement.scrollWidth") <= PHONE[0], (
        "no sideways scrolling"
    )
    sheet = phone.locator(".sheet-body")
    assert sheet.evaluate("node => node.scrollWidth <= node.clientWidth"), "the sheet fits"


def test_make_a_clip_picks_two_helpers_and_their_strengths(phone, gateway) -> None:
    make_sheet(phone, gateway)
    expect(phone.get_by_label("Helper 1", exact=True)).to_have_value("none")
    expect(strength(phone, 1, "high")).to_be_hidden()
    expect(phone.get_by_label("Helper 2", exact=True)).to_be_hidden()

    pick(phone, 1, "helper-a")
    expect(strength(phone, 1, "high")).to_have_value("0.9")  # the PC's default
    expect(strength(phone, 1, "low").locator("option")).to_have_count(10)  # Off, 0.2 ... 1
    strength(phone, 1, "high").select_option("0.7")
    pick(phone, 2, "helper-b")
    expect(strength(phone, 2, "low")).to_have_value("0.6")
    strength(phone, 2, "low").select_option("0")
    fits(phone)

    assert asked(phone, gateway) == {
        "step": "prepare",
        "settings": {
            "helper_1": "helper-a",
            "helper_1_high": 0.7,
            "helper_1_low": 0.9,
            "helper_2": "helper-b",
            "helper_2_high": 0.6,
            "helper_2_low": 0,
        },
        "settings_version": 1,
    }


def test_an_untouched_choice_sends_nothing_and_a_missing_half_is_off(phone, gateway) -> None:
    make_sheet(phone, gateway)
    pick(phone, 1, "helper-low")
    expect(strength(phone, 1, "high")).to_be_disabled()
    pick(phone, 1, "none")

    assert asked(phone, gateway) == {"step": "prepare"}


def test_a_workflow_without_helpers_hides_the_choice(phone, gateway) -> None:
    make_sheet(phone, gateway)
    pick(phone, 1, "helper-low")
    phone.get_by_label("Show experimental").check()
    phone.get_by_label("Engine").select_option(LTX)

    expect(phone.get_by_label("Helper 1", exact=True)).to_be_hidden()
    phone.get_by_label("Engine").select_option(FULL)
    expect(phone.get_by_label("Helper 1", exact=True)).to_have_value("helper-low")
    assert asked(phone, gateway)["settings"] == {"helper_1": "helper-low", "helper_1_low": 0.5}


def test_engine_variants_hide_helpers_unless_every_engine_takes_them(phone, gateway) -> None:
    make_sheet(phone, gateway)
    pick(phone, 1, "helper-a")
    phone.get_by_label("Show experimental").check()
    phone.get_by_text("Try variations").click()
    phone.get_by_label("Vary").select_option("workflow_id")
    phone.get_by_role("checkbox", name="A14B full picture").check()
    expect(phone.get_by_label("Helper 1", exact=True)).to_be_visible()
    phone.get_by_role("checkbox", name="LTX-2.5").check()

    expect(phone.get_by_label("Helper 1", exact=True)).to_be_hidden()
    expect(phone.get_by_text("No helpers: not every chosen engine takes them.")).to_be_visible()
    phone.get_by_label(TICK["text"]).check()
    assert not any(key.startswith("helper") for key in asked(phone, gateway)["settings"])


def test_length_variants_carry_the_helpers(phone, gateway) -> None:
    make_sheet(phone, gateway)
    pick(phone, 1, "helper-b")
    phone.get_by_text("Try variations").click()
    phone.get_by_label("Vary").select_option("duration_seconds")
    phone.get_by_role("checkbox", name="2.1 s").check()
    phone.get_by_role("checkbox", name="5.1 s").check()

    params = asked(phone, gateway)

    assert params["settings"]["helper_1"] == "helper-b"
    assert params["variants"]["key"] == "duration_seconds"


def test_an_older_pc_shows_no_helpers(phone, gateway) -> None:
    make_sheet(phone, gateway, helpers=False)

    expect(phone.get_by_text("Helpers", exact=True)).to_have_count(0)
    assert asked(phone, gateway) == {"step": "prepare"}


def test_the_pcs_reason_is_shown_and_the_choice_kept(phone, gateway) -> None:
    make_sheet(phone, gateway)
    pick(phone, 1, "helper-a")
    pick(phone, 2, "helper-a")
    hook(phone, "flow.check").click()
    record = latest(gateway, "prepare")
    why = "Helper A is chosen twice."
    gateway.acknowledge(
        record["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "setting_invalid",
            "settings": {
                "action": "make_video",
                "settings_version": 1,
                "hint": why,
                "settings": [],
            },
        },
    )

    expect(phone.get_by_text(f"Not possible: {why}")).to_be_visible()
    expect(phone.get_by_label("Helper 2", exact=True)).to_have_value("helper-a")


def test_again_starts_from_the_clips_helpers(phone, gateway) -> None:
    was = [{"id": "helper-a", "high": 0.7, "low": 0}, {"id": "helper-b", "high": 0.55, "low": 0.4}]
    again_sheet(phone, gateway, {"model_name": TAKES, "helpers": was})

    expect(phone.get_by_label("Helper 1", exact=True)).to_have_value("helper-a")
    expect(strength(phone, 1, "high")).to_have_value("0.7")
    expect(strength(phone, 1, "low")).to_have_value("0")
    expect(phone.get_by_label("Helper 2", exact=True)).to_have_value("helper-b")
    expect(strength(phone, 2, "high")).to_have_value("0.55")  # a desktop value between steps
    expect(phone.get_by_label("Helper 1", exact=True).locator("option")).to_have_count(4)
    fits(phone)

    assert asked(phone, gateway) == {"step": "prepare"}  # unchanged: the PC keeps them


@pytest.mark.parametrize(
    ("change", "settings"),
    [
        (
            "strength",
            {"helper_1": "helper-a", "helper_1_high": 0.8, "helper_1_low": 0.6},
        ),
        ("remove", {"helper_1": "none"}),
    ],
)
def test_again_sends_a_changed_choice(phone, gateway, change, settings) -> None:
    again_sheet(
        phone,
        gateway,
        {"model_name": TAKES, "helpers": [{"id": "helper-a", "high": 0.7, "low": 0.6}]},
    )
    if change == "strength":
        strength(phone, 1, "high").select_option("0.8")
    else:
        pick(phone, 1, "none")

    assert asked(phone, gateway)["settings"] == settings


def test_again_on_a_clip_that_says_no_helpers_starts_as_it_was(phone, gateway) -> None:
    again_sheet(phone, gateway, {"model_name": TAKES})
    expect(phone.get_by_label("Helper 1", exact=True)).to_have_value("")
    pick(phone, 1, "helper-b")

    assert asked(phone, gateway)["settings"] == {
        "helper_1": "helper-b",
        "helper_1_high": 0.6,
        "helper_1_low": 0.6,
    }


def test_again_hides_helpers_for_a_workflow_without_them(phone, gateway) -> None:
    again_sheet(phone, gateway, {"model_name": "ltx25_distilled_i2v_v1 1.0.0"})

    expect(phone.get_by_label("Helper 1", exact=True)).to_have_count(0)


def test_continue_offers_no_helpers(phone, gateway) -> None:
    publish_clip(gateway, {"model_name": TAKES})
    publish_engines(gateway)
    reviewing(phone, gateway)

    open_action(phone, "Continue clip")

    expect(phone.get_by_role("heading", name="Continue clip")).to_be_visible()
    expect(phone.get_by_label("Helper 1", exact=True)).to_have_count(0)
    # Only the untouched prepare that reads the clip's prompts: nothing the owner did not ask.
    (opened,) = wait_for(lambda: actions(gateway, "prepare"), what="the opening prepare")
    assert opened["action_request"]["params"] == {"step": "prepare"}


# -- VARY-HELPERS: "Try variations" ----------------------------------------------------------------------------------


def try_variants(phone, key: str) -> None:
    hook(phone, "clips.variants").click()
    hook(phone, "clips.vary").select_option(key)


def value(phone, number: int, half: str):
    return hook(phone, f"clips.vary-value-{number}-{half}")


def options(phone):
    return hook(phone, "clips.vary").locator("option")


def test_which_helper_keeps_the_second_slot_and_offers_none(phone, gateway) -> None:
    make_sheet(phone, gateway)
    pick(phone, 1, "helper-a")
    pick(phone, 2, "helper-b")
    pick(phone, 1, "none")
    try_variants(phone, "helper_1")
    hook(phone, "clips.vary-pick-none").check()
    hook(phone, "clips.vary-pick-helper-a").check()
    expect(hook(phone, "clips.total")).to_have_text("2 clips · one group · runs after queued work")
    fits(phone)

    params = asked(phone, gateway)

    assert params["variants"] == {"key": "helper_1", "values": ["none", "helper-a"]}
    assert params["settings"] == {
        "helper_1": "none",
        "helper_2": "helper-b",
        "helper_2_high": 0.6,
        "helper_2_low": 0.6,
    }


def test_helper_strength_starts_at_the_chosen_strengths(phone, gateway) -> None:
    make_sheet(phone, gateway)
    try_variants(phone, "helper_strength")
    expect(hook(phone, "clips.vary-note")).to_have_text("Choose a helper first.")

    pick(phone, 1, "helper-a")  # the rows follow the choice without opening Vary again
    expect(value(phone, 1, "high")).to_have_value("0.9")
    expect(value(phone, 2, "low")).to_have_value("0.9")
    expect(value(phone, 1, "high").locator("option")).to_have_count(
        10
    )  # the picker's limits and step
    value(phone, 2, "high").select_option("0.6")
    fits(phone)

    assert asked(phone, gateway)["variants"] == {
        "key": "helper_1_strength",
        "values": ["0.9/0.9", "0.6/0.9"],
    }


def test_either_slots_strength_can_vary_and_a_missing_half_stays_off(phone, gateway) -> None:
    make_sheet(phone, gateway)
    pick(phone, 1, "helper-a")
    pick(phone, 2, "helper-low")
    try_variants(phone, "helper_strength")
    hook(phone, "clips.vary-slot").select_option("1")
    hook(phone, "clips.vary-count").select_option("3")
    expect(value(phone, 3, "high")).to_be_disabled()
    value(phone, 2, "low").select_option("0.3")
    value(phone, 3, "low").select_option("0.4")

    assert asked(phone, gateway)["variants"] == {
        "key": "helper_2_strength",
        "values": ["0/0.5", "0/0.3", "0/0.4"],
    }


def test_variant_choices_need_a_pc_that_knows_them(phone, gateway) -> None:
    make_sheet(phone, gateway, vary=False)
    hook(phone, "clips.variants").click()

    expect(options(phone).and_(phone.locator("[value='helper_1']"))).to_have_count(0)
    expect(options(phone).and_(phone.locator("[value='helper_strength']"))).to_have_count(0)


def test_variant_choices_go_with_an_engine_without_helpers(phone, gateway) -> None:
    make_sheet(phone, gateway)
    hook(phone, "clips.show-experimental").check()
    try_variants(phone, "helper_1")
    hook(phone, "clips.engine").select_option(LTX)

    expect(options(phone).and_(phone.locator("[value='helper_1']"))).to_have_count(0)
    expect(hook(phone, "clips.vary")).to_have_value("")
    expect(hook(phone, "clips.vary-pick-helper-a")).to_have_count(0)
    hook(phone, "clips.engine").select_option(FULL)
    expect(options(phone).and_(phone.locator("[value='helper_1']"))).to_have_count(1)


def test_again_varies_the_strength_of_the_clips_own_helper(phone, gateway) -> None:
    again_sheet(
        phone,
        gateway,
        {"model_name": TAKES, "helpers": [{"id": "helper-a", "high": 0.7, "low": 0.6}]},
    )
    try_variants(phone, "helper_strength")
    expect(value(phone, 1, "high")).to_have_value("0.7")
    value(phone, 2, "high").select_option("1")

    params = asked(phone, gateway)

    assert params["variants"] == {"key": "helper_1_strength", "values": ["0.7/0.6", "1/0.6"]}
    assert "settings" not in params  # as it was: the PC keeps the clip's helpers


def test_again_offers_which_helper(phone, gateway) -> None:
    again_sheet(phone, gateway, {"model_name": TAKES})
    try_variants(phone, "helper_1")
    hook(phone, "clips.vary-pick-helper-b").check()
    hook(phone, "clips.vary-pick-helper-low").check()

    assert asked(phone, gateway)["variants"] == {
        "key": "helper_1",
        "values": ["helper-b", "helper-low"],
    }


def test_a_new_clip_starts_with_the_pcs_default_helpers_and_they_can_be_changed(
    phone, gateway
) -> None:
    gateway.publish("one")
    publish_engines(gateway, default=True)
    reviewing(phone, gateway)
    open_action(phone, "Make clip")
    expect(phone.get_by_label("Helper 1", exact=True)).to_have_value("helper-a")
    expect(phone.get_by_label("Helper 2", exact=True)).to_have_value("helper-b")
    expect(strength(phone, 1, "high")).to_have_value("0.9")
    expect(strength(phone, 2, "low")).to_have_value("0.6")
    fits(phone)

    strength(phone, 1, "high").select_option("0.7")

    assert asked(phone, gateway)["settings"] == {
        "helper_1": "helper-a",
        "helper_1_high": 0.7,
        "helper_1_low": 0.9,
        "helper_2": "helper-b",
        "helper_2_high": 0.6,
        "helper_2_low": 0.6,
    }


def test_a_new_clips_default_helpers_can_be_taken_off(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway, default=True)
    reviewing(phone, gateway)
    open_action(phone, "Make clip")
    pick(phone, 1, "helper-b")  # it moves up: a helper is used once
    expect(phone.get_by_label("Helper 2", exact=True)).to_have_value("none")
    pick(phone, 2, "none")
    pick(phone, 1, "none")

    assert "helper_1" not in asked(phone, gateway).get("settings", {})
