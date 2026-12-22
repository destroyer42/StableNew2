"""PHONE-UPDATE-TOGGLE on the PC: "Update on/off" for a paired phone.

The PC is the authority: its own ledger's ``admin`` counts at once for every update request, gateway or not. The
gateway is sent each phone's newest change until it answers, across restarts; an older gateway keeps the change
waiting while sync goes on; a revoked phone never gets the grant.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.app import review_gateway_protocol as protocol
from src.app.review_gateway_apply import RecordApplier
from src.app.review_gateway_grants import device_grant
from src.app.review_gateway_store import GatewaySettingsStore, SyncLedger
from src.app.review_gateway_sync import GRANTS_FEATURE, QUEUE_GRANTS_FEATURE, ReviewGatewaySync
from tests.helpers.review_gateway_fakes import SECRET, FakeGateway, validate_def

FINGERPRINT = "ab" * 32
NEW = "b" * 40
DEVICE = "phone-device-01"


def _now_text(**delta: float) -> str:
    return protocol.utc_text(datetime.now(UTC) + timedelta(**delta))


def _bound(ledger: SyncLedger, scopes=("review", "queue"), device_id: str = DEVICE) -> None:
    offer_id = str(uuid.uuid4())
    ledger.add_offer(offer_id, scopes, "Pixel", _now_text(minutes=5), "{}")
    ledger.mark_offer_sent(offer_id)
    assert ledger.bind_device(device_id, offer_id, "Pixel", _now_text())


def _store(path: Path) -> GatewaySettingsStore:
    def xor(data: bytes) -> bytes:
        return bytes(byte ^ 0x5A for byte in data)

    return GatewaySettingsStore(path, protect=xor, unprotect=xor)


class _Monotonic:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _Admin:
    """A remote update stand-in: the switch, and the requests that got past the PC's grant check."""

    def __init__(self, allowed: bool) -> None:
        self.handled: list[str] = []
        self.service = type("Service", (), {"allow_remote": lambda _self: allowed})()

    def handle(self, record):
        self.handled.append(record.record_id)
        return None

    def status_payload(self):
        return None


def _sync(tmp_path: Path, gateway: FakeGateway, ledger: SyncLedger) -> ReviewGatewaySync:
    applier = RecordApplier(ledger, tmp_path / "out", tmp_path / "records.jsonl", active_inputs=set)
    sync = ReviewGatewaySync(
        settings_store=_store(tmp_path / "settings.bin"),
        ledger=ledger,
        publisher_factory=lambda: None,
        applier=applier,
        transport_factory=lambda _settings: gateway,
        monotonic=_Monotonic(),
    )
    sync.configure("192.168.1.50", FINGERPRINT, SECRET)
    return sync


@pytest.fixture
def rig(tmp_path):
    gateway = FakeGateway()
    gateway.features = [GRANTS_FEATURE]
    ledger = SyncLedger(tmp_path / "ledger.sqlite3")
    _bound(ledger)
    gateway.enroll(
        {"offer_id": ledger.device(DEVICE).offer_id}, DEVICE
    )  # the gateway lists it as active
    yield _sync(tmp_path, gateway, ledger), gateway, ledger
    ledger.close()


def _admin_record(device_id: str = DEVICE) -> dict:
    return {
        "record_id": str(uuid.uuid4()),
        "idempotency_key": uuid.uuid4().hex,
        "device_id": device_id,
        "created_at": "2026-12-21T12:00:00.000Z",
        "kind": "admin_request",
        "admin_request": {"action": "update_and_restart", "expected_sha": NEW},
    }


# -- the payload ---------------------------------------------------------------------------------------------------


def test_the_grant_payload_matches_the_contract_and_refuses_a_bad_seq():
    payload = device_grant(DEVICE, admin=True, seq=3, at=datetime.now(UTC))
    validate_def(payload, "device_grant")
    for seq in (0, -1, True, "2"):
        with pytest.raises(protocol.ProtocolError):
            device_grant(DEVICE, admin=True, seq=seq, at=datetime.now(UTC))


# -- the ledger ----------------------------------------------------------------------------------------------------


def test_on_then_off_is_one_waiting_change_with_the_newest_seq(rig):
    _sync_, _gateway, ledger = rig

    assert ledger.set_device_admin(DEVICE, True, _now_text())
    assert "admin" in ledger.device(DEVICE).scopes
    assert ledger.set_device_admin(DEVICE, False, _now_text())

    assert ledger.device(DEVICE).scopes == ("review", "queue")
    assert [(d, a, s) for d, a, s, _at in ledger.unsent_grants()] == [(DEVICE, False, 2)]


