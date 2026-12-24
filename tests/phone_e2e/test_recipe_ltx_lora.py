"""PHONE-LTX-LORA-RECIPE: a clip recipe fills the Make a clip sheet's LTX LoRA, empties it when it holds none, says
why one cannot be used, and "Save as recipe" keeps the sheet's."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, open_action
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_clip_helpers import asked, reviewing
from tests.phone_e2e.test_clip_lab import engine
from tests.phone_e2e.test_recipe_apply_cases import use
from tests.phone_e2e.test_recipe_editor import clip, publish_editor
from tests.phone_e2e.test_recipes import control

PLAIN = "wan22_i2v_a14b_4step_full_picture_v1"
TAKES = "ltx25_i2v_test_v1"
FITS = "style/ltx_look.safetensors"
CATALOG = {
    "slots": 1,
    "minimum": 0.1,
    "maximum": 2.0,
    "default": 1.0,
    "step": 0.1,
    "licence_note": "LTX-2 licence applies.",
    "loras": [FITS],
    "not_listed": 0,
    "workflows": [f"{TAKES} 1.0.0"],
}


@pytest.fixture(autouse=True)
def _narrow_phone(phone) -> None:
    phone.set_viewport_size(viewport(PHONE))


def publish_engines(gateway) -> None:
    body: dict[str, Any] = {
        "engines": [
            {**engine(PLAIN, "A14B", recommended=True), "ltx_lora": False},
            {**engine(TAKES, "LTX-2.5"), "ltx_lora": True},
        ],
        "ltx_lora": CATALOG,
    }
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


def sheet(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    publish_editor(
        gateway,
        [
            clip(1, "Filmic", workflow_id=TAKES, ltx_lora=FITS, ltx_lora_strength=0.6),
            clip(2, "Bare", workflow_id=TAKES, motion="waves"),
            clip(3, "Gone", workflow_id=TAKES, ltx_lora="gone.safetensors"),
            clip(4, "Wrong engine", workflow_id=PLAIN, ltx_lora=FITS),
        ],
    )
    reviewing(phone, gateway)
    open_action(phone, "Make clip")
    expect(phone.get_by_role("heading", name="Make a clip")).to_be_visible()


def lora(phone):
    return phone.get_by_label("LTX LoRA", exact=True)


def states(lines: list[list[str]]) -> dict[str, str]:
    return {key: state for key, state, _text in lines}


def test_a_recipe_fills_the_lora_and_one_without_empties_it(phone, gateway) -> None:
    sheet(phone, gateway)

    assert states(use(phone, "Filmic"))["ltx_lora"] == "filled"
    expect(lora(phone)).to_have_value(FITS)
    expect(phone.get_by_label("LTX LoRA strength", exact=True)).to_have_value("0.6")
    settings = asked(phone, gateway)["settings"]
    assert (settings["ltx_lora"], settings["ltx_lora_strength"]) == (FITS, 0.6)


def test_the_field_is_emptied_and_an_unusable_lora_is_said(phone, gateway) -> None:
    sheet(phone, gateway)

    use(phone, "Filmic")
    use(phone, "Bare")
    expect(lora(phone)).to_have_value("none")

    use(phone, "Filmic")
    gone = use(phone, "Gone")
    assert states(gone)["ltx_lora"] == "skipped"
    assert any("gone.safetensors" in text for _key, _state, text in gone)
    expect(lora(phone)).to_have_value("none")

    wrong = use(phone, "Wrong engine")
    assert states(wrong)["ltx_lora"] == "skipped"
    assert any("takes no LTX LoRA" in text for _key, _state, text in wrong)


def test_save_as_recipe_keeps_the_sheets_lora(phone, gateway) -> None:
    sheet(phone, gateway)
    use(phone, "Filmic")

    phone.get_by_role("button", name="Save as recipe").click()
    tool = phone.locator(".recipe-save")
    tool.get_by_label("Recipe name").fill("Mine")
    hook(tool, "flow.check").click()

    values = control(phone, gateway, "prepare")["control_request"]["params"]["values"]
    assert (values["ltx_lora"], values["ltx_lora_strength"]) == (FITS, 0.6)
