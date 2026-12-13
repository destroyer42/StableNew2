"""CLIP-REVIEW CR-2 in a real browser: the clip screen, at 375 x 812 and 412 x 915.

- the Review home has "Review clips (N)", and it opens the review stream of the clips on the clip screen;
- the clip box has at least 75% of the height under the header, with at most two chip rows, and keeps it after a Delete,
  with a lane chosen and with the older, two-line reason row;
- a plain Keep is one swipe and sends no rating; ratings go with the decision as ``clip_review``;
- Same person is there only for a clip made from a source image;
- Undo takes the decision and its ratings back together; offline decisions are sent once;
- a decision the PC refused comes back to be reviewed, with its ratings still set.

Hosted Chromium cannot decode the clips' bytes (and H.264 never plays there), so nothing here relies on playback: the
decision buttons wake on the video's ``error`` as well as on its metadata, as on the picture screen.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    RUN,
    SCHEMA_VERSION,
    decisions,
    pair,
    png,
    ready,
    release_held,
    sha,
    swipe,
    wait_for,
)
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_review_lanes_triage import LISTS, publish_lists

RATING_LISTS: dict[str, Any] = {**LISTS, "clip_ratings": True}
HOLD_RATING_LISTS: dict[str, Any] = {**RATING_LISTS, "lane_hold": True}

LAYOUT = """() => {
  const box = (node) => {
    const r = node.getBoundingClientRect();
    return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom, right: r.right };
  };
  const seen = (node) => {
    const r = node.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(node).visibility !== "hidden";
  };
  const band = document.querySelector(".cr-band");
  const inBand = [...band.querySelectorAll("button, input, img, .chiprow-title")].filter(seen);
  const middles = [...new Set(inBand.map((node) => Math.round(box(node).y + box(node).height / 2)))].sort((a, b) => a - b);
  const lines = middles.filter((m, i) => i === 0 || m - middles[i - 1] > 6).length;
  return {
    header: box(document.getElementById("bar")).bottom,
    clip: box(document.querySelector(".triage .stage > video")),
    band: box(band),
    lines,
    actions: box(document.querySelector(".triage .actions")),
  };
}"""


def publish_video(gateway, name: str, *, source_image: bool = False) -> dict[str, str]:
    """One clip in the Movie clips section. Its bytes are not a playable video: the journeys are about the decision."""

    blobs = {
        "thumb_320": png(32, 48, (60, 90, 200)),
        "mobile_video": f"mobile-{name}".encode() * 16,
        "original": f"original-{name}".encode() * 16,
    }
    types = {"thumb_320": "image/png", "mobile_video": "video/mp4", "original": "video/mp4"}
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "type": "item_manifest",
        "item": {"library_id": f"lib-{name:_<8}", "sha256": sha(blobs["original"])},
        "kind": "video",
        "duration_s": 5.0,
        "run_id": RUN,
        "created_at": gateway.clock.stamp(),
        "media": {
            variant: {"sha256": sha(data), "bytes": len(data), "content_type": types[variant]}
            for variant, data in blobs.items()
        },
        "display": {"model": "wan", "prompt_excerpt": "a lighthouse", "seed": 7},
        "source": "video",
    }
    if source_image:
        manifest["info"] = {"source_image": True}
    response = gateway.sync.post("/sync/v1/items", json=manifest)
    assert response.status_code == 200, response.text
    by_digest = {sha(data): data for data in blobs.values()}
    for digest in response.json()["missing"]:
        uploaded = gateway.sync.put(f"/sync/v1/media/{digest}", content=by_digest[digest])
        assert uploaded.status_code in (200, 201), uploaded.text
    return manifest["item"]


def start(
    phone, gateway, size, *, lists=RATING_LISTS, clips=("a", "b", "c"), source=("a",)
) -> None:
    """Clips (those named in ``source`` made from a source image), the PC's lists and a phone that has read them."""

    for name in clips:
        publish_video(gateway, name, source_image=name in source)
    publish_lists(gateway, lists)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
        what="the lists on the phone",
        page=phone,
    )
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    phone.reload()  # the home screen is drawn again with the lists


