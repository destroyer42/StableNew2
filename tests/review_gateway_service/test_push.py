"""PHONE-NOTIFY: Web Push from the gateway. No test opens a connection: the transport and the resolver are fakes."""

from __future__ import annotations

import base64
import json
import logging
import os
import stat

import pytest
from review_gateway import push_crypto, push_sender, push_store
from review_gateway.contract import SCHEMA_VERSION
from review_gateway.phone_contract import FEATURES
from review_gateway.push_crypto import (
    PushUnavailable,
    VapidKey,
    b64,
    encrypt,
    is_public_point,
    unb64,
)
from review_gateway.push_sender import CODES, public_addresses

# RFC 8291, appendix A.
PHONE_KEY = (
    "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
)
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
SENDER_PRIVATE = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
BODY = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6Tlz"
    "AC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
)
FCM = "https://fcm.googleapis.com/fcm/send/abc:APA91_x-y"
APPLE = "https://web.push.apple.com/QOZ_x-1"


class FakeKey:
    def public(self) -> str:
        return "public-one"

    def authorization(self, audience: str, now: float) -> str:
        return f"vapid for {audience}"


class Service:
    """The push services: what they were sent, and what they answer."""

    def __init__(self) -> None:
        self.sent: list[tuple] = []
        self.answer: tuple[int, str | None] | Exception = (201, None)

    def __call__(self, host, path, headers, body):
        self.sent.append((host, path, headers, body))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def service(rig, monkeypatch) -> Service:
    monkeypatch.setattr(push_sender, "encrypt", lambda message, _key, _auth: b"sealed:" + message)
    rig.gateway.push_key = FakeKey()
    rig.phone = rig.new_phone()
    rig.sync = rig.client(rig.gateway.sync_app(), headers=rig.auth())
    rig.pair()
    return Service()


def subscription(endpoint: object = FCM, **keys) -> dict:
    return {"endpoint": endpoint, "keys": {"p256dh": PHONE_KEY, "auth": AUTH, **keys}}


def put(rig, body: dict | None = None):
    return rig.phone.put("/api/push/subscription", json=body or subscription())


def test_a_phone_turns_notifications_on_replaces_and_off(rig, service) -> None:
    state = rig.phone.get("/api/push").json()
    assert state == {
        "available": True,
        "public_key": "public-one",
        "subscribed": False,
        "allowed": True,
    }

    assert put(rig, {**subscription(), "expirationTime": None}).json() == {"state": "stored"}
    assert put(rig).json() == {"state": "unchanged"}
    assert rig.phone.get("/api/push").json()["subscribed"] is True
    assert put(rig, subscription(APPLE)).json() == {"state": "replaced"}
    assert rig.gateway.push_sender(service).send("needs_you") == {"sent": 1}
    assert [entry[0] for entry in service.sent] == ["web.push.apple.com"]

    assert rig.phone.delete("/api/push/subscription").json() == {"state": "removed"}
    assert rig.gateway.push_sender(service).send("run_finished") == {}


def test_only_a_signed_in_phone_may_ask(rig, service) -> None:
    stranger = rig.new_phone()
    assert stranger.get("/api/push").status_code == 401
    assert stranger.put("/api/push/subscription", json=subscription()).status_code == 401
    assert stranger.delete("/api/push/subscription").status_code == 401
    assert rig.sync.get("/api/push").status_code == 404


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://evil.example/x",
        "https://fcm.googleapis.com.evil.example/x",
        "https://evil.example/fcm.googleapis.com/x",
        "https://xfcm.googleapis.com/x",
        "http://fcm.googleapis.com/x",
        "https://fcm.googleapis.com:8443/x",
        "https://fcm.googleapis.com:443/x",
        "https://fcm.googleapis.com@10.0.0.1/x",
        "https://user:pw@fcm.googleapis.com/x",
        "https://127.0.0.1/x",
        "https://192.168.1.10/x",
        "https://[::1]/x",
        "https://2130706433/x",
        "https://localhost/x",
        "https://FCM.googleapis.com/x",
        "https://fcm.googleapis.com./x",
        "https://fcm.googleapis.com",
        "https://fcm.googleapis.com/x?next=1",
        "https://fcm.googleapis.com/x#y",
        "https://fcm.googleapis.com/x\r\nHost: evil.example",
        "https://fcm.googleapis.com/x\n",
        "https://fcm.googleapis.com\\@evil.example/x",
        "//fcm.googleapis.com/x",
        "file:///etc/passwd",
        "https://fcm.googleapis.com/" + "x" * 1001,
        "",
        None,
        7,
        ["https://fcm.googleapis.com/x"],
    ],
    ids=range(29),
)
def test_an_endpoint_anywhere_else_is_refused(rig, service, endpoint) -> None:
    answer = put(rig, subscription(endpoint))
    assert (answer.status_code, answer.json()) == (422, {"error": "invalid_subscription"})
    assert rig.gateway.pushes.subscriptions() == []


