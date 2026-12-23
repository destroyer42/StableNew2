"""PHONE-IDLE-EXPIRY: a paired phone not seen for 60 days must be paired again. Fake clock throughout."""

from __future__ import annotations

from review_gateway import push_sender
from review_gateway.share import MAXIMUM_DEVICES

from tests.review_gateway_service.test_push import FakeKey, Service, put

SEEN = "?device_fields=last_seen_at"


def seen_at(rig) -> str | None:
    [device] = rig.gateway.store.devices()
    return device["seen_at"]


def test_day_59_is_in_use_and_each_use_starts_the_count_again(rig) -> None:
    rig.pair()
    assert rig.phone.get("/api/session").status_code == 200
    for _ in range(3):
        rig.clock.advance(days=59)
        assert rig.phone.get("/api/session").status_code == 200


def test_day_61_is_refused_and_asking_again_does_not_bring_it_back(rig) -> None:
    device_id = rig.pair()
    assert rig.phone.get("/api/session").status_code == 200
    before = seen_at(rig)
    rig.clock.advance(days=61)

    for path in ("/api/session", "/api/session", "/api/runs", "/api/start"):
        refused = rig.phone.get(path)
        assert (refused.status_code, refused.json()["error"]) == (401, "pairing_expired"), path

    assert seen_at(rig) == before
    assert not rig.gateway.store.enrolled(device_id)
    assert rig.gateway.store.status()["devices"] == 0
    [device] = rig.gateway.store.devices()
    assert device["expired"] and device["revoked_at"] is None


def test_a_phone_never_seen_counts_from_its_pairing(rig) -> None:
    device_id = rig.pair()
    rig.clock.advance(days=59)
    assert rig.gateway.store.enrolled(device_id)
    rig.clock.advance(days=2)
    assert seen_at(rig) is None
    assert rig.phone.get("/api/session").json()["error"] == "pairing_expired"
    assert seen_at(rig) is None


def test_a_clock_moved_back_expires_nothing(rig) -> None:
    device_id = rig.pair()
    assert rig.phone.get("/api/session").status_code == 200
    rig.clock.advance(days=-400)

    assert rig.phone.get("/api/session").status_code == 200
    assert rig.gateway.store.enrolled(device_id)


def test_pairing_again_works_and_the_pc_still_lists_the_old_phone(rig) -> None:
    old = rig.pair()
    assert rig.phone.get("/api/session").status_code == 200
    rig.clock.advance(days=61)
    assert rig.phone.get("/api/session").status_code == 401

    new = rig.pair(code="M4NP7QRT")

    assert new != old
    assert rig.phone.get("/api/session").json()["device_id"] == new
    listed = rig.outbox(SEEN)["enrolled_devices"]
    assert [device["device_id"] for device in listed] == [new, old]
    assert listed[1]["last_seen_at"]
    assert rig.gateway.store.status()["devices"] == 1


def test_expired_phones_take_no_place_and_never_push_a_paired_one_off_the_list(rig) -> None:
    for number in range(MAXIMUM_DEVICES):
        rig.pair(rig.new_phone(), code=f"OLD{number:05d}")
    rig.clock.advance(days=61)

    fresh = rig.pair(code="M4NP7QRT")

    listed = rig.outbox()["enrolled_devices"]
    assert len(listed) == MAXIMUM_DEVICES
    assert listed[0]["device_id"] == fresh


def test_an_expired_phone_gets_no_push(rig, monkeypatch) -> None:
    monkeypatch.setattr(push_sender, "encrypt", lambda message, _key, _auth: message)
    rig.gateway.push_key = FakeKey()
    rig.phone = rig.new_phone()
    rig.pair()
    assert put(rig).status_code == 200
    service = Service()
    sender = rig.gateway.push_sender(service)
    rig.clock.advance(days=61)

    assert sender.send("needs_you") == {"removed": 1}
    assert service.sent == []
