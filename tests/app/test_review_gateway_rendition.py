"""PHONE-FAST (c), PHONE-UX-26A: published images and clips have a phone-sized version; older ones get one while idle."""

from __future__ import annotations

import io
import json
import os
import time
from threading import Event

import pytest
from PIL import Image

from src.app.review_gateway_client import GatewayClient
from src.app.review_gateway_clips import BUSY_CHECK_S, CLIP_BACKFILL_PER_PASS, CLIP_RETRY_S
from src.app.review_gateway_publish import GatewayPublisher, encode_preview_1080
from src.app.site_output_library import Preview
from tests.app.test_review_gateway_backlog import indexed
from tests.app.test_review_gateway_sync import RUN, Env, copy_strip
from tests.helpers.review_gateway_fakes import SECRET


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    yield environment
    environment.close()


def publish(env, **options):
    return env.publisher.publish(
        GatewayClient(env.gateway, SECRET), limit=8, cancel=Event(), **options
    )


@pytest.mark.parametrize(
    ("size", "expected"), [((1024, 1024), (1024, 1024)), ((2160, 1440), (1080, 720))]
)
def test_the_rendition_is_a_webp_of_at_most_1080_px(size, expected):
    source = io.BytesIO()
    Image.new("RGB", size, "#336699").save(source, "PNG")
    source.seek(0)
    encoded = encode_preview_1080(source, "image/png")
    assert encoded is not None
    data, content_type, width, height = encoded
    assert content_type == "image/webp" and (width, height) == expected
    assert len(data) < len(source.getvalue())


def forget_rendition(env, library_id: str) -> None:
    """As an item published before renditions: no preview at the gateway, no mark in the ledger."""

    with env.ledger._transaction() as db:
        db.execute("DELETE FROM renditions WHERE library_id = ?", (library_id,))
    env.gateway.manifests[library_id]["media"].pop("preview_1080")


def test_a_small_image_is_published_with_a_rendition(env):
    env.publish_all()
    small_id, _sha = env.item(env.small)
    assert env.gateway.manifests[small_id]["media"]["preview_1080"]["content_type"] == "image/webp"
    assert env.ledger.without_rendition(10) == []


def test_an_item_published_without_a_rendition_gets_one_while_idle_only(env):
    env.publish_all()
    library_id, _sha = env.item(env.small)
    forget_rendition(env, library_id)

    publish(env, hold_unlabelled_video=True)  # a job is running
    assert "preview_1080" not in env.gateway.manifests[library_id]["media"]

    assert publish(env).published == 1
    assert "preview_1080" in env.gateway.manifests[library_id]["media"]
    assert env.ledger.without_rendition(10) == []
    assert publish(env).published == 0


@pytest.mark.parametrize("change", ["gone", "frame"])
def test_an_upgrade_never_overwrites_a_published_row(env, monkeypatch, change):
    env.publish_all()
    library_id, _sha = env.item(env.small)
    forget_rendition(env, library_id)
    if change == "gone":
        env.small.unlink()
    else:
        monkeypatch.setattr(env.publisher._sources, "exclusion", lambda _item: "frame")
    publish(env)
    publish(env)
    row = env.ledger.published(library_id)
    assert row["state"] == "published" and row["sha256"]


# -- PHONE-UX-26A: clips ------------------------------------------------------------------------------------------------


class Transcoder:
    """Stands in for FFmpeg; ``during`` runs while "transcoding" (a job starting, say)."""

    def __init__(self, *, fails: bool = False) -> None:
        self.fails = fails
        self.during = lambda: None
        self.calls = 0

    def __call__(self, source, target, cancelled) -> bool:
        self.calls += 1
        self.during()
        if cancelled() or self.fails:
            return False
        target.write_bytes(b"phone:" + source.read())
        return True


@pytest.fixture
def clips(env, monkeypatch):
    """Three indexed MP4 clips and no pictures; a clock the test turns."""

    env.large.unlink()
    env.small.unlink()
    monkeypatch.setattr(
        env.library, "grid_preview", lambda *_a, **_k: Preview("image/jpeg", b"thumb")
    )
    for number in range(3):
        (env.root / RUN / f"clip{number}.mp4").write_bytes(
            b"\x00\x00\x00\x18ftypmp42" + bytes([65 + number]) * 512
        )
    indexed(env, 3)
    env.ticks = 1000.0
    return env


def publisher_with(env, transcode, strip=copy_strip) -> GatewayPublisher:
    return GatewayPublisher(
        env.library,
        env.ledger,
        transcode=transcode,
        strip=strip,
        monotonic=lambda: env.ticks,
    )


def run(env, publisher, **options):
    return publisher.publish(GatewayClient(env.gateway, SECRET), limit=8, cancel=Event(), **options)


def versions(env) -> int:
    return sum("mobile_video" in body["media"] for body in env.gateway.manifests.values())


def test_a_new_small_clip_is_published_with_its_phone_version(clips):
    transcoder = Transcoder()
    publisher = publisher_with(clips, transcoder)
    assert run(clips, publisher).published == 3
    assert versions(clips) == 3 and transcoder.calls == 3
    assert clips.ledger.without_rendition(10, kind="video") == []
    assert run(clips, publisher).published == 0 and transcoder.calls == 3


