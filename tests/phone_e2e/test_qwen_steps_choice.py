"""QWEN20-STEPS-CHOICE in a real browser: a Qwen-Image 20B pack run offers fast, full or best in place of the Steps number."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.test_pack_model_settings import SDXL, SETTINGS, _setting
from tests.phone_e2e.test_run_pack import (
    RUN_SET,
    controls,
    open_pack,
    publish_pack,
    put_section,
)

#: What the PC sends (``src/image_backends/qwen_step_choices.py``), typed here: this suite runs without the app's packages.
STEP_CHOICES = (
    (8, "Fast (8 steps, about 19 seconds, no negative words)"),
    (20, "Full (20 steps, about 90 seconds, uses negative words)"),
    (40, "Best (40 steps, about 1.8 times as long as 20 steps)"),
)
FAST, FULL, BEST = (label for _, label in STEP_CHOICES)
CHOICES = {
    "options": [{"value": steps, "label": label} for steps, label in STEP_CHOICES],
    "checkpoints": [SDXL],  # stands for the Qwen-Image 20B checkpoint
    "current": False,
}


def test_best_sends_40_and_fast_sends_8(phone, gateway) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    put_section(gateway, "settings", {"sets": [RUN_SET]})
    put_section(gateway, "pack_settings", SETTINGS)
    put_section(gateway, "step_choices", CHOICES)
    gateway.outbox_page()
    open_pack(phone, gateway)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.step_choices') !== null"),
        what="the step choices on the phone",
        page=phone,
    )
    phone.reload()
    hook(phone, "core.adjust").click()
    expect(_setting(phone, "steps")).to_have_attribute("type", "number")  # another checkpoint

    _setting(phone, "model").select_option(SDXL)
    hook(phone, "core.adjust").click()
    steps = _setting(phone, "steps")
    expect(steps.locator("option")).to_have_text(["As the PC has it", FAST, FULL, BEST])
    steps.select_option(label=BEST)
    hook(phone, "create.row_tick").first.check()
    steps.select_option(label=FAST)
    expect(steps).to_have_value("8")
    steps.select_option(label=BEST)
    hook(phone, "create.go").click()
    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    assert prepared["control_request"]["params"]["settings"] == {"model": SDXL, "steps": 40}
