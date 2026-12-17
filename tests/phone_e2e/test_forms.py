"""PHONE-CONTROL P0b: the generic settings form (``core/controls.js``), run as the page's own module in its browser.

Every descriptor kind of design 5.2, the basic and advanced groups, a kind from a newer PC, and the two hooks the
later packages use: ``form.tools`` and ``form:apply``.
"""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import LOAD

SET: dict[str, Any] = {
    "target": "another_model",
    "action": "another_model",
    "settings_version": 3,
    "hint": "Not enough change? Raise Denoise.",
    "settings": [
        {
            "key": "denoise",
            "label": "Denoise",
            "kind": "number",
            "min": 0.05,
            "max": 1.0,
            "step": 0.05,
            "default": 0.35,
        },
        {"key": "steps", "label": "Steps", "kind": "integer", "min": 4, "max": 80, "default": 28},
        {"key": "length", "label": "Length", "kind": "number", "unit": "s", "default": 3},
        {
            "key": "sampler",
            "label": "Sampler",
            "kind": "choice",
            "default": "euler",
            "choices": [
                {"id": "euler", "label": "Euler", "warnings": []},
                {"id": "x", "label": "<b>x</b>", "warnings": [{"title": "Unclassified."}]},
            ],
        },
        {"key": "seed", "label": "Seed", "kind": "seed", "default": "keep"},
        {
            "key": "prompt_extra",
            "label": "Add to prompt",
            "kind": "text",
            "max_length": 400,
            "default": "",
        },
        {"key": "prompt", "label": "Prompt", "kind": "text", "max_length": 4000, "default": ""},
        {
            "key": "upscale",
            "label": "Upscale",
            "kind": "toggle",
            "default": False,
            "group": "advanced",
        },
        {"key": "mask", "label": "Mask brush", "kind": "brush"},
        {"key": "attest", "label": "I confirm the content is not explicit", "kind": "attest"},
    ],
}


def open_page(phone) -> None:
    """The app, settled: unpaired, it has drawn its pairing screen and will not draw over what a test puts there."""

    phone.goto("/")
    expect(phone.locator("#title")).to_have_text("Pair this phone")


def build(phone, descriptors: dict[str, Any], values: dict[str, Any] | None = None) -> None:
    """Draw the form on the page and keep what it returned as ``window.form``."""

    open_page(phone)
    phone.evaluate(
        f"""async ([descriptors, values]) => {{ {LOAD}
        const {{ settingFields }} = await load("controls.js");
        window.changes = 0;
        window.form = settingFields(descriptors, values, {{ changed: () => window.changes++ }});
        const holder = document.createElement("div");
        holder.id = "holder";
        if (window.form) holder.append(window.form.node);
        document.getElementById("view").replaceChildren(holder);
        window.form && (window.form.node.open = true);
    }}""",
        [descriptors, values or {}],
    )


def read(phone) -> dict[str, Any]:
    return phone.evaluate("window.form.read()")


def test_every_kind_is_drawn_and_a_kind_from_a_newer_pc_is_left_out(phone) -> None:
    build(phone, SET)

    form = phone.locator("#holder details.adjust")
    expect(form.get_by_label("Denoise", exact=True)).to_have_attribute("type", "number")
    expect(form.get_by_label("Steps", exact=True)).to_have_attribute("inputmode", "numeric")
    expect(form.locator(".setting-name").nth(2)).to_have_text("Length (s)")
    expect(form.get_by_label("Sampler", exact=True).locator("option")).to_have_text(
        ["Euler (current)", "Euler", "<b>x</b> ⚠"]
    )
    expect(form.get_by_label("Seed", exact=True)).to_be_visible()
    expect(form.get_by_label("Add to prompt", exact=True)).to_have_js_property("tagName", "INPUT")
    expect(form.get_by_label("Prompt", exact=True)).to_have_js_property("tagName", "TEXTAREA")
    expect(form.get_by_label("I confirm the content is not explicit")).to_have_attribute(
        "type", "checkbox"
    )
    expect(form.get_by_text("Mask brush")).to_have_count(0)
    expect(form.get_by_text("Not enough change? Raise Denoise.")).to_be_visible()
    assert read(phone) == {}
    assert phone.evaluate("window.form.version") == 3


def test_advanced_settings_wait_under_more(phone) -> None:
    build(phone, SET)

    more = phone.locator("#holder details.more-settings")
    expect(more.locator("summary")).to_have_text("More")
    upscale = more.get_by_label("Upscale", exact=True)
    expect(upscale).to_be_hidden()
    expect(phone.locator("#holder .adjust > .setting")).to_have_count(
        8
    )  # the basic ones, the tick among them
    more.locator("summary").click()
    more.get_by_text("Upscale", exact=True).click()  # the words tick the box too: a bigger target
    expect(upscale).to_be_checked()
    assert read(phone) == {"upscale": True}


