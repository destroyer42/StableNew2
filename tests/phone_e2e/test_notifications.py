"""PHONE-NOTIFY in a real browser: the switch "Notifications on this phone", with a fake push service.

The browser's own part (its permission and its subscription) is a stand-in kept in the page's storage, because a test
browser has no push service. The gateway, the page and the service worker are the real ones; nothing is ever sent."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import CONTROLLED, hook, label, pair, wait_for
from tests.review_gateway_service.conftest import GATEWAY_ROOT
from tests.review_gateway_service.test_push import AUTH, PHONE_KEY

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
OTHER_KEY = (
    "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8"
)

#: ``fake.push`` in the page's storage: {permission, answer, sub, log}. ``sub`` is the key a subscription was made with.
FAKE = """
(() => {
  const KEY = "fake.push";
  const read = () => ({ permission: "default", answer: "granted", sub: null, log: [], ...JSON.parse(localStorage.getItem(KEY) || "{}") });
  const write = (change) => localStorage.setItem(KEY, JSON.stringify({ ...read(), ...change }));
  const log = (what) => write({ log: [...read().log, what] });
  const text = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
  const bytes = (key) => Uint8Array.from(atob(key.replaceAll("-", "+").replaceAll("_", "/")), (c) => c.charCodeAt(0)).buffer;
  const subscription = (key) => ({
    options: { applicationServerKey: bytes(key) },
    toJSON: () => ({ endpoint: "https://fcm.googleapis.com/fcm/send/fake", expirationTime: null, keys: PHONE_KEYS }),
    unsubscribe: async () => (log("unsubscribe"), write({ sub: null }), true),
  });
  Object.defineProperty(Notification, "permission", { get: () => read().permission });
  Notification.requestPermission = async () => {
    log(`ask:${navigator.userActivation.isActive}`);
    write({ permission: read().answer });
    return read().permission;
  };
  PushManager.prototype.getSubscription = async () => (read().sub ? subscription(read().sub) : null);
  PushManager.prototype.subscribe = async ({ applicationServerKey, userVisibleOnly }) => {
    if (!userVisibleOnly || read().permission !== "granted") throw new Error("not allowed");
    log("subscribe");
    write({ sub: text(applicationServerKey) });
    return subscription(read().sub);
  };
})();
""".replace("PHONE_KEYS", json.dumps({"p256dh": PHONE_KEY, "auth": AUTH}))


@pytest.fixture
def ready_phone(phone, gateway):
    """A paired phone with the stand-in browser part; the gateway's key needs no cryptography package."""

    gateway.gateway.push_key.public = lambda: PHONE_KEY
    phone.context.add_init_script(FAKE)
    pair(phone, gateway)
    return phone


def fake(phone) -> dict:
    return json.loads(phone.evaluate("localStorage.getItem('fake.push') || '{}'"))


def change_fake(phone, **change) -> None:
    phone.evaluate(
        "(change) => localStorage.setItem('fake.push', JSON.stringify("
        "{ ...JSON.parse(localStorage.getItem('fake.push') || '{}'), ...change }))",
        change,
    )


def held(gateway) -> list[str]:
    """The key each subscription at the gateway was made with."""

    return [vapid for _one, vapid in gateway.gateway.pushes.subscriptions()]


def settings(phone) -> None:
    phone.evaluate("location.hash = '#/'")
    phone.evaluate("location.hash = '#/settings'")
    expect(hook(phone, "settings.text")).to_be_visible()


def choice(phone, id: str):
    return hook(phone, "settings.notify-switch").locator(f"[data-segment='{id}']")


def is_on(phone, on: bool) -> None:
    expect(choice(phone, "on")).to_have_attribute("aria-pressed", str(on).lower())
    expect(choice(phone, "off")).to_have_attribute("aria-pressed", str(not on).lower())
    expect(choice(phone, "on")).to_be_enabled()


def only_says(phone, key: str) -> None:
    expect(hook(phone, "settings.notify")).to_contain_text(label(f"settings.{key}"))
    expect(hook(phone, "settings.notify-switch")).to_have_count(0)


def turn_on(phone) -> None:
    settings(phone)
    is_on(phone, False)
    choice(phone, "on").click()
    is_on(phone, True)


def test_on_and_off_ask_only_on_a_tap_and_reach_the_gateway(ready_phone, gateway) -> None:
    phone = ready_phone
    settings(phone)
    is_on(phone, False)
    assert fake(phone).get("log", []) == [] and held(gateway) == []  # opening it asks nothing

    choice(phone, "on").click()
    is_on(phone, True)
    assert fake(phone)["log"] == ["ask:true", "subscribe"]
    assert held(gateway) == [PHONE_KEY]

    choice(phone, "off").click()
    is_on(phone, False)
    assert fake(phone)["log"][-1] == "unsubscribe" and fake(phone)["sub"] is None
    assert held(gateway) == []

    phone.reload()
    settings(phone)
    is_on(phone, False)
    assert held(gateway) == [] and fake(phone)["log"].count("subscribe") == 1  # off stays off


