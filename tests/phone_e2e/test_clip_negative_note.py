"""PHONE-NEG-NOTE in a real browser: the Again and Continue sheets say "No effect on this engine" beside the negative
prompt when the clip's own engine samples at CFG 1 (the PC says "no_negative" in the engine's ``supports``, the same flag
Make Video reads), and say nothing for any other engine. The PC is stood in through the real sync API."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, open_action, wait_for
from tests.phone_e2e.test_batch_clips import select
from tests.phone_e2e.test_batch_continue import do_entry, start
from tests.phone_e2e.test_clip_helpers import publish_clip, reviewing
from tests.phone_e2e.test_clip_lab import FULL, LTX, TICK, engine
from tests.phone_e2e.test_continue_clip import actions, answer, sheet_set
from tests.phone_e2e.test_recipe_editor import publish_editor

NOTE = "No effect on this engine"
IGNORES = {"model_name": f"{FULL} 1.1.0"}  # the engine below that says no_negative
READS = {"model_name": f"{LTX} 1.0.0"}  # the engine below that reads the negative prompt


def publish_engines(gateway) -> None:
    ignoring = engine(FULL, "A14B full picture", recommended=True)
    ignoring["supports"] = [*ignoring["supports"], "no_negative"]
    reading = engine(
        LTX, "LTX-2.5", approved=False, experimental=True, needs_show_experimental=True, attest=TICK
    )
    body: dict[str, Any] = {"engines": [ignoring, reading]}
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "engines",
        "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/engines", json=section)
    assert response.status_code == 200, response.text


def single(phone, gateway, info: dict[str, Any], entry: str) -> None:
    publish_clip(gateway, info)
    publish_engines(gateway)
    publish_editor(gateway, [])  # the negative box needs editable recipes
    reviewing(phone, gateway)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.recipes') !== null"),
        what="the recipes section on the phone",
        page=phone,
    )
    open_action(phone, entry)


def batch(phone, gateway, infos: list[dict[str, Any]], entry: str) -> None:
    tiles = start(phone, gateway, infos=infos, helpers=True)
    publish_engines(gateway)
    wait_for(
        lambda: phone.evaluate(
            "(JSON.parse(localStorage.getItem('rg.section.engines') || '{}').body?.engines || [])"
            ".some((e) => e.supports.includes('no_negative'))"
        ),
        what="the engines the test published",
        page=phone,
    )
    phone.reload()
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(len(infos))
    select(phone, tiles, len(infos))
    hook(phone, "core.do").click()
    do_entry(phone, entry).click()


def note(phone):
    return hook(phone, "clips.negative-no-effect")


def test_again_on_a_clip_that_ignores_the_negative_prompt_says_so(phone, gateway) -> None:
    single(phone, gateway, IGNORES, "Again with changes")
    expect(phone.get_by_role("heading", name="Again with changes")).to_be_visible()
    expect(note(phone)).to_have_text(NOTE)


def test_again_on_a_clip_that_reads_the_negative_prompt_says_nothing(phone, gateway) -> None:
    single(phone, gateway, READS, "Again with changes")
    expect(phone.get_by_role("heading", name="Again with changes")).to_be_visible()
    expect(phone.get_by_label("Negative prompt", exact=True)).to_be_visible()
    expect(note(phone)).to_have_count(0)


def test_continue_says_it_beside_the_negative_box_once_the_pc_has_answered(phone, gateway) -> None:
    single(phone, gateway, IGNORES, "Continue clip")
    (opened,) = wait_for(lambda: actions(gateway, "prepare"), what="the opening prepare")
    expect(note(phone)).to_be_hidden()  # the box is not there yet, so neither is the note
    answer(gateway, opened, settings=sheet_set())
    expect(phone.get_by_role("textbox", name="Negative prompt", exact=True)).to_be_visible()
    expect(note(phone)).to_have_text(NOTE)


def test_continue_on_a_clip_that_reads_the_negative_prompt_says_nothing(phone, gateway) -> None:
    single(phone, gateway, READS, "Continue clip")
    (opened,) = wait_for(lambda: actions(gateway, "prepare"), what="the opening prepare")
    answer(gateway, opened, settings=sheet_set())
    expect(phone.get_by_role("textbox", name="Negative prompt", exact=True)).to_be_visible()
    expect(note(phone)).to_have_count(0)


def test_a_batch_says_it_only_when_every_clip_ignores_the_negative_prompt(phone, gateway) -> None:
    batch(phone, gateway, [IGNORES, IGNORES], "Again with changes")
    expect(note(phone)).to_have_text(NOTE)


def test_a_batch_with_one_clip_that_reads_it_says_nothing(phone, gateway) -> None:
    batch(phone, gateway, [IGNORES, READS], "Again with changes")
    expect(phone.get_by_role("heading", name="Again with changes: 2 clips")).to_be_visible()
    expect(note(phone)).to_have_count(0)
