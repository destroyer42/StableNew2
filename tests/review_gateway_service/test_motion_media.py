"""PHONE-MOTION PM-2 at the gateway: the ``motions`` section and the movement previews stored apart from review media."""

from __future__ import annotations

import hashlib
import json
import os

import pytest
from review_gateway import motion_store

from tests.review_gateway_service.conftest import SCHEMA_VERSION, sha

PREVIEW = b"\x00\x00\x00\x18ftypmp42" + bytes(range(200))
POSTER = b"\xff\xd8\xff\xe0" + bytes(range(100))


def entry(
    name: str = "wave", *, preview: bytes | None = PREVIEW, poster: bytes | None = POSTER, **more
):
    found = {
        "id": f"ma-{name}",
        "sha256": sha(name.encode()),
        "name": name,
        "seconds": 1.9,
        "fps": 24,
        "frames": 46,
        "w": 480,
        "h": 832,
        "harvested": True,
        **more,
    }
    if preview is not None:
        found["preview"] = sha(preview)
    if poster is not None:
        found["poster"] = sha(poster)
    return found


def section(rig, motions=None, **changes) -> dict:
    listed = [entry()] if motions is None else motions
    body = {"motions": listed, "total": len(listed), "truncated": False}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "motions",
        "revision": hashlib.sha256(canonical.encode()).hexdigest(),
        "published_at": rig.clock.stamp(),
        "truncated": False,
        "body": body,
        **changes,
    }


def put_section(rig, motions=None, **changes):
    return rig.sync.put("/sync/v1/catalog-sections/motions", json=section(rig, motions, **changes))


def put_media(rig, data: bytes, digest: str | None = None, **kwargs):
    return rig.sync.put(f"/sync/v1/motion/{digest or sha(data)}", content=data, **kwargs)


@pytest.fixture
def queue_rig(rig):
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def stored_files(rig) -> list[str]:
    return sorted(path.name for path in (rig.settings.media_dir / "motion" / "blobs").glob("*/*"))


def age_files(rig, hours: float) -> None:
    """The files were stored ``hours`` ago on the gateway's clock (retention counts from the file's own time)."""

    then = rig.clock().timestamp() - hours * 3600
    for path in (rig.settings.media_dir / "motion" / "blobs").glob("*/*"):
        os.utime(path, (then, then))


def test_the_health_lists_the_feature(rig) -> None:
    assert "motion_media" in rig.sync.get("/sync/v1/health").json()["features"]


def test_a_section_is_stored_and_a_named_preview_and_poster_are_served(queue_rig) -> None:
    assert put_section(queue_rig).status_code == 200
    shown = queue_rig.phone.get("/api/catalog/motions").json()
    assert shown["body"]["motions"][0]["name"] == "wave" and shown["received_at"].endswith("Z")

    assert put_media(queue_rig, PREVIEW).status_code == 201
    assert put_media(queue_rig, PREVIEW).status_code == 200  # again: nothing is written twice
    assert put_media(queue_rig, POSTER).status_code == 201

    video = queue_rig.phone.get(f"/motion-media/{sha(PREVIEW)}")
    assert (video.status_code, video.content, video.headers["content-type"]) == (
        200,
        PREVIEW,
        "video/mp4",
    )
    poster = queue_rig.phone.get(f"/motion-media/{sha(POSTER)}")
    assert (poster.content, poster.headers["content-type"]) == (POSTER, "image/jpeg")
    assert "private" in video.headers["cache-control"]


def test_the_player_may_ask_for_a_range(queue_rig) -> None:
    put_section(queue_rig)
    put_media(queue_rig, PREVIEW)

    part = queue_rig.phone.get(f"/motion-media/{sha(PREVIEW)}", headers={"Range": "bytes=4-11"})

    assert part.status_code == 206 and part.content == PREVIEW[4:12]
    assert part.headers["content-range"] == f"bytes 4-11/{len(PREVIEW)}"


