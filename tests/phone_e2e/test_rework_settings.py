"""PHONE-REWORK-KNOBS in a real browser: adjust a rework's settings, see "original → new", and queue it while away."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, SCHEMA_VERSION, hook, open_action, pair, ready, wait_for

LINE = "Denoise 0.31 → 0.55"


def denoise_change(to: str) -> dict:
    """A summary's change entry (PHONE-CONTROL 5.5); the page writes the line from it."""

    return {"key": "ad_denoise", "label": "Denoise", "from": "0.31", "to": to}


WORDS = {
    "key": "prompt_extra",
    "label": "Add to prompt",
    "from": "",
    "to": "<b>x</b>",
    "note": "clamped",
}

#: What the PC says a face fix may change. ``mask`` is a kind this page does not know: it must be left out.
FIX_FACE = {
    "action": "fix_face",
    "settings_version": 1,
    "hint": "Barely changed? Raise Denoise.",
    "settings": [
        {
            "key": "ad_denoise",
            "label": "Denoise",
            "kind": "number",
            "min": 0.05,
            "max": 1.0,
            "step": 0.05,
            "default": 0.31,
            "help": "How much the redrawn area may change.",
        },
        # A choice is {id, label, warnings}; a plain string is accepted too (PHONE-CONTROL 5.9).
        {
            "key": "sampler",
            "label": "Sampler",
            "kind": "choice",
            "choices": ["Euler", {"id": "other", "label": "<b>x</b>", "warnings": []}],
        },
        {"key": "seed", "label": "Seed", "kind": "seed", "default": "keep"},
        {"key": "prompt_extra", "label": "Add to prompt", "kind": "text", "max_length": 400},
        {"key": "mask", "label": "Mask brush", "kind": "brush"},
    ],
}


def summary(gateway, revision: str, changes: list[dict] | None = None) -> dict:
    body = {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "fix_face",
        "revision": revision,
        "title": "Fix face",
        "lines": ["ADetailer face pass on this image"],
        "job_count": 1,
        "queue_position": "next",
        "warnings": [],
    }
    if changes:
        body["changes"] = changes
    return body


def actions(gateway, step: str) -> list[dict]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "action_request" and record["action_request"]["params"]["step"] == step
    ]


def unanswered(gateway, step: str) -> dict:
    """The one request of ``step`` the PC has not answered yet (answered ones leave the outbox)."""

    (found,) = wait_for(lambda: actions(gateway, step), what=f"a {step} request")
    return found


def publish_catalog(gateway) -> None:
    catalog = {
        "schema_version": SCHEMA_VERSION,
        "type": "choice_catalog",
        "published_at": gateway.clock.stamp(),
        "models": [],
        "warnings": [],
        "ratios": [],
        "video": {"available": False},
        "image_backend_ready": True,
        "truncated": False,
        "settings_version": 1,
        # The catalog names no image, so it states no current values.
        "actions": [
            {
                **FIX_FACE,
                "settings": [
                    {key: value for key, value in item.items() if key != "default"}
                    for item in FIX_FACE["settings"]
                ],
            }
        ],
    }
    response = gateway.sync.put("/sync/v1/choice-catalog", json=catalog)
    assert response.status_code == 200, response.text


