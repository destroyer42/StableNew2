"""PHONE-REDO-ENGINE: Again with changes on another engine and with other finishing, for one clip and for many."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e import test_batch_continue as batch
from tests.phone_e2e.harness import RUN, hook, ready, wait_for
from tests.phone_e2e.test_clip_groups import publish_lists
from tests.phone_e2e.test_clip_lab import FULL, LTX, latest, publish_engines
from tests.phone_e2e.test_clip_review import RATING_LISTS, SIZES, start
from tests.phone_e2e.test_more_info_settings import controls, summary

pytestmark = pytest.mark.timeout(120)

LISTS = {**RATING_LISTS, "item_settings": True, "again_engine": True}
AUDIO = "ltx_audio"
WHY = "LTX end cannot end on a picture, and this clip has an end picture."
OWN = {
    "smooth": True,
    "smooth_method": "rife",
    "smooth_factor": "auto",
    "upscale": "seedvr2",
    "deflicker": False,
}
AGAIN = {
    "engine": FULL,
    "frames": True,
    "engines": [
        {"id": FULL, "label": "A14B full picture", "frames": True},
        {"id": LTX, "label": "LTX-2.5", "frames": True, "seconds": 3.4},
        {"id": AUDIO, "label": "LTX with audio", "frames": False, "seconds": 3.4},
        {"id": "ltx_end", "label": "LTX end", "frames": True, "why": WHY},
    ],
    "finishing": OWN,
}


def open_sheet(phone, gateway, lists: dict[str, Any]) -> None:
    gateway.outbox_page()  # the PC has been seen
    publish_engines(gateway)
    start(phone, gateway, SIZES[0], lists=lists)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.engines') !== null"),
        what="the engines list on the phone",
        page=phone,
    )
    phone.goto(f"/#/triage/{RUN}/lib-a_______")
    ready(phone)
    phone.locator(".cr-then button").first.click()  # Continue
    ready(phone)
    hook(phone, "triage.tool-sheet").locator(".clip-again button").click()


def answer(gateway, found: dict[str, Any]) -> None:
    (asked,) = wait_for(lambda: controls(gateway, "item_settings"), what="the engines ask")
    assert asked["control_request"]["params"] == {"step": "prepare", "again": True}
    gateway.acknowledge(
        asked["record_id"],
        receipt={
            "action_summary": summary(gateway, "item_settings", "Read."),
            "result": {"item_settings": {"kind": "clip", **found}},
        },
    )


def sent(phone, gateway) -> dict[str, Any]:
    hook(phone, "flow.check").click()
    return latest(gateway, "prepare")["action_request"]["params"]


def test_the_sheet_lists_the_engines_and_says_why_one_cannot(phone, gateway) -> None:
    open_sheet(phone, gateway, LISTS)
    answer(gateway, {"again": AGAIN})

    engine = hook(phone, "clips.again-engine")
    expect(engine).to_have_value("")
    expect(engine.locator("option[value='ltx_end']")).to_be_disabled()
    reasons = hook(phone, "clips.again-reasons")
    reasons.locator("summary").click()
    expect(reasons.locator("p")).to_have_text(WHY)
    expect(reasons.locator("p")).to_be_visible()
    hook(phone, "clips.again-show-experimental").check()
    engine.select_option(LTX)
    expect(hook(phone, "clips.again-length")).to_contain_text("3.4 s")

    assert sent(phone, gateway)["settings"] == {"workflow_id": LTX}


def test_only_what_differs_from_the_clips_own_finishing_is_sent(phone, gateway) -> None:
    open_sheet(phone, gateway, LISTS)
    answer(gateway, {"again": AGAIN})

    expect(hook(phone, "clips.upscale")).to_have_value("seedvr2")
    hook(phone, "clips.upscale").select_option("off")
    hook(phone, "clips.again-smooth").uncheck()

    assert sent(phone, gateway)["settings"] == {"upscale": "off", "smooth": False}


def test_an_untouched_sheet_asks_for_what_it_always_asked(phone, gateway) -> None:
    open_sheet(phone, gateway, LISTS)
    answer(gateway, {"again": AGAIN})
    expect(hook(phone, "clips.again-engine")).to_be_visible()

    params = sent(phone, gateway)

    assert not params.get("settings")


def test_finishing_that_needs_saved_frames_is_said_before_asking(phone, gateway) -> None:
    open_sheet(phone, gateway, LISTS)
    answer(gateway, {"again": AGAIN})
    hook(phone, "clips.again-engine").select_option(AUDIO)
    hook(phone, "flow.check").click()

    expect(hook(phone, "clips.problem")).to_contain_text("does not save its frames")
    hook(phone, "clips.upscale").select_option("off")
    assert sent(phone, gateway)["settings"] == {"workflow_id": AUDIO, "upscale": "off"}


def test_a_clip_that_keeps_its_engine_says_so(phone, gateway) -> None:
    open_sheet(phone, gateway, LISTS)
    answer(gateway, {})

    expect(hook(phone, "clips.again-status")).to_have_text(
        "This clip keeps its own engine and finishing."
    )
    expect(hook(phone, "clips.again-engine")).to_have_count(0)


def test_an_older_pc_gets_the_sheet_as_it_was(phone, gateway) -> None:
    open_sheet(phone, gateway, {**RATING_LISTS, "item_settings": True})

    expect(hook(phone, "flow.check")).to_be_visible()
    expect(hook(phone, "clips.again-choices")).to_have_count(0)
    assert not controls(gateway, "item_settings")


def test_many_clips_are_made_again_on_the_chosen_engine(phone, gateway) -> None:
    publish_lists(gateway, LISTS)
    tiles = batch.start(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
        what="the lists on the phone",
        page=phone,
    )
    batch.select(phone, tiles, 2)
    hook(phone, "core.do").click()
    batch.do_entry(phone, "Again with changes").click()
    hook(phone, "clips.again-show-experimental").check()
    hook(phone, "clips.again-engine").select_option(LTX)
    hook(phone, "flow.check").click()

    asked = wait_for(
        lambda: len(batch.requests(gateway, "rerun_clip", "prepare")) == 2
        and batch.requests(gateway, "rerun_clip", "prepare"),
        what="2 prepares",
        page=phone,
    )
    assert [each["action_request"]["params"]["settings"] for each in asked] == [
        {"workflow_id": LTX}
    ] * 2


def open_batch_again(phone, gateway, **kwargs) -> None:
    publish_lists(gateway, LISTS)
    tiles = batch.start(phone, gateway, **kwargs)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
        what="the lists on the phone",
        page=phone,
    )
    batch.select(phone, tiles, 2)
    hook(phone, "core.do").click()
    batch.do_entry(phone, "Again with changes").click()


def test_many_clips_offer_one_clips_finishing_and_send_only_what_is_chosen(phone, gateway) -> None:
    open_batch_again(phone, gateway)

    expect(hook(phone, "clips.upscale")).to_have_value("")
    expect(hook(phone, "clips.upscale-detail")).to_be_disabled()
    expect(hook(phone, "clips.deflicker-strength")).to_be_disabled()
    expect(hook(phone, "clips.smooth-method")).to_be_disabled()
    hook(phone, "clips.again-smooth").select_option("on")
    hook(phone, "clips.smooth-factor").select_option("4")
    hook(phone, "clips.upscale").select_option("relayvsr")
    hook(phone, "clips.upscale-detail").fill("0.4")
    hook(phone, "clips.deflicker").select_option("on")
    hook(phone, "clips.deflicker-strength").fill("2")

    for record in batch.prepares(phone, gateway, "rerun_clip"):
        assert record["action_request"]["params"]["settings"] == {
            "smooth": True,
            "smooth_factor": "4",
            "upscale": "relayvsr",
            "upscale_detail": 0.4,
            "deflicker": True,
            "deflicker_strength": 2,
        }


def test_many_clips_can_turn_a_pass_off(phone, gateway) -> None:
    open_batch_again(phone, gateway)

    hook(phone, "clips.upscale").select_option("off")
    hook(phone, "clips.deflicker").select_option("off")

    for record in batch.prepares(phone, gateway, "rerun_clip"):
        assert record["action_request"]["params"]["settings"] == {
            "upscale": "off",
            "deflicker": False,
        }


def test_many_clips_with_helpers_need_a_choice_for_an_engine_without_them(phone, gateway) -> None:
    carried = {
        "model_name": f"{FULL} 1.1.0",
        "helpers": [{"id": "helper-a", "high": 0.9, "low": 0.9}],
    }
    open_batch_again(phone, gateway, helpers=True, infos=[carried, None])

    hook(phone, "clips.again-engine").select_option(LTX)
    expect(hook(phone, "clips.again-helpers-lost")).to_contain_text("Clips with helper LoRAs: 1")
    hook(phone, "flow.check").click()
    expect(hook(phone, "clips.problem")).to_contain_text("helper LoRAs")
    assert not batch.requests(gateway, "rerun_clip", "prepare")
    hook(phone, "clips.again-helpers-choice").select_option("without")

    for record in batch.prepares(phone, gateway, "rerun_clip"):
        assert record["action_request"]["params"]["settings"] == {
            "workflow_id": LTX,
            "helper_1": "none",
        }


def test_one_clip_with_helpers_leaves_for_another_engine_only_when_ticked(phone, gateway) -> None:
    why = "LTX-2.5 does not take this clip's helper LoRAs."
    rows = [{**row, "why": why} if row["id"] == LTX else row for row in AGAIN["engines"]]
    open_sheet(phone, gateway, LISTS)
    answer(gateway, {"again": {**AGAIN, "engines": rows}})

    hook(phone, "clips.again-show-experimental").check()
    hook(phone, "clips.again-engine").select_option(LTX)
    expect(hook(phone, "clips.again-helpers-lost")).to_contain_text(why)
    hook(phone, "flow.check").click()
    expect(hook(phone, "clips.problem")).to_contain_text("Make it without the helper LoRAs")
    hook(phone, "clips.again-without-helpers").check()

    assert sent(phone, gateway)["settings"] == {"workflow_id": LTX, "helper_1": "none"}
