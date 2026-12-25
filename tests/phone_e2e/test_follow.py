"""PHONE-MOTION PM-3 in a real browser: Follow a movement.

The PC is stood in through the real sync API: it publishes the ``follow_engine`` section and the movements (PM-2), and
answers each request. The start picture takes at least three quarters of the height under the header with two thin rows
and Check with the PC below it, at both phone sizes. Chromium as Playwright ships it cannot decode H.264, so nothing here
plays a video: the journeys read what the page sends and shows.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, wait_for
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_continue_clip import actions, publish_clip
from tests.phone_e2e.test_movements import publish_motions

REVISION = "ef" * 32
WARNING = "Experimental: Wan-Animate-2 driving video has not been proven on this PC."
ENGINE = {
    "id": "wan_animate2_drive_i2v_v1",
    "version": "1.3.0",
    "label": "Wan-Animate-2 Driving Video Motion (Experimental)",
    "experimental": True,
    "warnings": [WARNING],
    "length": {"min_s": 0.7, "max_s": 3.4, "default_s": 1.7, "fps": 24},
    "align_supported": True,
    "default_prompt": "the same subject, clothing and background as the reference image",
    "motion_presets": [{"id": "gesture", "version": 1, "label": "Gesture"}],
}


def publish_engine(gateway, engine: dict[str, Any] | None = ENGINE) -> None:
    body = {"engine": engine}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "follow_engine",
        "revision": hashlib.sha256(canonical.encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/follow_engine", json=section)
    assert response.status_code == 200, response.text


def summary(gateway, jobs: int = 1) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "follow_motion",
        "revision": REVISION,
        "title": "Follow a movement",
        "lines": ["Movement: Movement 01. Uses all 1.9 s.", "Lined up: size 118%, moved 6% right."],
        "job_count": jobs,
        "queue_position": "last",
        "warnings": [
            {
                "code": "wan_animate2_experimental",
                "subject": "wan_animate2_drive_i2v_v1",
                "title": WARNING,
                "why": "",
                "fix": "",
            }
        ],
    }


def is_seconds(value: object) -> bool:
    """A frame time is a JSON number: the page cannot tell 0 from 0.0, so 0 arrives as an int."""

    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0


def latest(gateway, step: str) -> dict[str, Any]:
    return wait_for(lambda: actions(gateway, step), what=f"a {step} request")[-1]


def ready(phone, gateway, *, engine: dict[str, Any] | None = ENGINE) -> None:
    gateway.publish("one")
    publish_motions(gateway, 4)
    if engine is not None:
        publish_engine(gateway, engine)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.motions'))"),
        what="the movements on the phone",
        page=phone,
    )


def open_follow_from_a_movement(phone, gateway) -> None:
    ready(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.follow_engine'))"),
        what="the follow engine on the phone",
        page=phone,
    )
    phone.goto("/#/create/movement/mlib_01")
    phone.get_by_role("button", name="Follow this ▸").click()
    phone.get_by_role("button", name=re.compile(r"^Start from picture 1")).click()
    expect(phone.locator("#title")).to_have_text("Follow a movement")
    expect(hook(phone, "flow.check")).to_be_visible()


@pytest.mark.parametrize("size", SIZES)
def test_the_picture_takes_the_room_and_there_are_two_thin_rows(phone, gateway, size) -> None:
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    open_follow_from_a_movement(phone, gateway)

    header = phone.locator("#bar").bounding_box()["height"]
    stage = phone.locator(".follow .stage").bounding_box()
    assert stage["height"] / (size[1] - header) >= 0.75
    first = phone.locator(".follow-movements").bounding_box()
    second = phone.locator(".follow-controls").bounding_box()
    assert first["height"] <= 56 and second["height"] <= 48
    assert first["y"] < second["y"] < hook(phone, "flow.check").bounding_box()["y"]
    expect(phone.locator(".follow-movement")).to_have_count(4)
    expect(phone.locator(".follow-movement[aria-pressed='true']")).to_have_text("Movement 01")
    assert phone.evaluate("document.documentElement.scrollWidth") <= size[0]


def test_check_and_queue_sends_the_choices_and_queue_confirms_the_summary(phone, gateway) -> None:
    open_follow_from_a_movement(phone, gateway)
    phone.get_by_role("button", name="Line up: fit").click()
    phone.get_by_role("button", name="Not lined up").click()
    phone.get_by_role("button", name="Length: whole").click()
    phone.get_by_role("button", name="2 s", exact=True).click()
    phone.get_by_role("button", name="Words", exact=True).click()
    phone.get_by_label("Appearance words").fill("a woman in a red coat")
    phone.get_by_role("button", name="Done").click()

    hook(phone, "flow.check").click()

    prepared = latest(gateway, "prepare")
    request = prepared["action_request"]
    assert request["action"] == "follow_motion"
    settings = request["params"]["settings"]
    assert settings["motion_asset"] == "mlib_01" and re.fullmatch(
        r"[0-9a-f]{64}", settings["motion_sha256"]
    )
    assert (settings["align"], settings["duration_seconds"], settings["prompt"]) == (
        "none",
        2.0,
        "a woman in a red coat",
    )
    assert request["params"]["settings_version"] == 1 and "variants" not in request["params"]
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": summary(gateway)})
    expect(phone.get_by_text("Lined up: size 118%, moved 6% right.")).to_be_visible()
    expect(phone.get_by_text(WARNING)).to_be_visible()
    expect(phone.get_by_text("1 job, joins the end of the queue")).to_be_visible()

    hook(phone, "flow.go").click()
    confirmed = latest(gateway, "confirm")
    assert confirmed["action_request"]["params"]["summary_revision"] == REVISION
    assert confirmed["action_request"]["params"]["prepared_record"] == prepared["record_id"]
    gateway.acknowledge(
        confirmed["record_id"], receipt={"job_ids": ["a" * 32], "action_summary": summary(gateway)}
    )
    expect(phone.get_by_text("1 job admitted on the PC.", exact=False)).to_be_visible()


def test_a_fit_that_cannot_be_done_offers_to_queue_without_lining_up(phone, gateway) -> None:
    open_follow_from_a_movement(phone, gateway)
    hook(phone, "flow.check").click()
    prepared = latest(gateway, "prepare")
    assert prepared["action_request"]["params"]["settings"]["align"] == "fit"

    gateway.acknowledge(
        prepared["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "operation_unsupported",
            "result": {"follow_motion": {"code": "fit_failed", "why": "No person was found."}},
        },
    )

    expect(phone.get_by_text("could not line the movement up", exact=False)).to_be_visible()
    expect(phone.get_by_text("No person was found.", exact=False)).to_be_visible()
    phone.get_by_role("button", name="Queue without lining up").click()
    again = wait_for(
        lambda: [r for r in actions(gateway, "prepare") if r["record_id"] != prepared["record_id"]],
        what="the prepare without lining up",
    )[-1]
    assert again["action_request"]["params"]["settings"]["align"] == "none"


def test_trying_both_ways_of_lining_up_is_one_request_with_variants(phone, gateway) -> None:
    open_follow_from_a_movement(phone, gateway)
    phone.get_by_role("button", name="Variations", exact=True).click()
    phone.get_by_role("button", name="Fit and not lined up").click()
    expect(phone.get_by_role("button", name="Line up: both")).to_be_visible()

    hook(phone, "flow.check").click()

    params = latest(gateway, "prepare")["action_request"]["params"]
    assert params["variants"] == {"key": "align", "values": ["fit", "none"]}
    assert "align" not in params["settings"]


def test_the_make_a_clip_sheet_has_the_two_ways_and_the_second_opens_the_screen(
    phone, gateway
) -> None:
    from tests.phone_e2e.test_clip_lab import publish_engines

    publish_engines(gateway)
    ready(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.follow_engine'))"),
        what="the follow engine on the phone",
        page=phone,
    )
    phone.goto("/#/create/clip")
    phone.get_by_role("button", name="Make a clip from picture 1").click()
    expect(phone.get_by_role("button", name="From words")).to_have_attribute("aria-pressed", "true")

    phone.get_by_role("button", name="Follow a movement", exact=True).click()

    expect(phone.locator("#title")).to_have_text("Follow a movement")
    expect(hook(phone, "flow.check")).to_be_visible()


def test_a_clip_follows_from_its_last_frame_or_the_frame_on_screen(phone, gateway) -> None:
    publish_clip(gateway)
    ready(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.follow_engine'))"),
        what="the follow engine on the phone",
        page=phone,
    )
    phone.get_by_role("button", name=re.compile(r"^Review all")).click()
    phone.get_by_role("button", name="Continue ▸", exact=True).click()
    phone.locator(".tool-sheet").get_by_role("button", name="Follow a movement ▸").click()
    expect(phone.locator("#title")).to_have_text("Follow a movement")
    expect(phone.get_by_role("button", name="Start: last frame")).to_be_visible()
    phone.get_by_role("button", name="Start: last frame").click()
    expect(phone.get_by_role("button", name="Start: this frame")).to_be_visible()

    hook(phone, "flow.check").click()

    settings = latest(gateway, "prepare")["action_request"]["params"]["settings"]
    assert settings["frame"] == "at" and is_seconds(settings["frame_s"])


def test_an_older_pc_has_none_of_it(phone, gateway) -> None:
    ready(phone, gateway, engine=None)
    phone.goto("/#/create/movement/mlib_01")
    expect(phone.locator(".movement-info")).to_be_visible()
    expect(phone.get_by_role("button", name="Follow this ▸")).to_have_count(0)
    phone.goto("/#/follow")
    expect(phone.locator("#view")).to_contain_text("does not offer Follow a movement yet")


def test_a_pc_with_no_engine_offers_nothing(phone, gateway) -> None:
    ready(phone, gateway, engine=None)
    publish_engine(gateway, None)
    phone.goto("/#/create/movement/mlib_01")
    expect(phone.get_by_role("button", name="Follow this ▸")).to_have_count(0)


def test_a_phone_without_the_queue_grant_cannot_follow(phone, gateway) -> None:
    gateway.publish("one")
    publish_motions(gateway, 2)
    publish_engine(gateway)
    pair(phone, gateway)  # review only
    phone.goto("/#/follow")
    expect(phone.locator("#view")).to_contain_text("may not queue")


def publish_finishing_keys(gateway) -> None:
    """What a PC that takes the finishing keys lists for the action (the page reads only the keys)."""

    keys = [("upscale", "Upscale"), ("deflicker", "Deflicker")]
    body: dict[str, Any] = {
        "sets": [
            {
                "target": "follow_motion",
                "action": "follow_motion",
                "settings_version": 1,
                "settings": [{"key": key, "label": label, "kind": "text"} for key, label in keys],
            }
        ]
    }
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "settings",
        "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/settings", json=section)
    assert response.status_code == 200, response.text


def test_the_finishing_choices_are_sent_and_kept(phone, gateway) -> None:
    publish_finishing_keys(gateway)
    open_follow_from_a_movement(phone, gateway)
    hook(phone, "follow.finishing").click()
    hook(phone, "clips.upscale").select_option("seedvr2")
    hook(phone, "clips.deflicker").check()
    hook(phone, "clips.smooth-method").select_option("film")
    hook(phone, "follow.finishing-done").click()

    hook(phone, "follow.finishing").click()
    expect(hook(phone, "clips.upscale")).to_have_value("seedvr2")
    expect(hook(phone, "clips.deflicker")).to_be_checked()
    hook(phone, "follow.finishing-done").click()
    hook(phone, "flow.check").click()

    settings = latest(gateway, "prepare")["action_request"]["params"]["settings"]
    assert (settings["upscale"], settings["deflicker"], settings["smooth_method"]) == (
        "seedvr2",
        True,
        "film",
    )
    assert "smooth_factor" not in settings and "smooth" not in settings


def test_a_pc_that_lists_no_finishing_keys_offers_none(phone, gateway) -> None:
    open_follow_from_a_movement(phone, gateway)
    expect(hook(phone, "follow.finishing")).to_have_count(0)

    hook(phone, "flow.check").click()

    settings = latest(gateway, "prepare")["action_request"]["params"]["settings"]
    assert "upscale" not in settings and "deflicker" not in settings