def test_changing_denoise_shows_the_pcs_new_summary_before_it_can_be_queued(phone, gateway) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (2)").click()
    ready(phone)

    open_action(phone, "Fix face")
    first = unanswered(gateway, "prepare")
    assert "settings" not in first["action_request"]["params"]
    resolved = {
        "ad_denoise": {"value": 0.22, "source": "recorded"},
        "seed": {"value": "random", "source": "default"},
    }
    gateway.acknowledge(
        first["record_id"],
        receipt={
            "action_summary": {**summary(gateway, "a" * 64), "settings_resolved": resolved},
            "settings": FIX_FACE,
        },
    )

    # Collapsed until opened; every field says its default and what it does; an unknown kind is not drawn.
    section = phone.locator(".sheet details.adjust")
    expect(section.locator("summary")).to_have_text("Adjust options")
    expect(phone.get_by_label("Denoise", exact=True)).to_be_hidden()
    section.locator("summary").click()
    denoise = phone.get_by_label("Denoise", exact=True)
    expect(denoise).to_have_value("0.31")
    # This picture's own value, then the value the PC will use; a value the picture did not record is not
    # passed off as the picture's.
    expect(
        section.get_by_text(
            "This picture 0.22. Default 0.31. How much the redrawn area may change."
        )
    ).to_be_visible()
    expect(section.get_by_text("This picture random")).to_have_count(0)
    phone.get_by_label("Sampler", exact=True).select_option("other")
    phone.get_by_label("Sampler", exact=True).select_option("")
    expect(section.get_by_text("Barely changed? Raise Denoise.")).to_be_visible()
    expect(section.get_by_text("Mask brush")).to_have_count(0)
    assert phone.locator(".sheet b").count() == 0  # S7: PC text is text

    denoise.fill("0.55")
    expect(phone.get_by_role("button", name="Queue", exact=True)).to_be_hidden()
    expect(section.locator("summary")).to_have_text("Adjust options (1 changed)")
    phone.get_by_role("button", name="Check the changes").click()
    second = unanswered(gateway, "prepare")
    assert second["action_request"]["params"] == {
        "step": "prepare",
        "settings": {"ad_denoise": 0.55},
    }
    gateway.acknowledge(
        second["record_id"],
        receipt={
            "action_summary": summary(gateway, "b" * 64, [denoise_change("0.55"), WORDS]),
            "settings": FIX_FACE,
        },
    )
    expect(phone.get_by_text(LINE)).to_be_visible()
    expect(phone.get_by_text("Add to prompt: + <b>x</b> (clamped)")).to_be_visible()
    assert phone.locator(".sheet b").count() == 0

    phone.get_by_role("button", name="Queue", exact=True).click()
    confirmed = unanswered(gateway, "confirm")
    params = confirmed["action_request"]["params"]
    assert params["prepared_record"] == second["record_id"]
    assert params["summary_revision"] == "b" * 64
    assert "settings" not in params
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "job_ids": ["a" * 32],
            "action_summary": summary(gateway, "b" * 64, [denoise_change("0.55")]),
        },
    )
    expect(phone.get_by_role("heading", name="Fix face: queued")).to_be_visible()
    phone.locator(".sheet").get_by_role("button", name="Close", exact=True).click()

    # The next item is asked with the values last used; a PC that refuses them offers the way out.
    ready(phone)
    open_action(phone, "Fix face")
    third = unanswered(gateway, "prepare")
    assert third["action_request"]["params"]["settings"] == {"ad_denoise": 0.55}
    gateway.acknowledge(
        third["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "setting_unknown"},
    )
    expect(phone.get_by_text("does not know one of these options", exact=False)).to_be_visible()
    phone.get_by_role("button", name="Reset to defaults and ask again").click()
    fourth = unanswered(gateway, "prepare")
    assert "settings" not in fourth["action_request"]["params"]


def test_a_rework_made_offline_keeps_its_settings_and_sends_them_later(phone, gateway) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    publish_catalog(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (2)").click()
    ready(phone)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.catalog'))"),
        what="the catalog on the phone",
    )
    gateway.stop()

    open_action(phone, "Fix face")
    section = phone.locator(".sheet details.adjust")
    section.locator("summary").click()
    denoise = phone.get_by_label("Denoise", exact=True)
    expect(denoise).to_have_attribute("placeholder", "As the picture has it")
    denoise.fill("0.7")
    phone.get_by_label("Seed", exact=True).select_option("number")
    phone.get_by_label("Seed number").fill("12345")
    phone.get_by_label("Add to prompt", exact=True).fill("golden hour")
    phone.get_by_role("button", name="Queue when the PC is back").click()
    expect(phone.locator("#toast")).to_have_text("Saved; the PC runs it when it can")

    gateway.start()
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    queued = wait_for(
        lambda: actions(gateway, "queue"), what="the waiting request", timeout=40, page=phone
    )[0]
    assert queued["action_request"]["params"] == {
        "step": "queue",
        "settings": {"ad_denoise": 0.7, "seed": 12345, "prompt_extra": "golden hour"},
    }
    hook(phone, "triage.more").click()  # the header's "waiting for PC" is under More here
    hook(phone, "triage.more-waiting").click()
    expect(
        phone.get_by_text("Denoise 0.7 · Seed 12345 · Add to prompt golden hour")
    ).to_be_visible()

    # The PC is back: the next ask carries the values last used, and Reset asks again without them.
    gateway.acknowledge(
        queued["record_id"],
        receipt={
            "job_ids": ["a" * 32],
            "action_summary": summary(gateway, "c" * 64, [denoise_change("0.7")]),
        },
    )
    phone.reload()
    hook(
        phone, "queued.waiting"
    ).click()  # PHONE-UX-14C: an answered request leaves the Queue tab's own list
    expect(phone.get_by_text("Denoise 0.31 → 0.7")).to_be_visible()
    phone.goto(f"/#/triage/{RUN}")
    ready(phone)
    open_action(phone, "Fix face")
    asked = unanswered(gateway, "prepare")
    assert (
        asked["action_request"]["params"]["settings"]
        == queued["action_request"]["params"]["settings"]
    )
    gateway.acknowledge(
        asked["record_id"],
        receipt={
            "action_summary": summary(gateway, "d" * 64, [denoise_change("0.55")]),
            "settings": FIX_FACE,
        },
    )
    section = phone.locator(".sheet details.adjust")
    expect(section.locator("summary")).to_have_text("Adjust options (3 changed)")
    section.locator("summary").click()
    section.get_by_role("button", name="Reset to defaults").click()
    expect(section.locator("summary")).to_have_text("Adjust options")
    expect(phone.get_by_label("Denoise", exact=True)).to_have_value("0.31")
    expect(phone.get_by_role("button", name="Queue", exact=True)).to_be_hidden()
    phone.get_by_role("button", name="Check the changes").click()
    assert "settings" not in unanswered(gateway, "prepare")["action_request"]["params"]


def test_the_compare_view_says_what_was_changed_for_the_rework(phone, gateway) -> None:
    original = gateway.publish("orig")
    result = gateway.publish(
        "result",
        run_id="20261125_120000_reprocess",
        parent=original,
        colour=2,
        info={"phone_settings": LINE},
    )
    pair(phone, gateway)
    phone.goto(f"/#/triage/{RUN}/{result['library_id']}")

    expect(phone.locator(".compare-changes")).to_have_text(f"Rework with {LINE}")