def test_the_form_reads_only_what_differs_from_the_pcs_own(phone) -> None:
    build(phone, SET)

    phone.get_by_label("Denoise", exact=True).fill("0.55")
    phone.get_by_label("Sampler", exact=True).select_option("x")
    phone.get_by_label("Seed", exact=True).select_option("random")
    phone.get_by_label("Prompt", exact=True).fill("golden\nhour")

    assert read(phone) == {
        "denoise": 0.55,
        "sampler": "x",
        "seed": "random",
        "prompt": "golden hour",
    }
    assert phone.evaluate("window.changes") > 0
    expect(phone.locator("#holder summary").first).to_have_text("Adjust options (4 changed)")


def test_a_tick_the_pc_requires_is_never_filled_in_for_the_owner(phone) -> None:
    build(phone, SET, {"attest": True, "denoise": 0.5})

    tick = phone.get_by_label("I confirm the content is not explicit")
    expect(tick).not_to_be_checked()
    expect(phone.get_by_label("Denoise", exact=True)).to_have_value("0.5")
    assert phone.evaluate("window.form.unticked()") == ["I confirm the content is not explicit"]
    tick.check()
    assert phone.evaluate("window.form.unticked()") == []
    assert read(phone)["attest"] is True


def test_a_tick_is_not_kept_for_the_next_time(phone) -> None:
    # What is remembered is sent with the next ask before any form is drawn, so a tick must never be in it.
    build(phone, SET)
    phone.get_by_label("I confirm the content is not explicit").check()
    phone.get_by_label("Denoise", exact=True).fill("0.5")

    kept = phone.evaluate(
        f"""async () => {{ {LOAD}
        const {{ remember, remembered }} = await load("controls.js");
        remember("another_model", window.form.read());
        return remembered("another_model");
    }}"""
    )

    assert kept == {"denoise": 0.5}
    assert read(phone) == {"denoise": 0.5, "attest": True}, "this ask still carries the tick"


def test_a_set_with_a_required_tick_is_open_so_the_tick_is_seen(phone) -> None:
    open_page(phone)
    opened = phone.evaluate(
        f"""async (descriptors) => {{ {LOAD}
        const {{ settingFields }} = await load("controls.js");
        const closed = settingFields({{ ...descriptors, settings: descriptors.settings.slice(0, 2) }}).node.open;
        return [closed, settingFields(descriptors).node.open];
    }}""",
        SET,
    )

    assert opened == [False, True]


def test_without_a_pc_value_a_switch_can_be_left_as_the_image_has_it(phone) -> None:
    build(
        phone,
        {"target": "t", "settings": [{"key": "upscale", "label": "Upscale", "kind": "toggle"}]},
    )

    switch = phone.get_by_label("Upscale", exact=True)
    expect(switch.locator("option")).to_have_text(["As the picture has it", "On", "Off"])
    assert read(phone) == {}
    switch.select_option("off")
    assert read(phone) == {"upscale": False}


def test_a_set_of_only_unknown_kinds_draws_nothing(phone) -> None:
    build(phone, {"target": "t", "settings": [{"key": "mask", "label": "Mask", "kind": "brush"}]})

    assert phone.evaluate("window.form") is None


def apply(phone, payload: dict[str, Any]) -> None:
    phone.evaluate(
        f"""async (payload) => {{ {LOAD}
        const {{ bus }} = await load("bus.js");
        bus.emit("form:apply", payload);
    }}""",
        payload,
    )


def test_an_applied_set_of_values_fills_the_form_marks_it_and_never_ticks(phone) -> None:
    build(phone, SET)

    apply(phone, {"target": "run_pack", "values": {"denoise": 0.9}, "note": "from_recipe"})
    assert read(phone) == {}  # another form's target
    apply(
        phone,
        {
            "target": "another_model",
            "values": {
                "denoise": 0.45,
                "sampler": "x",
                "seed": 7,
                "upscale": True,
                "attest": True,
                "nope": 1,
            },
            "note": "from_recipe",
        },
    )

    assert read(phone) == {"denoise": 0.45, "sampler": "x", "seed": 7, "upscale": True}
    expect(phone.get_by_label("I confirm the content is not explicit")).not_to_be_checked()
    expect(phone.locator("#holder .setting-from")).to_have_text(["from recipe"] * 4)
    assert phone.evaluate("window.changes") > 0
    phone.get_by_role("button", name="Reset to defaults").click()
    expect(phone.locator("#holder .setting-from")).to_have_count(0)


def test_a_form_offers_the_buttons_other_packages_contribute(phone) -> None:
    open_page(phone)
    phone.evaluate(
        f"""async (descriptors) => {{ {LOAD}
        const {{ slots }} = await load("slots.js");
        const {{ settingFields }} = await load("controls.js");
        const {{ el }} = await load("dom.js");
        window.seen = null;
        slots.contribute("form.tools", (context) => {{
            window.seen = context;
            return el("button", {{ type: "button", text: "Save as recipe" }});
        }});
        const form = settingFields(descriptors, {{ steps: 40 }}, {{ context: {{ item: {{ library_id: "lib-1" }} }} }});
        form.node.open = true;
        document.getElementById("view").replaceChildren(form.node);
    }}""",
        SET,
    )

    expect(phone.get_by_role("button", name="Save as recipe")).to_be_visible()
    assert phone.evaluate(
        "[window.seen.target, window.seen.item.library_id, window.seen.read()]"
    ) == [
        "another_model",
        "lib-1",
        {"steps": 40},
    ]
