"""UNI3C-MORE-MOVES in a real browser: the camera engine asks for a move, how far and how fast, and sends them."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, open_action, pair, ready, wait_for
from tests.phone_e2e.test_clip_lab import FULL, engine, publish_engines
from tests.phone_e2e.test_continue_clip import actions

CAMERA = "wan22_i2v_a14b_camera_v1"


def test_the_camera_engine_asks_for_the_move_and_sends_it(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(
        gateway,
        [
            engine(FULL, "A14B full picture", recommended=True),
            engine(CAMERA, "Camera move", approved=False, supports=["prompt", "camera_move"]),
        ],
    )
    pair(phone, gateway, ("review", "queue"))
    hook(phone, "inbox.review-all").click()
    ready(phone)
    open_action(phone, "Make clip")
    expect(hook(phone, "clips.camera")).to_be_hidden()

    phone.locator(f"#sheet select:has(option[value='{CAMERA}'])").select_option(CAMERA)
    move, far = hook(phone, "clips.camera-move"), hook(phone, "clips.camera-far")
    move.select_option("dolly_out")
    far.select_option("2")
    move.select_option("truck_left")  # 2 is more than a truck allows: back to the usual distance
    expect(far).to_have_value("")
    expect(far.locator("option[value='0.8']")).to_have_count(0)
    far.select_option("0.5")
    hook(phone, "clips.camera-fast").select_option("2")
    hook(phone, "flow.check").click()

    sent = wait_for(lambda: actions(gateway, "prepare"), what="the request", page=phone)
    settings = sent[0]["action_request"]["params"]["settings"]
    assert settings["workflow_id"] == CAMERA
    assert (settings["camera_move"], settings["camera_distance"], settings["camera_speed"]) == (
        "truck_left",
        0.5,
        2,
    )