def test_older_clips_are_filled_in_a_few_at_a_time(clips):
    run(clips, publisher_with(clips, None))  # published before clips had a phone version
    assert versions(clips) == 0
    transcoder = Transcoder()
    publisher = publisher_with(clips, transcoder)

    run(clips, publisher, hold_unlabelled_video=True)  # a job is running
    run(clips, publisher, allow_transcode=lambda: False)
    assert transcoder.calls == 0

    assert run(clips, publisher).published == CLIP_BACKFILL_PER_PASS
    assert versions(clips) == CLIP_BACKFILL_PER_PASS
    assert run(clips, publisher).published == 3 - CLIP_BACKFILL_PER_PASS
    assert run(clips, publisher).published == 0
    assert versions(clips) == 3 and transcoder.calls == 3
    assert len(clips.gateway.manifests) == 3  # added to the same items


@pytest.mark.parametrize("older", [True, False])
def test_a_job_that_starts_stops_the_transcode_and_the_clip_is_done_later(clips, older):
    if older:
        run(clips, publisher_with(clips, None))
    transcoder = Transcoder()
    publisher = publisher_with(clips, transcoder)
    busy = []

    def job_starts() -> None:
        busy.append(True)
        clips.ticks += BUSY_CHECK_S

    transcoder.during = job_starts
    run(clips, publisher, allow_transcode=lambda: not busy)
    assert transcoder.calls == 1 and versions(clips) == 0
    assert len(clips.gateway.manifests) == 3  # the originals are on the phone
    assert len(clips.ledger.without_rendition(10, kind="video")) == 3

    transcoder.during = lambda: None
    run(clips, publisher)
    run(clips, publisher)
    assert versions(clips) == 3


@pytest.mark.parametrize("older", [True, False])
def test_a_clip_that_cannot_be_transcoded_is_published_and_not_tried_again(clips, older):
    if older:
        run(clips, publisher_with(clips, None))
    transcoder = Transcoder(fails=True)
    publisher = publisher_with(clips, transcoder)
    for _pass in range(4):
        run(clips, publisher)
    assert transcoder.calls == 3 and versions(clips) == 0
    assert len(clips.gateway.manifests) == 3
    assert clips.ledger.without_rendition(10, kind="video") == []


def test_a_clip_that_waits_does_not_keep_the_older_ones_waiting(clips):
    run(clips, publisher_with(clips, None))
    newest = clips.ledger.without_rendition(1, kind="video")[0]
    stuck = clips.ledger.published(newest)["rel_path"]
    marker = (clips.root / stuck).read_bytes()
    stripped = []

    def strip(source, target, cancelled) -> bool:
        data = source.read()
        stripped.append(data)
        source.seek(0)
        return data != marker and copy_strip(source, target, cancelled)

    publisher = publisher_with(clips, Transcoder(), strip)
    for _pass in range(3):
        run(clips, publisher)
    assert versions(clips) == 2 and stripped.count(marker) == 1
    clips.ticks += CLIP_RETRY_S
    run(clips, publisher)
    assert stripped.count(marker) == 2


def test_a_clip_whose_bytes_would_differ_is_not_sent_as_a_second_item(clips):
    run(clips, publisher_with(clips, None))

    def other_strip(source, target, _cancelled) -> bool:
        target.write_bytes(source.read() + b"changed")
        return True

    transcoder = Transcoder()
    publisher = publisher_with(clips, transcoder, other_strip)
    run(clips, publisher)
    run(clips, publisher)
    assert len(clips.gateway.manifests) == 3 and transcoder.calls == 0
    assert clips.ledger.without_rendition(10, kind="video") == []


def resend(env, *, changed: bool) -> None:
    """The index sees every clip again: with other bytes, or only another modification time."""

    stamps = set()
    for number in range(3):
        path = env.root / RUN / f"clip{number}.mp4"
        if changed:
            path.write_bytes(path.read_bytes() + b"edited")
        stamp = 1_800_000_000_000_000_000 + number * 1_000_000_000
        os.utime(path, ns=(stamp, stamp))
        stamps.add(path.stat().st_mtime_ns)
    env.library.start(refresh=True)
    deadline = time.monotonic() + 60
    while True:
        with env.library.store.connection() as db:
            rows = db.execute("SELECT version FROM media WHERE enriched = 1").fetchall()
        if stamps <= {json.loads(row[0])[3] for row in rows}:
            return
        assert time.monotonic() < deadline, "the index did not see the clips again"
        time.sleep(0.05)


def phone_versions(env) -> list[str]:
    """The phone version each clip's newest manifest names."""

    newest = {}
    for body in env.gateway.manifests.values():
        newest[body["item"]["library_id"], body["item"]["sha256"]] = body["media"]
    return sorted(
        media["mobile_video"]["sha256"] for media in newest.values() if "mobile_video" in media
    )


def test_a_clip_sent_again_with_the_same_bytes_keeps_its_version_and_is_not_converted_twice(clips):
    transcoder = Transcoder()
    publisher = publisher_with(clips, transcoder)
    run(clips, publisher)
    before = phone_versions(clips)

    resend(clips, changed=False)
    assert (
        run(clips, publisher, allow_transcode=lambda: False).published == 3
    )  # even while a job runs

    assert phone_versions(clips) == before and len(before) == 3
    assert transcoder.calls == 3
    assert clips.ledger.without_rendition(10, kind="video") == []


def test_a_clip_whose_bytes_changed_while_a_job_ran_gets_a_new_version_later(clips):
    transcoder = Transcoder()
    publisher = publisher_with(clips, transcoder)
    run(clips, publisher)
    before = set(phone_versions(clips))

    resend(clips, changed=True)
    run(clips, publisher, allow_transcode=lambda: False)
    assert len(clips.ledger.without_rendition(10, kind="video")) == 3

    for _pass in range(3):
        run(clips, publisher)
    assert len(set(phone_versions(clips)) - before) == 3
    assert transcoder.calls == 6
