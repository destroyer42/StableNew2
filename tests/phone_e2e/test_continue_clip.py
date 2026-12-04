"""V1-6 "Continue clip" in a real browser: offered on a video only, words, then the PC's summary, then Queue.

CONT-EDIT: the sheet is filled with the clip's own prompts by an untouched prepare, its boxes grow with their words,
and the continuation starts from the sharpest frame near the end, the last one, or the one on screen.
"""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, SCHEMA_VERSION, open_action, pair, png, sha, wait_for

REVISION = "cd" * 32


def publish_clip(gateway) -> dict[str, str]:
    """One video item. Its video bytes are not playable: the journey is about the action, not playback."""

    blobs = {
        "thumb_320": png(32, 48, (60, 90, 200)),
        "mobile_video": b"mobile-clip" * 16,
        "original": b"original-clip" * 16,
    }
    types = {"thumb_320": "image/png", "mobile_video": "video/mp4", "original": "video/mp4"}
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "type": "item_manifest",
        "item": {"library_id": "lib-clip____", "sha256": sha(blobs["original"])},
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
    response = gateway.sync.post("/sync/v1/items", json=manifest)
    assert response.status_code == 200, response.text
    by_digest = {sha(data): data for data in blobs.values()}
    for digest in response.json()["missing"]:
        uploaded = gateway.sync.put(f"/sync/v1/media/{digest}", content=by_digest[digest])
        assert uploaded.status_code in (200, 201), uploaded.text
    return manifest["item"]


def actions(gateway, step: str) -> list[dict]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "action_request" and record["action_request"]["params"]["step"] == step
    ]


def summary(gateway) -> dict:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "continue_clip",
        "revision": REVISION,
        "title": "Continue the clip",
        "lines": ["One take from the last frame"],
        "job_count": 1,
        "queue_position": "next",
        "warnings": [],
    }


SCENE = "a lighthouse on a rocky shore, a person in a yellow raincoat, overcast daylight"
NEGATIVE = "blurry, watermark"
MOTION = "slowly raises one hand"


def sheet_set(**cut: bool) -> dict:
    """``receipt.settings`` of a ``continue_clip`` prepare: the PC's words for this clip."""

    def words(key: str, label: str, value: str, limit: int) -> dict:
        found = {"key": key, "label": label, "kind": "text", "max_length": limit, "value": value}
        return {**found, "cut": True} if cut.get(key) else found

    return {
        "action": "continue_clip",
        "settings_version": 1,
        "settings": [
            words("prompt", "Scene prompt", SCENE, 4000),
            words("negative", "Negative prompt", NEGATIVE, 4000),
            words("motion", "Motion", MOTION, 1000),
            {
                "key": "frame",
                "label": "Start from",
                "kind": "choice",
                "default": "sharpest",
                "choices": [{"id": name, "label": name} for name in ("sharpest", "last", "at")],
            },
            {"key": "frame_s", "label": "Moment", "kind": "number", "min": 0, "max": 3600},
        ],
    }


def open_sheet(phone, gateway, *, at: float | None = None) -> tuple[dict, dict]:
    """The Continue sheet of one clip and the untouched prepare it sends on opening."""

    # The clip lab's tests import this module, so theirs are imported here.
    from tests.phone_e2e.test_clip_lab import paired, publish_engines

    clip = publish_clip(gateway)
    publish_engines(gateway)  # the PC's list: with it the clip lab's own sheets are offered
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    expect(phone.locator("video")).to_have_count(1)
    if at is not None:  # these bytes do not play: say where the player stands
        phone.evaluate(
            "(at) => Object.defineProperty(document.querySelector('video'), 'currentTime',"
            " { configurable: true, get: () => at })",
            at,
        )
    open_action(phone, "Continue clip")
    (opened,) = wait_for(lambda: actions(gateway, "prepare"), what="the opening prepare")
    assert opened["action_request"] == {"action": "continue_clip", "params": {"step": "prepare"}}
    assert opened["target"] == clip
    return clip, opened


def answer(gateway, record: dict, **receipt) -> None:
    gateway.acknowledge(
        record["record_id"], receipt={"action_summary": summary(gateway), **receipt}
    )


def asked(gateway, opened: dict) -> dict:
    """The params of the prepare the owner's "Ask the PC" sent."""

    found = wait_for(
        lambda: [r for r in actions(gateway, "prepare") if r["record_id"] != opened["record_id"]],
        what="the prepare request",
    )
    return found[0]["action_request"]["params"]


def box(phone, name: str):
    return phone.get_by_role("textbox", name=name, exact=True)


