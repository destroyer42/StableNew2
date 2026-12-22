"""PMF-2 in a real browser: a pack run's settings follow the chosen model, on a 375 x 812 phone.

The PC publishes ``pack_settings``: for each model family the run settings it does not use, its fixed values and its
checkpoints. Choosing Z-Image hides Steps and ADetailer, says how many settings do not apply and lists them; the steps
typed for SDXL are kept, never sent for Z-Image, and come back when SDXL is chosen again. The PC is played through the
sync API.
"""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.test_run_pack import (
    DIGEST,
    PACK,
    RUN_SET,
    controls,
    fits_the_width,
    open_pack,
    publish_pack,
    put_section,
)

SDXL = "1234567890abcdef"
ZIMAGE = "fedcba0987654321"
SETTINGS = {
    "settings_version": RUN_SET["settings_version"],
    "models": {
        "sdxl": {"label": "SDXL", "hidden": [], "fixed": [], "checkpoints": [SDXL]},
        "z_image": {
            "label": "Z-Image-Turbo",
            "hidden": ["steps", "adetailer", "face_lora"],
            "fixed": [{"key": "steps", "label": "Steps", "value": "9"}],
            "checkpoints": [ZIMAGE],
        },
    },
}


def _run_set() -> dict:
    settings = [dict(spec) for spec in RUN_SET["settings"]]
    for spec in settings:
        if spec["key"] == "model":
            spec["choices"] = [
                *spec["choices"],
                {"id": ZIMAGE, "label": "z_image_turbo.safetensors", "warnings": []},
            ]
    return {**RUN_SET, "settings": settings}


def _setting(phone, key: str):
    return hook(phone, f"core.setting.{key}").locator("input, select")


def _choose(phone, family: str) -> None:
    phone.evaluate(f"localStorage.setItem('stablenew.packs.model', '{family}')")
    phone.goto("/#/create/packs")
    expect(phone.locator("#title")).to_have_text("Prompt packs")
    hook(phone, "create.pack").click()
    expect(phone.locator("#title")).to_have_text("Forest walk")
    hook(phone, "core.adjust").click()


def test_hidden_settings_are_kept_never_sent_and_come_back(phone, gateway) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    put_section(gateway, "settings", {"sets": [_run_set()]})
    put_section(gateway, "pack_settings", SETTINGS)
    gateway.outbox_page()
    open_pack(phone, gateway)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.pack_settings') !== null"),
        what="the pack settings on the phone",
        page=phone,
    )

    _choose(phone, "sdxl")
    expect(hook(phone, "create.pack_model")).to_contain_text("Model SDXL")
    expect(hook(phone, "create.pack_unused")).to_have_count(0)
    _setting(phone, "steps").fill("30")
    hook(phone, "create.row_tick").first.check()

    _choose(phone, "z_image")
    expect(hook(phone, "create.pack_model")).to_contain_text("Model Z-Image-Turbo")
    expect(_setting(phone, "steps")).to_have_count(0)
    expect(_setting(phone, "adetailer")).to_have_count(0)
    expect(hook(phone, "create.pack_fixed")).to_have_text("Fixed: Steps 9")
    unused = hook(phone, "create.pack_unused")
    expect(unused.locator("summary")).to_have_text("3 settings do not apply to this model")
    unused.locator("summary").click()
    expect(unused).to_contain_text("Steps: 30, kept for another model")
    options = _setting(phone, "model").locator("option")
    expect(options).to_have_text(["As the PC has it", "z_image_turbo.safetensors"])
    assert fits_the_width(phone)

    _setting(phone, "loop_count").fill("2")
    hook(phone, "create.go").click()
    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    request = prepared["control_request"]
    assert request["target"] == {"pack": PACK, "digest": DIGEST}
    assert request["params"]["settings"] == {"loop_count": 2}  # the kept steps are not sent

    _choose(phone, "sdxl")
    expect(_setting(phone, "steps")).to_have_value("30")
    expect(_setting(phone, "loop_count")).to_have_value("2")