@pytest.mark.parametrize(
    "body",
    [
        {"endpoint": FCM},
        {"endpoint": FCM, "keys": []},
        {"endpoint": FCM, "keys": {"p256dh": PHONE_KEY}},
        {**subscription(), "device_id": "another"},
        subscription(p256dh=b64(unb64(PHONE_KEY)[:-1] + b"x")),  # not on the curve
        subscription(p256dh=PHONE_KEY + "="),
        subscription(auth="AAAA"),
        subscription(auth=5),
        subscription(auth="\u00e9" * 22),
    ],
    ids=range(9),
)
def test_malformed_keys_are_refused(rig, service, body) -> None:
    assert put(rig, body).status_code == 422
    assert rig.gateway.pushes.subscriptions() == []


def test_the_endpoint_is_checked_again_when_sent(rig, service) -> None:
    put(rig)
    with rig.gateway.pushes._write() as db:
        db.execute("UPDATE subscription SET endpoint = 'https://10.0.0.1/x'")
    assert rig.gateway.push_sender(service).send("needs_you") == {"failed": 1}
    assert service.sent == []


def test_a_push_is_a_fixed_code_and_nothing_else(rig, service) -> None:
    put(rig)
    sender = rig.gateway.push_sender(service)
    sender.send("job_trouble")
    host, path, headers, body = service.sent[0]
    assert (host, path) == ("fcm.googleapis.com", "/fcm/send/abc:APA91_x-y")
    assert body == b"sealed:3"
    assert headers["Authorization"] == "vapid for https://fcm.googleapis.com"
    assert (
        "Topic" not in headers
    )  # it is not encrypted, and would tell the push service what happened
    with pytest.raises(KeyError):
        sender.send("a picture's name")
    assert all(len(code) == 1 for code in CODES.values())
    assert len(set(CODES.values())) == len(CODES)


@pytest.mark.parametrize("status", [404, 410])
def test_a_dead_subscription_is_removed(rig, service, status) -> None:
    put(rig)
    service.answer = (status, None)
    assert rig.gateway.push_sender(service).send("needs_you") == {"removed": 1}
    assert rig.gateway.pushes.subscriptions() == []


def test_a_new_subscription_survives_the_old_ones_end(rig, service) -> None:
    put(rig)
    device = rig.gateway.pushes.subscriptions()[0][0].device_id
    put(rig, subscription(APPLE))
    assert rig.gateway.pushes.remove(device, FCM) is False
    assert len(rig.gateway.pushes.subscriptions()) == 1


@pytest.mark.parametrize(
    "answer", [(302, None), (400, None), (403, None), OSError("x"), TimeoutError()], ids=range(5)
)
def test_other_failures_keep_the_subscription_and_are_not_repeated(rig, service, answer) -> None:
    put(rig)
    service.answer = answer
    assert rig.gateway.push_sender(service).send("needs_you") == {"failed": 1}
    assert len(service.sent) == 1
    assert len(rig.gateway.pushes.subscriptions()) == 1


def test_a_busy_push_service_is_left_alone(rig, service, clock) -> None:
    put(rig)
    sender = rig.gateway.push_sender(service)
    service.answer = (429, "600")
    assert sender.send("needs_you") == {"failed": 1}
    service.answer = (201, None)
    clock.advance(seconds=599)
    assert sender.send("run_finished") == {"limited": 1}
    clock.advance(seconds=2)
    assert sender.send("run_finished") == {"sent": 1}


def test_sends_are_limited(rig, service, clock) -> None:
    put(rig)
    sender = rig.gateway.push_sender(service)
    assert sender.send("needs_you") == {"sent": 1}
    assert sender.send("needs_you") == {"limited": 1}
    for _ in range(push_store.SENDS_AN_HOUR - 1):
        clock.advance(minutes=2)
        assert sender.send("needs_you") == {"sent": 1}
    clock.advance(minutes=2)
    assert sender.send("pc_offline") == {"limited": 1}
    clock.advance(hours=1)
    assert sender.send("pc_offline") == {"sent": 1}


