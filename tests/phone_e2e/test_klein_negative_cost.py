"""KLEIN-NAG-DEFAULT in a real browser: a pack row's negative prompt box says what it costs for Klein on ComfyUI.

The line is there for the ComfyUI entry and not for Klein on Forge or another model. The PC is played through the sync API.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.test_run_pack import (
    DIGEST,
    PACK,
    RUN_SET,
    open_pack,
    publish_pack,
    put_section,
)

COMFY = "1111111111111111"
FORGE = "2222222222222222"
LINE = "A negative prompt adds about a second a picture. Leave it empty to switch it off."


def _run_set() -> dict:
    settings = [dict(spec) for spec in RUN_SET["settings"]]
    for spec in settings:
        if spec["key"] == "model":
            spec["choices"] = [
                *spec["choices"],
                {"id": COMFY, "label": "flux-2-klein-4b-fp8-comfy.safetensors", "warnings": []},
                {"id": FORGE, "label": "flux-2-klein-4b-fp8.safetensors", "warnings": []},
            ]
    return {**RUN_SET, "settings": settings}


@pytest.mark.parametrize(
    ("family", "label", "shown"),
    [
        ("flux2_klein", "FLUX.2 Klein 4B FP8 (Comfy)", True),
        ("flux2_klein", "FLUX.2 Klein 4B FP8", False),
        ("sdxl", "SDXL", False),
    ],
)
def test_the_negative_box_says_what_klein_on_comfyui_costs(
    phone, gateway, family: str, label: str, shown: bool
) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    put_section(gateway, "settings", {"sets": [_run_set()]})
    put_section(
        gateway,
        "pack_fit",
        {
            "models": [{"id": family, "label": label}],
            "packs": [{"id": PACK, "digest": DIGEST, "fits": {}}],
        },
    )
    gateway.outbox_page()
    open_pack(phone, gateway)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.pack_fit') !== null"),
        what="the pack marks on the phone",
        page=phone,
    )
    hook(phone, "create.row_edit").first.click()
    expect(hook(phone, "create.row_negative")).to_be_visible()
    if shown:
        expect(hook(phone, "create.negative_cost")).to_have_text(LINE)
    else:
        expect(hook(phone, "create.negative_cost")).to_have_count(0)
