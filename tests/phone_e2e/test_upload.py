"""PHONE-UPLOAD in a real browser: a picture or clip sent from the phone, on its own page and in the clip forms.

The gateway is the real one; the PC is stood in through the sync API: it publishes the ``uploads`` section, reads the
finished file, acknowledges the request and lists what it filed. The browser never decodes a clip, so a small MP4
structure is enough.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, label, pair, png, sha, wait_for
from tests.phone_e2e.sizes import SIZES, viewport
from tests.phone_e2e.test_clip_lab import FULL, engine

MIB = 1024**2
VIDEO = {
    "media_types": ["video/mp4", "video/quicktime"],
    "max_bytes": 64 * MIB,
    "max_side": 1920,
    "max_seconds": 30,
    "max_fps": 60,
    "max_frames": 1800,
}
PURPOSES = [
    {
        "purpose": "start_picture",
        "media_types": ["image/png", "image/jpeg"],
        "max_bytes": 16 * MIB,
        "min_side": 256,
        "max_side": 4096,
    },
    {"purpose": "drag_video", **VIDEO},
    {"purpose": "mask_video", **VIDEO},
]


def box(name: bytes, body: bytes = b"") -> bytes:
    return struct.pack(">I", 8 + len(body)) + name + body


def clip(size: int = 40) -> bytes:
    return box(b"ftyp", b"isom\0\0\0\0") + box(b"mdat", b"x" * size) + box(b"moov", b"y" * 20)


def publish_section(gateway, name: str, body: dict[str, Any]) -> None:
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": name,
        "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put(f"/sync/v1/catalog-sections/{name}", json=section)
    assert response.status_code == 200, response.text


def movement(motion_id: str, tag: str) -> dict[str, Any]:
    return {
        "id": motion_id,
        "sha256": sha(motion_id.encode()),
        "name": f"phone {tag}",
        "harvested": False,
        "seconds": 1.9,
        "fps": 24.0,
        "tags": [tag],
    }


def list_motions(gateway, *motions: dict[str, Any]) -> None:
    """What the phone reads as the PC's movements, given as the gateway's answer to it.

    Not published through the sync API: its schema has no ``tags`` on a movement yet, so the gateway refuses the section
    the PC sends for a tagged clip. An untagged list is published beside it, which tells the phone of the change.
    """

    body = {"motions": list(motions), "total": len(motions), "truncated": False}
    revision = sha(json.dumps(body).encode())
    now = gateway.clock.stamp()
    view = {"name": "motions", "revision": revision, "published_at": now, "received_at": now}
    answer = json.dumps({**view, "truncated": False, "body": body}).encode()
    headers = {"content-type": "application/json"}
    gateway.answers["/api/catalog/motions"] = (200, headers, answer, 0)
    plain = [{key: value for key, value in motion.items() if key != "tags"} for motion in motions]
    publish_section(gateway, "motions", {**body, "motions": plain})


def opened(phone, gateway) -> None:
    """Create > Send a file to the PC, on a phone that may queue work."""

    publish_section(gateway, "uploads", {"purposes": PURPOSES})
    pair(phone, gateway, scopes=("review", "queue"))
    phone.goto("/#/create")
    hook(phone, "create.upload").click()
    expect(hook(phone, "core.title")).to_have_text(label("upload.title"))


def choose(phone, purpose: str, data: bytes, kind: str) -> None:
    hook(phone, f"upload.file-{purpose}").set_input_files(
        {"name": "holiday at home", "mimeType": kind, "buffer": data}
    )


def status(phone, purpose: str) -> Any:
    return hook(phone, f"upload.status-{purpose}")


def sent(gateway) -> dict[str, Any]:
    """The request the PC would read for the finished file."""

    records = wait_for(gateway.outbox, what="the file's request")
    assert records[-1]["control_request"]["control"] == "file_upload"
    return records[-1]


def answer(gateway, record: dict[str, Any], outcome: str = "applied", **result: str) -> None:
    receipt = {"result": {"file_upload": result}}
    if outcome == "applied":
        gateway.acknowledge(record["record_id"], receipt=receipt)
    else:
        receipt["detail"] = "choice_unavailable"
        gateway.acknowledge(
            record["record_id"], "refused", reason_code="action_unavailable", receipt=receipt
        )


def pieces(gateway) -> list[int]:
    found = [re.fullmatch(r"/api/uploads/[0-9a-f-]{36}/(\d+)", path) for path in gateway.requests]
    return [int(match[1]) for match in found if match]


def test_a_picture_is_redrawn_sent_and_offered_for_a_clip(phone, gateway) -> None:
    opened(phone, gateway)
    original = png(400, 300, (20, 90, 160)) + b"GPS: at home"

    choose(phone, "start_picture", original, "image/png")

    expect(status(phone, "start_picture")).to_have_text(label("upload.stage.waiting"))
    record = sent(gateway)
    params = record["control_request"]["params"]
    held = gateway.sync.get(f"/sync/v1/uploads/{params['upload_id']}").content
    assert (params["purpose"], params["media_type"]) == ("start_picture", "image/png")
    assert sha(held) == params["sha256"]
    assert b"GPS" not in held and "holiday" not in json.dumps(record)

    item = gateway.publish("sent")
    answer(gateway, record, library_id=item["library_id"])
    expect(status(phone, "start_picture")).to_have_text(
        label("upload.stage.ready"), timeout=15_000
    )
    expect(hook(phone, "upload.use-start_picture")).to_be_visible()
    assert phone.evaluate("localStorage.getItem('rg.upload.start_picture')") == "null"


def test_a_lost_connection_goes_on_from_what_the_gateway_holds(phone, gateway) -> None:
    opened(phone, gateway)
    lost: list[str] = []

    def drop_once(route) -> None:
        if lost:
            return route.continue_()
        lost.append(route.request.url)
        return route.abort()

    phone.route(re.compile(rf"/api/uploads/[^/]+/{MIB}$"), drop_once)
    data = clip(2 * MIB + 500)

    choose(phone, "drag_video", data, "video/mp4")

    expect(status(phone, "drag_video")).to_contain_text("No connection")
    expect(status(phone, "drag_video")).to_have_text(label("upload.stage.waiting"))
    assert pieces(gateway) == [0, MIB, 2 * MIB]
    upload_id = sent(gateway)["control_request"]["params"]["upload_id"]
    assert gateway.sync.get(f"/sync/v1/uploads/{upload_id}").content == data


def test_after_a_reload_the_same_file_goes_on_where_it_stopped(phone, gateway) -> None:
    opened(phone, gateway)
    later = re.compile(rf"/api/uploads/[^/]+/{MIB}$")
    phone.route(later, lambda route: route.abort())
    data = clip(MIB + 500)
    choose(phone, "drag_video", data, "video/mp4")
    expect(status(phone, "drag_video")).to_contain_text("No connection")

    phone.unroute(later)
    gateway.requests.clear()
    phone.reload()
    expect(status(phone, "drag_video")).to_have_text(label("upload.stage.unfinished"))
    choose(phone, "drag_video", data, "video/mp4")

    expect(status(phone, "drag_video")).to_have_text(label("upload.stage.waiting"))
    assert pieces(gateway) == [MIB]

    phone.reload()  # the answer is waited for again
    expect(status(phone, "drag_video")).to_have_text(label("upload.stage.waiting"))
    answer(gateway, sent(gateway), "refused", code="video_too_long")
    expect(status(phone, "drag_video")).to_have_text(label("upload.refused.video_too_long"))


def test_a_file_that_is_not_what_it_says_is_refused_in_words(phone, gateway) -> None:
    opened(phone, gateway)

    choose(phone, "mask_video", b"not a video at all" * 10, "video/mp4")
    expect(status(phone, "mask_video")).to_have_text(label("upload.refused.wrong_type"))

    choose(phone, "start_picture", png(100, 100, (1, 2, 3)), "image/png")
    expect(status(phone, "start_picture")).to_have_text(label("upload.refused.picture_size"))
    assert gateway.outbox() == []


def test_a_sent_file_can_be_cancelled_before_the_pc_fetches_it(phone, gateway) -> None:
    opened(phone, gateway)
    choose(phone, "drag_video", clip(), "video/mp4")
    expect(status(phone, "drag_video")).to_have_text(label("upload.stage.waiting"))
    upload_id = sent(gateway)["control_request"]["params"]["upload_id"]

    hook(phone, "upload.cancel-drag_video").click()

    expect(status(phone, "drag_video")).to_have_text(label("upload.stage.cancelled"))
    wait_for(
        lambda: gateway.sync.get(f"/sync/v1/uploads/{upload_id}").status_code == 404,
        what="the gateway to drop the file",
    )


def test_a_pc_that_takes_no_files_shows_no_card(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway, scopes=("review", "queue"))
    phone.goto("/#/create")
    expect(hook(phone, "create.item")).to_be_visible()
    expect(hook(phone, "create.upload")).to_have_count(0)

    hook(phone, "create.item").click()
    expect(hook(phone, "start.pick")).to_have_count(1)
    expect(hook(phone, "upload.spot-start_picture")).to_be_hidden()


def test_the_clip_form_takes_a_drag_clip_sent_from_it(phone, gateway) -> None:
    gateway.publish("one")
    publish_section(gateway, "uploads", {"purposes": PURPOSES})
    list_motions(gateway)
    supports = ["prompt", "clip_files"]
    publish_section(gateway, "engines", {"engines": [engine(FULL, "Drag", supports=supports)]})
    pair(phone, gateway, scopes=("review", "queue"))
    phone.goto("/#/create/clip")
    expect(hook(phone, "upload.open-start_picture")).to_be_visible()
    hook(phone, "start.pick").click()

    hook(phone, "upload.open-drag_video").click()
    choose(phone, "drag_video", clip(), "video/mp4")
    expect(status(phone, "drag_video")).to_have_text(label("upload.stage.waiting"))
    list_motions(gateway, movement("mlib_sent", "ttm-drag"))
    answer(gateway, sent(gateway), motion_id="mlib_sent")

    movements = hook(phone, "clips.ttm_video").get_by_role("button")
    expect(movements).to_have_count(1, timeout=15_000)
    expect(movements).to_have_attribute("aria-pressed", "false")
    hook(phone, "upload.use-drag_video").click()
    expect(movements).to_have_attribute("aria-pressed", "true")
    expect(hook(phone, "clips.ttm_mask").get_by_role("button")).to_have_count(0)


def test_an_open_clip_form_lists_a_file_that_reaches_the_library(phone, gateway) -> None:
    """Without a panel in the form: what another phone or the PC adds is there as soon as the phone hears of it."""

    gateway.publish("one")
    list_motions(gateway)
    supports = ["prompt", "clip_files"]
    publish_section(gateway, "engines", {"engines": [engine(FULL, "Drag", supports=supports)]})
    pair(phone, gateway, scopes=("review", "queue"))
    phone.goto("/#/create/clip")
    hook(phone, "start.pick").click()
    expect(hook(phone, "clips.ttm_mask-note")).not_to_be_empty()

    list_motions(gateway, movement("mlib_mask", "ttm-mask"))

    expect(hook(phone, "clips.ttm_mask").get_by_role("button")).to_have_count(1, timeout=15_000)


@pytest.mark.parametrize("size", SIZES)
def test_the_page_fits_the_phone(phone, gateway, size) -> None:
    phone.set_viewport_size(viewport(size))
    opened(phone, gateway)
    choose(phone, "mask_video", b"not a video at all" * 10, "video/mp4")
    expect(status(phone, "mask_video")).to_be_visible()

    assert phone.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )
