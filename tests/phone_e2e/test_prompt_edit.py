"""PHONE-CONTROL P2 (CTL-PROMPT) in a real browser: edit a picture's prompt, read the diff, queue it, or queue it away."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, label, open_action, pair, ready, wait_for

POSITIVE = "a lighthouse, golden hour, <b>x</b>"
NEGATIVE = "blurry"
OWN = ("mode", "positive", "negative")


def descriptors(mode: str, *, values: dict | None = None, modes=("regenerate", "rework")) -> dict:
    """The PC's ``prompt_edit`` set (``src/app/phone_control/prompt_edit.py``); ``values`` are the recorded prompts."""

    labels = {
        "regenerate": "Regenerate",
        "rework": "Rework this picture",
        "klein_edit": "Edit with Klein",
        "edit": "Edit with Ideogram 4.6",
        "qwen_edit": "Edit with Qwen",
    }
    entries = [
        {
            "key": "mode",
            "label": "How",
            "kind": "choice",
            "choices": [{"id": name, "label": labels[name], "warnings": []} for name in modes],
        },
        {"key": "positive", "label": "Prompt", "kind": "text", "max_length": 4000},
        {"key": "negative", "label": "Negative prompt", "kind": "text", "max_length": 2000},
    ]
    if mode == "rework":
        entries.append(
            {
                "key": "denoise",
                "label": "Denoise",
                "kind": "number",
                "min": 0.05,
                "max": 1.0,
                "step": 0.05,
            }
        )
    elif mode == "regenerate":
        entries += [
            {"key": "steps", "label": "Steps", "kind": "integer", "min": 1, "max": 150},
            {"key": "seed", "label": "Seed", "kind": "seed", "default": "keep"},
        ]
    if values is not None:
        entries[0]["default"] = mode
        entries[1]["value"] = values["positive"]
        entries[2]["value"] = values["negative"]
    return {"action": "prompt_edit", "settings_version": 1, "settings": entries}


def summary(gateway, revision: str, changes: list[dict] | None = None) -> dict:
    body = {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "prompt_edit",
        "revision": revision,
        "title": "Regenerate with your prompt",
        "lines": ["A new picture from this picture's recipe."],
        "job_count": 1,
        "queue_position": "last",
        "warnings": [],
    }
    if changes:
        body["changes"] = changes
    return body


DIFF = [
    {"key": "positive", "label": "Prompt", "from": "", "to": "in the snow"},
    {"key": "positive_removed", "label": "Prompt", "from": "golden hour", "to": "removed"},
]


def actions(gateway, step: str) -> list[dict]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "action_request" and record["action_request"]["params"]["step"] == step
    ]


def unanswered(gateway, step: str, page=None) -> dict:
    (found,) = wait_for(lambda: actions(gateway, step), what=f"a {step} request", page=page)
    return found


def prepared(gateway, record, mode: str = "regenerate", **values) -> None:
    gateway.acknowledge(
        record["record_id"],
        receipt={
            "action_summary": summary(gateway, "a" * 64),
            "settings": descriptors(
                mode, values={"positive": POSITIVE, "negative": NEGATIVE, **values}
            ),
        },
    )


EDIT_FORMS = [(f"prompt_edit_{mode}", mode) for mode in ("klein_edit", "edit", "qwen_edit")]
EDIT_MODES = pytest.mark.parametrize("mode", ["klein_edit", "edit", "qwen_edit"])


def publish_sections(gateway, *, edit: bool = False) -> None:
    sets = []
    forms = [("prompt_edit", "regenerate"), ("prompt_edit_rework", "rework")]
    for target, mode in [*forms, *(EDIT_FORMS if edit else [])]:
        found = descriptors(mode)
        found = {**found, "target": target}
        if target != "prompt_edit":
            found.pop("action")
        sets.append(found)
    body = {"sets": sets}
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/settings",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "settings",
            "revision": "e" * 64,
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def pc_there(gateway) -> None:
    """The PC has just asked for its outbox, so the phone knows it is there."""

    gateway.outbox_page()