def test_the_clips_prompts_fill_the_sheet_and_only_what_was_changed_is_sent(phone, gateway) -> None:
    _clip, opened = open_sheet(phone, gateway)
    expect(phone.get_by_text("Asking the PC for this clip's prompts…")).to_be_visible()
    expect(box(phone, "Scene prompt")).to_be_hidden()

    answer(gateway, opened, settings=sheet_set())

    expect(box(phone, "Scene prompt")).to_have_value(SCENE)
    expect(box(phone, "Negative prompt")).to_have_value(NEGATIVE)
    expect(box(phone, "Motion")).to_have_value(MOTION)
    expect(phone.get_by_role("button", name="Sharpest near end")).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(phone.get_by_role("button", name="This frame", exact=False)).to_have_count(0)

    # The box grows with its words, so none of them scroll out of sight inside it; the sheet scrolls instead.
    before = box(phone, "Motion").bounding_box()["height"]
    long_motion = "she turns toward the sea and " * 20 + "waves"
    box(phone, "Motion").fill(long_motion)
    hidden = box(phone, "Motion").evaluate("node => node.scrollHeight - node.clientHeight")
    assert box(phone, "Motion").bounding_box()["height"] > before and hidden <= 1
    expect(phone.get_by_text(f"{len(long_motion)} / 1000")).to_be_visible()
    phone.get_by_role("button", name="Last frame").click()
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    assert asked(gateway, opened) == {
        "step": "prepare",
        "settings": {"motion": long_motion, "frame": "last"},
        "settings_version": 1,
    }


def test_the_frame_on_screen_an_emptied_motion_and_a_cut_prompt(phone, gateway) -> None:
    _clip, opened = open_sheet(phone, gateway, at=3.2)
    answer(gateway, opened, settings=sheet_set(prompt=True))

    expect(box(phone, "Scene prompt")).to_have_attribute("readonly", "")
    expect(phone.get_by_text("Too long to edit here; leaving it keeps all of it.")).to_be_visible()
    box(phone, "Motion").fill("")
    phone.get_by_role("button", name="This frame (3.2 s)").click()
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    assert asked(gateway, opened)["settings"] == {"motion": "", "frame": "at", "frame_s": 3.2}


def test_a_video_is_continued_after_the_pcs_summary(phone, gateway) -> None:
    _clip, opened = open_sheet(phone, gateway)
    # Typed before the PC answered: the answer does not overwrite it.
    box(phone, "Motion").fill("she sits down")
    answer(gateway, opened, settings=sheet_set())
    expect(box(phone, "Scene prompt")).to_have_value(SCENE)
    expect(box(phone, "Motion")).to_have_value("she sits down")
    box(phone, "Scene prompt").fill(f"{SCENE}, evening")
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    assert asked(gateway, opened)["settings"] == {
        "motion": "she sits down",
        "prompt": f"{SCENE}, evening",
    }
    prepared = next(r for r in actions(gateway, "prepare") if r["record_id"] != opened["record_id"])
    answer(gateway, prepared, settings=sheet_set())
    expect(phone.get_by_text("One take from the last frame")).to_be_visible()

    phone.get_by_role("button", name="Queue", exact=True).click()
    (confirmed,) = wait_for(lambda: actions(gateway, "confirm"), what="the confirm request")
    assert confirmed["action_request"]["params"]["prepared_record"] == prepared["record_id"]
    gateway.acknowledge(
        confirmed["record_id"], receipt={"job_ids": ["b" * 32], "action_summary": summary(gateway)}
    )
    expect(phone.get_by_role("heading", name="Continue clip: queued")).to_be_visible()


def test_an_older_pc_gets_the_one_box_it_understands(phone, gateway) -> None:
    _clip, opened = open_sheet(phone, gateway)
    answer(gateway, opened)  # a summary, but no settings

    expect(
        phone.get_by_text(
            "What happens next? Your words replace the clip's motion words and the scene stays. Leave it empty to keep the clip's own prompt."
        )
    ).to_be_visible()
    expect(box(phone, "Scene prompt")).to_be_hidden()
    expect(box(phone, "Motion")).to_have_attribute("maxlength", "200")
    box(phone, "Motion").fill("she sits down")
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    assert asked(gateway, opened) == {"step": "prepare", "text": "she sits down"}


def test_without_the_pcs_engine_list_the_plain_sheet_is_kept(phone, gateway) -> None:
    publish_clip(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (1)").click()
    expect(phone.get_by_role("button", name="Rework ▸", exact=True)).to_have_count(
        0
    )  # no fixes for a clip
    open_action(phone, "Continue clip")
    box(phone, "Continue clip").fill("she sits down")
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    (prepared,) = wait_for(lambda: actions(gateway, "prepare"), what="the prepare request")
    assert prepared["action_request"] == {
        "action": "continue_clip",
        "params": {"step": "prepare", "text": "she sits down"},
    }


def test_an_image_is_not_offered_continue_clip(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (1)").click()

    expect(phone.get_by_role("button", name="Continue ▸", exact=True)).to_have_count(0)
    phone.get_by_role("button", name="Rework ▸", exact=True).click()
    expect(phone.get_by_role("button", name="Fix face", exact=True)).to_be_visible()
    expect(phone.get_by_role("button", name="Continue clip", exact=True)).to_have_count(0)
