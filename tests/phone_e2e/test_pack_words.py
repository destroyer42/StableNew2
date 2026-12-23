"""PMF-5 in a real browser: a pack row shows its own words for the chosen model, a run uses them, and a save goes to the PC
only after its check. A refusal, or a PC that is away, keeps the typed words. The PC is stood in through the sync API."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.test_run_pack import (
    DIGEST,
    PACK,
    ROWS,
    controls,
    fits_the_width,
    open_pack,
    publish_pack,
    put_section,
)

FAMILY = "z_image"
OWN = "An old oak in low sun."
NEXT = "e" * 64


def publish_words(gateway, digest: str = DIGEST, text: str = OWN) -> None:
    """What the PC says about the pack's words; ``digest`` is the pack's fingerprint now."""

    put_section(
        gateway,
        "pack_fit",
        {
            "models": [{"id": FAMILY, "label": "Z-Image"}, {"id": "sdxl", "label": "SDXL"}],
            "packs": [],
        },
    )
    listed = {"id": PACK, "digest": digest, "basic": "sdxl", "families": [FAMILY], "pages": 1}
    put_section(gateway, "pack_sections", {"packs": [listed]})
    entries = [{"row": 2, "family": FAMILY, "text": text}]
    put_section(
        gateway,
        f"pack_words/{PACK}",
        {"pack": PACK, "digest": digest, "page": 1, "pages": 1, "entries": entries},
    )


def publish_changed(gateway, text: str) -> None:
    rows = [
        {
            "index": row["index"],
            "label": row["positive"],
            "positive": row["positive"],
            "has_negative": False,
        }
        for row in ROWS
    ]
    pack = {
        "id": PACK,
        "label": "Forest walk",
        "digest": NEXT,
        "row_count": 3,
        "pages": 1,
        "rows": rows,
    }
    page = {"pack": PACK, "digest": NEXT, "page": 1, "pages": 1, "rows": ROWS}
    put_section(gateway, f"pack/{PACK}", page)
    publish_words(gateway, NEXT, text)
    put_section(gateway, "packs", {"packs": [pack]})


def open_row(phone, gateway, *, seen: bool = True) -> Any:
    gateway.publish("one")
    publish_pack(gateway)
    publish_words(gateway)
    if seen:
        gateway.outbox_page()  # the PC has just been there
    open_pack(phone, gateway)
    row = phone.locator(".pack-row").nth(1)
    expect(row).to_contain_text(OWN)
    expect(hook(row, "create.own_line")).to_have_text("Own words for Z-Image")
    hook(row, "create.row_edit").click()
    return row


def box(phone, name: str) -> Any:
    return hook(
        phone, {"Prompt": "create.row_positive", "Negative prompt": "create.row_negative"}[name]
    )


def asked(phone, gateway, step: str) -> dict[str, Any]:
    wait_for(lambda: len(controls(gateway, step)) == 1, what=f"the {step}", page=phone)
    record = controls(gateway, step)[-1]
    assert record["control_request"]["control"] == "pack_words_save"
    return record


def summary() -> dict[str, Any]:
    return {
        "action": "pack_words_save",
        "revision": "ab" * 32,
        "title": "Save words for Z-Image",
        "lines": ["Row 2 of Forest walk, its own words for Z-Image."],
        "job_count": 0,
        "queue_position": "none",
        "warnings": [],
        "expires_at": "2099-01-01T00:00:00Z",
    }


def test_own_words_are_read_and_saved_for_the_chosen_model(phone, gateway) -> None:
    open_row(phone, gateway)
    expect(box(phone, "Prompt")).to_have_value(OWN)
    expect(hook(phone, "create.own_positive")).to_be_checked()
    expect(hook(phone, "create.own_negative")).not_to_be_checked()
    assert fits_the_width(phone)

    # Unticked: the pack's basic words; ticked again: the own ones.
    hook(phone, "create.own_positive").uncheck()
    expect(box(phone, "Prompt")).to_have_value(ROWS[1]["positive"])
    hook(phone, "create.own_positive").check()
    expect(box(phone, "Prompt")).to_have_value(OWN)

    hook(phone, "create.own_save").click()
    expect(phone.locator("#sheet")).to_contain_text("Nothing to save")
    assert controls(gateway, "prepare") == []

    box(phone, "Prompt").fill("An oak at noon.")
    box(phone, "Negative prompt").fill("fog")
    expect(hook(phone, "create.own_negative")).to_be_checked()
    hook(phone, "create.own_save").click()
    record = asked(phone, gateway, "prepare")
    assert record["control_request"]["target"] == {"pack": PACK, "digest": DIGEST}
    assert record["control_request"]["params"] == {
        "step": "prepare",
        "row": 2,
        "family": FAMILY,
        "text": "An oak at noon.",
        "negative": "fog",
    }
    gateway.acknowledge(record["record_id"], receipt={"action_summary": summary()})
    hook(phone, "flow.go").click()
    confirm = asked(phone, gateway, "confirm")
    result = {"pack_words_save": {"digest": NEXT, "row": 2, "family": FAMILY}}
    publish_changed(gateway, "An oak at noon.")
    gateway.acknowledge(
        confirm["record_id"], receipt={"action_summary": summary(), "result": result}
    )
    expect(phone.locator("#sheet")).to_contain_text("Saved in the pack")
    expect(phone.locator(".pack-row").nth(1)).to_contain_text("An oak at noon.")
    assert phone.evaluate("localStorage.getItem('rg.pack-words')") == "[]"


def test_a_run_sends_only_what_differs_from_the_models_own_words(phone, gateway) -> None:
    open_row(phone, gateway)
    box(phone, "Negative prompt").fill("fog")
    hook(phone, "create.row_use").click()
    hook(phone, "create.go").click()
    wait_for(lambda: len(controls(gateway, "prepare")) == 1, what="the run", page=phone)
    [record] = controls(gateway, "prepare")
    assert record["control_request"]["control"] == "run_pack"
    assert record["control_request"]["params"]["rows"] == [2]
    assert record["control_request"]["params"]["row_edits"] == {"2": {"negative": "fog"}}


def test_a_refused_save_says_why_and_keeps_the_words(phone, gateway) -> None:
    open_row(phone, gateway)
    box(phone, "Prompt").fill("An oak at noon.")
    hook(phone, "create.own_save").click()
    record = asked(phone, gateway, "prepare")
    publish_changed(gateway, "Changed on the PC.")
    gateway.acknowledge(
        record["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "source_changed"},
    )
    expect(phone.locator("#sheet .error", has_text="the pack changed on the PC")).to_be_visible()
    expect(box(phone, "Prompt")).to_have_value("An oak at noon.")
    # The pack as it is now comes in, still with the typed words: the next save names the new fingerprint.
    expect(hook(phone, "create.own_draft")).to_contain_text("The pack has changed on the PC")
    expect(phone.locator(".pack-row").nth(1)).to_contain_text("Changed on the PC.")
    hook(phone, "create.own_save").click()
    again = asked(phone, gateway, "prepare")  # the refused one is answered and gone
    assert again["control_request"]["target"]["digest"] == NEXT


def test_with_the_pc_away_nothing_is_sent_and_the_words_stay(phone, gateway) -> None:
    open_row(phone, gateway, seen=False)
    box(phone, "Prompt").fill("An oak at noon.")
    hook(phone, "create.own_save").click()
    expect(phone.locator("#sheet .error", has_text="The PC is away")).to_be_visible()
    expect(box(phone, "Prompt")).to_have_value("An oak at noon.")
    assert controls(gateway, "prepare") == []

    hook(phone, "create.row_close").click()
    phone.reload()
    row = phone.locator(".pack-row").nth(1)
    expect(row).to_contain_text(OWN)
    hook(row, "create.row_edit").click()
    expect(box(phone, "Prompt")).to_have_value("An oak at noon.")
    expect(hook(phone, "create.own_draft")).to_contain_text("not in the pack yet")
