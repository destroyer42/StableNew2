"""REFPACK-POSE-SET in a real browser: "OpenPose poses" under More.

- nothing is offered until the PC publishes its ``pose_set`` section;
- the row says how many of the set the PC holds; the sheet lists the section's bodies and head angles;
- Make on the PC sends one ``pose_set`` prepare with the ticked ids, shows the PC's summary and sends a confirm that
  names only its prepare; the PC's counts are shown; nothing is queued.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from src.app.phone_control.pose_set import pose_section
from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, wait_for


def publish_pose_set(gateway) -> None:
    body = pose_section(
        lambda: ("app_made/refpack_stand_yaw00.png", "app_made/refpack_wave_yaw30.png")
    ).body
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/pose_set",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "pose_set",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def controls(gateway, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "control_request"
        and record["control_request"]["control"] == "pose_set"
        and record["control_request"]["params"]["step"] == step
    ]


def open_more(phone, gateway, *, published: bool = True) -> None:
    gateway.publish("one")
    if published:
        publish_pose_set(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    if published:
        wait_for(
            lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.pose_set'))"),
            what="the pose set on the phone",
            page=phone,
        )
    hook(phone, "tabs.more").click()


def test_an_older_pc_has_no_pose_row(phone, gateway) -> None:
    open_more(phone, gateway, published=False)

    expect(hook(phone, "poseset.row")).to_have_count(0)


def test_the_row_counts_what_the_pc_holds_and_make_sends_one_prepare_then_a_confirm(
    phone, gateway
) -> None:
    open_more(phone, gateway)
    row = hook(phone, "poseset.row")
    expect(row).to_have_text("OpenPose poses · 2 of 90 made")
    row.click()

    sheet = hook(phone, "core.sheet")
    expect(sheet.get_by_text("90 chosen, 2 already made on the PC.")).to_be_visible()
    hook(phone, "poseset.seated").uncheck()
    hook(phone, "poseset.walk").uncheck()
    expect(sheet.get_by_text("60 chosen, 2 already made on the PC.")).to_be_visible()
    sheet.get_by_role("button", name="Make on the PC").click()

    (asked,) = wait_for(lambda: controls(gateway, "prepare"), what="the pose set ask")
    request = asked["control_request"]
    assert request["target"] == {}
    assert sorted(request["params"]["bodies"]) == ["apose", "stand", "threeq", "wave"]
    assert len(request["params"]["angles"]) == 15
    revision = "e" * 64
    gateway.acknowledge(
        asked["record_id"],
        receipt={
            "action_summary": {
                "expires_at": gateway.clock.stamp(minutes=30),
                "action": "pose_set",
                "revision": revision,
                "title": "Make pose set",
                "lines": ["Draws 60 OpenPose pictures."],
                "job_count": 0,
                "queue_position": "none",
                "warnings": [],
            }
        },
    )
    expect(sheet.get_by_text("Draws 60 OpenPose pictures.")).to_be_visible()
    sheet.get_by_role("button", name="Confirm").click()

    (confirmed,) = wait_for(lambda: controls(gateway, "confirm"), what="the pose set confirm")
    params = confirmed["control_request"]["params"]
    assert params["prepared_record"] == asked["record_id"]
    assert params["summary_revision"] == revision
    assert set(params) == {"step", "prepared_record", "summary_revision"}
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "result": {"pose_set": {"written": 58, "present": 2, "rewritten": 0, "total": 60}}
        },
    )
    expect(sheet.get_by_text("58 new, 2 already there, 0 redrawn.")).to_be_visible()
