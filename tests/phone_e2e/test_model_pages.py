"""MODEL-PAGE on the phone in a real browser at 360 x 740: the list of models, one model's five questions, and the ways in
from Analytics and Learn. The records are made up; the app's own test keeps them in step with what the PC sends."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair
from tests.phone_e2e.sizes import SMALL, viewport
from tests.phone_e2e.test_analytics import publish as publish_analytics
from tests.phone_e2e.test_learned import card, learned_body, publish_learned
from tests.phone_e2e.test_learning_tests import body as learning_body
from tests.phone_e2e.test_learning_tests import no_sideways_scroll, publish_learning

SECTIONS = json.loads(
    Path(__file__).with_name("model_pages_sections.json").read_text(encoding="utf-8")
)
HEAD = next(section["body"] for section in SECTIONS if section["name"] == "model_pages")


def publish(gateway, sections: list[dict[str, Any]] = SECTIONS) -> None:
    for section in sections:
        canonical = json.dumps(section["body"], sort_keys=True, separators=(",", ":"))
        response = gateway.sync.put(
            f"/sync/v1/catalog-sections/{section['name']}",
            json={
                "schema_version": SCHEMA_VERSION,
                "type": "catalog_section",
                "revision": hashlib.sha256(canonical.encode()).hexdigest(),
                "published_at": gateway.clock.stamp(),
                "truncated": False,
                **section,
            },
        )
        assert response.status_code == 200, response.text


def head_only(gateway, state: str) -> None:
    mark = HEAD["copy"] if state == "ready" else ""  # as the PC sends it before its first reading
    body = {**HEAD, "copy": mark, "state": state, "pages": 0, "count": 0, "problems": []}
    publish(gateway, [{"name": "model_pages", "body": body}])


def paired(phone, gateway, address: str) -> None:
    phone.set_viewport_size(viewport(SMALL))
    pair(phone, gateway, scopes=("review", "queue"))
    phone.evaluate("(address) => { location.hash = address; }", address)


def open_analytics_models(phone) -> None:
    hook(phone, "analytics.section").nth(1).click()
    hook(phone, "analytics.models").locator("summary").first.click()


def row(phone, model: str):
    return phone.locator(f"[data-hook='models.row'][data-model='{model}']")


def names(phone) -> list[str]:
    return hook(phone, "models.row").locator("strong").all_inner_texts()


def test_the_list_opens_from_more_and_is_searched_and_sorted_by_keep_rate(phone, gateway) -> None:
    publish(gateway)
    paired(phone, gateway, "#/more")
    hook(phone, "models.open").click()

    expect(hook(phone, "models.row")).to_have_count(4)
    # few decisions after the well known ones, no decisions last, whichever way the rates run
    assert names(phone) == ["Delta", "Alpha One", "Gamma", "Beta"]
    rows = hook(phone, "models.row")
    expect(rows.nth(0)).to_contain_text("95% kept of 100")
    expect(rows.nth(2)).to_contain_text("Too few decisions (2)")
    expect(rows.nth(3)).to_contain_text("Not known")
    hook(phone, "models.sort").select_option("low")
    assert names(phone) == ["Alpha One", "Delta", "Gamma", "Beta"]
    no_sideways_scroll(phone)

    hook(phone, "models.find").fill("ALPHA")
    expect(rows).to_have_count(1)
    expect(hook(phone, "models.count")).to_have_text("1 of 4 models")
    hook(phone, "models.find").fill("zzz")
    expect(hook(phone, "models.none")).to_be_visible()
    hook(phone, "models.find").fill("")
    row(phone, "beta").click()
    expect(hook(phone, "models.block-1")).to_be_visible()


def test_a_page_answers_five_questions_in_order_and_shows_both_sides_of_a_clash(
    phone, gateway
) -> None:
    publish(gateway)
    paired(phone, gateway, "#/models")
    row(phone, "alpha one").click()

    expect(hook(phone, "core.title")).to_have_text("Alpha One")
    expect(phone.locator(".model-block h2")).to_have_text(
        [
            "1. Is it worth keeping?",
            "2. Best settings",
            "3. Speed and LoRA",
            "4. Why it fails, and is that fixed?",
            "5. What to test next",
        ]
    )
    expect(hook(phone, "models.keep_rate")).to_contain_text("40 of 50 kept (80%)")
    best = hook(phone, "models.best_settings")
    expect(best).to_have_attribute("data-state", "clash")
    expect(best.locator("[data-hook='models.clash']")).to_be_visible()
    sides = best.locator("[data-hook='models.fact']")
    expect(sides).to_have_count(2)
    expect(sides.nth(0)).to_contain_text("app rules for this model · a rule in the app")
    expect(sides.nth(1)).to_contain_text("saved recipe, user: Mine · 2026-03-04")
    expect(hook(phone, "models.failures")).to_contain_text("last time 2026-02-03")
    no_sideways_scroll(phone)
    small = phone.evaluate(
        "[...document.querySelectorAll('.model-fact p')].filter("
        "(p) => parseFloat(getComputedStyle(p).fontSize) < 14).length"
    )
    assert small == 0


def test_what_is_not_known_says_so_and_a_family_fact_says_it_is_one(phone, gateway) -> None:
    publish(gateway)
    paired(phone, gateway, "#/models")
    row(phone, "beta").click()

    for ask in ("keep_rate", "best_settings", "speed", "failures"):
        expect(hook(phone, f"models.{ask}")).to_have_attribute("data-state", "not known")
        expect(hook(phone, f"models.{ask}")).to_contain_text("Not known")
    lora = hook(phone, "models.lora")
    expect(lora.locator("[data-hook='models.scope']")).to_have_text(
        "About the model family, not this file"
    )


@pytest.mark.parametrize(
    ("state", "says"),
    [
        ("ready", "The PC has no picture models yet."),
        ("reading", "The PC is reading what it knows"),
        ("failed", "The PC could not read its model facts."),
    ],
)
def test_without_records_the_page_says_why(phone, gateway, state: str, says: str) -> None:
    head_only(gateway, state)
    paired(phone, gateway, "#/models")
    expect(hook(phone, "models.message")).to_contain_text(says)


def test_an_older_pc_app_has_no_row_and_a_link_says_it_needs_an_update(phone, gateway) -> None:
    publish_analytics(gateway)
    paired(phone, gateway, "#/more")
    expect(hook(phone, "analytics.row")).to_be_visible()
    expect(hook(phone, "models.open")).to_be_hidden()

    hook(phone, "analytics.row").click()
    open_analytics_models(phone)
    hook(phone, "analytics.model-page").first.click()
    expect(hook(phone, "models.message")).to_contain_text("The PC app needs an update")


def test_the_page_stays_readable_offline_and_says_it_is_a_copy(phone, gateway) -> None:
    publish(gateway)
    paired(phone, gateway, "#/models")
    expect(hook(phone, "models.row")).to_have_count(4)
    phone.context.set_offline(True)
    hook(phone, "models.row").first.click()
    expect(hook(phone, "models.block-1")).to_be_visible()
    expect(hook(phone, "models.kept")).to_contain_text("Last copy kept on this phone")


def test_the_next_test_opens_the_learned_card_of_this_model(phone, gateway) -> None:
    publish(gateway)
    gateway.publish("one")
    mine = card(2, "test_this")
    mine["test"] = {"model": "Juggernaut", "model_key": "juggernaut", "variable": "steps"}
    sections = copy.deepcopy(SECTIONS)
    for section in sections:
        for model in section["body"].get("models", []):
            if model["name"] == "Alpha One":
                model["key"] = "juggernaut"  # the model that made the phone's picture
    publish(gateway, sections)
    publish_learning(gateway, learning_body())
    publish_learned(gateway, learned_body([mine]))
    paired(phone, gateway, "#/models")
    row(phone, "alpha one").click()

    expect(hook(phone, "models.test")).to_have_text("Test it")
    hook(phone, "models.test").click()
    expect(phone).to_have_url(re.compile(f"#/learned/test/{mine['id']}$"))


def test_without_a_next_test_the_page_gives_the_reason(phone, gateway) -> None:
    publish(gateway)
    paired(phone, gateway, "#/models")
    row(phone, "alpha one").click()
    expect(hook(phone, "models.no-test")).to_have_text("The PC does not offer Learning tests now.")

    publish_learning(gateway, learning_body())
    phone.evaluate("location.hash = '#/models'")
    row(phone, "alpha one").click()
    expect(hook(phone, "models.no-test")).to_have_text(
        "The app keeps these fixed for this model: Steps, CFG. "
        "The PC suggests no test for this model now."
    )
    expect(hook(phone, "models.test")).to_have_count(0)


def test_the_page_lists_the_tests_the_pc_suggests(phone, gateway) -> None:
    sections = copy.deepcopy(SECTIONS)
    for section in sections:
        for model in section["body"].get("models", []):
            if model["name"] == "Alpha One":
                ready = {
                    "title": "Try fewer steps",
                    "purpose": "p",
                    "state": "Ready",
                    "ready": True,
                }
                blocked = {
                    "title": "Compare VAEs",
                    "purpose": "q",
                    "state": "Blocked",
                    "ready": False,
                    "why": "no second VAE",
                }
                model["next"] = {"status": "s", "cards": [ready, blocked]}
    publish(gateway, sections)
    paired(phone, gateway, "#/models")
    row(phone, "alpha one").click()

    cards = hook(phone, "models.next-test")
    expect(cards).to_have_count(2)
    expect(cards.first).to_contain_text("Try fewer steps")
    expect(cards.nth(1)).to_contain_text("no second VAE")


def test_the_page_opens_from_analytics_and_from_learn(phone, gateway) -> None:
    publish_analytics(gateway)
    publish(gateway)
    publish_learning(gateway, learning_body())
    about = card(2, "test_this")
    about["test"] = {"model": "Beta", "model_key": "beta", "variable": "steps"}
    publish_learned(gateway, learned_body([about]))
    paired(phone, gateway, "#/analytics")

    open_analytics_models(phone)
    links = hook(phone, "analytics.model-page")
    expect(links).to_have_count(2)
    links.first.click()  # catalogue entry m1, which the PC joins to Beta
    expect(hook(phone, "core.title")).to_have_text("Beta")

    phone.evaluate("location.hash = '#/analytics'")
    open_analytics_models(phone)
    links.nth(1).click()  # m2 fits no file here: say so and show the list
    expect(hook(phone, "models.message")).to_contain_text("No model file on the PC fits")
    expect(hook(phone, "models.row")).to_have_count(4)

    phone.evaluate("location.hash = '#/learned'")
    hook(phone, "learned.model").click()
    expect(hook(phone, "core.title")).to_have_text("Beta")

    phone.evaluate("location.hash = '#/create/tests'")
    hook(phone, "learn.models").click()
    expect(hook(phone, "models.row")).to_have_count(4)


def test_when_the_pc_has_no_test_the_page_gives_the_pcs_reason(phone, gateway) -> None:
    reason = (
        "This model's profile fixes its steps and CFG; only the seed and the prompt can change."
    )
    sections = copy.deepcopy(SECTIONS)
    for section in sections:
        for model in section["body"].get("models", []):
            if model["name"] == "Alpha One":
                nothing = {"title": "No test now", "state": "Not available now.", "ready": False}
                model["next"] = {"status": reason, "cards": [{**nothing, "purpose": "p"}]}
    publish(gateway, sections)
    publish_learning(gateway, learning_body())
    paired(phone, gateway, "#/models")
    row(phone, "alpha one").click()

    expect(hook(phone, "models.no-test")).to_have_text(reason)
    expect(hook(phone, "models.on-pc")).to_have_count(0)