def open_clips(phone, count: int) -> None:
    phone.get_by_role("button", name=f"Review clips ({count})", exact=True).click()
    expect(phone.locator("#title")).to_have_text("To review: Movie clips")
    expect(phone.locator(".triage.cr")).to_be_visible()
    ready(phone)


def on_screen(phone) -> str:
    source = phone.locator(".triage .stage > video").get_attribute("src")
    return next(part for part in source.split("/") if part.startswith("lib-"))


def chip(phone, name: str):
    return phone.locator(".cr-ratings").get_by_role("button", name=re.compile(rf"^{name}"))


def sent(gateway, count: int = 1) -> list[dict[str, Any]]:
    found = wait_for(
        lambda: len(decisions(gateway.outbox())) == count and decisions(gateway.outbox()),
        what=f"{count} decisions",
    )
    return found


def room(phone, height: int, state: str) -> dict[str, Any]:
    layout = phone.evaluate(LAYOUT)
    below = height - layout["header"]
    share = layout["clip"]["height"] / below
    assert share >= 0.75, (
        f"{state}: the clip has {share:.0%} of the screen under the header: {layout}"
    )
    assert layout["lines"] <= 2, f"{state}: the band is {layout['lines']} lines"
    assert layout["band"]["height"] <= 4.25 * 16, f"{state}: the band is thin: {layout['band']}"
    assert layout["band"]["bottom"] <= layout["actions"]["y"] + 1, (
        f"{state}: the band is above the choices"
    )
    return layout


# --- the entry -----------------------------------------------------------------------------------------------------


def test_review_home_offers_the_clips_and_opens_them_on_the_clip_screen(phone, gateway) -> None:
    gateway.publish("pic", colour=0)
    start(phone, gateway, SIZES[0])

    expect(
        phone.get_by_role("button", name="Review all (4)")
    ).to_be_visible()  # the ordinary stream is as it was
    open_clips(phone, 3)

    expect(phone.locator(".cr-ratings button")).to_have_count(4)  # clip "a" has a source image
    expect(phone.locator(".triage .stage > img")).to_have_count(0)


def test_an_older_pc_has_no_clips_button_and_a_clip_looks_as_before(phone, gateway) -> None:
    start(phone, gateway, SIZES[0], lists=LISTS)  # lists that do not say clip_ratings

    expect(phone.get_by_role("button", name=re.compile("^Review clips"))).to_have_count(0)
    phone.get_by_role("button", name="Review all (3)").click()
    expect(phone.locator(".triage .stage > video")).to_be_visible()
    expect(phone.locator(".cr-band")).to_have_count(0)


# --- the room ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("hold", [False, True], ids=["lists", "lane_hold"])
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_the_clip_has_three_quarters_of_the_screen_in_every_state(
    phone, gateway, size, hold
) -> None:
    start(phone, gateway, size, lists=HOLD_RATING_LISTS if hold else RATING_LISTS)
    open_clips(phone, 3)
    height = size[1]
    empty = room(phone, height, "before deciding")
    expect(phone.locator(".cr-row")).to_have_count(3)  # ratings, lanes, and the lanes under More

    chip(phone, "Motion").click()
    chip(phone, "Same person").click()
    chip(phone, "Action").click()
    assert room(phone, height, "rated")["clip"] == empty["clip"]

    swipe(phone, -220, 0)  # no bad rating given: the reasons are asked, in the same band
    ready(phone)
    expect(phone.locator(".chiprow")).to_be_visible()
    assert room(phone, height, "after a Delete with no bad rating")["clip"] == empty["clip"]
    phone.locator(".chiprow-close").click()

    swipe(phone, 220, 0)
    ready(phone)
    assert room(phone, height, "after Keep")["clip"] == empty["clip"]
    release_held(phone)


# --- one gesture, and the ratings ----------------------------------------------------------------------------------


