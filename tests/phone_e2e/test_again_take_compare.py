"""PHONE-AGAIN-TAKES-2 in a real browser: a remade Storyboard take opens against the take it remakes, as two
clips side by side, and each of the four choices sends the keeps and deletes the PC maps to the take marks. Every
element is found with ``hook()``; the PC is played over the sync API."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    RUN,
    SCHEMA_VERSION,
    decisions,
    hook,
    pair,
    png,
    release_held,
    sha,
    wait_for,
)

CHOICES = {
    # hook: (kept, deleted) as "original" / "remake"
    "compare.neither": ((), ("original", "remake")),
    "compare.original": (("original",), ("remake",)),
    "compare.both": (("original", "remake"), ()),
    "compare.result": (("remake",), ("original",)),
}


def publish_take(gateway, name: str, *, parent: dict[str, str] | None = None) -> dict[str, str]:
    """One published clip (a Storyboard take) with its poster; the bytes do not play, as in the other clip tests."""

    blobs = {
        "thumb_320": png(32, 48, (60, 90, 200)),
        "mobile_video": b"mobile-take-" + name.encode() * 16,
        "original": b"original-take-" + name.encode() * 16,
    }
    types = {"thumb_320": "image/png", "mobile_video": "video/mp4", "original": "video/mp4"}
    item = {"library_id": f"lib-{name:_<8}", "sha256": sha(blobs["original"])}
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "type": "item_manifest",
        "item": item,
        "kind": "video",
        "duration_s": 5.0,
        "run_id": RUN,
        "created_at": gateway.clock.stamp(),
        "media": {
            variant: {"sha256": sha(data), "bytes": len(data), "content_type": types[variant]}
            for variant, data in blobs.items()
        },
        "display": {"model": "wan", "prompt_excerpt": "a lighthouse", "seed": 7},
        "source": "pipeline",
    }
    if parent is not None:
        manifest["parent"] = parent
    response = gateway.sync.post("/sync/v1/items", json=manifest)
    assert response.status_code == 200, response.text
    by_digest = {sha(data): data for data in blobs.values()}
    for digest in response.json()["missing"]:
        uploaded = gateway.sync.put(f"/sync/v1/media/{digest}", content=by_digest[digest])
        assert uploaded.status_code in (200, 201), uploaded.text
    return item


def loaded(phone) -> None:
    """These bytes do not play: say that both players have their length, as a real clip would."""

    phone.evaluate(
        "() => document.querySelectorAll('[data-hook=\"compare.clip\"]')"
        ".forEach((video) => video.dispatchEvent(new Event('loadedmetadata')))"
    )


def open_pair(phone, gateway) -> tuple[dict[str, str], dict[str, str]]:
    original = publish_take(gateway, "orig")
    remake = publish_take(gateway, "remake", parent=original)
    pair(phone, gateway)
    phone.goto(f"/#/triage/{RUN}/{remake['library_id']}")
    return original, remake


def test_a_remade_take_is_shown_beside_the_original_as_two_clips(phone, gateway) -> None:
    open_pair(phone, gateway)

    # ``compare.stage`` is the picture compare's stage; a clip compare shows its two players as ``compare.clip``.
    expect(hook(phone, "compare.clip")).to_have_count(2)
    expect(hook(phone, "compare.clip").first).to_be_visible()
    expect(hook(phone, "compare.clip").last).to_be_visible()
    for choice in CHOICES:
        expect(hook(phone, choice)).to_be_visible()


@pytest.mark.parametrize("choice", sorted(CHOICES))
def test_each_choice_sends_the_keeps_and_deletes_the_pc_turns_into_take_marks(
    phone, gateway, choice: str
) -> None:
    original, remake = open_pair(phone, gateway)
    expect(hook(phone, "compare.clip")).to_have_count(2)
    loaded(phone)
    button = hook(phone, choice)
    expect(button).to_be_enabled()
    button.click()
    release_held(phone)

    sent = wait_for(
        lambda: len(decisions(gateway.outbox())) == 2 and gateway.outbox(), what="the compare pick"
    )
    verdicts = {
        record["target"]["library_id"]: record["decision"]["verdict"] for record in decisions(sent)
    }
    ids = {"original": original["library_id"], "remake": remake["library_id"]}
    kept, deleted = CHOICES[choice]
    assert verdicts == {
        **{ids[which]: "keep" for which in kept},
        **{ids[which]: "delete" for which in deleted},
    }
