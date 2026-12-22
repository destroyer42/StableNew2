"""ANALYTICS-2: the PC's Analytics page on the phone, from made-up figures (kept in step by the app's own test)."""

import hashlib
import json
from pathlib import Path

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair

SECTIONS = json.loads(
    Path(__file__).with_name("analytics_sections.json").read_text(encoding="utf-8")
)


def publish(gateway) -> None:
    for section in SECTIONS:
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


def test_no_row_without_the_pcs_page(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    phone.evaluate("location.hash = '#/more'")
    expect(hook(phone, "rating.to-rate")).to_be_visible()
    expect(hook(phone, "analytics.row")).to_be_hidden()


def test_no_row_on_a_phone_that_only_reviews(phone, gateway) -> None:
    publish(gateway)
    asked = []
    phone.on(
        "request",
        lambda request: asked.append(request.url) if "/catalog/analytics" in request.url else None,
    )
    pair(phone, gateway)
    phone.evaluate("location.hash = '#/more'")
    expect(hook(phone, "rating.to-rate")).to_be_visible()
    expect(hook(phone, "analytics.row")).to_be_hidden()
    assert not asked


def test_the_page_reads_when_opened_and_stays_offline(phone, gateway) -> None:
    publish(gateway)
    asked = []
    phone.on(
        "request",
        lambda request: asked.append(request.url) if "/catalog/analytics/" in request.url else None,
    )
    pair(phone, gateway, scopes=("review", "queue"))
    phone.evaluate("location.hash = '#/more'")
    expect(hook(phone, "analytics.row")).to_be_visible()
    assert not asked
    hook(phone, "analytics.row").click()
    expect(hook(phone, "analytics.overview")).to_contain_text("2 models, 50 timing rows")
    assert asked

    phone.get_by_role("button", name="Image", exact=True).click()
    expect(hook(phone, "analytics.bar")).to_have_count(40)
    expect(hook(phone, "analytics.bar").first).to_contain_text("stage 49")
    expect(hook(phone, "analytics.missing")).to_have_text("Not measured here: Model Two")
    hook(phone, "analytics.warm").select_option("warm")
    expect(hook(phone, "analytics.bar")).to_have_count(1)

    phone.get_by_role("button", name="Things to test", exact=True).click()
    expect(hook(phone, "analytics.tests.row").first).to_contain_text("Trick 2")
    hook(phone, "analytics.tests.sort").select_option("cost_rank")
    hook(phone, "analytics.tests.way").click()
    expect(hook(phone, "analytics.tests.row").first).to_contain_text("Trick 0")

    phone.get_by_role("button", name="Feature matrix", exact=True).click()
    hook(phone, "analytics.cell").click()
    expect(hook(phone, "analytics.cell-detail")).to_contain_text("Evidence: a test")
    assert phone.evaluate("document.documentElement.scrollWidth <= innerWidth")

    phone.context.set_offline(True)
    phone.evaluate("location.hash = '#/more'")
    phone.evaluate("location.hash = '#/analytics'")
    expect(hook(phone, "analytics.kept")).to_be_visible()
    expect(hook(phone, "analytics.status")).to_contain_text("2026-01-02T03:04:05Z")
