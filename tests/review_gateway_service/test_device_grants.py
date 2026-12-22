"""PHONE-UPDATE-TOGGLE on the gateway: the PC turns a paired phone's update (``admin``) grant on or off.

Sync side only, behind the sync secret; the newest change wins, a late older one is ignored, a revoked phone never
gets the grant, and the phone sees the change on its next request without pairing again.
"""

from __future__ import annotations

import sqlite3

import pytest
from review_gateway.phone_contract import FEATURES

from tests.review_gateway_service.conftest import SCHEMA_VERSION
from tests.review_gateway_service.test_actions import prepare


def grant(device_id: str, admin: bool, seq: int, rig) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "device_grant",
        "device_id": device_id,
        "admin": admin,
        "seq": seq,
        "changed_at": rig.clock.stamp(),
    }


def send(rig, device_id: str, admin: bool, seq: int):
    return rig.sync.post("/sync/v1/device-grants", json=grant(device_id, admin, seq, rig))


def scopes(rig) -> list[str]:
    return rig.phone.get("/api/session").json()["scopes"]


def test_health_lists_the_feature() -> None:
    assert "device_grants" in FEATURES


def test_turning_update_on_and_off_reaches_the_phone_without_pairing_again(rig) -> None:
    device_id = rig.pair(scopes=("review", "queue"))
    assert rig.phone.get("/api/admin").status_code == 403

    assert send(rig, device_id, True, 1).json() == {"status": "applied"}
    assert scopes(rig) == ["review", "queue", "admin"]
    assert rig.phone.get("/api/admin").status_code == 200

    assert send(rig, device_id, False, 2).json() == {"status": "applied"}
    assert scopes(rig) == ["review", "queue"]
    assert rig.phone.get("/api/admin").status_code == 403


def test_a_late_older_change_never_brings_a_withdrawn_grant_back(rig) -> None:
    device_id = rig.pair(scopes=("review",))
    assert send(rig, device_id, False, 3).json() == {"status": "applied"}

    assert send(rig, device_id, True, 2).json() == {"status": "stale"}
    assert send(rig, device_id, True, 3).json() == {
        "status": "stale"
    }  # the same change again is no newer
    assert "admin" not in scopes(rig)


def test_a_revoked_phone_never_gets_the_grant(rig) -> None:
    device_id = rig.pair(scopes=("review",))
    revoke = {
        "schema_version": SCHEMA_VERSION,
        "type": "device_revocation",
        "device_id": device_id,
        "revoked_at": rig.clock.stamp(),
    }
    assert rig.sync.post("/sync/v1/device-revocations", json=revoke).status_code == 200

    assert send(rig, device_id, True, 1).json() == {"status": "revoked"}
    with sqlite3.connect(rig.settings.data_dir / "gateway.sqlite3") as db:
        stored = db.execute(
            "SELECT scopes FROM device WHERE device_id = ?", (device_id,)
        ).fetchone()
    assert "admin" not in stored[0]


def test_an_unknown_phone_is_reported(rig) -> None:
    assert send(rig, "nobody-device-01", True, 1).json() == {"status": "unknown_device"}


def test_the_route_needs_the_sync_secret_and_no_phone_route_changes_scopes(rig) -> None:
    device_id = rig.pair(scopes=("review",))
    body = grant(device_id, True, 1, rig)
    assert rig.phone.post("/sync/v1/device-grants", json=body).status_code in (401, 403, 404, 405)
    assert rig.phone.post("/api/device-grants", json=body).status_code in (401, 403, 404, 405)
    assert "admin" not in scopes(rig)


@pytest.mark.parametrize(
    "change",
    [
        {"seq": 0},
        {"seq": True},
        {"admin": "yes"},
        {"device_id": "x"},
        {"extra": 1},
        {"changed_at": "soon"},
    ],
)
def test_a_malformed_grant_is_refused_by_the_contract(rig, change) -> None:
    device_id = rig.pair(scopes=("review",))
    body = {**grant(device_id, True, 1, rig), **change}

    assert rig.sync.post("/sync/v1/device-grants", json=body).status_code == 422
    assert "admin" not in scopes(rig)


def test_a_gateway_database_from_before_keeps_its_grants_and_takes_changes(
    rig, tmp_path, clock
) -> None:
    from tests.review_gateway_service.conftest import Rig

    device_id = rig.pair(scopes=("review", "admin"))
    path = rig.settings.data_dir / "gateway.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute(
            "ALTER TABLE device DROP COLUMN grant_seq"
        )  # as a gateway from before this left it

    again = Rig(tmp_path, clock)  # the same data folder, opened again
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT grant_seq, scopes FROM device").fetchone() == (
            0,
            '["review", "admin"]',
        )

    assert send(again, device_id, False, 1).json() == {"status": "applied"}
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT grant_seq, scopes FROM device").fetchone() == (1, '["review"]')
    again.close()


# -- PHONE-QUEUE-TOGGLE-GATEWAY: the queue grant over the same route -----------------------------------------------


def queue_grant(device_id: str, queue: object, seq: int, rig) -> dict:
    body = grant(device_id, False, seq, rig)
    del body["admin"]
    return {**body, "queue": queue}


def send_queue(rig, device_id: str, queue: bool, seq: int):
    return rig.sync.post("/sync/v1/device-grants", json=queue_grant(device_id, queue, seq, rig))


def test_queueing_on_and_off_reaches_a_phone_paired_without_it(rig) -> None:
    item = rig.publish()
    device_id = rig.pair(scopes=("review",))
    assert prepare(rig, item).json() == {"error": "not_granted"}

    assert send_queue(rig, device_id, True, 1).json() == {"status": "applied"}
    assert scopes(rig) == ["review", "queue"]
    assert prepare(rig, item).status_code != 403

    assert send_queue(rig, device_id, False, 2).json() == {"status": "applied"}
    assert scopes(rig) == ["review"]
    assert prepare(rig, item).json() == {"error": "not_granted"}
    assert send_queue(rig, device_id, True, 1).json() == {"status": "stale"}
    assert scopes(rig) == ["review"]


def test_the_queue_and_update_grants_count_their_own_changes(rig) -> None:
    device_id = rig.pair(scopes=("review", "queue"))

    assert send(rig, device_id, True, 5).json() == {"status": "applied"}
    assert scopes(rig) == ["review", "queue", "admin"]  # an older PC's change keeps queueing
    assert send_queue(rig, device_id, False, 1).json() == {"status": "applied"}
    assert scopes(rig) == ["review", "admin"]


@pytest.mark.parametrize("value", ["yes", 1, None])
def test_an_unreadable_queue_value_grants_nothing(rig, value) -> None:
    device_id = rig.pair(scopes=("review",))

    body = queue_grant(device_id, value, 1, rig)
    assert rig.sync.post("/sync/v1/device-grants", json=body).status_code == 422
    assert scopes(rig) == ["review"]


def test_a_grant_names_exactly_one_scope(rig) -> None:
    device_id = rig.pair(scopes=("review",))
    both = {**grant(device_id, True, 1, rig), "queue": True}
    neither = queue_grant(device_id, True, 1, rig)
    del neither["queue"]

    for body in (both, neither):
        assert rig.sync.post("/sync/v1/device-grants", json=body).status_code == 422
    assert scopes(rig) == ["review"]


def test_the_phone_cannot_raise_its_own_queue_grant(rig) -> None:
    device_id = rig.pair(scopes=("review",))
    body = queue_grant(device_id, True, 1, rig)

    assert rig.phone.post("/sync/v1/device-grants", json=body).status_code in (401, 403, 404, 405)
    assert scopes(rig) == ["review"]
