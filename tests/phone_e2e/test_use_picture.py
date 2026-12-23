"""PHONE-PICTURE-TOOLS in a real browser: Use this picture, from a picture to a queued request.

- nothing is offered until the PC publishes its "use_picture" section;
- each of the four tools asks for the PC's form, sends the words and what was changed, and queues after one tap;
- "Make it larger" opens the shapes of the outpaint action;
- a tool this PC cannot run is greyed with its reason, and a refusal says the PC's own reason;
- with the PC away the words wait on the phone.

``STABLENEW_PHONE_SHOTS=<folder>`` also writes a picture of each screen. CI-only (the browser is not installed locally).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.sizes import OWNER, SIZES, viewport
from tests.phone_e2e.test_create_from_item import open_picker
from tests.phone_e2e.test_phone_replay_job import choice_catalog, put_section
from tests.review_gateway_service.labels_file import label

TOOLS = ("pose", "outlines", "depth", "face")
MODELS = [
    {"id": "a" * 16, "label": "first.safetensors"},
    {"id": "b" * 16, "label": "second.safetensors"},
]
REVISION = "d" * 64
WHY = "The PC has no depth ControlNet model for SDXL."


def number(key: str, name: str, high: float, default: float) -> dict[str, Any]:
    spec = {"key": key, "label": name, "kind": "number", "min": 0, "max": high, "step": 0.05}
    return {**spec, "default": default}


def form(tool: str) -> dict[str, Any]:
    """The PC's filled-in form (``src/app/phone_control/use_picture.py``)."""

    words = {"key": "positive", "label": "Words", "kind": "text", "max_length": 4000}
    return {
        "action": "use_picture",
        "settings_version": 1,
        "settings": [
            {"key": "tool", "label": "Tool", "kind": "fixed", "default": tool},
            {**words, "value": "a lighthouse at dusk"},
            {
                "key": "checkpoint",
                "label": "Model",
                "kind": "choice",
                "choices": MODELS,
                "default": "b" * 16,
            },
            number("strength", "Strength", 2, 1.0),
            number("start", "Guide from", 1, 0.0),
            number("end", "Guide to", 1, 1.0),
            {"key": "seed", "label": "Seed", "kind": "seed", "default": "random"},
        ],
    }


def publish(gateway: Any, *missing: str) -> None:
    tools = [
        {"id": t, "available": t not in missing, "why": WHY if t in missing else ""} for t in TOOLS
    ]
    put_section(gateway, "use_picture", {"tools": tools, "models": MODELS})
    response = gateway.sync.put("/sync/v1/choice-catalog", json=choice_catalog(gateway))
    assert response.status_code == 200, response.text


def shot(phone: Any, name: str) -> None:
    if folder := os.environ.get("STABLENEW_PHONE_SHOTS"):
        phone.screenshot(path=str(Path(folder) / f"{name}.png"))


def asked(gateway: Any, step: str, phone: Any) -> dict[str, Any]:
    def found() -> list[dict[str, Any]]:
        return [
            record
            for record in gateway.outbox()
            if record["kind"] == "action_request"
            and record["action_request"]["action"] == "use_picture"
            and record["action_request"]["params"]["step"] == step
        ]

    return wait_for(found, what=f"a {step} request", page=phone)[-1]


def open_tools(phone: Any, gateway: Any, *missing: str, there: bool = True) -> None:
    gateway.publish("one")
    publish(gateway, *missing)
    if there:
        gateway.outbox_page()
    open_picker(phone, gateway, "use_picture")
    hook(phone, "start.pick").click()
    hook(phone, "create.do-use_picture").click()
    expect(hook(phone, "usepicture.tools")).to_be_visible()


def answer_form(phone: Any, gateway: Any, tool: str) -> None:
    hook(phone, f"usepicture.do-{tool}").click()
    first = asked(gateway, "prepare", phone)
    assert first["action_request"]["params"]["settings"] == {"tool": tool}
    gateway.acknowledge(
        first["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "prompt_required", "settings": form(tool)},
    )
    expect(hook(phone, "usepicture.words")).to_have_value("a lighthouse at dusk")


def second_prepare(phone: Any, gateway: Any) -> dict[str, Any]:
    def found() -> bool:
        return (
            "positive" in asked(gateway, "prepare", phone)["action_request"]["params"]["settings"]
        )

    wait_for(found, what="the request with the words", page=phone)
    return asked(gateway, "prepare", phone)


def summary(gateway: Any, tool: str) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "use_picture",
        "revision": REVISION,
        "title": label(f"usepicture.{tool}.title"),
        "lines": ["832 × 1216, 28 steps, CFG 6.", "This picture stays as it is."],
        "job_count": 1,
        "queue_position": "last",
        "warnings": [],
    }


