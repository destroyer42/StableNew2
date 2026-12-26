"""UXM-08 in a real browser: "More settings" on Make a clip folds the settings a routine clip leaves alone, says how
many differ from their default, is remembered, and sends what the unfolded form would."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, label, open_action, open_more, pair, ready, wait_for
from tests.phone_e2e.test_clip_lab import publish_engines


def make_a_clip(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    pair(phone, gateway, ("review", "queue"))
    hook(phone, "inbox.review-all").click()
    ready(phone)
    open_action(phone, "Make clip")
    expect(phone.get_by_role("heading", name="Make a clip")).to_be_visible()


def test_the_fold_starts_closed_counts_what_changed_and_is_remembered(phone, gateway) -> None:
    make_a_clip(phone, gateway)
    fold = hook(phone, "clips.more")
    expect(fold).to_have_text(label("clips.more"))
    expect(phone.get_by_label("Upscale", exact=True)).to_be_hidden()
    expect(hook(phone, "clips.motion-words")).to_be_visible()
    expect(phone.get_by_label("Smooth playback")).to_be_visible()

    open_more(phone)
    phone.get_by_label("Seed", exact=True).select_option("number")
    phone.get_by_label("Seed number").fill("7")
    hook(phone, "clips.upscale").select_option("seedvr2")
    expect(fold).to_have_text(label("clips.more_changed").replace("{count}", "2"))
    hook(phone, "clips.upscale").select_option("off")
    expect(fold).to_have_text(label("clips.more_changed").replace("{count}", "1"))

    fold.click()
    expect(phone.get_by_label("Upscale", exact=True)).to_be_hidden()
    open_more(phone)
    expect(phone.get_by_label("Upscale", exact=True)).to_be_visible()
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.clip_more')") == "1",
        what="the fold remembered",
    )
    phone.reload()
    ready(phone)
    open_action(phone, "Make clip")
    expect(phone.get_by_label("Upscale", exact=True)).to_be_visible()