def test_changes_are_limited(rig, service, clock) -> None:
    for number in range(push_store.CHANGES_AN_HOUR):
        assert put(rig, subscription(f"{FCM}{number}")).status_code == 200
    assert put(rig).status_code == 429
    clock.advance(hours=2)
    assert put(rig).status_code == 200


def test_a_revoked_phone_is_told_nothing_more(rig, service) -> None:
    put(rig)
    device = rig.gateway.pushes.subscriptions()[0][0].device_id
    rig.gateway.store.revoke_device(device)
    assert rig.gateway.push_sender(service).send("needs_you") == {"removed": 1}
    assert service.sent == []


def test_a_browser_paired_again_is_told_once(rig, service) -> None:
    put(rig)
    rig.phone = rig.new_phone()
    rig.pair(code="Q7QF2M9D")
    assert put(rig).json() == {"state": "stored"}
    assert rig.gateway.push_sender(service).send("needs_you") == {"sent": 1}


def test_a_new_key_ends_old_subscriptions(rig, service) -> None:
    put(rig)
    rig.gateway.push_key.public = lambda: "public-two"
    assert rig.phone.get("/api/push").json()["subscribed"] is False
    assert rig.gateway.push_sender(service).send("needs_you") == {"removed": 1}


def test_without_the_package_push_is_unavailable_and_the_rest_works(rig, service) -> None:
    def missing() -> str:
        raise PushUnavailable("no package")

    put(rig)
    rig.gateway.push_key.public = missing
    state = rig.phone.get("/api/push").json()
    assert state == {
        "available": False,
        "public_key": None,
        "subscribed": False,
        "allowed": True,
    }
    assert put(rig).status_code == 503
    assert rig.gateway.push_sender(service).send("needs_you") == {"unavailable": 1}
    assert len(rig.gateway.pushes.subscriptions()) == 1


def test_logs_name_no_endpoint_or_key(rig, service, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    put(rig)
    service.answer = OSError(FCM)
    rig.gateway.push_sender(service).send("needs_you")
    assert "a push was not sent" in caplog.text
    for secret in ("abc:APA91", PHONE_KEY, AUTH):
        assert secret not in caplog.text
        assert secret not in repr(rig.gateway.pushes.subscriptions())


@pytest.mark.parametrize(
    "address", ["10.0.0.1", "192.168.1.5", "127.0.0.1", "169.254.1.1", "100.64.0.1"]
)
def test_a_host_that_resolves_inside_is_refused(monkeypatch, address) -> None:
    def resolve(*_args):
        return [(2, 1, 6, "", ("142.250.1.1", 443)), (2, 1, 6, "", (address, 443))]

    monkeypatch.setattr(push_sender.socket, "getaddrinfo", resolve)
    connected: list = []
    monkeypatch.setattr(push_sender.socket, "create_connection", lambda *a: connected.append(a))
    with pytest.raises(OSError, match="public"):
        push_sender.post("fcm.googleapis.com", "/x", {}, b"")
    assert connected == []


def test_the_connection_goes_to_the_checked_address(monkeypatch) -> None:
    monkeypatch.setattr(
        push_sender.socket, "getaddrinfo", lambda *_a: [(2, 1, 6, "", ("142.250.1.1", 443))]
    )
    asked: list = []

    def connect(address, timeout):
        asked.append((address, timeout))
        raise ConnectionRefusedError

    monkeypatch.setattr(push_sender.socket, "create_connection", connect)
    with pytest.raises(ConnectionRefusedError):
        push_sender.post("fcm.googleapis.com", "/x", {}, b"")
    assert asked == [(("142.250.1.1", 443), push_sender.TIMEOUT_S)]
    assert public_addresses("fcm.googleapis.com") == ["142.250.1.1"]


def test_the_curve_check() -> None:
    assert is_public_point(unb64(PHONE_KEY))
    assert is_public_point(unb64(BODY)[21:86])
    assert not is_public_point(b"\x04" + bytes(64))
    assert not is_public_point(b"\x02" + unb64(PHONE_KEY)[1:])


def test_a_damaged_or_open_key_file_is_refused(tmp_path) -> None:
    path = tmp_path / "key"
    path.write_text("short", encoding="ascii")
    path.chmod(0o600)
    with pytest.raises(PushUnavailable):
        push_crypto._read(path)
    if os.name == "posix":
        path.write_text(b64(bytes(31) + b"\x01"), encoding="ascii")
        path.chmod(0o640)
        with pytest.raises(PushUnavailable):
            push_crypto._read(path)


def test_a_key_file_is_never_replaced(tmp_path) -> None:
    path = tmp_path / "data" / "key"
    push_crypto._write_new(path, "first")
    push_crypto._write_new(path, "second")
    assert path.read_text() == "first"
    assert [entry.name for entry in path.parent.iterdir()] == ["key"]
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


# --- with the real package (hosted CI and the gateway) ----------------------------------------------------------


def test_the_encryption_matches_the_rfc() -> None:
    ec = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ec")
    sender = ec.derive_private_key(int.from_bytes(unb64(SENDER_PRIVATE), "big"), ec.SECP256R1())
    text = b"When I grow up, I want to be a watermelon"
    sealed = encrypt(text, unb64(PHONE_KEY), unb64(AUTH), _salt=unb64(SALT), _sender=sender)
    assert b64(sealed) == BODY


def test_the_key_is_made_once_and_signs_for_the_push_service(tmp_path) -> None:
    ec = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ec")
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    key = VapidKey(tmp_path / "key")
    public = key.public()
    assert VapidKey(tmp_path / "key").public() == public
    scheme, token, sent_key = key.authorization("https://web.push.apple.com", 1000).split(" ")
    assert (scheme, sent_key) == ("vapid", f"k={public}")
    signed, _dot, signature = token.removeprefix("t=").removesuffix(",").rpartition(".")
    claims = json.loads(base64.urlsafe_b64decode(signed.split(".")[1] + "=="))
    assert claims["aud"] == "https://web.push.apple.com" and claims["exp"] == 1000 + 6 * 3600
    raw = unb64(signature)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    point = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(public))
    point.verify(der, signed.encode(), ec.ECDSA(hashes.SHA256()))
    secret = (tmp_path / "key").read_text()
    assert secret not in repr(key) and secret not in token


