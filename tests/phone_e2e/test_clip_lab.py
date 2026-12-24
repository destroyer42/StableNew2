"""PHONE-CONTROL P4 in a real browser: Create > Clip lab, the clip sheet with variants and the LTX confirmation,
the variants compare, Continue with a length and Again with changes. The PC is stood in through the real sync API."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    RUN,
    SCHEMA_VERSION,
    decisions,
    hook,
    open_action,
    pair,
    release_held,
    sha,
    wait_for,
)
from tests.phone_e2e.test_continue_clip import actions, publish_clip

REVISION = "ab" * 32
SENTENCE = "I confirm this source and prompt are not sexually explicit."
TICK = {"version": "ltx25-non-explicit-1", "text": SENTENCE}
FULL = "wan22_i2v_a14b_4step_full_picture_v1"
LTX = "ltx25_distilled_i2v_v1"


def engine(workflow_id: str, label: str, **changes: Any) -> dict[str, Any]:
    return {
        "id": workflow_id,
        "label": label,
        "approved": True,
        "experimental": False,
        "needs_show_experimental": False,
        "recommended": False,
        "attest": None,
        "warnings": [],
        "length": {
            "min_s": 1.1,
            "max_s": 7.6,
            "default_s": 5.1,
            "default_frames": 81,
            "fps": 16,
            "presets_s": [2.1, 3.1, 5.1, 7.6],
            "presets_frames": [33, 49, 81, 121],
        },
        "supports": ["prompt", "continue", "variants"],
        "motion_presets": [{"id": "gesture", "version": 1, "label": "Gesture"}],
        **changes,
    }


def publish_engines(gateway, engines: list[dict[str, Any]] | None = None) -> None:
    body = {
        "engines": engines
        or [
            engine(FULL, "A14B full picture", recommended=True),
            engine(
                LTX,
                "LTX-2.5",
                approved=False,
                experimental=True,
                needs_show_experimental=True,
                attest=TICK,
                warnings=["Experimental: screened once."],
            ),
        ]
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


def paired(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    # The page's CSP bans wait_for_function; evaluate is allowed.
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.engines') !== null"),
        what="the engines list on the phone",
        page=phone,
    )


def summary(gateway, action: str, title: str, jobs: int, *lines: str) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": action,
        "revision": REVISION,
        "title": title,
        "lines": list(lines),
        "job_count": jobs,
        "queue_position": "last",
        "warnings": [],
    }


def latest(gateway, step: str) -> dict[str, Any]:
    """The newest unanswered request of this step."""

    return wait_for(lambda: actions(gateway, step), what=f"a {step} request")[-1]


def test_the_clip_lab_makes_two_variants_after_the_confirmation(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    paired(phone, gateway)

    phone.get_by_role("link", name="Create").click()
    phone.get_by_role("button", name="Clip lab").click()
    phone.get_by_role("button", name="Make a clip from picture 1").click()

    expect(phone.get_by_role("heading", name="Make a clip")).to_be_visible()
    expect(phone.get_by_text("5.1 s · 81 frames at 16 fps")).to_be_visible()
    expect(phone.get_by_label("Engine").locator("option")).to_have_count(1)
    phone.get_by_role("button", name="2.1 s", exact=True).click()
    expect(phone.get_by_text("2.1 s · 33 frames at 16 fps")).to_be_visible()

    phone.get_by_label("Show experimental").check()
    expect(phone.get_by_label("Engine").locator("option")).to_have_count(2)
    expect(phone.get_by_label(SENTENCE)).to_have_count(0)
    phone.get_by_text("Try variations").click()
    phone.get_by_label("Vary").select_option("workflow_id")
    phone.get_by_role("checkbox", name="A14B full picture").check()
    phone.get_by_role("checkbox", name="LTX-2.5").check()
    expect(phone.get_by_text("2 clips · one group · runs after queued work")).to_be_visible()

    hook(phone, "flow.check").click()
    expect(phone.get_by_text("Tick the confirmation first.")).to_be_visible()
    assert actions(gateway, "prepare") == []
    phone.get_by_label(SENTENCE).check()
    hook(phone, "flow.check").click()

    prepared = latest(gateway, "prepare")
    assert prepared["action_request"] == {
        "action": "make_video",
        "params": {
            "step": "prepare",
            "settings": {
                "duration_seconds": 33 / 16,
                "licence_attestation": True,
                "attestation_version": TICK["version"],
            },
            "settings_version": 1,
            "variants": {"key": "workflow_id", "values": [FULL, LTX]},
        },
    }
    shown = summary(gateway, "make_video", "Make a video", 2, "Varies: Engine A14B · LTX-2.5")
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": shown})
    expect(phone.get_by_text("Varies: Engine A14B · LTX-2.5")).to_be_visible()
    expect(phone.get_by_text("2 jobs, joins the end of the queue")).to_be_visible()

    hook(phone, "flow.go").click()
    confirmed = latest(gateway, "confirm")
    assert confirmed["action_request"]["params"]["summary_revision"] == REVISION
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={"job_ids": ["a" * 32, "b" * 32], "action_summary": shown},
    )
    expect(
        phone.get_by_text("2 clips admitted on the PC. They arrive as one group.")
    ).to_be_visible()


def test_an_untouched_clip_sheet_asks_for_todays_make_video(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()

    open_action(phone, "Make clip")
    hook(phone, "flow.check").click()

    assert latest(gateway, "prepare")["action_request"] == {
        "action": "make_video",
        "params": {"step": "prepare"},
    }


def test_the_lengths_say_how_long_they_take_when_the_pc_does(phone, gateway) -> None:
    gateway.publish("one")
    length = engine(FULL, "A14B full picture")["length"]
    times = ["about 2 min", "about 3 min", "about 4 min", "no data yet"]
    publish_engines(
        gateway,
        [
            engine(
                FULL,
                "A14B full picture",
                recommended=True,
                length={**length, "times": times, "default_time": "about 4 min"},
            )
        ],
    )
    paired(phone, gateway)
    hook(phone, "inbox.review-all").click()
    open_action(phone, "Make clip")

    expect(phone.locator(".clip-chips[aria-label='Length'] button")).to_have_text(
        [
            "Default (5.1 s · about 4 min)",
            "2.1 s · about 2 min",
            "3.1 s · about 3 min",
            "5.1 s · about 4 min",
            "7.6 s · no data yet",
        ]
    )


def test_smooth_playback_starts_ticked_and_only_an_off_is_sent(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()

    open_action(phone, "Make clip")
    box = phone.get_by_role("checkbox", name="Smooth playback")
    expect(box).to_be_checked()
    box.uncheck()
    hook(phone, "flow.check").click()

    assert latest(gateway, "prepare")["action_request"]["params"] == {
        "step": "prepare",
        "settings": {"smooth": False},
        "settings_version": 1,
    }


def publish_variants(gateway) -> list[dict[str, str]]:
    batch = {"batch_id": str(uuid.uuid4()), "name": "Clip variants: Length", "cell": {}}
    items = []
    for number, label in enumerate(("Length 2.1 s", "Length 5.1 s"), 1):
        blobs = {
            "thumb_320": (b"\x89PNG\r\n\x1a\n" + f"thumb{number}".encode(), "image/png"),
            "mobile_video": (f"mobile-{number}".encode() * 16, "video/mp4"),
            "original": (f"original-{number}".encode() * 16, "video/mp4"),
        }
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "type": "item_manifest",
            "item": {"library_id": f"lib-variant{number}", "sha256": sha(blobs["original"][0])},
            "kind": "video",
            "duration_s": 2.0 * number,
            "run_id": f"{RUN}_{number}",
            "created_at": gateway.clock.stamp(),
            "media": {
                name: {"sha256": sha(data), "bytes": len(data), "content_type": kind}
                for name, (data, kind) in blobs.items()
            },
            "display": {"model": "wan", "prompt_excerpt": "a lighthouse", "seed": 7},
            "source": "pipeline",
            "batch": batch,
            "info": {"phone_settings": f"{label} · Motion words: + she waves"},
        }
        response = gateway.sync.post("/sync/v1/items", json=manifest)
        assert response.status_code == 200, response.text
        by_digest = {sha(data): data for data, _kind in blobs.values()}
        for digest in response.json()["missing"]:
            uploaded = gateway.sync.put(f"/sync/v1/media/{digest}", content=by_digest[digest])
            assert uploaded.status_code in (200, 201), uploaded.text
        items.append(manifest["item"])
    return items


def test_variants_are_compared_side_by_side_and_decided(phone, gateway) -> None:
    first, second = publish_variants(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (2)").click()

    expect(phone.get_by_text("2 variations · 2 to decide")).to_be_visible()
    for label in ("Length 2.1 s", "Length 5.1 s"):
        expect(phone.locator(f'figure[data-label="{label}"]')).to_be_visible()
    phone.get_by_role("button", name="Flip", exact=True).click()
    expect(phone.locator("figure.variant.shown")).to_have_count(1)
    expect(phone.locator("figure.variant:visible")).to_have_count(1)
    phone.get_by_role("button", name="Side by side", exact=True).click()
    expect(phone.locator("figure.variant:visible")).to_have_count(2)

    keep = phone.get_by_role("button", name="Keep Length 2.1 s", exact=True)
    expect(
        keep
    ).to_be_enabled()  # the test clips are not playable; a failed load can still be decided
    phone.wait_for_timeout(300)
    keep.click()
    expect(phone.get_by_text("2 variations · 1 to decide")).to_be_visible()
    drop = phone.get_by_role("button", name="Delete Length 5.1 s", exact=True)
    expect(drop).to_be_enabled()
    phone.wait_for_timeout(300)
    drop.click()
    expect(phone.get_by_text("2 variations")).to_have_count(
        0
    )  # every clip has a decision: review moves on
    release_held(phone)

    sent = wait_for(
        lambda: len(decisions(gateway.outbox())) == 2 and decisions(gateway.outbox()),
        what="both decisions",
    )
    verdicts = {record["target"]["library_id"]: record["decision"]["verdict"] for record in sent}
    assert verdicts == {first["library_id"]: "keep", second["library_id"]: "delete"}


def test_continue_adds_a_chosen_length(phone, gateway) -> None:
    publish_clip(gateway)
    publish_engines(gateway)
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()

    open_action(phone, "Continue clip")
    # CONT-EDIT: opening sends an untouched prepare; asked before its answer, the words go as the request's text.
    wait_for(lambda: len(actions(gateway, "prepare")) == 1, what="the opening prepare", page=phone)
    phone.get_by_role("textbox", name="Motion", exact=True).fill("she sits down")
    phone.get_by_role("button", name="3 s", exact=True).click()
    hook(phone, "flow.check").click()

    wait_for(lambda: len(actions(gateway, "prepare")) == 2, what="the owner's prepare", page=phone)
    assert latest(gateway, "prepare")["action_request"] == {
        "action": "continue_clip",
        "params": {
            "step": "prepare",
            "text": "she sits down",
            "settings": {"duration_seconds": 3},
            "settings_version": 1,
        },
    }


def test_again_with_changes_shows_the_pcs_confirmation_when_it_asks(phone, gateway) -> None:
    publish_clip(gateway)
    publish_engines(gateway)
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()

    open_action(phone, "Again with changes")
    phone.get_by_label("Motion preset").select_option("gesture")
    phone.get_by_label("Seed", exact=True).select_option("same")
    hook(phone, "flow.check").click()

    asked = latest(gateway, "prepare")
    assert asked["action_request"] == {
        "action": "rerun_clip",
        "params": {
            "step": "prepare",
            "settings": {"preset": "gesture", "seed": "keep"},
            "settings_version": 1,
        },
    }
    tick = {
        "key": "licence_attestation",
        "label": "Confirm: not sexually explicit",
        "kind": "attest",
        "help": SENTENCE,
        "version": TICK["version"],
    }
    gateway.acknowledge(
        asked["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "attest_required",
            "settings": {"action": "rerun_clip", "settings_version": 1, "settings": [tick]},
        },
    )
    expect(phone.get_by_text("a confirmation tick is required", exact=False)).to_be_visible()
    phone.get_by_label(SENTENCE).check()
    hook(phone, "flow.check").click()

    again = latest(gateway, "prepare")["action_request"]["params"]  # the answered one is gone
    assert again["settings"] == {
        "preset": "gesture",
        "seed": "keep",
        "licence_attestation": True,
        "attestation_version": TICK["version"],
    }


def test_again_with_changes_takes_a_preset_or_a_motion_step_not_both(phone, gateway) -> None:
    publish_clip(gateway)
    publish_engines(gateway)
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()

    open_action(phone, "Again with changes")
    phone.get_by_label("Motion preset").select_option("gesture")
    phone.get_by_role("button", name="More motion", exact=True).click()
    hook(phone, "flow.check").click()

    expect(phone.get_by_text("Choose a motion preset or a motion step, not both.")).to_be_visible()
    assert actions(gateway, "prepare") == []


def test_the_clip_lab_shows_older_pictures_than_the_newest_page(phone, gateway) -> None:
    for index in range(32):
        gateway.publish(f"pic{index}")
    publish_engines(gateway)
    paired(phone, gateway)

    phone.goto("/#/create/clip")
    tiles, older = hook(phone, "start.pick"), hook(phone, "start.older")
    expect(tiles).to_have_count(30)
    older.click()

    expect(tiles).to_have_count(32)
    expect(older).to_have_count(0)
    tiles.last.click()
    expect(phone.locator("#sheet h2")).to_be_visible()
