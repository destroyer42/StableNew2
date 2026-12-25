"""PHONE-LORA-PICKER in a real browser: LoRAs picked from a list for a pack row and for a picture's prompt. The list is
what the PC would publish; a pick must leave the phone as the tag a typed one is."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, open_action, wait_for
from tests.phone_e2e.sizes import SIZES, viewport
from tests.phone_e2e.test_prompt_edit import POSITIVE, open_review, prepared, unanswered
from tests.phone_e2e.test_run_pack import (
    controls,
    fits_the_width,
    open_pack,
    publish_pack,
    put_section,
)

CHECKPOINT = "1234567890abcdef"  # RUN_SET's one checkpoint
LONG = "a_very_long_lora_name_" * 4 + "end"
NOTE = "2 installed LoRAs are not listed: they are for another model family."


def publish_loras(gateway, *, fits=(0, 1, 2), note="", picture_name="juggernautXL") -> None:
    put_section(
        gateway,
        "picture_loras",
        {
            "loras": ["Snow Style", "detail_tweaker", LONG],
            "not_listed": 0,
            "step": 0.05,
            "default": 0.8,
            "checkpoints": [{"id": CHECKPOINT, "name": picture_name, "group": 0}],
            "groups": [
                {
                    "label": "SDXL",
                    "family": "sdxl",
                    "minimum": 0.05,
                    "maximum": 2.0,
                    "fits": list(fits),
                    "note": note,
                }
            ],
        },
    )


def edit_row(phone, gateway, *, checkpoint: bool = True):
    gateway.outbox_page()
    open_pack(phone, gateway)
    if checkpoint:
        phone.locator("details.adjust summary").first.click()
        phone.locator(f"select:has(option[value='{CHECKPOINT}'])").select_option(CHECKPOINT)
    hook(phone, "create.row_edit").first.click()
    return phone.locator(".pack-field textarea").first


def big_enough(phone) -> None:
    """Every control of the picker on screen is at least a thumb (44 px) high and wide."""

    small = phone.evaluate(
        """() => [...document.querySelectorAll('.lora-picker button, .lora-picker input, .lora-picker summary')]
        .filter((node) => node.checkVisibility()).map((node) => [node.textContent || node.type, node.getBoundingClientRect()])
        .filter(([, box]) => box.width < 44 || box.height < 44).map(([name, box]) => `${name} ${box.width}x${box.height}`)"""
    )
    assert small == []


@pytest.mark.parametrize("size", SIZES)
def test_loras_are_added_weighed_and_removed_for_a_row(phone, gateway, size) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    publish_loras(gateway)
    words = edit_row(phone, gateway)
    phone.set_viewport_size(viewport(size))

    hook(phone, "lora.add").locator("summary").click()
    expect(hook(phone, "lora.option")).to_have_count(3)
    big_enough(phone)
    hook(phone, "lora.find").fill("SNOW")
    expect(hook(phone, "lora.option")).to_have_text(["Snow Style"])
    hook(phone, "lora.option").click()
    expect(words).to_have_value("misty path, golden light <lora:Snow Style:0.8>")
    expect(hook(phone, "lora.none")).to_be_visible()  # it is picked already
    hook(phone, "lora.find").fill("")
    hook(phone, "lora.option").last.click()
    expect(hook(phone, "lora.chosen")).to_have_count(2)

    hook(phone, "lora.less").first.click()
    hook(phone, "lora.less").first.click()
    hook(phone, "lora.weight").last.fill("9")
    hook(phone, "lora.weight").last.blur()  # held to the PC's bounds
    expect(words).to_have_value(f"misty path, golden light <lora:Snow Style:0.7> <lora:{LONG}:2>")
    assert fits_the_width(phone)
    big_enough(phone)
    hook(phone, "lora.remove").last.click()
    expect(words).to_have_value("misty path, golden light <lora:Snow Style:0.7>")
    # A tag typed by hand shows as a pick does, and typing keeps the box.
    words.fill("misty path, <lora:detail_tweaker:0.5>, fog <lora:Snow Style:0.7>")
    expect(hook(phone, "lora.chosen")).to_have_count(2)
    hook(phone, "lora.remove").first.click()
    expect(words).to_have_value("misty path, fog <lora:Snow Style:0.7>")

    hook(phone, "create.row_use").click()
    hook(phone, "create.go").click()
    [asked] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    assert asked["control_request"]["params"]["row_edits"] == {
        "1": {"positive": "misty path, fog <lora:Snow Style:0.7>"}
    }


def test_no_lora_that_fits_says_why(phone, gateway) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    publish_loras(gateway, fits=(), note=NOTE)
    edit_row(phone, gateway)

    hook(phone, "lora.add").locator("summary").click()
    expect(hook(phone, "lora.about")).to_have_text(f"No LoRA fits SDXL. {NOTE}")
    expect(hook(phone, "lora.option")).to_have_count(0)


def test_without_a_checkpoint_the_row_asks_for_one(phone, gateway) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    publish_loras(gateway)
    edit_row(phone, gateway, checkpoint=False)

    hook(phone, "lora.add").locator("summary").click()
    expect(hook(phone, "lora.about")).to_contain_text("Choose a checkpoint")


def test_a_pc_without_the_list_leaves_the_form_as_it_was(phone, gateway) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    words = edit_row(phone, gateway)

    expect(words).to_be_visible()
    expect(hook(phone, "lora.picker")).to_be_hidden()
    words.fill("misty path <lora:typed:0.5>")
    hook(phone, "create.row_use").click()
    expect(phone.locator(".pack-row.edited")).to_contain_text("<lora:typed:0.5>")


def test_a_pictures_prompt_takes_a_picked_lora(phone, gateway) -> None:
    publish_loras(
        gateway, picture_name="Juggernaut.safetensors"
    )  # the picture's own checkpoint, by name
    open_review(phone, gateway)
    open_action(phone, "Edit prompt")
    prepared(gateway, unanswered(gateway, "prepare"))

    expect(hook(phone, "lora.picker")).to_be_visible()
    hook(phone, "lora.add").locator("summary").click()
    hook(phone, "lora.option").first.click()
    expect(phone.locator("[data-prompt='positive']")).to_have_value(
        f"{POSITIVE} <lora:Snow Style:0.8>"
    )
    hook(phone, "flow.check").click()
    asked = unanswered(gateway, "prepare", phone)
    assert (
        asked["action_request"]["params"]["settings"]["positive"]
        == f"{POSITIVE} <lora:Snow Style:0.8>"
    )


NEW, OLD = "0" * 16, "1" * 16


def publish_labels(gateway, *, labelled: bool = False, **state) -> None:
    new = {"id": NEW, "name": "Snow Style", "family": "", "label": "No label yet", "missing": True}
    new |= {"suggestion": "sdxl", "why": "its layers have that model's sizes"}
    if labelled:
        new |= {"family": "sdxl", "label": "SDXL (read from the file)", "missing": False}
        new |= {"suggestion": "", "why": ""}
    old = {"id": OLD, "name": LONG, "family": "flux1", "label": "FLUX.1 (looked up online)"}
    old |= {"missing": False, "suggestion": "", "why": ""}
    body = {"running": False, "text": "", "done": 0, "total": 0, **state}
    body |= {"loras": [new, old], "not_listed": 0, "about": "Sends only each new file's hash."}
    body["families"] = [{"id": "sdxl", "name": "SDXL"}, {"id": "flux1", "name": "FLUX.1"}]
    put_section(gateway, "lora_labels", body)


def asked_to(phone, gateway, act: str) -> dict:
    def of_act():
        return [one for one in controls(gateway, "queue") if act_of(one)["act"] == act]

    return wait_for(of_act, what=f"the {act}", page=phone)[0]


def act_of(record) -> dict:
    return record["control_request"]["params"]


def told(gateway, record, text: str) -> None:
    gateway.acknowledge(record["record_id"], receipt={"result": {"lora_labels": {"text": text}}})


@pytest.mark.parametrize("size", SIZES)
def test_labels_are_looked_up_agreed_to_and_set_by_hand(phone, gateway, size) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    publish_loras(gateway)
    publish_labels(gateway)
    edit_row(phone, gateway)
    phone.set_viewport_size(viewport(size))
    hook(phone, "loralabels.title").click()
    expect(hook(phone, "loralabels.lora")).to_have_count(2)
    big_enough(phone)

    hook(phone, "loralabels.run").click()
    told(gateway, asked_to(phone, gateway, "look_up"), "Looking for new LoRAs")
    expect(hook(phone, "loralabels.said")).to_have_text("Looking for new LoRAs")

    # What the file looks made for is only offered; a press agrees to it.
    hook(phone, "loralabels.lora").first.click()
    expect(hook(phone, "loralabels.suggestion")).to_be_visible()
    big_enough(phone)
    assert fits_the_width(phone)
    hook(phone, "loralabels.agree").click()
    asked = asked_to(phone, gateway, "set")
    assert act_of(asked) == {"step": "queue", "act": "set", "lora": NEW, "family": "sdxl"}
    publish_labels(gateway, labelled=True)
    told(gateway, asked, "Labelled for SDXL.")
    expect(hook(phone, "loralabels.said")).to_have_text("Labelled for SDXL.")
    expect(hook(phone, "loralabels.label").first).to_have_text("SDXL (read from the file)")

    # A label is changed from the list, and the button waits for a choice.
    hook(phone, "loralabels.lora").last.click()
    hook(phone, "loralabels.family").select_option("")
    expect(hook(phone, "loralabels.save")).to_be_disabled()
    hook(phone, "loralabels.family").select_option("sdxl")
    hook(phone, "loralabels.save").click()

    def by_hand():
        return [one for one in controls(gateway, "queue") if act_of(one).get("lora") == OLD]

    [change] = wait_for(by_hand, what="the change by hand", page=phone)
    assert act_of(change)["family"] == "sdxl"


def test_a_running_look_up_shows_its_progress_and_a_stop(phone, gateway) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    publish_loras(gateway)
    publish_labels(gateway, running=True, text="Looking up new LoRAs.", done=1, total=3)
    edit_row(phone, gateway)
    hook(phone, "loralabels.title").click()
    expect(hook(phone, "loralabels.status")).to_contain_text("1 of 3")
    hook(phone, "loralabels.run").click()
    asked_to(phone, gateway, "stop")


def test_an_older_pc_shows_no_labels(phone, gateway) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    publish_loras(gateway)
    edit_row(phone, gateway)
    expect(hook(phone, "lora.add")).to_be_visible()
    expect(hook(phone, "loralabels.box")).to_be_hidden()
