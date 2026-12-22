"""CLIP-OPEN-SOURCE: a clip's More info opens the picture it was made from, and its own full file, inside the app."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_clip_groups import GROUP_LISTS, start
from tests.phone_e2e.test_more_info_settings import controls, summary

pytestmark = pytest.mark.timeout(120)

LISTS = {**GROUP_LISTS, "item_settings": True, "start_picture": True}
NOT_HERE = "The start picture is not on the phone site."


def clip_info(phone, gateway, monkeypatch, lists: dict[str, Any]) -> Any:
    """A group of two clips made from a picture, on the review screen with More info open."""

    from tests.phone_e2e import test_clip_groups

    post = gateway.sync.post

    def with_source(url: str, *args: Any, **kwargs: Any) -> Any:
        manifest = kwargs.get("json")
        if url == "/sync/v1/items" and manifest.get("kind") == "video":
            manifest["info"] = {"source_image": True}
        return post(url, *args, **kwargs)

    monkeypatch.setattr(gateway.sync, "post", with_source)
    count = start(phone, gateway, SIZES[0], members=2, lists=lists, single=False)
    gateway.outbox_page()  # the PC has been seen
    test_clip_groups.open_group(phone, count)
    hook(phone, "triage.info").click()
    return hook(phone, "triage.info-sheet")


def answer(phone, gateway, found: dict[str, Any]) -> None:
    (asked,) = wait_for(lambda: controls(gateway, "item_settings"), what="the settings ask")
    assert asked["control_request"]["params"] == {"step": "prepare", "start_picture": True}
    gateway.acknowledge(
        asked["record_id"],
        receipt={
            "action_summary": summary(gateway, "item_settings", "Read."),
            "result": {"item_settings": {"kind": "clip", **found}},
        },
    )


@pytest.mark.parametrize("kind", ["picture", "frame"])
def test_a_group_clip_opens_its_start_picture_in_the_app(phone, gateway, monkeypatch, kind) -> None:
    picture = gateway.publish("lighthouse")
    sheet = clip_info(phone, gateway, monkeypatch, LISTS)
    pages = len(phone.context.pages)

    sheet.get_by_role("button", name="Open start picture").click()
    answer(
        phone,
        gateway,
        {"start_item": {k: picture[k] for k in ("library_id", "sha256")}, "start_kind": kind},
    )

    viewer = hook(phone, "triage.viewer")
    expect(viewer).to_be_visible()
    expect(hook(phone, "triage.viewer-image")).to_have_attribute(
        "src", f"/media/{picture['library_id']}/{picture['sha256']}/original"
    )
    expect(hook(phone, "triage.viewer-status")).to_be_hidden()  # it loaded, with the cookie
    expect(hook(phone, "triage.viewer-caption")).to_contain_text(
        "earlier clip" if kind == "frame" else "Start picture"
    )
    assert len(phone.context.pages) == pages
    hook(phone, "triage.viewer-close").click()
    expect(viewer).to_have_count(0)


def test_a_start_picture_that_is_not_on_the_gateway_is_said_plainly(
    phone, gateway, monkeypatch
) -> None:
    sheet = clip_info(phone, gateway, monkeypatch, LISTS)

    sheet.get_by_role("button", name="Open start picture").click()
    answer(phone, gateway, {})

    expect(sheet.get_by_text(NOT_HERE)).to_be_visible()
    expect(hook(phone, "triage.viewer")).to_have_count(0)


def test_an_older_pc_offers_only_the_clips_own_file_in_the_app(phone, gateway, monkeypatch) -> None:
    sheet = clip_info(phone, gateway, monkeypatch, GROUP_LISTS)
    pages = len(phone.context.pages)

    expect(sheet.get_by_role("button", name="Open start picture")).to_have_count(0)
    sheet.get_by_role("button", name="Open full clip").click()

    expect(hook(phone, "triage.viewer-video")).to_be_visible()
    expect(sheet.locator("a[target='_blank']")).to_have_count(0)
    assert len(phone.context.pages) == pages