def test_refusing_the_browsers_question_is_said_and_nothing_is_stored(ready_phone, gateway) -> None:
    change_fake(ready_phone, answer="denied")
    settings(ready_phone)
    choice(ready_phone, "on").click()
    only_says(ready_phone, "notify_blocked")
    assert held(gateway) == []


def test_a_start_sends_the_subscription_again_and_restores_a_dropped_one(
    ready_phone, gateway
) -> None:
    phone = ready_phone
    turn_on(phone)
    with gateway.gateway.pushes._write() as db:
        db.execute("DELETE FROM subscription")  # a gateway restored from before it
    phone.reload()
    wait_for(lambda: held(gateway) == [PHONE_KEY])
    assert fake(phone)["log"].count("subscribe") == 1  # the same one

    change_fake(phone, sub=None)  # as Reload does when it takes the worker away
    phone.reload()
    wait_for(lambda: fake(phone)["log"].count("subscribe") == 2)
    settings(phone)
    is_on(phone, True)
    assert fake(phone)["log"].count("ask:true") == 1  # a start never asks


def test_after_a_new_key_the_old_subscription_goes_first(ready_phone, gateway) -> None:
    phone = ready_phone
    turn_on(phone)
    gateway.gateway.push_key.public = lambda: OTHER_KEY
    phone.reload()
    wait_for(lambda: held(gateway) == [OTHER_KEY])
    assert fake(phone)["log"][-2:] == ["unsubscribe", "subscribe"]
    assert fake(phone)["sub"] == OTHER_KEY


def test_a_gateway_that_refuses_leaves_it_off_and_says_so(ready_phone, gateway) -> None:
    phone = ready_phone
    settings(phone)
    phone.route("**/api/push/subscription", lambda route: route.fulfill(status=503, json={}))
    choice(phone, "on").click()
    expect(hook(phone, "settings.notify")).to_contain_text(label("settings.notify_failed"))
    is_on(phone, False)
    assert fake(phone)["sub"] is None and held(gateway) == []


def test_off_works_without_the_gateways_answer(ready_phone, gateway) -> None:
    phone = ready_phone
    turn_on(phone)
    phone.route("**/api/push/subscription", lambda route: route.abort())
    choice(phone, "off").click()
    is_on(phone, False)
    assert (
        fake(phone)["sub"] is None
    )  # its push service now refuses it, and the gateway then drops it


def test_the_pcs_switch_is_shown_and_keeps_this_phones_choice(ready_phone, gateway) -> None:
    turn_on(ready_phone)
    body = {
        "schema_version": "stablenew.review-gateway-sync.v1",
        "type": "push_switch",
        "allowed": False,
    }
    assert gateway.sync.post("/sync/v1/push", json=body).status_code == 200
    settings(ready_phone)
    is_on(ready_phone, True)
    expect(hook(ready_phone, "settings.notify")).to_contain_text(label("settings.notify_paused"))


@pytest.mark.parametrize(
    ("script", "says"),
    [
        ("delete window.PushManager", "notify_unsupported"),
        (
            "delete window.PushManager;"
            "Object.defineProperty(navigator, 'userAgent', { get: () => 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)' })",
            "notify_install",
        ),
    ],
    ids=["no push", "iPhone page"],
)
def test_a_browser_that_cannot_says_why(ready_phone, script, says) -> None:
    ready_phone.context.add_init_script(script)
    ready_phone.reload()
    settings(ready_phone)
    only_says(ready_phone, says)


def test_a_gateway_that_cannot_send_says_so(ready_phone, gateway) -> None:
    def missing() -> str:
        raise OSError("no key")

    gateway.gateway.push_key.public = missing
    settings(ready_phone)
    only_says(ready_phone, "notify_unavailable")


def test_an_older_gateway_shows_no_switch(ready_phone, gateway) -> None:
    gateway.deploy(STATIC, "c" * 40)  # the harness's deploy has no push routes
    with ready_phone.expect_response("**/api/push") as answer:
        settings(ready_phone)
    assert answer.value.status == 404
    expect(hook(ready_phone, "settings.device")).to_be_visible()
    expect(hook(ready_phone, "settings.notify")).to_be_empty()


def test_a_tap_on_a_notification_moves_the_open_app(ready_phone, gateway) -> None:
    phone = ready_phone
    phone.reload()
    phone.wait_for_function(CONTROLLED)
    [worker] = phone.context.service_workers
    phone.evaluate("window.stayed = true")
    worker.evaluate("openPushed('#/queue').catch(() => {})")  # focus needs a real tap
    expect(phone).to_have_url(f"{gateway.url}/#/queue")
    assert phone.evaluate("window.stayed") is True  # without loading again
