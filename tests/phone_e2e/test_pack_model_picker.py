"""PMF-1 in a real browser: Create > Prompt packs groups the packs by their mark for the chosen Model, says what a pack
leaves out or why it cannot run, keeps the choice, and still opens a pack that cannot run."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_run_pack import fits_the_width, put_section

DIGEST = "d" * 64
PACKS = (("a" * 16, "Alder"), ("b" * 16, "Birch"), ("c" * 16, "Cedar"))


def publish(gateway) -> None:
    rows = [{"index": 1, "label": "a row", "positive": "a row", "has_negative": False}]
    put_section(
        gateway,
        "packs",
        {
            "packs": [
                {
                    "id": ident,
                    "label": name,
                    "digest": DIGEST,
                    "row_count": 1,
                    "pages": 1,
                    "rows": rows,
                }
                for ident, name in PACKS
            ]
        },
    )
    written = {"mark": "written_for_it"}
    fits = {
        "a" * 16: {
            "sdxl": written,
            "z_image": {"mark": "cannot_run", "reasons": ["Z-Image has no ControlNet."]},
        },
        "b" * 16: {
            "sdxl": written,
            "z_image": {
                "mark": "converted",
                "left_out": [{"what": "negative", "count": 2}, {"what": "loras", "count": 2}],
            },
        },
        "c" * 16: {"sdxl": written, "z_image": written},
    }
    put_section(
        gateway,
        "pack_fit",
        {
            "models": [{"id": "sdxl", "label": "SDXL"}, {"id": "z_image", "label": "Z-Image"}],
            "packs": [{"id": ident, "digest": DIGEST, "fits": fits[ident]} for ident, _ in PACKS],
        },
    )


def open_list(phone) -> None:
    phone.locator("#tabs a", has_text="Create").click()
    phone.get_by_role("button", name=re.compile(r"^Prompt packs")).click()
    expect(phone.locator("#title")).to_have_text("Prompt packs")


def test_the_model_picker_marks_the_packs_and_is_remembered(phone, gateway) -> None:
    gateway.publish("one")
    publish(gateway)
    gateway.outbox_page()  # the PC has just been there
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.packs') !== null"),
        what="the pack list on the phone",
        page=phone,
    )
    open_list(phone)
    picker = hook(phone, "create.packs.model")
    expect(picker).to_have_value("sdxl")
    expect(phone.locator(".pack-group h3")).to_have_text(["Written for it (3)"])

    picker.select_option("z_image")
    expect(phone.locator(".pack-group h3")).to_have_text(["Written for it (1)", "Converted (1)"])
    expect(phone.get_by_text("leaves out negative prompt, 2 LoRAs")).to_be_visible()
    refused = phone.locator("details.pack-group")
    expect(refused.locator("summary")).to_have_text("Cannot run (1)")
    expect(phone.get_by_text("Z-Image has no ControlNet.")).to_be_hidden()  # folded
    refused.locator("summary").click()
    expect(phone.get_by_text("Z-Image has no ControlNet.")).to_be_visible()
    assert fits_the_width(phone)

    refused.get_by_role("button", name=re.compile(r"^Alder")).click()  # chosen on purpose
    expect(phone.locator("#title")).to_have_text("Alder")
    open_list(phone)
    expect(hook(phone, "create.packs.model")).to_have_value("z_image")

    hook(phone, "create.packs.model").select_option("none")
    expect(phone.locator(".pack-group")).to_have_count(0)
    expect(hook(phone, "create.pack")).to_have_count(3)