def test_nothing_is_offered_until_the_pc_publishes_its_section(phone, gateway) -> None:
    gateway.publish("one")
    open_picker(phone, gateway)
    hook(phone, "start.pick").click()

    expect(hook(phone, "create.do-prompt_edit")).to_be_visible()
    expect(hook(phone, "create.do-use_picture")).to_have_count(0)


@pytest.mark.parametrize("tool", TOOLS)
def test_a_tool_goes_from_the_picture_to_a_queued_request(phone, gateway, tool) -> None:
    phone.set_viewport_size(viewport(OWNER))
    open_tools(phone, gateway)
    shot(phone, "1-tools")
    answer_form(phone, gateway, tool)
    shot(phone, f"2-form-{tool}")

    hook(phone, "usepicture.words").fill("a knight")
    hook(phone, "usepicture.model").select_option("a" * 16)
    hook(phone, "core.adjust").click()
    hook(phone, "core.setting.strength").locator("input").fill("0.8")
    shot(phone, f"3-options-{tool}")
    hook(phone, "flow.check").click()

    sent = second_prepare(phone, gateway)
    assert sent["action_request"]["params"] == {
        "step": "prepare",
        "settings_version": 1,
        "settings": {"tool": tool, "positive": "a knight", "checkpoint": "a" * 16, "strength": 0.8},
    }
    gateway.acknowledge(sent["record_id"], receipt={"action_summary": summary(gateway, tool)})
    expect(hook(phone, "flow.go")).to_be_visible()
    shot(phone, f"4-check-{tool}")
    hook(phone, "flow.go").click()

    confirmed = asked(gateway, "confirm", phone)
    assert confirmed["action_request"]["params"]["summary_revision"] == REVISION
    receipt = {"job_ids": ["a" * 32], "action_summary": summary(gateway, tool)}
    gateway.acknowledge(confirmed["record_id"], receipt=receipt)
    expect(hook(phone, "core.sheet")).to_contain_text(label("usepicture.queued"))


def test_make_it_larger_asks_for_the_shapes(phone, gateway) -> None:
    open_tools(phone, gateway)
    hook(phone, "usepicture.do-larger").click()

    def shapes() -> list[dict[str, Any]]:
        return [r for r in gateway.outbox() if r["kind"] == "action_request"]

    (record,) = wait_for(shapes, what="the request for the shapes", page=phone)
    assert record["action_request"]["action"] == "aspect_ratio"
    items = [{"id": "1x1", "label": "1:1"}, {"id": "2x3", "label": "2:3"}]
    gateway.acknowledge(
        record["record_id"], receipt={"choices": {"action": "aspect_ratio", "items": items}}
    )
    expect(hook(phone, "core.sheet")).to_contain_text("2:3")
    shot(phone, "5-larger")


def test_a_tool_the_pc_cannot_run_is_greyed_with_its_reason(phone, gateway) -> None:
    open_tools(phone, gateway, "depth")

    expect(hook(phone, "usepicture.do-depth")).to_have_attribute("aria-disabled", "true")
    expect(hook(phone, "usepicture.do-depth")).to_contain_text(WHY)
    shot(phone, "6-not-available")


def test_a_refusal_says_the_pcs_reason_and_back_keeps_the_words(phone, gateway) -> None:
    open_tools(phone, gateway)
    answer_form(phone, gateway, "pose")
    hook(phone, "usepicture.words").fill("a knight")
    hook(phone, "flow.check").click()
    why = "The PC found no person in this picture, so there is no pose to copy."
    gateway.acknowledge(
        second_prepare(phone, gateway)["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "operation_unsupported", "result": {"use_picture": {"why": why}}},
    )

    expect(hook(phone, "core.sheet")).to_contain_text(why)
    shot(phone, "7-refused")
    hook(phone, "flow.back").click()
    expect(hook(phone, "usepicture.words")).to_have_value("a knight")


def test_with_the_pc_away_the_words_wait_on_the_phone(phone, gateway) -> None:
    open_tools(phone, gateway, there=False)
    hook(phone, "usepicture.do-face").click()
    expect(hook(phone, "core.sheet")).to_contain_text(label("usepicture.words_away"))
    hook(phone, "flow.check").click()
    expect(hook(phone, "core.sheet")).to_contain_text(label("usepicture.words_needed"))
    hook(phone, "usepicture.words").fill("a knight")
    shot(phone, "8-pc-away")
    hook(phone, "flow.check").click()

    kept = asked(gateway, "queue", phone)["action_request"]["params"]
    assert kept == {"step": "queue", "settings": {"tool": "face", "positive": "a knight"}}


@pytest.mark.parametrize("size", SIZES)
def test_the_form_fits_the_phone(phone, gateway, size) -> None:
    phone.set_viewport_size(viewport(size))
    open_tools(phone, gateway)
    answer_form(phone, gateway, "pose")

    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    expect(hook(phone, "flow.check")).to_be_in_viewport()
