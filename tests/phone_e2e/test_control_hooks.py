"""PHONE-CONTROL P0b: the hooks that wait for P0a and P2-P8: catalog sections, control requests, result lines.

The gateway on this branch has no control routes or sections yet (P0a adds them), so those answers are stood in here
with the shapes P0a published for this package.
"""

from __future__ import annotations

import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import LOAD, RUN, WAITING, hook, open_action, pair, ready, wait_for
from tests.phone_e2e.test_rework_settings import FIX_FACE, publish_catalog

SECTION = "/api/catalog/settings"
JSON = {"content-type": "application/json"}
ITEM_SET = {
    "target": "fix_face",
    "action": "fix_face",
    "settings_version": 2,
    "settings": [{"key": "ad_denoise", "label": "Denoise from the section", "kind": "number"}],
}


def section(revision: str, sets: list[dict[str, Any]]) -> bytes:
    return json.dumps(
        {
            "schema_version": "stablenew.review-gateway-sync.v1",
            "type": "catalog_section",
            "name": "settings",
            "revision": revision * 64,
            "published_at": "2026-11-28T10:00:00Z",
            "truncated": False,
            "body": {"sets": sets},
            "received_at": "2026-11-28T10:00:01Z",
        }
    ).encode()


def watch_catalog(phone) -> None:
    phone.evaluate(
        f"""async () => {{ {LOAD}
        const {{ bus }} = await load("bus.js");
        window.heard = [];
        bus.on("catalog:changed", (name) => window.heard.push(name));
        window.catalog = await load("catalog.js");
    }}"""
    )


def refresh(phone) -> Any:
    return phone.evaluate("window.catalog.refreshSection('settings', 0)")


def asked(gateway, start: int = 0) -> list[str]:
    """The catalog and session reads that reached the gateway."""

    return [path for path in gateway.requests[start:] if "catalog" in path or "session" in path]


def settled(phone, gateway) -> None:
    """Wait for the reads the page makes on its own at start, so that a late one is not counted as the test's.

    The last of them is "refpack", asked behind the "packs" answer; then nothing new for half a second.
    """

    wait_for(
        lambda: "/api/catalog/refpack" in gateway.requests,
        what="the page's own start reads",
        page=phone,
    )
    seen = -1
    while seen != len(asked(gateway)):
        seen = len(asked(gateway))
        phone.wait_for_timeout(500)


