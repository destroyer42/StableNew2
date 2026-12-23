"""REFPACK-FACE-SCREEN in a real browser: the face match line in "More info", and beside an answered sitting's clips once
the PC has taken the answers. An open sitting shows nothing about it, and Review looks the same without a match."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, pair, ready, release_held
from tests.phone_e2e.test_ai_look_chip import arrived, keep_and_go_on, more_info
from tests.phone_e2e.test_rating_kinds import open_task, submit
from tests.review_gateway_service.rating_samples import acknowledgement, publish, score_task

STRONG = {"status": "scored", "word": "strong", "score": 0.62}
LINES = ".facematch-line, .facematch-rated"


def publish_matches(
    gateway: Any, items: list[dict[str, Any]], ratings: list[dict[str, Any]] | None = None
) -> None:
    body = {"items": items, "ratings": ratings or []}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/face_match",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "face_match",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def test_more_info_has_one_plain_line_and_nothing_else_changes(phone: Any, gateway: Any) -> None:
    items = [gateway.publish(f"n{index}", colour=index) for index in range(3)]
    publish_matches(
        gateway,
        [
            {"sha256": items[0]["sha256"], **STRONG},
            {"sha256": items[1]["sha256"], "status": "no_face"},
        ],
    )
    pair(phone, gateway, scopes=("review", "queue"))
    arrived(phone, "face_match")
    phone.get_by_role("button", name="Review all (3)").click()
    ready(phone)

    for text in ("Face match: strong (0.62)", "Face match: no face found"):
        expect(phone.locator("#state")).to_have_text("Not decided")
        with more_info(phone) as panel:
            expect(panel.locator(".facematch-line")).to_have_text(text)
        keep_and_go_on(phone)
    with more_info(phone) as panel:
        expect(panel.locator(".facematch-line")).to_be_hidden()
    release_held(phone)


def test_a_sitting_shows_the_match_only_after_it_is_answered(phone: Any, gateway: Any) -> None:
    task = score_task()
    publish(gateway, task)
    (item,) = task["items"]
    clip = item["clips"][0]
    publish_matches(gateway, [])
    pair(phone, gateway, scopes=("review", "queue"))
    arrived(phone, "face_match")
    open_task(phone, "Demo scores")
    expect(phone.locator("#rt-submit")).to_have_text("0 of 1 answered")
    expect(phone.locator(LINES)).to_have_count(0)

    for position in range(len(item["clips"])):
        shown = phone.locator(".rt-scored").nth(position)
        shown.locator(".rt-options.score").first.get_by_role("button", name="4").click()
        shown.get_by_role("button", name="Yes", exact=True).click()
    submit(phone, gateway)
    expect(phone.locator(LINES)).to_have_count(0)

    (sent,) = gateway.rating_submissions()
    reply = gateway.sync.post(
        "/sync/v1/rating-acknowledgements", json=acknowledgement(sent["submission_id"])
    )
    assert reply.status_code == 200, reply.text
    publish_matches(
        gateway,
        [],
        [
            {
                "task_id": task["task_id"],
                "item_id": item["item_id"],
                "clip_id": clip["clip_id"],
                **STRONG,
            }
        ],
    )
    phone.reload()
    arrived(phone, "face_match")
    phone.wait_for_function(
        "() => JSON.parse(localStorage.getItem('rg.section.face_match')).body?.ratings?.length === 1"
    )
    phone.evaluate("id => { location.hash = '#/rate/' + id; }", task["task_id"])
    expect(phone.locator(".facematch-rated li")).to_have_count(1)
    expect(phone.locator(".facematch-rated li")).to_contain_text("Face match: strong (0.62)")
