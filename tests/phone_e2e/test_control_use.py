"""CONTROL-USE-COUNT in a real browser: a tap is counted by its hook name and sent when the page is put away."""

from __future__ import annotations

from tests.phone_e2e.harness import hook, pair, wait_for

#: The page says it is hidden, as when the phone is put away.
PUT_AWAY = """() => {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
  document.dispatchEvent(new Event("visibilitychange"));
}"""


def counted(gateway) -> list[tuple[str, int]]:
    response = gateway.sync.get("/sync/v1/control-use")
    assert response.status_code == 200, response.text
    return [(one["name"], one["count"]) for one in response.json()["counts"]]


def test_taps_are_counted_by_name_and_sent_when_the_page_is_put_away(phone, gateway) -> None:
    pair(phone, gateway)
    hook(phone, "tabs.queue").click()
    hook(phone, "tabs.queue").click()

    phone.evaluate(PUT_AWAY)

    found = wait_for(lambda: counted(gateway), what="the counts", page=phone)
    assert ("tabs.queue", 2) in found
