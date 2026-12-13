"""D5 / S1 / S11: single-use pairing codes, hashed device tokens, scopes and revocation."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta

import pytest
from review_gateway.contract import Contract
from review_gateway.errors import GatewayError

from tests.review_gateway_service.conftest import SCHEMA_PATH, SCHEMA_VERSION, Rig, sha


def database(rig) -> bytes:
    with sqlite3.connect(rig.settings.data_dir / "gateway.sqlite3") as connection:
        return "\n".join(connection.iterdump()).encode()


def offer(rig, **options) -> dict:
    payload = rig.offer(**options)
    assert rig.sync.post("/sync/v1/pairing-offers", json=payload).status_code == 200
    return payload


def enter(phone, code: str, **fields):
    return phone.post("/api/pair", json={"code": code, **fields})


def revocation(rig, device_id: str) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "device_revocation",
        "device_id": device_id,
        "revoked_at": rig.clock.stamp(),
    }


def test_pairing_sets_a_locked_down_cookie_and_enrolls_the_device(rig) -> None:
    sent = offer(rig)

    response = enter(rig.phone, "K7QF2M9D")

    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    for attribute in ("httponly", "secure", "samesite=lax", "path=/", "max-age="):
        assert attribute in cookie
    assert rig.phone.get("/api/session").json()["device_id"] == response.json()["device_id"]
    page = rig.outbox()
    Contract(SCHEMA_PATH).validate("outbox_page", page)
    [device] = page["enrolled_devices"]
    assert device["device_id"] == response.json()["device_id"]
    assert device["offer_id"] == sent["offer_id"]
    assert device["label"] == "Pixel"


def test_the_code_is_accepted_however_the_owner_types_it(rig) -> None:
    offer(rig)

    assert enter(rig.phone, " k7qf-2m9d ").status_code == 200


def test_the_device_token_is_stored_only_as_a_hash(rig) -> None:
    offer(rig)
    enter(rig.phone, "K7QF2M9D")
    token = rig.phone.cookies["rg_session"]

    dump = database(rig)

    assert token.encode() not in dump
    assert sha(token.encode()).encode() in dump


def test_a_code_works_once(rig) -> None:
    offer(rig)
    assert enter(rig.phone, "K7QF2M9D").status_code == 200

    second = enter(rig.new_phone(), "K7QF2M9D")

    assert second.status_code == 403
    assert second.json() == {"error": "invalid_code"}
    assert "set-cookie" not in second.headers


def test_a_code_expires_after_five_minutes_even_if_the_offer_asks_for_longer(rig) -> None:
    offer(rig, expires_in=3600)
    rig.clock.advance(minutes=5, seconds=1)

    assert enter(rig.phone, "K7QF2M9D").status_code == 403


def test_an_already_expired_offer_is_refused(rig) -> None:
    response = rig.sync.post("/sync/v1/pairing-offers", json=rig.offer(expires_in=-1))

    assert response.status_code == 422
    assert response.json() == {"error": "offer_expired"}


def test_wrong_codes_use_up_the_offer(rig) -> None:
    offer(rig, max_attempts=3)
    for _ in range(3):
        assert enter(rig.phone, "WRONG234").status_code == 403

    assert enter(rig.phone, "K7QF2M9D").status_code == 403


def test_an_offer_without_a_cap_allows_five_attempts(rig) -> None:
    offer(rig)
    for _ in range(4):
        enter(rig.phone, "WRONG234")
    assert enter(rig.phone, "K7QF2M9D").status_code == 200

    offer(rig, code="SECOND22")
    for _ in range(5):
        enter(rig.new_phone(), "WRONG234")
    assert enter(rig.new_phone(), "SECOND22").status_code == 403


def test_guessing_is_rate_limited_across_offers(rig) -> None:
    phone = rig.new_phone()
    statuses = [enter(phone, "WRONG234").status_code for _ in range(21)]

    assert statuses[:20] == [403] * 20
    assert statuses[20] == 429
    rig.clock.advance(minutes=10, seconds=1)
    assert enter(phone, "WRONG234").status_code == 403


def test_reposting_an_offer_is_harmless_but_changing_it_is_a_conflict(rig) -> None:
    sent = offer(rig, max_attempts=1)
    enter(rig.phone, "WRONG234")

    assert rig.sync.post("/sync/v1/pairing-offers", json=sent).status_code == 200
    assert enter(rig.phone, "K7QF2M9D").status_code == 403  # re-posting did not reset attempts
    changed = rig.sync.post("/sync/v1/pairing-offers", json={**sent, "code_salt": "c" * 32})
    assert changed.status_code == 409
    assert changed.json() == {"error": "offer_conflict"}


@pytest.mark.parametrize("body", [{}, {"code": ""}, {"code": 12345678}, {"code": "x" * 200}])
def test_a_malformed_pairing_request_is_refused(rig, body) -> None:
    assert rig.phone.post("/api/pair", json=body).status_code == 400


def test_a_revocation_from_the_desktop_refuses_the_next_request(rig) -> None:
    item = rig.publish()
    device_id = rig.pair()
    assert rig.phone.get("/api/runs").status_code == 200

    response = rig.sync.post("/sync/v1/device-revocations", json=revocation(rig, device_id))

    assert response.json() == {"status": "revoked"}
    assert rig.phone.get("/api/runs").status_code == 401
    assert rig.decide(item).status_code == 401
    assert rig.phone.get(f"/media/{item['library_id']}/{item['sha256']}/thumb").status_code == 401
    assert rig.outbox()["enrolled_devices"] == []


def test_a_local_revocation_refuses_the_next_request(rig) -> None:
    """S11: the gateway can revoke while the PC is off."""

    device_id = rig.pair()

    assert rig.gateway.store.revoke_device(device_id) is True

    assert rig.phone.get("/api/session").status_code == 401


def test_revoking_an_unknown_device_is_reported(rig) -> None:
    response = rig.sync.post("/sync/v1/device-revocations", json=revocation(rig, "nobody-here"))

    assert response.json() == {"status": "unknown_device"}


def test_every_phone_data_route_needs_an_enrolled_session(rig) -> None:
    item = rig.publish()
    media = f"/media/{item['library_id']}/{item['sha256']}"
    for method, path in (
        ("GET", "/api/session"),
        ("GET", "/api/runs"),
        ("GET", "/api/runs/20261125_101500_pack"),
        ("POST", "/api/decisions"),
        ("POST", "/api/actions"),
        ("GET", f"{media}/thumb"),
        ("GET", f"{media}/preview"),
        ("GET", f"{media}/original"),
    ):
        assert rig.phone.request(method, path, json={}).status_code == 401, path
        forged = {"Cookie": "rg_session=forged-token"}
        assert rig.phone.request(method, path, json={}, headers=forged).status_code == 401, path


def test_a_device_without_the_review_scope_cannot_see_or_decide(rig) -> None:
    item = rig.publish()
    rig.pair(scopes=("queue",))

    assert rig.phone.get("/api/runs").status_code == 403
    assert rig.decide(item).status_code == 403
    assert rig.phone.get(f"/media/{item['library_id']}/{item['sha256']}/thumb").status_code == 403


def test_a_review_only_grant_cannot_create_an_action_request(rig) -> None:
    """D6: queueing is a separate grant (RG-140); the decision route never takes an action either."""

    item = rig.publish()
    rig.pair()
    request = {**item, "action": "fix_face", "idempotency_key": "k" * 20}

    for path in ("/api/actions", "/api/decisions"):
        response = rig.phone.post(path, json={**request, "kind": "action_request"})
        assert response.status_code == 403, path
        assert response.json() == {"error": "not_granted"}
    assert rig.outbox()["records"] == []


def test_a_decision_still_in_flight_when_the_device_is_revoked_is_not_recorded(rig) -> None:
    """The device is checked again inside the write, after the request body has arrived."""

    item = rig.publish()
    device_id = rig.pair()
    rig.gateway.store.revoke_device(device_id)

    with pytest.raises(GatewayError) as refused:
        rig.gateway.store.decide(
            device_id, item, {"verdict": "delete", "favorite": False, "tags": []}, "k" * 20
        )

    assert refused.value.status == 401
    assert rig.outbox()["records"] == []


def test_the_pc_is_told_when_a_phone_was_last_seen_only_when_it_asks(rig) -> None:
    """PHONE-CORE PP-1: additive, and opt-in because an older PC refuses a field it does not know."""

    offer(rig)
    enter(rig.phone, "K7QF2M9D")
    asking = "?device_fields=last_seen_at"
    [never] = rig.outbox(asking)["enrolled_devices"]
    assert "last_seen_at" not in never  # paired, and nothing asked for since

    assert rig.phone.get("/api/session").status_code == 200
    first = rig.clock()
    rig.clock.advance(hours=2)
    page = rig.outbox(asking)
    Contract(SCHEMA_PATH).validate("outbox_page", page)
    assert datetime.fromisoformat(page["enrolled_devices"][0]["last_seen_at"]) == first
    assert "last_seen_at" not in rig.outbox()["enrolled_devices"][0]  # an older PC

    assert rig.phone.get("/api/session").status_code == 200
    [device] = rig.outbox(asking)["enrolled_devices"]
    assert datetime.fromisoformat(device["last_seen_at"]) == rig.clock()


# --- PHONE-UX-28: codes without look-alikes ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "typed",
    ["2586FK7QM", "258-6fk-7qm", "ZSBGEK7QM", "zsb-gek-7qm", "Z5B6EK7QM"],
)
def test_a_misread_look_alike_still_pairs(rig, typed) -> None:
    offer(rig, code="2586FK7QM")

    assert enter(rig.phone, typed).status_code == 200


def test_any_other_wrong_character_is_still_refused_and_charged(rig) -> None:
    offer(rig, code="2586FK7QM", max_attempts=2)

    assert enter(rig.phone, "2586FK7QN").status_code == 403
    assert enter(rig.phone, "ZSBGEK7QN").status_code == 403

    assert enter(rig.phone, "2586FK7QM").status_code == 403


def test_a_code_from_an_older_pc_app_works_as_it_was_shown(rig) -> None:
    """Its eight characters may hold either of two look-alikes, so nothing is read for another."""

    offer(rig, code="ZSBGE258")

    assert enter(rig.phone, "25868258").status_code == 403
    assert enter(rig.phone, "zsbg-e258").status_code == 200


def test_the_gateway_reads_exactly_what_the_pcs_codes_leave_out() -> None:
    """The two sides share no code, so their rules are compared here."""

    from review_gateway.store import MISREAD, PAIRING_CODE_LENGTH, normalize_code

    from src.app import review_gateway_protocol as pc

    assert PAIRING_CODE_LENGTH == pc.PAIRING_CODE_LENGTH
    assert not MISREAD.keys() & set(pc.PAIRING_ALPHABET)
    assert set(MISREAD.values()) <= set(pc.PAIRING_ALPHABET)
    for _ in range(50):
        code = pc.new_pairing_code()
        assert normalize_code(pc.display_code(code).lower()) == code


# --- PHONE-UX-28: the cookie is renewed while the phone is in use -----------------------------------------------------


def set_cookies(response) -> list[str]:
    return response.headers.get_list("set-cookie")


def test_a_cookie_is_renewed_once_it_is_more_than_thirty_days_old(rig) -> None:
    device_id = rig.pair()
    token = rig.phone.cookies["rg_session"]

    rig.clock.advance(days=30)
    assert set_cookies(rig.phone.get("/api/session")) == []

    rig.clock.advance(seconds=1)
    response = rig.phone.get("/api/session")
    [cookie] = set_cookies(response)
    assert cookie.startswith(f"rg_session={token};"), "the token does not rotate"
    for attribute in ("httponly", "secure", "samesite=lax", "path=/", f"max-age={365 * 24 * 3600}"):
        assert attribute in cookie.lower()
    assert response.json()["device_id"] == device_id
    assert [device["device_id"] for device in rig.outbox()["enrolled_devices"]] == [device_id]

    assert set_cookies(rig.phone.get("/api/session")) == []  # and not again until
    rig.clock.advance(days=30, seconds=1)  # the new one is as old
    assert len(set_cookies(rig.phone.get("/api/runs"))) == 1  # any API answer may carry it


def test_a_revoked_phone_is_never_renewed(rig) -> None:
    device_id = rig.pair()
    rig.clock.advance(days=31)
    rig.gateway.store.revoke_device(device_id)

    response = rig.phone.get("/api/session")

    assert response.status_code == 401
    assert set_cookies(response) == []
    # Revoked between the check and the renewal: the write looks again.
    assert rig.gateway.store.renew_cookie(device_id, rig.clock()) is False


def test_one_of_several_requests_at_once_renews(rig) -> None:
    device_id = rig.pair()
    rig.clock.advance(days=31)
    before = rig.clock() - timedelta(days=30)

    claims = [rig.gateway.store.renew_cookie(device_id, before) for _ in range(3)]

    assert claims == [True, False, False]


def test_a_picture_and_a_held_read_never_carry_the_cookie(rig) -> None:
    """A picture is cached with its headers; a held read may end after the phone has paired anew."""

    item = rig.publish()
    rig.pair(scopes=("review", "queue"))
    rig.clock.advance(days=31)

    picture = rig.phone.get(f"/media/{item['library_id']}/{item['sha256']}/thumb")
    held = rig.phone.get(f"/api/actions/{uuid.uuid4()}?wait=1")

    assert picture.status_code == 200 and set_cookies(picture) == []
    assert held.status_code == 404 and set_cookies(held) == []
    assert len(set_cookies(rig.phone.get("/api/session"))) == 1


def test_an_unknown_token_is_given_no_cookie(rig) -> None:
    rig.pair()
    rig.clock.advance(days=31)

    response = rig.new_phone().get("/api/session", headers={"Cookie": "rg_session=forged-token"})

    assert response.status_code == 401
    assert set_cookies(response) == []


def test_a_phone_paired_before_renewal_existed_is_renewed_from_its_pairing_date(
    tmp_path, clock
) -> None:
    rig = Rig(tmp_path, clock)
    try:
        device_id = rig.pair()
        cookie = {"Cookie": f"rg_session={rig.phone.cookies['rg_session']}"}
        with rig.gateway.store.write() as db:  # the database an older gateway leaves
            db.execute("ALTER TABLE device DROP COLUMN cookie_at")
    finally:
        rig.close()

    clock.advance(days=40)
    rig = Rig(tmp_path, clock)
    try:
        response = rig.phone.get("/api/session", headers=cookie)
        assert response.json()["device_id"] == device_id
        assert len(set_cookies(response)) == 1
    finally:
        rig.close()
