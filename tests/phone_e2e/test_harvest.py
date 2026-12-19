"""PHONE-MOTION PM-1 in a real browser: the harvest screen of a clip in the Harvest lane.

The clip takes at least three quarters of the height under the header at 375 x 812 and 412 x 915, with two thin rows
under it; Start and End take the frame on screen, both included; the sheet opens in place with the PC's summary; Save
confirms it; a PC that is away gets a waiting request; without the PC's flag the lane stays desk only.

The clip's bytes do not play (CI has no encoder for them), so the player's position is stood in by the test.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import pair, wait_for
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_continue_clip import publish_clip
from tests.phone_e2e.test_review_lanes_triage import LISTS, publish_lists
from tests.phone_e2e.test_review_lanes_view import entry, lane, publish_lanes

REVISION = "ef" * 32
ASSET = "ma-0123456789abcdef"
# A position the test can read and set on a video that cannot play.
STAND_IN = """() => {
  const video = document.querySelector('video');
  let at = 0;
  Object.defineProperty(video, 'currentTime', {
    configurable: true,
    get: () => at,
    set: (value) => { at = value; video.dispatchEvent(new Event('seeked')); },
  });
}"""


def publish_harvest(gateway, *, offered: bool = True) -> dict[str, str]:
    clip = publish_clip(gateway)
    harvest = {
        "id": "harvest",
        "label": "Harvest motion",
        "media": ["clip"],
        "actions": ["desk"],
        "upload": "now",
        "order": 16,
    }
    body: dict[str, Any] = {**LISTS, "lanes": [*LISTS["lanes"], harvest], "lane_hold": True}
    if offered:
        body["motion_harvest"] = True
    publish_lists(gateway, body)
    waiting = entry(gateway, clip, media="clip", action="desk")
    publish_lanes(
        gateway, {"lanes": [lane("harvest", [waiting]), lane("done", [])], "not_on_phone": {}}
    )
    return clip


def open_lane(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    for name in ("lanes", "review_lists"):
        wait_for(
            lambda name=name: phone.evaluate(f"Boolean(localStorage.getItem('rg.section.{name}'))"),
            what=f"the {name} section on the phone",
            page=phone,
        )
    phone.goto("/#/lanes/harvest")
    expect(phone.locator(".lane-item")).to_have_count(1)


def controls(gateway, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "control_request"
        and record["control_request"]["control"] == "motion_harvest"
        and record["control_request"]["params"]["step"] == step
    ]


def asked(gateway, step: str) -> dict[str, Any]:
    """The request of this step the PC has not answered yet (the outbox lists no others)."""

    (found,) = wait_for(lambda: controls(gateway, step), what=f"the {step} request")
    return found


FACTS = {"fps": 24.0, "rate": "24/1", "frame_count": 120, "seconds": 5.0, "follow_max_s": 1.0}


def summary(gateway) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "motion_harvest",
        "revision": REVISION,
        "title": "Harvest movement",
        "lines": ["Frames 29–74: 46 frames, 1.9 s at 24 fps."],
        "job_count": 0,
        "queue_position": "none",
        "warnings": [],
    }


def answer(gateway, record: dict[str, Any], result: dict[str, Any], *, said: bool = True) -> None:
    receipt: dict[str, Any] = {"result": {"motion_harvest": result}}
    if said:
        receipt["action_summary"] = summary(gateway)
    gateway.acknowledge(record["record_id"], receipt=receipt)


def open_screen(phone, gateway) -> dict[str, str]:
    clip = publish_harvest(gateway)
    open_lane(phone, gateway)
    expect(phone.locator(".lane-item-text")).not_to_contain_text("on the desk")
    phone.locator(".lane-item").get_by_role("button", name="Harvest ▸").click()
    expect(phone.locator("#title")).to_have_text("Harvest · clip 1/1")
    expect(phone.locator(".harvest video")).to_have_count(1)
    phone.evaluate(STAND_IN)
    return clip


def seek(phone, seconds: float) -> None:
    phone.evaluate("(at) => (document.querySelector('video').currentTime = at)", seconds)


def mark(phone, name: str, seconds: float) -> None:
    seek(phone, seconds)
    phone.get_by_role("button", name=name).click()


def share(phone, height: int) -> float:
    header = phone.locator("#bar").bounding_box()["height"]
    return phone.locator(".harvest .stage").bounding_box()["height"] / (height - header)


@pytest.mark.parametrize("size", SIZES)
def test_marks_the_pcs_summary_and_save(phone, gateway, size: tuple[int, int]) -> None:
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    clip = open_screen(phone, gateway)
    opening = asked(gateway, "prepare")
    assert opening["control_request"]["params"] == {"step": "prepare"}
    assert opening["control_request"]["target"] == {"item": clip}
    save = phone.get_by_role("button", name="Harvest…")
    expect(save).to_be_disabled()
    assert share(phone, size[1]) >= 0.75
    answer(gateway, opening, FACTS)
    expect(phone.locator(".harvest-note")).to_be_hidden()

    # The frame on screen: a position inside frame 29 marks that frame's start.
    mark(phone, "Start on this frame", 29.4 / 24)
    mark(phone, "End on this frame", 10 / 24)
    expect(phone.locator(".harvest-span")).to_have_text("Set End after Start.")
    expect(save).to_be_disabled()
    mark(phone, "End on this frame", 73 / 24)
    phone.get_by_role("button", name="Forward one frame").click()
    assert phone.evaluate("() => document.querySelector('video').currentTime") == pytest.approx(
        74.5 / 24
    )
    phone.get_by_role("button", name="End on this frame").click()
    expect(phone.locator(".harvest-span")).to_have_text("1.2–3.1 s")
    expect(save).to_be_enabled()
    expect(phone.locator(".harvest-part")).to_be_visible()
    assert share(phone, size[1]) >= 0.75
    rows = phone.locator(".harvest-scrub, .harvest-marks")
    expect(rows).to_have_count(2)
    assert all(rows.nth(at).bounding_box()["height"] <= 44 for at in range(2))

    address = phone.url
    save.click()
    expect(phone.locator("#sheet")).to_be_visible()
    assert phone.url == address  # in place
    prepared = asked(gateway, "prepare")
    params = prepared["control_request"]["params"]
    assert params["first_s"] == pytest.approx(29 / 24, abs=1e-5)
    assert params["last_s"] == pytest.approx(74 / 24, abs=1e-5)
    assert params["name"].startswith("Movement, ") and "label" not in params
    answer(gateway, prepared, {**FACTS, "start": 29, "end": 75, "frames": 46, "seconds": 1.917})
    expect(phone.locator("#sheet")).to_contain_text("Frames 29–74: 46 frames")
    expect(phone.locator("#sheet")).to_contain_text("Follow a movement uses the first 1.0 s.")
    assert not controls(gateway, "confirm")  # nothing is saved before Save

    # A label chosen after the summary: the PC is asked again, and that summary is the one confirmed.
    phone.locator("#sheet").get_by_role("button", name="wave").click()
    expect(phone.get_by_label("Name")).to_have_value("wave")
    phone.get_by_role("button", name="Save movement").click()
    renamed = asked(gateway, "prepare")
    assert renamed["control_request"]["params"]["label"] == "wave"
    answer(gateway, renamed, {**FACTS, "start": 29, "end": 75, "frames": 46, "seconds": 1.917})
    confirm = asked(gateway, "confirm")
    assert confirm["control_request"]["params"] == {
        "step": "confirm",
        "prepared_record": renamed["record_id"],
        "summary_revision": REVISION,
    }
    answer(
        gateway,
        confirm,
        {
            "status": "harvested",
            "asset_id": ASSET,
            "name": "wave",
            "frames": 46,
            "seconds": 1.917,
            "start": 29,
            "end": 75,
            "not_applied": [],
            "lane": "done",
        },
        said=False,
    )
    expect(phone.locator("#sheet h2")).to_have_text("Saved as wave")
    phone.get_by_role("button", name="Done").click()
    expect(phone.locator("#title")).to_have_text("Harvest motion (1)")


def test_a_clip_the_pc_cannot_harvest_is_said_before_any_marking(phone, gateway) -> None:
    open_screen(phone, gateway)
    gateway.acknowledge(
        asked(gateway, "prepare")["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "choice_unavailable",
            "result": {"motion_harvest": {"code": "variable_frame_rate"}},
        },
    )
    expect(phone.locator(".harvest-note")).to_contain_text("frame rate varies")
    expect(phone.get_by_role("button", name="Start on this frame")).to_be_disabled()
    expect(phone.get_by_role("button", name="Harvest…")).to_be_disabled()


def test_with_the_pc_away_the_harvest_waits_and_the_marks_stay(phone, gateway) -> None:
    clip = open_screen(phone, gateway)
    mark(phone, "Start on this frame", 0.5)
    mark(phone, "End on this frame", 1.5)
    phone.get_by_role("button", name="Harvest…").click()
    phone.get_by_role("button", name="Harvest when the PC is back").click()
    queued = asked(gateway, "queue")
    assert queued["control_request"]["target"] == {"item": clip}
    params = queued["control_request"]["params"]
    assert (params["first_s"], params["last_s"]) == (0.5, 1.5)
    expect(phone.locator("#sheet")).to_have_count(0)
    phone.reload()
    expect(phone.locator(".harvest-span")).to_have_text("0.5–1.5 s")


def test_without_the_pcs_flag_the_lane_stays_on_the_desk(phone, gateway) -> None:
    publish_harvest(gateway, offered=False)
    open_lane(phone, gateway)
    expect(phone.locator(".lane-item-text")).to_contain_text("on the desk")
    expect(phone.get_by_role("button", name="Harvest ▸")).to_have_count(0)


def test_the_lanes_tools_under_the_picture_open_the_harvest_screen(phone, gateway) -> None:
    publish_harvest(gateway)
    open_lane(phone, gateway)
    phone.goto("/#/")
    phone.get_by_role("button", name="Review all (1)").click()
    # The clip waits in the Harvest lane, so the lane's tools button leads its chips.
    phone.locator(".laneline").get_by_role("button", name="Harvest ▸").click()
    expect(phone.locator("#sheet h2")).to_have_text("Harvest")
    phone.locator("#sheet").get_by_role("button", name="Harvest ▸").click()
    expect(phone.locator(".harvest video")).to_have_count(1)


def test_a_clips_own_lane_screen_has_harvest(phone, gateway) -> None:
    publish_harvest(gateway)
    open_lane(phone, gateway)
    phone.locator(".lane-item-text").click()
    phone.locator(".lane-view .tray").get_by_role("button", name="Harvest ▸").click()
    expect(phone.locator("#title")).to_have_text("Harvest · clip 1/1")
    phone.locator("#back").click()
    expect(phone.locator(".lane-view .tray")).to_be_visible()
