"""A request made while the PC is away (RG-160), and every place the page then shows that it is waiting."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, SCHEMA_VERSION, hook, open_action, pair, ready, wait_for


def publish_catalog(gateway, *, image_backend_ready: bool = True) -> None:
    """What the PC offers while it is away. The PC never polls the outbox here, so the gateway has not seen it."""

    catalog = {
        "schema_version": SCHEMA_VERSION,
        "type": "choice_catalog",
        "published_at": gateway.clock.stamp(),
        "models": [{"id": "0123456789abcdef", "label": "juggernautXL.safetensors", "warnings": []}],
        "warnings": [],
        "ratios": [{"id": "1x1", "label": "Square 1:1"}],
        "video": {"available": True, "label": "Wan2.2 I2V"},
        "models_as_of": gateway.clock.stamp(),
        "image_backend_ready": image_backend_ready,
        "truncated": False,
    }
    response = gateway.sync.put("/sync/v1/choice-catalog", json=catalog)
    assert response.status_code == 200, response.text


def test_a_request_made_while_the_pc_is_away_waits_and_shows_everywhere(phone, gateway) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    publish_catalog(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    expect(phone.locator('[data-hook="core.status-chip"]')).to_be_hidden()
    phone.get_by_role("button", name="Review all (2)").click()
    ready(phone)

    open_action(phone, "Make clip")
    phone.get_by_role("button", name="Queue when the PC is back").click()
    expect(phone.locator("#toast")).to_have_text("Saved; the PC runs it when it can")
    expect(phone.locator("#state")).to_have_text("Not decided · request sent")
    expect(phone.locator('[data-hook="core.status-chip"]')).to_have_text("Sent (1)")
    order = phone.evaluate("[...document.querySelectorAll('#bar > *')].map((node) => node.id)")
    # PHONE-NAV: the title and the PC's line share the "heading" column.
    assert order == ["back", "heading", "status-chip"]

    # Deleting that item asks first, on the item and for the whole run.
    phone.get_by_role("button", name="Delete", exact=True).click()
    expect(phone.get_by_role("heading", name="Delete this picture?")).to_be_visible()
    phone.locator(".sheet").get_by_role("button", name="Close", exact=True).click()
    phone.goto(f"/#/run/{RUN}")
    expect(phone.locator(".grid .badge.waiting")).to_have_count(1)
    phone.get_by_role("button", name="Delete this run…").click()
    expect(phone.get_by_text("1 have a request waiting. Deleting cancels it.")).to_be_visible()
    phone.locator(".sheet").get_by_role("button", name="Close", exact=True).click()

    phone.locator('[data-hook="core.status-chip"]').click()
    expect(phone.locator("#title")).to_have_text("Queue")
    expect(hook(phone, "queue.section-phone")).to_have_text("From this phone")
    expect(phone.get_by_role("heading", name="Make clip")).to_be_visible()
    wait_for(
        lambda: [record for record in gateway.outbox() if record["kind"] == "action_request"],
        what="the waiting request at the gateway",
    )


def test_a_rework_queued_while_the_pc_is_away_moves_on_to_the_next_item(phone, gateway) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    publish_catalog(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (2)").click()
    ready(phone)

    open_action(phone, "Fix face")
    expect(phone.get_by_role("button", name="Face", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    phone.get_by_role("button", name="Queue when the PC is back").click()

    expect(hook(phone, "triage.position")).to_contain_text("2 / 2")
    expect(phone.locator(".sheet")).to_have_count(0)


def test_a_request_the_pc_answered_is_not_shown_as_waiting(phone, gateway) -> None:
    """PHONE-STUCK (2026-11-29): four clips the PC had taken, made and published were read as never having reached it.
    The header said "4 from PC", and the page headed "Sent" listed all four, each saying "Queued"."""

    gateway.publish("one")
    gateway.publish("two", colour=1)
    publish_catalog(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (2)").click()
    ready(phone)
    open_action(phone, "Make clip")
    phone.get_by_role("button", name="Queue when the PC is back").click()
    expect(phone.locator('[data-hook="core.status-chip"]')).to_have_text("Sent (1)")
    open_action(phone, "Fix face")
    phone.get_by_role("button", name="Queue when the PC is back").click()
    records = wait_for(
        lambda: (found := [r for r in gateway.outbox() if r["kind"] == "action_request"])
        and len(found) == 2
        and found,
        what="both waiting requests at the gateway",
    )
    clip, fix = (record["record_id"] for record in records)
    gateway.acknowledge(clip, receipt={"job_ids": ["a" * 32]})

    # One still waiting comes first, under its own title; the answered one is set apart below it.
    phone.goto("/#/requests")
    expect(phone.locator("#title")).to_have_text("Sent")
    expect(phone.locator('[data-hook="core.status-chip"]')).to_have_text("Sent (1)")
    expect(phone.locator("#answered-heading")).to_have_text("Answered by the PC (1)")
    expect(phone.locator("#view")).not_to_contain_text("Nothing is waiting.")
    order = phone.evaluate(
        "[...document.querySelectorAll('#view .request-row h2, #answered-heading')]"
        ".map((node) => node.textContent)"
    )
    assert order == ["Fix face", "Answered by the PC (1)", "Make clip"]

    # With everything answered the page no longer says anything waits, and neither does the header.
    gateway.acknowledge(fix, receipt={"job_ids": ["b" * 32]})
    phone.goto("/#/")
    phone.goto("/#/requests")
    expect(phone.locator("#title")).to_have_text("Answered by the PC")
    expect(
        phone.locator('[data-hook="core.status-chip"]')
    ).to_be_hidden()  # PHONE-UX-14A: answered is not pressing
    expect(phone.locator("#view")).to_contain_text("Nothing is waiting.")
    expect(phone.locator("#answered-heading")).to_have_text("Answered by the PC (2)")
    expect(phone.locator(".request-row p.muted")).to_have_text(["The PC queued 1 job"] * 2)

    for left in (1, 0):
        phone.locator(".request-row").first.get_by_role("button", name="Dismiss").click()
        expect(phone.locator(".request-row")).to_have_count(left)
    expect(phone.locator("#title")).to_have_text("Sent")
    expect(phone.locator("#answered-heading")).to_have_count(0)
    expect(phone.locator('[data-hook="core.status-chip"]')).to_be_hidden()


def test_a_request_the_pc_refused_or_warned_about_needs_the_owner(phone, gateway) -> None:
    """PHONE-UX-14C: both are listed under "Needs you" on the Queue tab, with their reason, until they are dismissed."""

    gateway.publish("one")
    gateway.publish("two", colour=1)
    publish_catalog(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    hook(phone, "inbox.review-all").click()
    ready(phone)
    for action in ("Make clip", "Fix face"):
        open_action(phone, action)
        hook(phone, "queued.leave").click()
    clip, fix = wait_for(
        lambda: (found := [r for r in gateway.outbox() if r["kind"] == "action_request"])
        and len(found) == 2
        and found,
        what="both waiting requests at the gateway",
    )
    summary = {
        "action": "make_video",
        "revision": "b" * 64,
        "title": "Make clip",
        "lines": [],
        "job_count": 1,
        "queue_position": "none",
        "warnings": [
            {"code": "low_memory", "subject": "-", "title": "The PC is low on memory", "why": "w"}
        ],
        "expires_at": gateway.clock.stamp(minutes=30),
    }
    gateway.acknowledge(
        clip["record_id"], receipt={"job_ids": ["a" * 32], "action_summary": summary}
    )
    gateway.acknowledge(fix["record_id"], "refused", reason_code="action_unavailable")

    phone.goto("/#/")
    phone.reload()
    chip = phone.locator('[data-hook="core.status-chip"]')
    expect(chip).to_have_text("Needs you (2)")
    chip.click()
    expect(hook(phone, "queue.section-needs")).to_have_text("Needs you (2)")
    rows = phone.locator(".request-row")
    warned, refused = (
        phone.locator(f".request-row[data-entry='{record['record_id']}']") for record in (clip, fix)
    )
    expect(warned).to_contain_text("The PC is low on memory")
    expect(hook(warned, "queued.retry")).to_have_count(0)
    expect(hook(refused, "queued.retry")).to_be_visible()
    for left in (1, 0):
        hook(rows.first, "queued.dismiss").click()
        expect(rows).to_have_count(left)
    expect(hook(phone, "queue.section-needs")).to_have_count(0)
    expect(chip).to_be_hidden()


def test_a_delivered_video_request_never_says_it_waits_for_forge(phone, gateway) -> None:
    """BUG-FORGE-WAIT (2026-11-28): with Forge down a clip was said to wait for it, though it runs on ComfyUI."""

    gateway.publish("one")
    gateway.publish("two", colour=1)
    publish_catalog(gateway, image_backend_ready=False)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (2)").click()
    ready(phone)
    open_action(phone, "Make clip")
    phone.get_by_role("button", name="Queue when the PC is back").click()
    expect(phone.locator('[data-hook="core.status-chip"]')).to_have_text("Sent (1)")
    open_action(phone, "Fix face")
    phone.get_by_role("button", name="Queue when the PC is back").click()
    wait_for(
        lambda: len([r for r in gateway.outbox() if r["kind"] == "action_request"]) == 2,
        what="both waiting requests at the gateway",
    )  # listing them is the PC taking them: both are now delivered

    phone.goto("/#/requests")
    clip = phone.locator(".request-row").filter(has=phone.get_by_role("heading", name="Make clip"))
    fix = phone.locator(".request-row").filter(has=phone.get_by_role("heading", name="Fix face"))
    expect(clip.locator("p.muted").first).to_have_text("The PC has it")
    expect(fix.locator("p.muted").first).to_have_text("Waiting for Forge on the PC")