def open_review(phone, gateway, *, edit: bool = False) -> list[dict[str, str]]:
    items = [gateway.publish("one"), gateway.publish("two", colour=1)]
    publish_sections(gateway, edit=edit)
    pc_there(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (2)").click()
    ready(phone)
    return items


def test_editing_the_prompt_shows_the_diff_and_queues_it(phone, gateway) -> None:
    open_review(phone, gateway)

    open_action(phone, "Edit prompt")
    first = unanswered(gateway, "prepare")
    assert first["action_request"] == {"action": "prompt_edit", "params": {"step": "prepare"}}
    prepared(gateway, first)

    # The whole prompt and negative prompt, with Regenerate pressed and the settings under them; text stays text.
    prompt = phone.get_by_label("Prompt", exact=True)
    expect(prompt).to_have_value(POSITIVE)
    expect(phone.get_by_label("Negative prompt")).to_have_value(NEGATIVE)
    expect(phone.get_by_role("button", name="Regenerate", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    assert phone.locator(".sheet b").count() == 0
    section = phone.locator(".sheet details.adjust")
    section.locator("summary").click()
    phone.get_by_label("Steps", exact=True).fill("40")
    prompt.fill("a lighthouse, <b>x</b>, in the snow")

    hook(phone, "flow.check").click()
    second = unanswered(gateway, "prepare")
    assert second["action_request"]["params"] == {
        "step": "prepare",
        "settings": {
            "steps": 40,
            "positive": "a lighthouse, <b>x</b>, in the snow",
            "mode": "regenerate",
        },
    }
    gateway.acknowledge(
        second["record_id"],
        receipt={
            "action_summary": summary(gateway, "b" * 64, DIFF),
            "settings": descriptors(
                "regenerate", values={"positive": POSITIVE, "negative": NEGATIVE}
            ),
        },
    )
    expect(phone.get_by_text("Prompt: + in the snow")).to_be_visible()
    expect(phone.get_by_text("Prompt golden hour → removed")).to_be_visible()

    # Back keeps what was typed.
    hook(phone, "flow.back").click()
    expect(phone.get_by_label("Prompt", exact=True)).to_have_value(
        "a lighthouse, <b>x</b>, in the snow"
    )
    hook(phone, "flow.check").click()
    third = unanswered(gateway, "prepare")
    gateway.acknowledge(
        third["record_id"], receipt={"action_summary": summary(gateway, "c" * 64, DIFF)}
    )
    hook(phone, "flow.go").click()
    confirmed = unanswered(gateway, "confirm")
    params = confirmed["action_request"]["params"]
    assert params == {
        "step": "confirm",
        "prepared_record": third["record_id"],
        "summary_revision": "c" * 64,
    }
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={"job_ids": ["a" * 32], "action_summary": summary(gateway, "c" * 64, DIFF)},
    )
    expect(phone.get_by_role("heading", name="Edit prompt: queued")).to_be_visible()


def test_rework_asks_for_its_own_form_and_keeps_the_typed_prompt(phone, gateway) -> None:
    open_review(phone, gateway)
    open_action(phone, "Edit prompt")
    prepared(gateway, unanswered(gateway, "prepare"))
    phone.get_by_label("Prompt", exact=True).fill("a blue heron")

    phone.get_by_role("button", name="Rework this picture").click()
    switched = unanswered(gateway, "prepare")
    assert switched["action_request"]["params"] == {
        "step": "prepare",
        "settings": {"mode": "rework"},
    }
    prepared(gateway, switched, "rework")

    expect(phone.get_by_label("Prompt", exact=True)).to_have_value("a blue heron")
    expect(phone.get_by_label("Negative prompt")).to_have_value(NEGATIVE)
    expect(phone.get_by_role("button", name="Rework this picture")).to_have_attribute(
        "aria-pressed", "true"
    )
    # Emptying the prompt never leaves the phone.
    phone.get_by_label("Prompt", exact=True).fill("")
    hook(phone, "flow.check").click()
    expect(phone.get_by_text("The prompt cannot be empty.")).to_be_visible()
    assert not actions(gateway, "prepare")

    phone.get_by_label("Prompt", exact=True).fill("a blue heron")
    phone.get_by_label("Negative prompt").fill("")
    hook(phone, "flow.check").click()
    checked = unanswered(gateway, "prepare")
    assert checked["action_request"]["params"]["settings"] == {
        "positive": "a blue heron",
        "negative": "",
        "mode": "rework",
    }
    gateway.acknowledge(
        checked["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "prompt_required"},
    )
    expect(
        phone.get_by_text("there are no words to use for the prompt", exact=False)
    ).to_be_visible()
    hook(phone, "flow.back").click()
    expect(phone.get_by_label("Prompt", exact=True)).to_have_value("a blue heron")


def test_an_edit_made_offline_waits_and_is_sent_once(phone, gateway) -> None:
    open_review(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.settings'))"),
        what="the settings section on the phone",
        page=phone,
    )
    # One look while the PC answers, so the phone has the prompt; then nothing is reachable.
    open_action(phone, "Edit prompt")
    prepared(gateway, unanswered(gateway, "prepare"))
    expect(phone.get_by_label("Prompt", exact=True)).to_have_value(POSITIVE)
    phone.locator(".sheet").get_by_role("button", name="Close", exact=True).click()
    gateway.stop()

    open_action(phone, "Edit prompt")
    expect(
        phone.get_by_text("This is the prompt as last read from it.", exact=False)
    ).to_be_visible()
    expect(phone.get_by_label("Prompt", exact=True)).to_have_value(POSITIVE)
    hook(phone, "flow.check").click()
    expect(phone.get_by_text("Change the prompt or a setting first.")).to_be_visible()
    phone.get_by_label("Prompt", exact=True).fill("a lighthouse in the snow")
    phone.locator(".sheet details.adjust summary").click()
    phone.get_by_label("Steps", exact=True).fill("40")
    hook(phone, "flow.check").click()
    expect(phone.locator("#toast")).to_have_text("Saved; the PC runs it when it can")

    gateway.start()
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    queued = wait_for(
        lambda: actions(gateway, "queue"), what="the waiting edit", timeout=40, page=phone
    )
    assert [record["action_request"]["params"] for record in queued] == [
        {"step": "queue", "settings": {"steps": 40, "positive": "a lighthouse in the snow"}}
    ]
    gateway.acknowledge(
        queued[0]["record_id"],
        receipt={"job_ids": ["a" * 32], "action_summary": summary(gateway, "d" * 64, DIFF)},
    )
    assert not actions(gateway, "queue")


def test_a_picture_whose_prompt_the_phone_never_read_can_still_be_edited_away(
    phone, gateway
) -> None:
    open_review(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.settings'))"),
        what="the settings section on the phone",
        page=phone,
    )
    gateway.stop()

    open_action(phone, "Edit prompt")
    expect(
        phone.get_by_text("this picture's prompt is not on this phone", exact=False)
    ).to_be_visible()
    expect(phone.get_by_label("Prompt", exact=True)).to_have_value("")
    phone.get_by_role("button", name="Rework this picture").click()
    phone.get_by_label("Prompt", exact=True).fill("a blue heron")
    hook(phone, "flow.check").click()

    gateway.start()
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    queued = wait_for(
        lambda: actions(gateway, "queue"), what="the waiting edit", timeout=40, page=phone
    )
    assert queued[0]["action_request"]["params"]["settings"] == {
        "positive": "a blue heron",
        "mode": "rework",
    }


@EDIT_MODES
def test_a_picture_edit_takes_an_instruction_and_nothing_else(phone, gateway, mode) -> None:
    open_review(phone, gateway)
    open_action(phone, "Edit prompt")
    modes = ("regenerate", "rework", "klein_edit", "edit", "qwen_edit")
    first = unanswered(gateway, "prepare")
    gateway.acknowledge(
        first["record_id"],
        receipt={
            "action_summary": summary(gateway, "a" * 64),
            "settings": descriptors(
                "regenerate", values={"positive": POSITIVE, "negative": NEGATIVE}, modes=modes
            ),
        },
    )
    phone.locator("[data-prompt=positive]").fill("a blue heron")
    hook(phone, f"prompt.mode-{mode}").click()
    switched = unanswered(gateway, "prepare")
    assert switched["action_request"]["params"]["settings"] == {"mode": mode}
    # The PC has no instruction yet: it answers with the form.
    form = descriptors(mode, values={"positive": "", "negative": ""}, modes=modes)
    gateway.acknowledge(
        switched["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "prompt_required",
            "settings": {**form, "hint": "Sides from 256 to 1536 pixels."},
        },
    )

    box = phone.locator("[data-prompt=positive]")
    expect(box).to_have_value("")  # the edited prompt is not an instruction
    expect(hook(phone, "prompt.hint")).to_have_text("Sides from 256 to 1536 pixels.")
    help_id = {"klein_edit": "klein", "edit": "ideogram", "qwen_edit": "qwen"}[mode]
    expect(phone.locator(f"[data-help='image.edit.{help_id}']")).to_have_count(1)
    expect(phone.locator(".prompt-field")).to_have_text(["What to change"])
    expect(phone.locator("[data-prompt=negative]")).to_have_count(0)
    hook(phone, "flow.check").click()
    expect(phone.locator(".sheet .error:visible")).to_have_text("Say what to change.")
    box.fill("make the bicycle red")
    hook(phone, "flow.check").click()
    checked = unanswered(gateway, "prepare")
    assert checked["action_request"]["params"]["settings"] == {
        "positive": "make the bicycle red",
        "mode": mode,
    }
    gateway.acknowledge(
        checked["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "setting_invalid",
            "settings": {
                "action": "prompt_edit",
                "settings_version": 1,
                "settings": [],
                "hint": "The picture to edit is 4000x3000, which is too large.",
            },
        },
    )
    expect(phone.locator(".sheet")).to_contain_text("The picture to edit is 4000x3000")
    hook(phone, "flow.back").click()
    expect(phone.locator("[data-prompt=positive]")).to_have_value("make the bicycle red")


def test_words_typed_under_one_kind_of_mode_come_back_with_it(phone, gateway) -> None:
    open_review(phone, gateway)
    open_action(phone, "Edit prompt")
    modes = ("regenerate", "rework", "klein_edit")

    def answer(mode: str, **values) -> None:
        record = unanswered(gateway, "prepare")
        assert record["action_request"]["params"].get("settings", {"mode": mode}) == {"mode": mode}
        found = {"positive": POSITIVE, "negative": NEGATIVE, **values}
        gateway.acknowledge(
            record["record_id"],
            receipt={
                "action_summary": summary(gateway, "a" * 64),
                "settings": descriptors(mode, values=found, modes=modes),
            },
        )

    box = phone.locator("[data-prompt=positive]")
    answer("regenerate")
    box.fill("a blue heron")
    hook(phone, "prompt.mode-klein_edit").click()
    answer("klein_edit", positive="", negative="")
    expect(box).to_have_value("")
    box.fill("make the bicycle red")

    hook(phone, "prompt.mode-regenerate").click()
    answer("regenerate")
    expect(box).to_have_value("a blue heron")  # not the picture's own prompt again

    hook(phone, "prompt.mode-klein_edit").click()
    answer("klein_edit", positive="", negative="")
    expect(box).to_have_value("make the bicycle red")


def test_words_typed_away_come_back_with_their_kind_of_mode(phone, gateway) -> None:
    open_review(phone, gateway, edit=True)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.settings'))"),
        what="the settings section on the phone",
        page=phone,
    )
    gateway.stop()
    open_action(phone, "Edit prompt")
    box = phone.locator("[data-prompt=positive]")
    box.fill("a blue heron")
    hook(phone, "prompt.mode-klein_edit").click()
    expect(box).to_have_value("")
    box.fill("make the bicycle red")

    hook(phone, "prompt.mode-rework").click()
    expect(box).to_have_value("a blue heron")
    hook(phone, "prompt.mode-klein_edit").click()
    expect(box).to_have_value("make the bicycle red")
    gateway.start()


def test_a_switch_the_pc_is_too_busy_for_keeps_the_words(phone, gateway) -> None:
    open_review(phone, gateway)
    open_action(phone, "Edit prompt")
    prepared(gateway, unanswered(gateway, "prepare"))
    phone.locator("[data-prompt=positive]").fill("a blue heron")

    busy = {"status": 429, "content_type": "application/json", "body": '{"error": "rate_limited"}'}
    phone.route("**/api/actions", lambda route: route.fulfill(**busy))
    hook(phone, "prompt.mode-rework").click()

    hook(phone, "flow.back").click()  # the message alone, with only Close, cost the words
    expect(phone.locator("[data-prompt=positive]")).to_have_value("a blue heron")
    phone.unroute("**/api/actions")


@EDIT_MODES
def test_a_picture_edit_made_offline_waits_as_an_edit(phone, gateway, mode) -> None:
    open_review(phone, gateway, edit=True)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.settings'))"),
        what="the settings section on the phone",
        page=phone,
    )
    gateway.stop()
    open_action(phone, "Edit prompt")
    phone.locator("[data-prompt=positive]").fill("a blue heron")
    hook(phone, f"prompt.mode-{mode}").click()
    expect(phone.locator("[data-prompt=positive]")).to_have_value("")
    phone.locator("[data-prompt=positive]").fill("make the bicycle red")
    hook(phone, "flow.check").click()

    gateway.start()
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    queued = wait_for(
        lambda: actions(gateway, "queue"), what="the waiting edit", timeout=40, page=phone
    )
    assert queued[0]["action_request"]["params"]["settings"] == {
        "positive": "make the bicycle red",
        "mode": mode,
    }


def test_a_phone_without_the_queue_grant_is_offered_no_editor(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)

    expect(phone.get_by_role("button", name="Edit prompt")).to_have_count(0)


def made_with(*, reason: str = "") -> dict:
    """The PC's "Made with" (``src/app/phone_control/klein_engine.py``): a choice, or a fixed Forge with the reason."""

    entry = {"key": "engine", "label": "Made with"}
    if reason:
        return {**entry, "kind": "fixed", "default": "Forge", "help": reason}
    choices = [("forge_webui", "Forge"), ("comfyui", "ComfyUI")]
    return {
        **entry,
        "kind": "choice",
        "default": "forge_webui",
        "choices": [{"id": name, "label": text, "warnings": []} for name, text in choices],
    }


def open_klein(phone, gateway, engine: dict | None) -> list[dict[str, str]]:
    """The Klein editor, whose form has ``engine``; ``None`` is a PC from before "Made with"."""

    items = open_review(phone, gateway)
    open_action(phone, "Edit prompt")
    form = descriptors("klein_edit", values={"positive": "", "negative": ""}, modes=("klein_edit",))
    form["settings"] += [engine] if engine else []
    gateway.acknowledge(
        unanswered(gateway, "prepare")["record_id"],
        receipt={"action_summary": summary(gateway, "a" * 64), "settings": form},
    )
    phone.locator("[data-prompt=positive]").fill("make the coat blue")
    return items


def test_a_klein_edit_with_comfyui_takes_a_second_picture(phone, gateway) -> None:
    items = open_klein(phone, gateway, made_with())
    engine = hook(phone, "prompt.made-with")
    expect(engine).to_have_value("forge_webui")
    expect(engine.locator("option")).to_have_text(["Forge", "ComfyUI"])
    expect(hook(phone, "prompt.second")).to_be_hidden()

    engine.select_option("comfyui")
    expect(hook(phone, "prompt.second-note")).to_have_text(label("prompt.second_none"))
    hook(phone, "prompt.second-open").click()
    hook(phone, "prompt.second-pick").first.click()
    expect(hook(phone, "prompt.second-chosen")).to_be_visible()
    hook(phone, "flow.check").click()

    checked = unanswered(gateway, "prepare", phone)
    settings = checked["action_request"]["params"]["settings"]
    picked = {(item["library_id"], item["sha256"]) for item in items}
    assert (settings.pop("second_library_id"), settings.pop("second_sha256")) in picked
    assert settings == {"positive": "make the coat blue", "mode": "klein_edit", "engine": "comfyui"}

    # Back is the form as it was; without the picture, and then with Forge, nothing of it is sent.
    gateway.acknowledge(
        checked["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "setting_invalid"},
    )
    hook(phone, "flow.back").click()
    expect(hook(phone, "prompt.second-chosen")).to_be_visible()
    hook(phone, "prompt.second-remove").click()
    expect(hook(phone, "prompt.second-chosen")).to_have_count(0)
    engine.select_option("forge_webui")
    expect(hook(phone, "prompt.second")).to_be_hidden()
    hook(phone, "flow.check").click()
    plain = unanswered(gateway, "prepare", phone)
    assert plain["action_request"]["params"]["settings"] == {
        "positive": "make the coat blue",
        "mode": "klein_edit",
    }


def test_the_reason_is_shown_when_comfyui_cannot_make_a_klein_edit(phone, gateway) -> None:
    reason = "ComfyUI cannot be chosen: ComfyUI is not set up on the PC."
    open_klein(phone, gateway, made_with(reason=reason))

    expect(hook(phone, "prompt.made-with-fixed")).to_contain_text("Made with: Forge")
    expect(hook(phone, "prompt.made-with-fixed")).to_contain_text(reason)
    expect(hook(phone, "prompt.made-with")).to_have_count(0)


def test_a_pc_from_before_made_with_shows_nothing_of_it(phone, gateway) -> None:
    open_klein(phone, gateway, None)

    expect(hook(phone, "prompt.made-with")).to_have_count(0)
    expect(hook(phone, "prompt.second")).to_have_count(0)
