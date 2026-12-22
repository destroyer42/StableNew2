"""PHONE-MOTION PM-2 in a real browser: Create > Movements, a grid of the PC's movements with looping previews.

The PC is stood in through the real sync API: it publishes the ``motions`` section and uploads each small preview and
poster to the gateway, which keeps them for the phone. The grid has two columns, at most four tiles play at a time, a
tile opens the movement full screen (the preview takes at least three quarters of the height under the header, with
one thin row under it), a phone that asks for reduced motion plays nothing, and a PC or gateway that never published
the section leaves Create as it was.

Chromium as Playwright ships it cannot decode H.264, so the preview bytes here are not a real video: the tests read
the page's own ``data-loop`` mark on each video (on while the page wants it playing) instead of the picture.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, pair, png, sha, wait_for
from tests.phone_e2e.sizes import PHONE, SIZES, viewport

POSTER = png(48, 64, (90, 140, 200))


def publish_motions(
    gateway, count: int = 12, *, previews: bool = True, total: int | None = None
) -> list[dict[str, Any]]:
    """Publish ``count`` movements (with a preview and a poster each, uploaded) as the PC's ``motions`` section."""

    motions: list[dict[str, Any]] = []
    for index in range(count):
        entry: dict[str, Any] = {
            "id": f"mlib_{index:02d}",
            "sha256": sha(f"clip {index}".encode()),
            "name": f"Movement {index:02d}",
            "harvested": index % 2 == 0,
            "seconds": 1.9,
            "fps": 24.0,
        }
        if previews:
            entry["preview"] = sha(f"preview {index}".encode())
            entry["poster"] = sha(POSTER + bytes([index]))
        motions.append(entry)
    body = {"motions": motions, "total": total or count, "truncated": bool(total and total > count)}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "motions",
        "revision": hashlib.sha256(canonical.encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/motions", json=section)
    assert response.status_code == 200, response.text
    for index, entry in enumerate(motions if previews else []):
        for key, data in (
            ("preview", f"preview {index}".encode()),
            ("poster", POSTER + bytes([index])),
        ):
            upload = gateway.sync.put(f"/sync/v1/motion/{entry[key]}", content=data)
            assert upload.status_code in (200, 201), upload.text
    return motions


def open_create(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.motions'))"),
        what="the motions section on the phone",
        page=phone,
    )
    phone.goto("/#/create")


def open_grid(phone, gateway) -> None:
    open_create(phone, gateway)
    phone.get_by_role("button", name=re.compile(r"^Movements")).click()
    expect(phone.locator("#title")).to_have_text("Movements")
    expect(phone.locator(".movement-tile")).not_to_have_count(0)


def playing(phone) -> int:
    return phone.locator('.movement-grid video[data-loop="on"]').count()


def test_the_grid_has_two_columns_and_at_most_four_tiles_play(phone, gateway) -> None:
    phone.set_viewport_size(viewport(PHONE))
    publish_motions(gateway, 12)
    open_grid(phone, gateway)
    expect(phone.locator(".movement-tile")).to_have_count(12)
    columns = phone.evaluate(
        "() => getComputedStyle(document.querySelector('.movement-grid')).gridTemplateColumns.split(' ').length"
    )
    assert columns == 2
    left = [phone.locator(".movement-tile").nth(at).bounding_box()["x"] for at in (0, 1, 2, 3)]
    assert left[0] == left[2] and left[1] == left[3] and left[1] > left[0]
    # Several tiles are on screen at once, yet no more than four are wanted playing.
    wait_for(lambda: playing(phone) == 4, what="four tiles looping", page=phone)
    phone.wait_for_timeout(300)
    assert playing(phone) == 4
    # A tile that has not been seen does not fetch its preview.
    far = phone.locator(".movement-grid video").nth(11)
    assert far.get_attribute("src") is None
    expect(phone.locator(".movement-name").first).to_have_text("Movement 00")
    scroll_width = phone.evaluate("document.documentElement.scrollWidth")
    assert scroll_width <= phone.viewport_size["width"]
    assert any(path.startswith("/motion-media/") for path in gateway.requests)


def test_scrolling_hands_the_loops_to_the_tiles_now_on_screen(phone, gateway) -> None:
    phone.set_viewport_size(viewport(PHONE))
    publish_motions(gateway, 12)
    open_grid(phone, gateway)
    wait_for(lambda: playing(phone) == 4, what="four tiles looping", page=phone)
    phone.locator(".movement-tile").nth(11).scroll_into_view_if_needed()
    # The first tiles have left the screen and stop; the loops pass to tiles now on it (the first four of those).
    wait_for(
        lambda: phone.locator(".movement-grid video").nth(0).get_attribute("data-loop") == "off",
        what="the first tile paused once it left the screen",
        page=phone,
    )
    wait_for(lambda: 1 <= playing(phone) <= 4, what="the tiles now on screen looping", page=phone)
    height = phone.viewport_size["height"]
    on_screen = phone.evaluate(
        """(height) => [...document.querySelectorAll('.movement-grid video[data-loop="on"]')].every((video) => {
          const box = video.getBoundingClientRect();
          return box.bottom > 0 && box.top < height;
        })""",
        height,
    )
    assert on_screen


@pytest.mark.parametrize("size", SIZES)
def test_a_tile_opens_the_movement_with_the_preview_taking_the_room(
    phone, gateway, size: tuple[int, int]
) -> None:
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    publish_motions(gateway, 4)
    open_grid(phone, gateway)
    phone.get_by_role("button", name=re.compile(r"^Movement 02")).click()
    expect(phone.locator("#title")).to_have_text("Movement 02")
    assert phone.url.endswith("#/create/movement/mlib_02")
    expect(phone.locator(".movement video")).to_have_count(1)
    info = phone.locator(".movement-info")
    expect(info).to_have_text("Movement 02 · 1.9 s · 24 fps · Harvested")
    header = phone.locator("#bar").bounding_box()["height"]
    assert phone.locator(".movement .stage").bounding_box()["height"] / (size[1] - header) >= 0.75
    assert info.bounding_box()["height"] <= 44
    # Nothing but the one row: no buttons until another feature adds some.
    expect(phone.locator(".movement-tools")).to_have_count(0)
    expect(phone.locator(".movement video")).to_have_attribute("data-loop", "on")
    phone.locator(".movement .stage").click()
    expect(phone.locator(".movement video")).to_have_attribute("data-loop", "off")
    # Back returns to the grid.
    phone.go_back()
    expect(phone.locator("#title")).to_have_text("Movements")


def test_a_movement_says_whether_it_was_harvested_or_marked_good_for_motion(phone, gateway) -> None:
    publish_motions(gateway, 2)
    open_grid(phone, gateway)
    phone.get_by_role("button", name=re.compile(r"^Movement 00")).click()
    expect(phone.locator(".movement-info")).to_contain_text("Harvested")
    phone.go_back()
    phone.get_by_role("button", name=re.compile(r"^Movement 01")).click()
    expect(phone.locator(".movement-info")).to_contain_text("Marked good for motion")


def test_a_phone_that_asks_for_reduced_motion_plays_nothing(phone, gateway) -> None:
    phone.emulate_media(reduced_motion="reduce")
    publish_motions(gateway, 6)
    open_grid(phone, gateway)
    expect(phone.locator(".movement-tile")).to_have_count(6)
    phone.wait_for_timeout(500)
    assert playing(phone) == 0
    assert phone.locator(".movement-grid video[src]").count() == 0


def test_under_data_saver_an_opened_movement_waits_and_reads_only_what_it_shows(
    phone, gateway
) -> None:
    publish_motions(gateway, 1)
    phone.add_init_script("localStorage.setItem('rg.pref.saver', 'true')")
    open_grid(phone, gateway)
    phone.locator(".movement-tile").click()
    video = phone.locator(".movement video")
    expect(video).to_have_attribute("preload", "metadata")
    expect(video).to_have_attribute("data-loop", "off")


def test_a_movement_without_a_preview_shows_its_name_and_says_so(phone, gateway) -> None:
    phone.set_viewport_size(viewport(PHONE))
    publish_motions(gateway, 3, previews=False)
    open_grid(phone, gateway)
    expect(phone.locator(".movement-none")).to_have_count(3)
    expect(phone.locator(".movement-none").first).to_have_text("No preview yet")
    expect(phone.locator(".movement-grid video")).to_have_count(0)
    phone.get_by_role("button", name=re.compile(r"^Movement 01")).click()
    expect(phone.locator(".movement-info")).to_contain_text("Movement 01")
    expect(phone.locator(".movement")).to_contain_text("No preview yet")


def test_a_long_list_says_how_many_the_phone_shows(phone, gateway) -> None:
    publish_motions(gateway, 4, total=9)
    open_grid(phone, gateway)
    expect(phone.locator("#view")).to_contain_text("Showing the newest 4 movements of 9.")


def test_the_list_stays_while_the_pc_is_away(phone, gateway) -> None:
    """The list and its previews are on the gateway: the PC need not be reachable to browse them."""

    publish_motions(gateway, 3)
    open_grid(phone, gateway)
    expect(phone.locator(".movement-tile")).to_have_count(3)
    phone.reload()
    expect(phone.locator(".movement-tile")).to_have_count(3)
    wait_for(
        lambda: any(path.startswith("/motion-media/") for path in gateway.requests),
        what="a preview fetched from the gateway",
        page=phone,
    )


def test_without_the_section_create_is_as_before(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    phone.goto("/#/create")
    expect(phone.locator("#title")).to_have_text("Create")
    expect(phone.get_by_role("button", name=re.compile(r"^Movements"))).to_have_count(0)
    phone.goto("/#/create/movements")
    expect(phone.locator("#view")).to_contain_text("The PC has not published its movements yet.")


def test_an_empty_section_adds_no_card(phone, gateway) -> None:
    publish_motions(gateway, 0)
    open_create(phone, gateway)
    expect(phone.locator("#title")).to_have_text("Create")
    expect(phone.get_by_role("button", name=re.compile(r"^Movements"))).to_have_count(0)


def test_a_phone_without_the_queue_grant_has_no_movements(phone, gateway) -> None:
    publish_motions(gateway, 3)
    pair(phone, gateway)  # review only
    phone.goto("/#/create/movements")
    expect(phone.locator("#view")).to_contain_text("may not queue")
    expect(phone.locator(".movement-tile")).to_have_count(0)
