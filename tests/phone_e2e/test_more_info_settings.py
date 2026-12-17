"""MORE-INFO-2 in a real browser: More info's full prompt and the settings used, Copy, and Save as recipe.

- a PC that says it takes ``item_settings`` is asked once, when More info opens, and its answer is shown as text: the
  checkpoint, sampler, steps, size, seed and each prompt, with a Copy button that puts that prompt on the clipboard
  (or, where the page may not write the clipboard, selects it);
- Save as recipe sends ``recipe_save`` with the PC's values and the picture, and nothing is saved before Save;
- a PC that is away leaves a line saying the full settings appear when it is back; an older PC is never asked.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, hook, pair, wait_for
from tests.phone_e2e.test_review_lanes_triage import LISTS, publish_lists

PROMPT = "portrait of a sailor, golden hour"
FOUND = {
    "kind": "image",
    "model": "juggernautXL_v9",
    "sampler": "DPM++ 2M",
    "scheduler": "Karras",
    "steps": 30,
    "cfg": 6.5,
    "width": 832,
    "height": 1216,
    "seed": "1234",
    "loras": [{"name": "detail_tweaker", "weight": 0.6}],
    "stages": ["txt2img", "img2img"],
    "prompt": PROMPT,
    "negative": "lowres",
    "recipe": {
        "for": "prompt_edit",
        "values": {
            "mode": "regenerate",
            "positive": PROMPT,
            "negative": "lowres",
            "steps": 30,
            "cfg": 6.5,
        },
    },
}
#: Stands in for a clipboard the page may write; what was written is kept on ``window``.
CLIPBOARD = """() => Object.defineProperty(navigator, 'clipboard', { configurable: true,
  value: { writeText: async (text) => { window.copied = text; } } })"""
NO_CLIPBOARD = """() => Object.defineProperty(navigator, 'clipboard', { configurable: true,
  value: { writeText: async () => { throw new Error('not allowed'); } } })"""


def controls(gateway, name: str, step: str = "prepare") -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "control_request"
        and record["control_request"]["control"] == name
        and record["control_request"]["params"]["step"] == step
    ]


def summary(gateway, action: str, *lines: str) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": action,
        "revision": "d" * 64,
        "title": "Full settings",
        "lines": list(lines),
        "job_count": 0,
        "queue_position": "none",
        "warnings": [],
    }


def open_info(phone, gateway, *, claims: bool = True, away: bool = False) -> dict[str, Any]:
    """One picture on the review screen of a phone that may queue, with More info opened."""

    item = gateway.publish("sailor")
    publish_lists(gateway, {**LISTS, "item_settings": True} if claims else LISTS)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
        what="the lists on the phone",
        page=phone,
    )
    if not away:
        gateway.outbox_page()  # the PC has been seen
    phone.goto(f"/#/triage/{RUN}/{item['library_id']}")
    hook(phone, "triage.info").click()
    return item


def answered(phone, gateway, item: dict[str, Any]):
    (asked,) = wait_for(lambda: controls(gateway, "item_settings"), what="the settings ask")
    request = asked["control_request"]
    assert request["target"] == {
        "item": {"library_id": item["library_id"], "sha256": item["sha256"]}
    }
    assert request["params"] == {"step": "prepare"}
    gateway.acknowledge(
        asked["record_id"],
        receipt={
            "action_summary": summary(
                gateway,
                "item_settings",
                "The prompt and the settings used this picture was made with.",
            ),
            "result": {"item_settings": FOUND},
        },
    )
    panel = hook(phone, "triage.info-sheet").locator("[data-hook='info.panel']")
    expect(panel.get_by_role("heading", name="Settings used")).to_be_visible()
    return panel


def test_more_info_shows_the_full_settings_and_copies_a_prompt(phone, gateway) -> None:
    item = open_info(phone, gateway)
    panel = answered(phone, gateway, item)

    for line in (
        "Checkpoint: juggernautXL_v9",
        "Sampler: DPM++ 2M · Karras",
        "Steps: 30",
        "CFG: 6.5",
        "Size: 832 × 1216",
        "Seed: 1234",
        "LoRAs: detail_tweaker 0.6",
        "Stages: txt2img → img2img",
    ):
        expect(panel.get_by_text(line, exact=True)).to_be_visible()
    expect(panel.get_by_text(PROMPT, exact=True)).to_be_visible()

    phone.evaluate(CLIPBOARD)
    copy = panel.get_by_role("button", name="Copy Prompt", exact=True)
    copy.click()
    expect(copy).to_have_text("Copied")
    assert phone.evaluate("window.copied") == PROMPT

    hook(phone, "triage.info-close").click()  # closed and opened again: the PC is not asked again
    hook(phone, "triage.info").click()
    expect(panel.get_by_role("heading", name="Settings used")).to_be_visible()
    phone.wait_for_timeout(500)
    assert not controls(gateway, "item_settings")


def test_without_the_clipboard_copy_selects_the_prompt(phone, gateway) -> None:
    item = open_info(phone, gateway)
    panel = answered(phone, gateway, item)
    phone.evaluate(NO_CLIPBOARD)

    panel.get_by_role("button", name="Copy Negative prompt", exact=True).click()

    assert phone.evaluate("String(window.getSelection())") == "lowres"


def test_save_as_recipe_sends_the_pc_its_own_values_and_saves_only_on_save(phone, gateway) -> None:
    item = open_info(phone, gateway)
    panel = answered(phone, gateway, item)

    panel.get_by_role("button", name="Save as recipe", exact=True).click()
    panel.get_by_label("Recipe name").fill("Sailor light")
    panel.get_by_role("button", name="Check on the PC", exact=True).click()

    (prepared,) = wait_for(lambda: controls(gateway, "recipe_save"), what="the recipe check")
    params = prepared["control_request"]["params"]
    assert params["name"] == "Sailor light" and params["for"] == "prompt_edit"
    assert params["values"] == FOUND["recipe"]["values"]
    assert params["item"] == {"library_id": item["library_id"], "sha256": item["sha256"]}
    gateway.acknowledge(
        prepared["record_id"],
        receipt={
            "action_summary": summary(
                gateway, "recipe_save", "Saves “Sailor light” for Edit prompt."
            )
        },
    )
    expect(panel.get_by_role("button", name="Save", exact=True)).to_be_visible()
    assert not controls(
        gateway, "recipe_save", "confirm"
    )  # nothing is saved before the owner's tap


def test_with_the_pc_away_the_panel_says_when_the_settings_appear(phone, gateway) -> None:
    open_info(phone, gateway, away=True)

    panel = hook(phone, "triage.info-sheet").locator("[data-hook='info.panel']")
    expect(
        panel.get_by_text("The full prompt and the settings used appear here when the PC is back.")
    ).to_be_visible()
    expect(panel.get_by_text("Seed: 42", exact=True)).to_be_visible()  # the panel as it was
    assert not controls(gateway, "item_settings")


def test_an_older_pc_is_never_asked(phone, gateway) -> None:
    open_info(phone, gateway, claims=False)

    panel = hook(phone, "triage.info-sheet").locator("[data-hook='info.panel']")
    expect(panel.get_by_text("Seed: 42", exact=True)).to_be_visible()
    expect(panel.get_by_role("heading", name="Settings used")).to_have_count(0)
    assert not controls(gateway, "item_settings")
