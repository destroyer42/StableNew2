"""KLEIN-COMFY-SIZES in a real browser: a pack whose size the picked model cannot make offers the nearest one, and only a
press puts it in the run. The PC is stood in through the sync API."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.sizes import PACK_ASKED, PACK_OFFERED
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

FAMILY = "flux2_klein"
FIT = {
    "mark": "cannot_run",
    "left_out": [],
    "reasons": ["size 570x1000 is not supported"],
    "size_offer": {"asked": list(PACK_ASKED), "use": list(PACK_OFFERED)},
}


def test_the_offered_size_is_used_only_after_a_press(phone, gateway) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    settings = list(RUN_SET["settings"])
    width = next(spec for spec in settings if spec["key"] == "width")
    settings.insert(settings.index(width) + 1, {**width, "key": "height", "label": "Height"})
    put_section(gateway, "settings", {"sets": [{**RUN_SET, "settings": settings}]})
    pack = {"id": PACK, "digest": DIGEST, "fits": {FAMILY: FIT}}
    models = [{"id": FAMILY, "label": "FLUX.2 Klein"}]
    put_section(gateway, "pack_fit", {"models": models, "packs": [pack]})
    gateway.outbox_page()  # the PC has just been there
    open_pack(phone, gateway, folded=True)

    offer = hook(phone, "create.size_offer")
    expect(offer).to_contain_text("570x1000")
    expect(offer).to_contain_text("576x1008")
    expect(hook(phone, "create.options")).to_be_empty()  # nothing changed by itself
    assert fits_the_width(phone)
    hook(phone, "create.size_use").click()
    expect(hook(phone, "create.options")).to_contain_text("576")
    hook(phone, "create.size_use").click()  # and back again
    expect(hook(phone, "create.options")).to_be_empty()

    hook(phone, "create.size_use").click()
    phone.get_by_label("Row 1", exact=True).check()
    hook(phone, "create.go").click()
    wait_for(lambda: len(controls(gateway, "prepare")) == 1, what="the check", page=phone)
    sent = controls(gateway, "prepare")[0]["control_request"]["params"]["settings"]
    assert (sent["width"], sent["height"]) == PACK_OFFERED