def test_head_says_whether_a_digest_is_stored(queue_rig) -> None:
    put_section(queue_rig)
    assert queue_rig.sync.head(f"/sync/v1/motion/{sha(PREVIEW)}").status_code == 404
    put_media(queue_rig, PREVIEW)
    assert queue_rig.sync.head(f"/sync/v1/motion/{sha(PREVIEW)}").status_code == 200


def test_an_unnamed_digest_is_refused_and_nothing_is_kept(queue_rig) -> None:
    other = b"not named by any section"
    assert put_media(queue_rig, other).status_code == 409  # no section yet
    put_section(queue_rig)
    assert put_media(queue_rig, other).status_code == 409
    assert stored_files(queue_rig) == []


def test_a_file_over_its_cap_is_refused_by_what_the_section_names_it_as(queue_rig) -> None:
    big_preview = b"p" * (motion_store.PREVIEW_MAX_BYTES + 1)
    big_poster = b"q" * (motion_store.POSTER_MAX_BYTES + 1)
    put_section(queue_rig, [entry(preview=big_preview, poster=big_poster)])

    assert put_media(queue_rig, big_preview).status_code == 413
    assert put_media(queue_rig, big_poster).status_code == 413
    exact = b"e" * motion_store.POSTER_MAX_BYTES
    # A poster at its cap is fine; the same size as a preview is fine too (its cap is larger).
    put_section(queue_rig, [entry(preview=exact, poster=exact)])
    assert put_media(queue_rig, exact).status_code == 201
    assert stored_files(queue_rig) == [sha(exact)]


def test_a_body_that_is_not_the_named_bytes_is_refused(queue_rig) -> None:
    put_section(queue_rig)

    wrong = put_media(queue_rig, PREVIEW[:-1] + b"?", digest=sha(PREVIEW))

    assert wrong.status_code == 422 and wrong.json() == {"error": "digest_mismatch"}
    assert stored_files(queue_rig) == []


def test_an_upload_with_no_length_is_refused(queue_rig) -> None:
    put_section(queue_rig)

    chunked = queue_rig.sync.put(f"/sync/v1/motion/{sha(PREVIEW)}", content=iter([PREVIEW]))

    assert chunked.status_code == 411


def test_the_whole_directory_is_capped(queue_rig, monkeypatch) -> None:
    monkeypatch.setattr(motion_store, "TOTAL_MAX_BYTES", len(PREVIEW) + len(POSTER) - 1)
    put_section(queue_rig)

    assert put_media(queue_rig, PREVIEW).status_code == 201
    full = put_media(queue_rig, POSTER)

    assert full.status_code == 507 and full.json() == {"error": "motion_media_full"}
    assert stored_files(queue_rig) == [sha(PREVIEW)]


def test_the_sync_secret_guards_the_upload(queue_rig) -> None:
    put_section(queue_rig)
    bare = queue_rig.client(queue_rig.gateway.sync_app())  # no Authorization header

    assert bare.put(f"/sync/v1/motion/{sha(PREVIEW)}", content=PREVIEW).status_code == 401
    assert bare.head(f"/sync/v1/motion/{sha(PREVIEW)}").status_code == 401


def test_only_a_queueing_phone_reads_and_only_what_the_section_names(rig) -> None:
    rig.pair()  # review only
    rig.sync.put("/sync/v1/catalog-sections/motions", json=section(rig))
    put_media(rig, PREVIEW)
    assert rig.phone.get(f"/motion-media/{sha(PREVIEW)}").status_code == 403
    assert rig.new_phone().get(f"/motion-media/{sha(PREVIEW)}").status_code == 401

    rig.sync.post("/sync/v1/pairing-offers", json=rig.offer("ABCD2345", scopes=("review", "queue")))
    queueing = rig.new_phone()
    assert queueing.post("/api/pair", json={"code": "ABCD2345"}).status_code == 200
    assert queueing.get(f"/motion-media/{sha(PREVIEW)}").status_code == 200
    assert queueing.get(f"/motion-media/{sha(b'other')}").status_code == 404
    assert queueing.get("/motion-media/not-a-digest").status_code == 404