# -- the PC's side: how many phones, and one switch for all of them ---------------------------------------------------


def switch(rig, allowed: object) -> object:
    return rig.sync.post(
        "/sync/v1/push",
        json={"schema_version": SCHEMA_VERSION, "type": "push_switch", "allowed": allowed},
    )


def pc_view(rig) -> tuple[int, bool]:
    body = rig.sync.get("/sync/v1/push").json()
    rig.gateway.contract.validate("push_state", body)
    return body["phones"], body["allowed"]


def test_the_pc_turns_notifications_off_for_all_phones_and_on_again(rig, service) -> None:
    assert "push_switch" in FEATURES
    assert pc_view(rig) == (0, True)
    put(rig)
    assert pc_view(rig) == (1, True)
    sender = rig.gateway.push_sender(service)

    assert switch(rig, False).json()["allowed"] is False
    assert pc_view(rig) == (1, False)
    assert sender.send("needs_you") == {} and service.sent == []
    state = rig.phone.get("/api/push").json()
    assert (state["subscribed"], state["allowed"]) == (True, False)
    # It is kept in the file, not in the process.
    assert push_store.PushStore(rig.gateway.pushes.database, rig.clock).allowed() is False

    assert switch(rig, True).json()["allowed"] is True
    assert sender.send("needs_you") == {"sent": 1}  # the phone did not have to ask again


def test_the_pc_counts_only_phones_a_push_would_reach(rig, service) -> None:
    put(rig)
    rig.gateway.push_key.public = lambda: "public-two"  # made with another key: never delivered
    assert pc_view(rig) == (0, True)
    put(rig)
    assert pc_view(rig) == (1, True)
    device = rig.gateway.pushes.subscriptions()[0][0].device_id
    rig.gateway.store.revoke_device(device)
    assert pc_view(rig) == (0, True)


def test_the_switch_takes_only_its_own_payload_and_only_from_the_pc(rig, service) -> None:
    assert switch(rig, "no").status_code == 422
    assert rig.phone.post("/sync/v1/push", json={}).status_code in (401, 403, 404, 405)
    assert rig.phone.get("/sync/v1/push").status_code in (401, 403, 404, 405)
    assert pc_view(rig) == (0, True)