@pytest.mark.parametrize("hold", [False, True], ids=["lists", "lane_hold"])
def test_a_plain_keep_is_one_swipe_and_sends_no_rating(phone, gateway, hold) -> None:
    start(phone, gateway, SIZES[0], lists=HOLD_RATING_LISTS if hold else RATING_LISTS)
    open_clips(phone, 3)
    first = on_screen(phone)

    swipe(phone, 220, 0)
    ready(phone)
    assert on_screen(phone) != first  # it moved on
    release_held(phone)

    [record] = sent(gateway)
    assert record["target"]["library_id"] == first
    assert record["decision"]["verdict"] == "keep"
    assert "clip_review" not in record["decision"]
    assert len(gateway.outbox()) == 1  # nothing else was sent


def test_ratings_travel_with_the_decision_and_unset_stays_unset(phone, gateway) -> None:
    start(phone, gateway, SIZES[0])
    open_clips(phone, 3)

    expect(chip(phone, "Motion")).to_have_text("Motion ·")
    chip(phone, "Motion").click()
    expect(chip(phone, "Motion")).to_have_text("Motion ✓")
    chip(phone, "Action").click()
    chip(phone, "Action").click()
    expect(chip(phone, "Action")).to_have_text("Action partly")
    chip(phone, "Prompt").click()
    chip(phone, "Prompt").click()
    expect(chip(phone, "Prompt")).to_have_text("Prompt ✗")
    phone.get_by_role("button", name="Keep", exact=True).click()
    release_held(phone)

    [record] = sent(gateway)
    assert record["decision"]["clip_review"] == {
        "v": 1,
        "motion": "good",
        "action": "partly",
        "prompt": "bad",
    }  # Same person was not tapped, so it is absent


def test_a_tap_that_comes_back_to_unset_sends_nothing(phone, gateway) -> None:
    start(phone, gateway, SIZES[0])
    open_clips(phone, 3)

    for _ in range(3):  # Motion: good, bad, unset
        chip(phone, "Motion").click()
    expect(chip(phone, "Motion")).to_have_text("Motion ·")
    phone.get_by_role("button", name="Keep", exact=True).click()
    release_held(phone)

    [record] = sent(gateway)
    assert "clip_review" not in record["decision"]


def test_same_person_is_there_only_for_a_clip_made_from_a_source_image(phone, gateway) -> None:
    start(phone, gateway, SIZES[0])  # "a" has a source image, "b" and "c" have none
    open_clips(phone, 3)
    assert on_screen(phone) == "lib-a_______"
    expect(chip(phone, "Same person")).to_have_text("Same person ·")
    chip(phone, "Same person").click()
    phone.get_by_role("button", name="Keep", exact=True).click()
    ready(phone)

    assert on_screen(phone) == "lib-b_______"
    expect(phone.get_by_role("button", name=re.compile("^Same person"))).to_have_count(0)
    expect(phone.locator(".cr-ratings button")).to_have_count(3)
    release_held(phone)
    [record] = sent(gateway)
    assert record["decision"]["clip_review"] == {"v": 1, "identity": "good"}


def test_a_bad_rating_is_the_reason_and_the_reasons_are_not_asked_again(phone, gateway) -> None:
    start(phone, gateway, SIZES[0])
    open_clips(phone, 3)

    chip(phone, "Motion").click()
    chip(phone, "Motion").click()  # bad
    phone.get_by_role("button", name="Delete", exact=True).click()
    ready(phone)
    expect(phone.locator(".chiprow")).to_be_hidden()
    release_held(phone)
    [record] = sent(gateway)
    assert record["decision"]["verdict"] == "delete"
    assert record["decision"]["clip_review"] == {"v": 1, "motion": "bad"}
    assert "reasons" not in record["decision"]  # the PC adds the reason the rating stands for


def test_a_delete_with_no_bad_rating_asks_the_reasons_and_they_can_be_ignored(
    phone, gateway
) -> None:
    start(phone, gateway, SIZES[0])
    open_clips(phone, 3)

    phone.get_by_role("button", name="Delete", exact=True).click()
    ready(phone)
    expect(phone.locator(".chiprow-title")).to_have_text("Clip deleted · why?")
    ready(phone)  # the next clip can be seen
    swipe(phone, 220, 0)  # it is decided without answering
    ready(phone)
    release_held(phone)

    records = sent(gateway, 2)
    assert [r["decision"]["verdict"] for r in records] == ["delete", "keep"]
    assert "reasons" not in records[0]["decision"]


# --- lanes ---------------------------------------------------------------------------------------------------------


