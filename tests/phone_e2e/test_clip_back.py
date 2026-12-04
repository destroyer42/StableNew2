"""CLIP-BACK in a real browser: the top-left back button of the item screen leads out of a clip as out of a picture.

Owner, 2026-12-04: "When viewing a movie clip on the phone the 'To review' button in the top left (essentially the back
button) is broken and doesn't work. You can't get back to the previous review screen by pressing that button anymore."

- from the review stream ("To review") the button leaves to the screen the stream was opened from, for a picture and
  for a clip alike;
- from a run's grid the button returns to that grid, with the tile that was opened still in view, for both.

The clip's bytes do not play (CI has no encoder for them); the button does not depend on playback.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, pair
from tests.phone_e2e.test_continue_clip import publish_clip

CLIP = "lib-clip____"
PICTURE = "lib-pic_____"  # what ``gateway.publish("pic")`` names it


def start(phone, gateway) -> None:
    gateway.publish("pic", colour=0)
    publish_clip(gateway)
    pair(phone, gateway)


def stage_media(phone, kind: str):
    return phone.locator(".triage .stage > video" if kind == "clip" else ".triage .stage > img")


def to_item(phone, kind: str) -> None:
    """Step along the stream until the wanted kind of item is on screen."""

    for _ in range(2):
        if stage_media(phone, kind).count():
            return
        phone.get_by_role("button", name="Next item", exact=True).click()
    expect(stage_media(phone, kind)).to_have_count(1)


@pytest.mark.parametrize("kind", ["picture", "clip"])
def test_back_from_the_review_stream_leaves_it_for_a_picture_and_a_clip(
    phone, gateway, kind
) -> None:
    start(phone, gateway)
    phone.get_by_role("button", name="Review all (2)").click()
    expect(phone.locator("#title")).to_have_text("To review")
    to_item(phone, "clip" if kind == "clip" else "image")

    phone.get_by_role("button", name="Back").click()

    expect(phone.locator("#title")).to_have_text("Review")
    expect(phone.get_by_role("button", name="Back")).to_be_hidden()
    assert phone.evaluate("location.hash") == "#/"


@pytest.mark.parametrize("kind", ["picture", "clip"])
def test_back_from_an_item_opened_in_a_grid_returns_to_the_grid_at_that_tile(
    phone, gateway, kind
) -> None:
    start(phone, gateway)
    phone.goto(f"/#/run/{RUN}")
    grid = phone.locator(".grid")
    expect(grid).to_be_visible()
    wanted = CLIP if kind == "clip" else PICTURE
    tile = phone.locator(f".tile[data-anchor='{wanted}']")
    expect(tile).to_be_visible()
    tile.click()
    expect(phone.locator(".triage")).to_be_visible()

    phone.get_by_role("button", name="Back").click()

    expect(grid).to_be_visible()
    assert phone.evaluate("location.hash") == f"#/run/{RUN}"
    expect(tile).to_be_in_viewport()
