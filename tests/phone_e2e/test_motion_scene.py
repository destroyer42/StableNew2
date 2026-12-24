"""MOTION-SCENE in a real browser: save a clip's whole movement, and run a saved one with a new picture.

- nothing is offered until the PC publishes its "motion_scenes" section;
- "Save this movement" is under More on a clip: a name, the PC's summary, Save; a refusal says why and keeps the name;
- Create > "Use a movement": a movement, a picture, the box for an experimental run, the PC's summary, Queue;
- with the PC away both wait on the phone.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for
from tests.phone_e2e.sizes import SIZES, viewport
from tests.phone_e2e.test_clip_review import open_clips, start
from tests.phone_e2e.test_phone_replay_job import put_section
from tests.review_gateway_service.labels_file import label

REVISION = "d" * 64
WALK = {
    "id": "0f" * 16,
    "name": "Window walk",
    "parts": 3,
    "seconds": 14.6,
    "minutes_low": 21,
    "minutes_high": 30,
    "created_at": "2026-12-23T20:00:00Z",
}
LONG = {
    "id": "1e" * 16,
    "name": "Too long",
    "parts": 9,
    "seconds": 45.0,
    "created_at": "2026-12-22T20:00:00Z",
    "why": "This movement has 9 parts and the first 8 fit in one job.",
}


def publish(gateway: Any, *scenes: dict[str, Any]) -> None:
    put_section(gateway, "motion_scenes", {"scenes": list(scenes), "total": len(scenes)})


def section_read(phone: Any) -> None:
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.motion_scenes') !== null"),
        what="the saved movements on the phone",
        page=phone,
    )


def asked(gateway: Any, name: str, step: str, phone: Any) -> dict[str, Any]:
    """The newest request of this step: its record id, target and params."""

    def found() -> list[dict[str, Any]]:
        bodies = [
            (record, record.get("control_request") or record.get("action_request") or {})
            for record in gateway.outbox()
        ]
        return [
            {"record_id": record["record_id"], **body}
            for record, body in bodies
            if name in (body.get("control"), body.get("action")) and body["params"]["step"] == step
        ]

    return wait_for(found, what=f"a {step} request", page=phone)[-1]


def summary(gateway: Any, action: str, title: str, line: str, jobs: int) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": action,
        "revision": REVISION,
        "title": title,
        "lines": [line],
        "job_count": jobs,
        "queue_position": "last" if jobs else "none",
        "warnings": [],
    }


def open_save(phone: Any, gateway: Any, size: tuple[int, int] = SIZES[0]) -> None:
    publish(gateway)
    start(phone, gateway, size, clips=("a",), source=())
    section_read(phone)
    open_clips(phone, 1)
    hook(phone, "triage.info").click()
    hook(phone, "motionscene.save").click()
    expect(hook(phone, "motionscene.name")).to_be_visible()


def open_use(phone: Any, gateway: Any, *scenes: dict[str, Any]) -> None:
    gateway.publish("one")
    publish(gateway, *scenes)
    pair(phone, gateway, scopes=("review", "queue"))
    section_read(phone)
    hook(phone, "tabs.create").click()


def set_up(phone: Any) -> None:
    hook(phone, "create.scenes").click()
    expect(hook(phone, "core.title")).to_have_text(label("motionscene.use"))
    hook(phone, f"motionscene.scene-{WALK['id']}").click()
    hook(phone, "start.pick").first.click()
    expect(hook(phone, "motionscene.consent")).to_be_visible()


@pytest.mark.parametrize("size", SIZES)
def test_a_clips_movement_is_saved_after_the_pcs_summary(phone, gateway, size) -> None:
    gateway.outbox_page()
    open_save(phone, gateway, size)
    hook(phone, "flow.check").click()
    expect(hook(phone, "core.sheet")).to_contain_text(label("motionscene.name_needed"))
    hook(phone, "motionscene.name").fill("  Window  walk ")
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    hook(phone, "flow.check").click()

    sent = asked(gateway, "motion_scene_save", "prepare", phone)
    assert sent["params"] == {"step": "prepare", "name": "Window walk"}
    assert set(sent["target"]["item"]) == {"library_id", "sha256"}
    line = "3 parts, 14.6 s of movement."
    shown = summary(gateway, "motion_scene_save", label("motionscene.save"), line, 0)
    gateway.acknowledge(sent["record_id"], receipt={"action_summary": shown})
    expect(hook(phone, "core.sheet")).to_contain_text(line)
    expect(hook(phone, "flow.go")).to_have_text(label("flow.save"))
    hook(phone, "flow.go").click()

    confirmed = asked(gateway, "motion_scene_save", "confirm", phone)
    publish(gateway, WALK)
    kept = {key: WALK[key] for key in ("id", "name", "parts", "seconds")}
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={"action_summary": shown, "result": {"motion_scene_save": kept}},
    )
    expect(hook(phone, "core.sheet")).to_contain_text("Saved as Window walk.")
    hook(phone, "flow.go").click()
    expect(hook(phone, f"motionscene.scene-{WALK['id']}")).to_contain_text("3 parts · 14.6 s")


def test_a_clip_on_its_own_says_why_and_the_name_stays(phone, gateway) -> None:
    gateway.outbox_page()
    open_save(phone, gateway)
    hook(phone, "motionscene.name").fill("Walk")
    hook(phone, "flow.check").click()
    why = "This is one clip on its own. Continue it first."
    gateway.acknowledge(
        asked(gateway, "motion_scene_save", "prepare", phone)["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "operation_unsupported", "result": {"motion_scene_save": {"why": why}}},
    )

    expect(hook(phone, "core.sheet")).to_contain_text(why)
    expect(hook(phone, "motionscene.name")).to_have_value("Walk")


@pytest.mark.parametrize("size", SIZES)
def test_a_saved_movement_runs_with_a_new_picture(phone, gateway, size) -> None:
    phone.set_viewport_size(viewport(size))
    gateway.outbox_page()
    open_use(phone, gateway, WALK, LONG)
    hook(phone, "create.scenes").click()
    off = hook(phone, f"motionscene.scene-{LONG['id']}")
    expect(off).to_have_attribute("aria-disabled", "true")
    expect(off).to_contain_text(LONG["why"])
    expect(hook(phone, f"motionscene.scene-{WALK['id']}")).to_contain_text("about 21 to 30 minutes")
    phone.go_back()
    set_up(phone)
    hook(phone, "flow.check").click()
    expect(hook(phone, "core.sheet")).to_contain_text(label("motionscene.consent_needed"))
    assert not [r for r in gateway.outbox() if r["kind"] == "action_request"]
    hook(phone, "motionscene.consent").check()
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    hook(phone, "flow.check").click()

    sent = asked(gateway, "motion_scene", "prepare", phone)
    settings = {"scene": WALK["id"], "experimental": True}
    assert sent["params"] == {"step": "prepare", "settings": settings}
    line = "3 parts, 15.0 s of film, about 21 to 30 minutes."
    shown = summary(gateway, "motion_scene", label("motionscene.use"), line, 1)
    gateway.acknowledge(sent["record_id"], receipt={"action_summary": shown})
    expect(hook(phone, "core.sheet")).to_contain_text(line)
    hook(phone, "flow.go").click()

    confirmed = asked(gateway, "motion_scene", "confirm", phone)
    assert confirmed["params"]["summary_revision"] == REVISION
    gateway.acknowledge(
        confirmed["record_id"], receipt={"job_ids": ["a" * 32], "action_summary": shown}
    )
    expect(hook(phone, "core.sheet")).to_contain_text(label("motionscene.queued"))


def test_with_the_pc_away_both_wait_on_the_phone(phone, gateway) -> None:
    gateway.publish("one")
    open_save(phone, gateway)
    hook(phone, "motionscene.name").fill("Walk")
    hook(phone, "flow.check").click()
    hook(phone, "flow.later").click()
    kept = asked(gateway, "motion_scene_save", "queue", phone)["params"]
    assert kept == {"step": "queue", "name": "Walk"}


def test_a_run_waits_for_an_away_pc(phone, gateway) -> None:
    open_use(phone, gateway, WALK)
    set_up(phone)
    hook(phone, "motionscene.consent").check()
    hook(phone, "flow.check").click()
    hook(phone, "flow.later").click()
    kept = asked(gateway, "motion_scene", "queue", phone)["params"]
    assert kept == {"step": "queue", "settings": {"scene": WALK["id"], "experimental": True}}


def test_nothing_is_offered_without_the_pcs_list_and_an_empty_one_says_how(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway, scopes=("review", "queue"))
    hook(phone, "tabs.create").click()
    expect(hook(phone, "create.item")).to_be_visible()
    expect(hook(phone, "create.scenes")).to_have_count(0)

    publish(gateway)
    phone.reload()
    # The page before the reload may already have saved the list, and then nothing redraws a Create screen drawn
    # before the new page knows this phone may queue. More waits for that, so go there and back.
    hook(phone, "tabs.more").click()
    expect(hook(phone, "core.settings")).to_be_visible()
    hook(phone, "tabs.create").click()
    section_read(phone)
    expect(hook(phone, "create.scenes")).to_have_attribute("aria-disabled", "true")
    expect(hook(phone, "create.scenes")).to_contain_text(label("motionscene.none"))