def test_a_lane_chip_is_a_keep_into_that_lane_and_moves_on(phone, gateway) -> None:
    start(phone, gateway, SIZES[0])
    open_clips(phone, 3)
    first = on_screen(phone)
    chip(phone, "Motion").click()

    phone.locator(".cr-then").get_by_role("button", name="Later", exact=True).click()
    ready(phone)
    assert on_screen(phone) != first
    release_held(phone)

    [record] = sent(gateway)
    decision = record["decision"]
    assert (decision["verdict"], decision["lane"]["id"]) == ("keep", "inbox")
    assert decision["clip_review"] == {"v": 1, "motion": "good"}
    expect(phone.locator(".cr-then").get_by_role("button")).to_have_text(["Continue", "Later"])


def test_the_other_lanes_are_under_more_and_rate_is_not_one_of_them(phone, gateway) -> None:
    start(phone, gateway, SIZES[0])
    open_clips(phone, 3)

    phone.get_by_role("button", name="More", exact=True).click()

    more = phone.locator(".cr-more")
    expect(more).to_be_visible()
    expect(more.get_by_role("button")).to_have_text(
        ["Gallery ▾"]
    )  # Rate drops clips (#683); the rest are not in the test lists
    expect(phone.get_by_text("Made from a source image.")).to_be_visible()


# --- Undo, offline and a refusal ----------------------------------------------------------------------------------


def test_undo_takes_back_the_decision_and_its_ratings(phone, gateway) -> None:
    start(phone, gateway, SIZES[0])
    open_clips(phone, 3)
    first = on_screen(phone)
    chip(phone, "Motion").click()
    chip(phone, "Action").click()
    phone.get_by_role("button", name="Keep", exact=True).click()
    ready(phone)
    assert on_screen(phone) != first

    phone.locator("#undo").click()

    assert on_screen(phone) == first
    expect(chip(phone, "Motion")).to_have_text("Motion ·")  # the ratings went with the decision
    expect(chip(phone, "Action")).to_have_text("Action ·")
    release_held(phone)
    phone.wait_for_timeout(500)
    assert decisions(gateway.outbox()) == []


def test_a_decision_made_offline_is_sent_once_with_its_ratings(phone, gateway) -> None:
    start(phone, gateway, SIZES[0])
    open_clips(phone, 3)
    first = on_screen(phone)
    phone.context.set_offline(True)
    chip(phone, "Motion").click()
    chip(phone, "Prompt").click()
    phone.get_by_role("button", name="Keep", exact=True).click()
    ready(phone)
    release_held(phone)
    phone.wait_for_timeout(500)
    assert decisions(gateway.outbox()) == []
    assert phone.evaluate("JSON.parse(localStorage.getItem('rg.unsent')).length") == 1

    phone.context.set_offline(False)
    phone.evaluate("window.dispatchEvent(new Event('online'))")

    [record] = sent(gateway)
    assert record["target"]["library_id"] == first
    assert record["decision"]["clip_review"] == {"v": 1, "motion": "good", "prompt": "good"}
    phone.wait_for_timeout(1500)  # nothing sends it a second time
    assert len(decisions(gateway.outbox())) == 1
    assert phone.evaluate("JSON.parse(localStorage.getItem('rg.unsent')).length") == 0


def test_a_decision_the_pc_refused_is_back_in_the_review_list_with_its_ratings(
    phone, gateway
) -> None:
    start(phone, gateway, SIZES[0], clips=("a",), source=())
    open_clips(phone, 1)
    chip(phone, "Motion").click()
    chip(phone, "Action").click()
    phone.get_by_role("button", name="Keep", exact=True).click()
    release_held(phone)
    [record] = sent(gateway)
    gateway.acknowledge(record["record_id"], outcome="refused", reason_code="digest_mismatch")

    phone.goto("/#/")  # a refusal is read from the gateway: the clip is still to be reviewed
    open_clips(phone, 1)

    expect(phone.locator("#state")).to_contain_text("refused: the file changed on the PC")
    expect(chip(phone, "Motion")).to_have_text("Motion ✓")
    expect(chip(phone, "Action")).to_have_text("Action yes")