def test_a_section_is_kept_on_the_phone_and_says_when_it_changes(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    watch_catalog(phone)
    assert phone.evaluate("window.catalog.section('settings')") is None
    gateway.answers[SECTION] = (200, JSON, section("a", [ITEM_SET]), 0)

    refresh(phone)
    refresh(phone)
    kept = phone.evaluate("window.catalog.section('settings')")
    assert kept["body"]["sets"] == [ITEM_SET]
    assert phone.evaluate("window.heard") == ["settings"], "an unchanged revision is not a change"

    gateway.answers[SECTION] = (200, JSON, section("b", []), 0)
    refresh(phone)
    assert phone.evaluate("window.heard") == ["settings", "settings"]
    gateway.answers[SECTION] = (404, JSON, b'{"error":"not_found"}', 0)  # an older PC or gateway
    refresh(phone)
    assert phone.evaluate("window.catalog.section('settings')") is None


def test_a_name_that_is_not_a_sections_asks_nothing(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    watch_catalog(phone)
    settled(phone, gateway)
    before = len(gateway.requests)

    for name in ("../session", "pack/../../session", "settings?x=1", "pack/XYZ"):
        phone.evaluate("(name) => window.catalog.refreshSection(name, 0)", name)
    phone.evaluate("(name) => window.catalog.refreshSection(name, 0)", "pack/0123456789abcdef/2")

    assert asked(gateway, before) == ["/api/catalog/pack/0123456789abcdef/2"]


def test_sections_go_when_the_gateway_no_longer_knows_the_phone(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    watch_catalog(phone)
    gateway.answers[SECTION] = (200, JSON, section("a", [ITEM_SET]), 0)
    refresh(phone)
    assert phone.evaluate("localStorage.getItem('rg.section.settings')")

    gateway.answers["/api/status"] = (401, JSON, b'{"error":"unauthorized"}', 0)
    phone.evaluate(
        f"""async () => {{ {LOAD}
        const {{ api }} = await load("api.js");
        await api("/api/status").catch(() => null);
    }}"""
    )
    assert phone.evaluate("localStorage.getItem('rg.section.settings')") is None


def test_the_offline_sheet_takes_the_settings_section_over_the_choice_catalog(
    phone, gateway
) -> None:
    gateway.publish("one")
    publish_catalog(gateway)
    gateway.answers[SECTION] = (200, JSON, section("a", [ITEM_SET]), 0)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(lambda: SECTION in gateway.requests, what="the section being read", page=phone)
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)

    open_action(phone, "Fix face")
    sheet = phone.locator(".sheet")
    expect(hook(sheet, "flow.later")).to_be_visible()
    sheet.locator("details.adjust > summary").click()
    expect(sheet.get_by_label("Denoise from the section")).to_be_visible()
    expect(sheet.get_by_label("Sampler")).to_have_count(0)  # the catalog's list is not used
    assert FIX_FACE["settings"][0]["label"] == "Denoise"


# --- control requests -----------------------------------------------------------------------------------------------

CONTROL = {
    "control": "run_pack",
    "target": {"pack": "0" * 16, "digest": "f" * 64},
    "params": {"step": "queue", "rows": [1]},
    "idempotency_key": "c" * 32,
}


def save(phone, entry: dict[str, Any]) -> None:
    phone.evaluate(
        f"""async (entry) => {{ {LOAD}
        const {{ QUEUE_KEY, changeList, flush }} = await load("outbox.js");
        changeList(QUEUE_KEY, (list) => [...list, entry]);
        await flush();
    }}""",
        entry,
    )


def test_a_saved_control_request_goes_to_its_own_route(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    sent: list[dict[str, Any]] = []

    def answer(route) -> None:
        sent.append(route.request.post_data_json)
        route.fulfill(status=200, json={"record_id": "r1", "state": "pending"})

    phone.route("**/api/controls", answer)
    save(phone, CONTROL)

    assert sent == [CONTROL]
    assert phone.evaluate(WAITING, "rg.unsent") == []
    expect(phone.locator('[data-hook="core.status-chip"]')).to_be_hidden()


def test_a_control_the_gateway_will_not_take_is_listed_without_a_picture(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    phone.route(
        "**/api/controls", lambda route: route.fulfill(status=422, json={"error": "invalid_record"})
    )

    save(phone, CONTROL)
    expect(phone.locator("#toast")).to_have_text("Needs you: a request")
    phone.locator('[data-hook="core.status-chip"]').click()
    row = phone.locator("#view .run")
    expect(row.get_by_role("heading")).to_have_text("Needs you: Run pack")
    expect(row.locator("img")).to_have_count(0)


def test_the_waiting_list_shows_a_control_with_no_item(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    row = {
        "record_id": "r9",
        "kind": "control_request",
        "action": "recipe_save",
        "control": "recipe_save",
        "target": {"recipe": None},
        "step": "queue",
        "params": {},
        "library_id": None,
        "sha256": None,
        "settings": None,
        "state": "refused",
        "delivered": True,
        "too_late": False,
        "reason_code": "action_unavailable",
        "receipt": {"detail": "control_unavailable"},
        "created_at": "2026-11-28T10:00:00Z",
    }
    waiting = {
        **row,
        "record_id": "r8",
        "action": "run_pack",
        "control": "run_pack",
        "state": "pending",
    }
    body = {
        "requests": [waiting, row],
        "pc_seen_at": gateway.clock.stamp(),
        "now": gateway.clock.stamp(),
        "image_backend_ready": True,
        "catalog_at": None,
    }
    phone.route("**/api/requests", lambda route: route.fulfill(status=200, json=body))
    phone.goto("/#/requests")

    rows = phone.locator(".request-row")
    expect(rows).to_have_count(2)
    expect(rows.get_by_role("heading")).to_have_text(["Run pack", "Save recipe"])
    expect(rows.locator("img")).to_have_count(0)
    expect(rows.nth(1)).to_contain_text("Needs you: the PC does not offer this yet.")
    expect(rows.get_by_role("button", name="Try again")).to_have_count(0)


def test_a_waiting_controls_settings_are_named_by_its_own_set(phone, gateway) -> None:
    run_pack = {
        "target": "run_pack",
        "settings": [{"key": "steps", "label": "Steps", "kind": "integer"}],
    }
    gateway.answers[SECTION] = (200, JSON, section("a", [run_pack]), 0)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(lambda: SECTION in gateway.requests, what="the section being read", page=phone)
    phone.route("**/api/controls", lambda route: route.abort("internetdisconnected"))

    save(phone, {**CONTROL, "params": {"step": "queue", "settings": {"steps": 30}}})
    phone.evaluate("location.hash = '#/requests'")

    row = phone.locator(".request-row")
    expect(row.get_by_role("heading")).to_have_text("Run pack")
    expect(row.locator(".change")).to_have_text("Steps 30")


def test_the_summary_of_a_change_that_queues_nothing_names_no_jobs(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    text = phone.evaluate(
        f"""async () => {{ {LOAD}
        const {{ summaryView }} = await load("ask.js");
        const holder = document.createElement("div");
        holder.append(...summaryView({{
            title: "Pause the queue", lines: [], warnings: [], job_count: 0, queue_position: "none",
        }}).filter(Boolean));
        return holder.textContent;
    }}"""
    )

    assert text == "Pause the queue"


def test_a_result_shows_the_lines_contributed_under_it(phone, gateway) -> None:
    original = gateway.publish("orig")
    result = gateway.publish(
        "result", run_id="20261125_120000_reprocess", parent=original, colour=2
    )
    pair(phone, gateway)
    phone.evaluate(
        f"""async () => {{ {LOAD}
        const {{ slots }} = await load("slots.js");
        const {{ el }} = await load("dom.js");
        slots.contribute("item.result", ({{ item }}) => el("p", {{ class: "next", text: `Next? ${{item.library_id}}` }}));
    }}"""
    )

    phone.evaluate(f"location.hash = '#/triage/{RUN}/{result['library_id']}'")
    expect(phone.locator(".next")).to_have_text(f"Next? {result['library_id']}")