def test_a_revoked_or_unknown_phone_gets_no_grant(rig):
    _sync_, _gateway, ledger = rig
    ledger.revoke_device(DEVICE, _now_text())

    assert not ledger.set_device_admin(DEVICE, True, _now_text())
    assert not ledger.set_device_admin("nobody-device-01", True, _now_text())
    assert "admin" not in ledger.device(DEVICE).scopes
    assert ledger.unsent_grants() == []


def test_a_change_waiting_when_the_phone_is_revoked_is_never_sent(rig):
    sync, gateway, ledger = rig
    ledger.set_device_admin(DEVICE, True, _now_text())
    sync.revoke(DEVICE)

    sync.run_cycle()

    assert gateway.grants == []
    assert [r["device_id"] for r in gateway.revocations] == [DEVICE]


def test_a_ledger_from_before_gets_the_table_and_keeps_its_devices(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    old = SyncLedger(path)
    _bound(old, ("review", "queue", "admin"))
    old.close()
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE device_grants")  # as an app from before this left it
        # an app from before still writes ``devices`` with its seven columns
        db.execute(
            "INSERT INTO devices VALUES ('older-device-01', 'o', '[\"review\"]', 'Old', 'x', NULL, 0)"
        )

    ledger = SyncLedger(path)
    try:
        assert ledger.device(DEVICE).scopes == ("review", "queue", "admin")
        assert ledger.unsent_grants() == []
        assert ledger.set_device_admin("older-device-01", True, _now_text())
        assert [d for d, *_ in ledger.unsent_grants()] == ["older-device-01"]
    finally:
        ledger.close()


# -- the PC is the authority -----------------------------------------------------------------------------------------


def test_off_counts_on_the_pc_at_once_even_with_the_gateway_unreachable(rig, tmp_path):
    sync, gateway, ledger = rig
    sync.set_update(DEVICE, True)
    admin = _Admin(allowed=True)
    applier = RecordApplier(
        ledger, tmp_path / "out", tmp_path / "records.jsonl", active_inputs=set, admin=admin
    )
    first = _admin_record()
    assert applier.handle(first).outcome != "refused"

    gateway.fail_next = 503
    sync.set_update(DEVICE, False)
    sync.run_cycle()  # the gateway is not reached

    result = applier.handle(_admin_record())
    assert (result.outcome, result.reason) == ("refused", "not_granted")
    assert admin.handled == [first["record_id"]]
    assert [d for d, *_ in ledger.unsent_grants()] == [DEVICE]  # still owed


# -- sending to the gateway -----------------------------------------------------------------------------------------


def test_the_change_is_sent_and_settled_once_the_gateway_answers(rig):
    sync, gateway, ledger = rig
    assert sync.set_update(DEVICE, True)
    assert sync.status().grants_waiting == 1

    sync.run_cycle()

    assert [(g["device_id"], g["admin"], g["seq"]) for g in gateway.grants] == [(DEVICE, True, 1)]
    assert ledger.unsent_grants() == []
    assert sync.status().grants_waiting == 0
    sync.run_cycle()
    assert len(gateway.grants) == 1  # not sent again


def test_only_the_newest_change_is_sent_and_a_stale_answer_settles_it(rig):
    sync, gateway, ledger = rig
    sync.set_update(DEVICE, True)
    sync.set_update(DEVICE, False)
    sync.set_update(DEVICE, True)
    gateway.grant_answer = "stale"  # the gateway already has this change or a newer one

    sync.run_cycle()

    assert [(g["admin"], g["seq"]) for g in gateway.grants] == [(True, 3)]
    assert ledger.unsent_grants() == []


def test_a_change_made_while_the_last_was_on_its_way_stays_owed(rig):
    _sync_, _gateway, ledger = rig
    ledger.set_device_admin(DEVICE, True, _now_text())
    ledger.set_device_admin(DEVICE, False, _now_text())

    ledger.mark_grant_sent(DEVICE, 1)  # the answer to the older change

    assert [(a, s) for _d, a, s, _at in ledger.unsent_grants()] == [(False, 2)]


def test_a_waiting_change_survives_a_restart_and_is_sent_after_it(tmp_path):
    gateway = FakeGateway()
    gateway.features = [GRANTS_FEATURE]
    ledger = SyncLedger(tmp_path / "ledger.sqlite3")
    _bound(ledger)
    gateway.enroll({"offer_id": ledger.device(DEVICE).offer_id}, DEVICE)
    _sync(tmp_path, gateway, ledger).set_update(DEVICE, True)
    ledger.close()  # the app stops before a cycle ran

    again = SyncLedger(tmp_path / "ledger.sqlite3")
    try:
        sync = _sync(tmp_path, gateway, again)
        assert "admin" in again.device(DEVICE).scopes
        sync.run_cycle()
        assert [(g["admin"], g["seq"]) for g in gateway.grants] == [(True, 1)]
        assert again.unsent_grants() == []
    finally:
        again.close()


@pytest.mark.parametrize("old", ["no_feature", "no_route"])
def test_an_older_gateway_keeps_the_change_waiting_and_sync_goes_on(rig, old):
    sync, gateway, ledger = rig
    if old == "no_feature":
        gateway.features = []
    else:
        gateway.offers_grants = False  # lists the feature but has no route (404)
    sync.set_update(DEVICE, True)
    sync.revoke("nobody-device-01")  # nothing to revoke; sync must still finish

    sync.run_cycle()

    status = sync.status()
    assert status.state == "idle"
    assert status.grants_waiting == 1 and status.gateway_lacks_grants
    assert [d for d, *_ in ledger.unsent_grants()] == [DEVICE]
    assert "admin" in ledger.device(DEVICE).scopes  # it already counts on the PC

    gateway.features, gateway.offers_grants = [GRANTS_FEATURE], True  # the gateway is updated
    sync.run_cycle()
    assert [(g["admin"], g["seq"]) for g in gateway.grants][-1] == (True, 1)
    assert not sync.status().gateway_lacks_grants and sync.status().grants_waiting == 0


def test_nothing_is_sent_before_the_gateway_said_what_it_takes(rig):
    sync, gateway, ledger = rig
    ledger.set_device_admin(DEVICE, True, _now_text())

    from src.app.review_gateway_client import GatewayClient

    sync._flush_grants(GatewayClient(gateway, SECRET))  # no health answer yet

    assert gateway.grants == []
    assert not sync.status().gateway_lacks_grants


def test_the_remote_update_switch_is_read_from_the_attached_update(rig):
    sync, _gateway, _ledger = rig
    assert sync.remote_update_allowed() is None
    sync.attach_remote_update(_Admin(allowed=False))
    assert sync.remote_update_allowed() is False


def test_the_scopes_on_the_pc_stay_json_lists(rig):
    sync, _gateway, ledger = rig
    sync.set_update(DEVICE, True)
    with sqlite3.connect(ledger.path) as db:
        stored = db.execute("SELECT scopes FROM devices WHERE device_id = ?", (DEVICE,)).fetchone()[
            0
        ]
    assert json.loads(stored) == ["review", "queue", "admin"]


# -- PHONE-QUEUE-TOGGLE-GATEWAY: "Queueing on/off" reaches the gateway too ------------------------------------------


def test_queueing_on_and_off_is_sent_to_the_gateway(rig) -> None:
    sync, gateway, ledger = rig
    gateway.features = [GRANTS_FEATURE, QUEUE_GRANTS_FEATURE]

    for allowed in (False, True):
        sync.set_queue(DEVICE, allowed)
        sync.run_cycle()

    assert [(g["queue"], g["seq"], "admin" in g) for g in gateway.grants] == [
        (False, 1, False),
        (True, 2, False),
    ]
    assert ledger.unsent_queue_grants() == [] and sync.status().grants_waiting == 0


def test_a_gateway_without_queue_grants_keeps_queueing_waiting_and_takes_update(rig) -> None:
    sync, gateway, ledger = rig  # lists device_grants only
    sync.set_queue(DEVICE, False)
    sync.set_update(DEVICE, True)

    sync.run_cycle()

    assert [sorted(g.keys() & {"admin", "queue"}) for g in gateway.grants] == [["admin"]]
    status = sync.status()
    assert status.state == "idle"
    assert status.grants_waiting == 1 and status.gateway_lacks_grants

    gateway.features = [GRANTS_FEATURE, QUEUE_GRANTS_FEATURE]  # the gateway is updated
    sync.run_cycle()
    assert gateway.grants[-1]["queue"] is False
    assert sync.status().grants_waiting == 0 and not sync.status().gateway_lacks_grants


def test_the_value_sent_is_what_the_ledger_holds_now(rig) -> None:
    _sync_worker, _gateway, ledger = rig
    ledger.set_device_queue(DEVICE, True, _now_text())
    with sqlite3.connect(ledger.path) as db:  # an app from before this withdraws it
        db.execute("UPDATE devices SET scopes = ?", (json.dumps(["review"]),))

    assert [(d, q) for d, q, *_ in ledger.unsent_queue_grants()] == [(DEVICE, False)]


def test_a_revoked_phone_is_owed_no_queue_grant(rig) -> None:
    _sync_worker, _gateway, ledger = rig
    ledger.set_device_queue(DEVICE, True, _now_text())
    ledger.revoke_device(DEVICE, _now_text())

    assert ledger.unsent_queue_grants() == []


def test_the_queue_payload_meets_the_contract() -> None:
    payload = device_grant(DEVICE, queue=True, seq=1, at=datetime.now(UTC))
    validate_def(payload, "device_grant")
    assert "admin" not in payload
    for scope in ({}, {"admin": True, "queue": True}):
        with pytest.raises(protocol.ProtocolError):
            device_grant(DEVICE, seq=1, at=datetime.now(UTC), **scope)