def test_a_replaced_section_stops_serving_what_it_no_longer_names(queue_rig) -> None:
    put_section(queue_rig)
    put_media(queue_rig, PREVIEW)
    put_section(queue_rig, [entry("turn", preview=None, poster=None)])

    assert queue_rig.phone.get(f"/motion-media/{sha(PREVIEW)}").status_code == 404
    assert stored_files(queue_rig) == [sha(PREVIEW)]  # still on disk until it is a day old


def test_retention_keeps_named_media_and_removes_the_rest_after_a_day(queue_rig) -> None:
    kept = b"the other movement's preview"
    keeper = entry("turn", preview=kept, poster=None)
    put_section(queue_rig, [entry(), keeper])
    put_media(queue_rig, PREVIEW)
    put_media(queue_rig, POSTER)
    put_media(queue_rig, kept)
    put_section(queue_rig, [keeper])  # "wave" drops out
    assert put_media(queue_rig, PREVIEW).status_code == 409

    age_files(queue_rig, 23)
    assert queue_rig.gateway.motions.retention() == {"motion_files_removed": 0}
    assert len(stored_files(queue_rig)) == 3

    age_files(queue_rig, 25)
    assert queue_rig.gateway.retention()["motion_files_removed"] == 2
    assert stored_files(queue_rig) == [sha(kept)]

    age_files(queue_rig, 48)  # named, so it stays however old
    assert queue_rig.gateway.motions.retention() == {"motion_files_removed": 0}
    assert stored_files(queue_rig) == [sha(kept)]


def test_review_purge_leaves_movement_media_and_movement_retention_leaves_review_media(
    queue_rig,
) -> None:
    item = queue_rig.publish("one")
    put_section(queue_rig)
    put_media(queue_rig, PREVIEW)
    age_files(queue_rig, 24 * 30)
    queue_rig.clock.advance(days=30)

    queue_rig.gateway.store.retention()
    assert stored_files(queue_rig) == [sha(PREVIEW)]

    queue_rig.gateway.motions.retention()
    assert (
        queue_rig.phone.get(f"/media/{item['library_id']}/{item['sha256']}/original").status_code
        == 200
    )


@pytest.mark.parametrize(
    "change",
    [
        {"path": "C:\\Users\\x\\wave.mp4"},
        {"name": "a/b"},
        {"name": "x" * 81},
        {"id": "../x"},
        {"preview": "xyz"},
        {"harvested": "yes"},
    ],
)
def test_an_entry_outside_the_contract_is_refused(queue_rig, change) -> None:
    assert put_section(queue_rig, [{**entry(), **change}]).status_code == 422
    assert queue_rig.phone.get("/api/catalog/motions").status_code == 404


def test_the_list_is_capped_at_a_hundred_and_stays_in_the_body_limit(queue_rig) -> None:
    many = [entry(f"m{n:03d}", label="wave") for n in range(101)]
    assert put_section(queue_rig, many).status_code == 422
    hundred = [
        entry(f"{'n' * 70}{n:03d}", label="w" * 40, id=f"ma-{'i' * 100}{n:03d}") for n in range(100)
    ]
    assert put_section(queue_rig, hundred).status_code == 200


def test_an_older_gateway_page_without_motions_still_builds(rig) -> None:
    from review_gateway.phone_app import build_phone_app
    from review_gateway.sync_app import build_sync_app

    store = rig.gateway.store
    secret = rig.settings.secret_file.read_text().strip().encode()
    phone = build_phone_app(store, rig.clock, rig.gateway.ratings, rig.gateway.timings)
    sync = build_sync_app(
        store, rig.gateway.contract, secret, None, rig.gateway.ratings, rig.gateway.timings
    )
    assert not [route for route in phone.routes if "motion" in route.path]
    assert not [route for route in sync.routes if "motion" in route.path]
