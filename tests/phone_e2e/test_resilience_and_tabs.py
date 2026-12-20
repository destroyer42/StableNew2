"""What the phone does when the gateway refuses, cannot be reached or loses a reply; the To rate tab; Update the PC."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import decisions, hook, pair, ready, release_held, wait_for
from tests.review_gateway_service.rating_samples import choice_task

HEAD = "1" * 40
MAIN = "2" * 40


def test_a_decision_the_gateway_will_not_take_is_kept_as_not_saved(phone, gateway) -> None:
    item = gateway.publish("one")
    pair(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    assert (
        gateway.store.withdraw([item["library_id"]]) == 1
    )  # gone from the gateway after the page loaded it
    phone.get_by_role("button", name="Keep", exact=True).click()
    release_held(phone)

    lost = phone.locator('[data-hook="core.status-chip"]')
    expect(lost).to_have_text("Needs you (1)")
    lost.click()
    expect(hook(phone, "queue.section-needs")).to_have_text("Needs you (1)")
    assert phone.evaluate("location.hash") == "#/queue"  # PHONE-UX-14C: no screen of its own
    expect(phone.get_by_role("heading", name="Needs you: Keep")).to_be_visible()
    expect(phone.get_by_role("button", name="Try again")).to_be_visible()
    assert decisions(gateway.outbox()) == []

    hook(phone, "core.dismiss").click()
    expect(hook(phone, "queue.section-needs")).to_have_count(0)
    expect(lost).to_be_hidden()


def test_a_decision_made_while_the_gateway_is_unreachable_is_sent_once_when_it_is_back(
    phone, gateway
) -> None:
    gateway.publish("one")
    pair(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    phone.context.route("**/api/decisions", lambda route: route.abort("internetdisconnected"))
    phone.get_by_role("button", name="Keep", exact=True).click()
    release_held(phone)
    expect(phone.locator('[data-hook="core.status-chip"]')).to_have_text("Saved on this phone (1)")
    assert decisions(gateway.outbox()) == []

    phone.context.unroute("**/api/decisions")
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    expect(phone.locator('[data-hook="core.status-chip"]')).to_be_hidden()
    sent = wait_for(lambda: decisions(gateway.outbox()), what="the decision")
    assert len(sent) == 1


def test_a_lost_reply_is_resent_with_the_same_key_and_recorded_once(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    keys: list[str] = []

    def reply_lost(route) -> None:
        # Only the first send loses its reply; a resend goes to the gateway untouched. The key is recorded once the
        # route is finished, so the test never unroutes while this handler still owns it (Playwright would then
        # continue the route itself and the abort below would find it already handled).
        if keys:
            route.fallback()
            return
        key = route.request.post_data_json["idempotency_key"]
        route.fetch()  # the gateway records it...
        route.abort("connectionreset")  # ...and the phone never hears back
        keys.append(key)

    phone.context.route("**/api/decisions", reply_lost)
    phone.get_by_role("button", name="Keep", exact=True).click()
    release_held(phone)
    wait_for(lambda: keys, what="the first send to finish", page=phone)
    phone.context.unroute("**/api/decisions")
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    expect(phone.locator('[data-hook="core.status-chip"]')).to_be_hidden()

    (record,) = decisions(gateway.outbox())
    assert record["idempotency_key"] == keys[0], (
        "the resend reuses the key, so the gateway keeps one record"
    )


def test_the_to_rate_tab_saves_an_answer_and_submits(phone, gateway) -> None:
    gateway.rating_task(choice_task())
    pair(phone, gateway)
    phone.get_by_role("button", name="To rate").click()
    phone.get_by_role("heading", name="Which step count next?").click()
    phone.locator("button[data-value='hy12']").click()
    submit = phone.locator("#rt-submit")
    expect(submit).to_have_text("Submit ratings")
    submit.click()
    hook(phone, "rating.submit-confirm").click()
    expect(phone.locator("#toast")).to_contain_text("Submitted")

    (submission,) = wait_for(gateway.rating_submissions, what="the submission")
    assert submission["task_id"] == "demo-choice"
    answers = submission["answers"]
    assert [answer["values"] for answer in answers] == [{"pick": "hy12"}]


def test_the_update_screen_shows_when_the_pc_last_reported(phone, gateway) -> None:
    gateway.pc_status(HEAD, MAIN)
    pair(phone, gateway, scopes=("review", "queue", "admin"))
    hook(phone, "tabs.more").click()
    hook(phone, "status.update-pc").click()
    report = phone.locator(".run.pc")
    expect(report).to_contain_text("PC last reported")
    expect(report).to_contain_text(f"Running main at {HEAD[:10]}")
    expect(report).to_contain_text(f"origin/main is {MAIN[:10]} (3 new commits)")
    assert "NaN" not in report.inner_text(), "both times are real durations"


CHIP = '[data-hook="core.status-chip"]'
ENTRY = {"library_id": "lib", "sha256": "a" * 64, "verdict": "keep", "favorite": False, "tags": []}


def seed(phone, unsent: int, rejected: int) -> None:
    """Put entries in the phone's two lists, as another tab would, and let the page notice."""
    entries = lambda name, n: [{**ENTRY, "idempotency_key": f"{name}-{i}"} for i in range(n)]  # noqa: E731
    phone.evaluate(
        "([u, r]) => { localStorage.setItem('rg.unsent', JSON.stringify(u));"
        " localStorage.setItem('rg.rejected', JSON.stringify(r));"
        " window.dispatchEvent(new Event('storage')); }",
        [entries("u", unsent), entries("r", rejected)],
    )


def test_the_header_chip_names_the_most_pressing_state_and_opens_its_section(
    phone, gateway
) -> None:
    """PHONE-UX-14A: one chip replaces the unsent and rejected badges; the most pressing state wins."""
    pair(phone, gateway)
    phone.context.route("**/api/decisions", lambda route: route.abort("internetdisconnected"))
    chip = phone.locator(CHIP)
    expect(chip).to_be_hidden()
    assert phone.locator("#unsent, #rejected, #waiting").count() == 0

    seed(phone, unsent=2, rejected=1)  # needs you wins over what is saved
    expect(chip).to_have_text("Needs you (1)")
    chip.click()
    expect(hook(phone, "queue.section-needs")).to_be_in_viewport()
    assert phone.evaluate("location.hash") == "#/queue"

    seed(phone, unsent=2, rejected=0)
    expect(chip).to_have_text("Saved on this phone (2)")
    chip.click()
    expect(hook(phone, "queue.section-phone")).to_be_in_viewport()
    expect(hook(phone, "queue.decisions-saved")).to_contain_text("2 decisions")
    assert phone.evaluate("location.hash") == "#/queue"

    seed(phone, unsent=0, rejected=0)  # all done: nothing in the header
    expect(chip).to_be_hidden()
    expect(phone.locator('[data-hook="core.pc-line"]')).to_have_count(1)  # the PC line stays
