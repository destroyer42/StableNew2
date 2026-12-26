"""NIGHTLY-RUN-PHONE in a real browser: the Queue tab shows the PC's nightly check, switches it and chooses a model. An
older PC (no "nightly_check" section) shows nothing.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

import hashlib
import json

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, wait_for

CHOICE = "0123456789abcdef"
BODY = {
    "on": True,
    "line": "Nightly check: 5 of 6 worked, 03:12",
    "failed": ["Klein: no model to use is installed"],
    "automatic": "Automatic (the first that fits)",
    "names": [
        {
            "key": "lora",
            "label": "LoRA",
            "chosen": "",
            "missing": "",
            "choices": [{"id": CHOICE, "name": "Snow Style"}],
        }
    ],
}


def publish(gateway) -> None:
    canonical = json.dumps(BODY, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/nightly_check",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "nightly_check",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": BODY,
        },
    )
    assert response.status_code == 200, response.text


def asked(phone, gateway, act: str) -> dict:
    def of_act():
        return [
            record["control_request"]["params"]
            for record in gateway.outbox()
            if record.get("kind") == "control_request"
            and record["control_request"]["control"] == "nightly_check"
            and record["control_request"]["params"]["act"] == act
        ]

    return wait_for(of_act, what=f"the {act}", page=phone)[0]


def test_the_queue_tab_shows_switches_and_names(phone, gateway) -> None:
    publish(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.nightly_check'))"),
        what="the nightly check on the phone",
        page=phone,
    )

    hook(phone, "tabs.queue").click()

    expect(hook(phone, "nightly.line")).to_have_text("5 of 6 worked, 03:12")
    expect(hook(phone, "nightly.failed")).to_have_text(BODY["failed"][0])
    hook(phone, "nightly.switch").click()
    assert asked(phone, gateway, "off")["step"] == "queue"

    hook(phone, "nightly.names").click()
    hook(phone, "nightly.name-lora").select_option(CHOICE)
    sent = asked(phone, gateway, "name")
    assert (sent["name"], sent["choice"]) == ("lora", CHOICE)


def test_an_older_pc_shows_no_nightly_check(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))

    hook(phone, "tabs.queue").click()

    expect(hook(phone, "nightly.check")).to_have_count(0)
