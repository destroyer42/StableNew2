"""PHONE-UPDATE-TOGGLE in a real browser: the PC turns a paired phone's Update on and off; the phone follows without
pairing again."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, label, pair

HEAD = "a" * 40
MAIN = "b" * 40


def grant(gateway, admin: bool, seq: int) -> None:
    device_id = gateway.outbox_page()["enrolled_devices"][0]["device_id"]
    body = {
        "schema_version": SCHEMA_VERSION,
        "type": "device_grant",
        "device_id": device_id,
        "admin": admin,
        "seq": seq,
        "changed_at": gateway.clock.stamp(),
    }
    response = gateway.sync.post("/sync/v1/device-grants", json=body)
    assert response.json() == {"status": "applied"}, response.text


def open_update(phone) -> None:
    phone.evaluate("location.hash = '#/more'")
    phone.evaluate("location.hash = '#/update'")


def test_update_turned_on_and_off_on_the_pc_reaches_a_paired_phone(phone, gateway) -> None:
    gateway.pc_status(HEAD, MAIN)
    pair(phone, gateway, scopes=("review", "queue"))
    open_update(phone)
    expect(hook(phone, "status.update-why")).to_have_text(label("status.update_not_granted"))
    assert "Update on/off" in label("status.update_not_granted")

    grant(gateway, True, 1)
    open_update(phone)
    expect(hook(phone, "status.pc")).to_contain_text("PC last reported")
    expect(hook(phone, "status.update-why")).to_have_count(0)

    grant(gateway, False, 2)
    open_update(phone)
    expect(hook(phone, "status.update-why")).to_have_text(label("status.update_not_granted"))
