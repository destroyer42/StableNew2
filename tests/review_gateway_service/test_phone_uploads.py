"""PHONE-UPLOAD-GATEWAY: a phone sends a file in pieces, the gateway holds it, the PC fetches and answers it."""

from __future__ import annotations

import asyncio
import json
import logging
import struct
import uuid
import zlib

import pytest

from tests.review_gateway_service.conftest import SCHEMA_VERSION, Rig, sha

MIB = 1024**2
SCOPES = ("review", "queue")
SECTION = {
    "purposes": [
        {"purpose": name, "media_types": types, "max_bytes": size, "max_side": side}
        for name, types, size, side in (
            ("start_picture", ["image/png", "image/jpeg"], 16 * MIB, 4096),
            ("drag_video", ["video/mp4", "video/quicktime"], 64 * MIB, 1920),
            ("mask_video", ["video/mp4", "video/quicktime"], 64 * MIB, 1920),
        )
    ]
}


def png(width: int = 512, height: int = 512, extra: int = 0) -> bytes:
    chunk = b"IHDR" + struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    head = struct.pack(">I", 13) + chunk + struct.pack(">I", zlib.crc32(chunk))
    return bytes.fromhex("89504e470d0a1a0a") + head + b"picture-content" + b"\0" * extra


def jpeg(width: int = 512, height: int = 512) -> bytes:
    size = struct.pack(">BHH", 8, height, width)
    return b"\xff\xd8\xff\xe0\x00\x04ab\xff\xff\xc0\x00\x0b" + size + b"\x01\x01\x11\x00"


def box(name: bytes, body: bytes = b"") -> bytes:
    return struct.pack(">I", 8 + len(body)) + name + body


def mp4(brand: bytes = b"isom") -> bytes:
    return box(b"ftyp", brand + b"\0\0\0\0") + box(b"mdat", b"x" * 40) + box(b"moov", b"y" * 20)


def publish_section(rig: Rig) -> None:
    sent = rig.sync.put(
        "/sync/v1/catalog-sections/uploads",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "uploads",
            "revision": "a" * 64,
            "published_at": rig.clock.stamp(),
            "truncated": False,
            "body": SECTION,
        },
    )
    assert sent.status_code == 200, sent.text


@pytest.fixture
def up(rig):
    rig.device = rig.pair(scopes=SCOPES)
    publish_section(rig)
    return rig


def declare(rig, data: bytes = b"", phone=None, **changes):
    body = {
        "upload_id": str(uuid.uuid4()),
        "purpose": "start_picture",
        "media_type": "image/png",
        "size": len(data),
        "sha256": sha(data),
        **changes,
    }
    return body, (phone or rig.phone).post("/api/uploads", json=body)


def send(rig, upload_id: str, data: bytes, offset: int = 0, phone=None):
    return (phone or rig.phone).put(f"/api/uploads/{upload_id}/{offset}", content=data)


def complete(rig, data: bytes | None = None, **changes) -> tuple[str, dict]:
    data = png() if data is None else data
    body, started = declare(rig, data, **changes)
    assert started.status_code == 200, started.text
    for at in range(0, len(data), MIB):
        assert send(rig, body["upload_id"], data[at : at + MIB], at).status_code == 200
    done = rig.phone.post(f"/api/uploads/{body['upload_id']}/finish")
    assert done.status_code == 200, done.text
    return body["upload_id"], done.json()


def held(rig) -> list[str]:
    return sorted(path.name for path in rig.gateway.store.phone_files.directory.iterdir())


def state(rig, upload_id: str) -> str:
    return rig.phone.get(f"/api/uploads/{upload_id}").json()["state"]


def test_a_file_goes_from_the_phone_to_the_pc_and_leaves_the_gateway(up) -> None:
    data = png(extra=MIB + 100)
    upload_id, done = complete(up, data)
    assert done["state"] == "finished"
    assert up.phone.post(f"/api/uploads/{upload_id}/finish").json() == done
    (record,) = up.outbox()["records"]
    assert record["record_id"] == done["record_id"]
    params = record["control_request"]["params"]
    assert params == {
        "step": "queue",
        "upload_id": upload_id,
        "purpose": "start_picture",
        "media_type": "image/png",
        "size": len(data),
        "sha256": sha(data),
    }
    assert up.sync.get(f"/sync/v1/uploads/{upload_id}").content == data
    result = {
        "file_upload": {"library_id": "a" * 32, "source_sha256": sha(data), "sha256": "b" * 64}
    }
    answered = up.acknowledge(done["record_id"], receipt={"result": result})
    assert answered.status_code == 200, answered.text
    assert held(up) == [] and state(up, upload_id) == "applied"
    assert up.sync.get(f"/sync/v1/uploads/{upload_id}").status_code == 404
    read_back = up.phone.get(f"/api/actions/{done['record_id']}").json()
    assert read_back["receipt"]["result"] == result


def test_the_wire_record_is_one_the_pc_reads(up) -> None:
    from src.app.review_gateway_protocol import parse_record

    upload_id, _done = complete(up)
    request = parse_record(up.outbox()["records"][0]).request
    assert request.control == "file_upload" and request.params["upload_id"] == upload_id


@pytest.mark.parametrize("scopes", [("review",), ("queue",)])
def test_every_phone_route_needs_both_grants(rig, scopes) -> None:
    rig.pair(scopes=scopes)
    publish_section(rig)
    body, started = declare(rig, png())
    one = f"/api/uploads/{body['upload_id']}"
    answers = [
        started,
        rig.phone.get(one),
        rig.phone.delete(one),
        rig.phone.post(f"{one}/finish"),
        send(rig, body["upload_id"], b"x"),
    ]
    assert [answer.status_code for answer in answers] == [403] * 5
    assert held(rig) == []


def test_a_grant_taken_away_is_seen_by_the_write_itself(up) -> None:
    from review_gateway.errors import GatewayError

    body, _started = declare(up, png())
    with up.gateway.store.write() as db:
        db.execute("UPDATE device SET scopes = ?", (json.dumps(["review"]),))
    with pytest.raises(GatewayError, match="not_granted"):
        up.gateway.uploads.write_piece(up.device, body["upload_id"], 0, png())


def test_strangers_and_forged_requests_are_refused(up) -> None:
    body, _started = declare(up, png())
    one = f"/api/uploads/{body['upload_id']}"
    assert up.new_phone().get(one).status_code == 401
    bare = up.client(up.gateway.phone_app())
    assert bare.post("/api/uploads", json=body).status_code == 403
    assert up.client(up.gateway.sync_app()).get(f"/sync/v1{one[4:]}").status_code == 401


def test_another_phones_upload_does_not_exist(up) -> None:
    body, _started = declare(up, png())
    other = up.new_phone()
    up.pair(other, "H3KM7PQR", scopes=SCOPES)
    one = f"/api/uploads/{body['upload_id']}"
    answers = [
        other.get(one),
        other.delete(one),
        other.post(f"{one}/finish"),
        send(up, body["upload_id"], b"x", phone=other),
        other.post("/api/uploads", json=body),
    ]
    assert [answer.status_code for answer in answers] == [404] * 5
    assert state(up, body["upload_id"]) == "open"


def test_a_phone_cannot_make_the_record_itself(up) -> None:
    params = {"step": "queue", "upload_id": str(uuid.uuid4()), "purpose": "start_picture"}
    params |= {"media_type": "image/png", "size": 1, "sha256": "a" * 64}
    body = {"control": "file_upload", "target": {}, "params": params, "idempotency_key": "k" * 16}
    assert up.phone.post("/api/controls", json=body).status_code == 422
    assert up.outbox()["records"] == []


def test_the_same_start_repeats_its_state_and_another_body_conflicts(up) -> None:
    data = png()
    body, first = declare(up, data)
    assert up.phone.post("/api/uploads", json=body).json() == first.json()
    changed = up.phone.post("/api/uploads", json={**body, "size": body["size"] + 1})
    assert (changed.status_code, changed.json()["error"]) == (409, "upload_conflict")


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"size": 16 * MIB + 1}, 413),
        ({"size": 64 * MIB + 1, "purpose": "drag_video", "media_type": "video/mp4"}, 413),
        ({"size": 0}, 422),
        ({"size": True}, 422),
        ({"sha256": "A" * 64}, 422),
        ({"upload_id": "../../etc/passwd"}, 422),
        ({"purpose": "mask_video"}, 422),
        ({"purpose": ["start_picture"]}, 422),
        ({"media_type": "image/heic"}, 422),
        ({"name": "holiday.png"}, 422),
    ],
)
def test_a_declaration_outside_the_limits_is_refused(up, changes, status) -> None:
    assert declare(up, png(), **changes)[1].status_code == status


def test_a_piece_is_held_to_its_cap_and_to_the_declared_size(up) -> None:
    body, _started = declare(up, b"x" * 10)
    assert send(up, body["upload_id"], b"x" * (MIB + 1)).status_code == 413
    assert send(up, body["upload_id"], b"x" * 11).status_code == 413
    assert send(up, body["upload_id"], b"").status_code == 422
    unsized = up.phone.put(f"/api/uploads/{body['upload_id']}/0", content=iter([b"x"]))
    assert unsized.status_code == 411
    assert up.phone.put(f"/api/uploads/{body['upload_id']}/-1", content=b"x").status_code == 404
    assert held(up) == []


def video(size: int) -> dict:
    return {"purpose": "drag_video", "media_type": "video/mp4", "size": size}


def test_one_phones_open_uploads_are_capped_until_one_is_dropped(up) -> None:
    bodies = [declare(up, **video(64 * MIB))[0] for _ in range(4)]
    fifth = declare(up, png())[1]
    assert (fifth.status_code, fifth.json()["error"]) == (429, "too_many_uploads")
    assert up.phone.delete(f"/api/uploads/{bodies[0]['upload_id']}").json()["state"] == "cancelled"
    assert declare(up, png())[1].status_code == 200


def test_the_bytes_of_one_phone_are_capped(up, monkeypatch) -> None:
    monkeypatch.setattr("review_gateway.upload_store.PHONE_FILES", 9)
    assert all(declare(up, **video(64 * MIB))[1].is_success for _ in range(4))
    assert declare(up, png())[1].json()["error"] == "too_many_uploads"


@pytest.mark.parametrize(("size", "allowed"), [(1, 100), (64 * MIB, 16)])
def test_the_daily_allowance_counts_cancelled_uploads(up, size, allowed) -> None:
    for _ in range(allowed):
        body, started = declare(up, **video(size))
        assert started.status_code == 200
        up.phone.delete(f"/api/uploads/{body['upload_id']}")
    over = declare(up, png())[1]
    assert (over.status_code, over.json()["error"]) == (429, "daily_limit")
    up.clock.advance(hours=24, seconds=1)
    assert declare(up, png())[1].status_code == 200


def test_the_gateways_own_cap_counts_every_phone(up, monkeypatch) -> None:
    monkeypatch.setattr("review_gateway.upload_store.GATEWAY_BYTES", 100 * MIB)
    assert declare(up, **video(64 * MIB))[1].status_code == 200
    other = up.new_phone()
    up.pair(other, "H3KM7PQR", scopes=SCOPES)
    full = declare(up, phone=other, **video(64 * MIB))[1]
    assert (full.status_code, full.json()["error"]) == (507, "uploads_full")


def test_an_upload_never_takes_the_room_decisions_need(up, monkeypatch) -> None:
    from review_gateway.media import FREE_SPACE_RESERVE

    monkeypatch.setattr(
        "review_gateway.upload_store.shutil.disk_usage",
        lambda _path: type("Usage", (), {"free": FREE_SPACE_RESERVE + 10}),
    )
    assert declare(up, b"x" * 11)[1].json()["error"] == "storage_unavailable"


def test_one_phone_receives_two_pieces_at_once_and_a_slow_one_ends(up, monkeypatch) -> None:
    monkeypatch.setattr("review_gateway.upload_routes.PIECE_SECONDS", 1.0)
    data = png()
    bodies = [declare(up, data)[0]["upload_id"] for _ in range(2)]
    app = up.gateway.phone_app()
    second = up.new_phone()
    up.pair(second, code="M7RX3N9D", scopes=("review", "queue"))
    others = declare(up, data, phone=second)[0]["upload_id"]

    async def put(upload_id: str, *, stall: bool, phone=up.phone) -> int:
        cookie = "; ".join(f"{name}={value}" for name, value in phone.cookies.items())

        async def receive():
            if stall:
                await asyncio.sleep(30)
            return {"type": "http.request", "body": data, "more_body": False}

        status = []

        async def answer(message):
            status.append(message.get("status"))

        headers = {"x-review-gateway": "1", "cookie": cookie, "content-length": str(len(data))}
        path = f"/api/uploads/{upload_id}/0"
        scope = {"type": "http", "method": "PUT", "path": path, "raw_path": path.encode()}
        scope |= {"query_string": b"", "root_path": "", "scheme": "https", "http_version": "1.1"}
        scope["headers"] = [(name.encode(), value.encode()) for name, value in headers.items()]
        await app(scope, receive, answer)
        return status[0]

    async def scene() -> tuple[list[int], int, int, int]:
        slow = [asyncio.create_task(put(upload_id, stall=True)) for upload_id in bodies]
        await asyncio.sleep(0.5)
        third = await put(bodies[0], stall=False)
        other = await put(others, stall=False, phone=second)  # the other phone does not notice
        ended = await asyncio.gather(*slow)
        return ended, third, other, await put(bodies[0], stall=False)

    assert asyncio.run(scene()) == ([408] * 2, 503, 200, 200)


def test_a_lost_connection_continues_at_the_offset_held(up) -> None:
    data = png(extra=300)
    body, _started = declare(up, data)
    upload_id = body["upload_id"]
    assert send(up, upload_id, data[:100]).json()["received"] == 100
    again = send(up, upload_id, data[:100])
    assert (again.status_code, again.json()) == (409, {"error": "wrong_offset", "received": 100})
    early = up.phone.post(f"/api/uploads/{upload_id}/finish")
    assert (early.status_code, early.json()["error"]) == (409, "incomplete")
    assert up.phone.post("/api/uploads", json=body).json()["received"] == 100
    assert send(up, upload_id, data[100:], 100).status_code == 200
    assert up.phone.post(f"/api/uploads/{upload_id}/finish").status_code == 200


def test_a_crash_between_the_file_and_its_record_loses_nothing(up, monkeypatch) -> None:
    data = png(extra=300)
    upload_id = declare(up, data)[0]["upload_id"]
    send(up, upload_id, data[:100])
    # The piece reached the disk, its offset did not: what is on disk past the offset is cut off again.
    up.gateway.store.phone_files.write(upload_id, 100, b"torn" * 200)
    assert up.phone.get(f"/api/uploads/{upload_id}").json()["received"] == 100
    assert send(up, upload_id, data[100:], 100).status_code == 200
    path = up.gateway.store.phone_files.path(upload_id)
    assert path.read_bytes() == data

    # The check passed, the record was not written: finishing again writes the one record.
    def stop(*_args):
        raise OSError("stopped")

    with monkeypatch.context() as crash:
        crash.setattr(up.gateway.store, "enter_request", stop)
        assert up.phone.post(f"/api/uploads/{upload_id}/finish").status_code == 507
    assert state(up, upload_id) == "open" and up.outbox()["records"] == []
    assert up.phone.post(f"/api/uploads/{upload_id}/finish").status_code == 200
    assert len(up.outbox()["records"]) == 1


def test_a_file_shorter_than_its_record_is_sent_again_from_there(up) -> None:
    data = png(extra=300)
    upload_id = declare(up, data)[0]["upload_id"]
    send(up, upload_id, data[:200])
    up.gateway.store.phone_files.path(upload_id).write_bytes(data[:50])
    assert send(up, upload_id, data[200:], 200).json() == {"error": "wrong_offset", "received": 50}
    assert send(up, upload_id, data[50:], 50).status_code == 200
    assert up.phone.post(f"/api/uploads/{upload_id}/finish").status_code == 200


VIDEO = ("drag_video", "video/mp4")
PNG = ("start_picture", "image/png")
JPEG = ("start_picture", "image/jpeg")


@pytest.mark.parametrize(
    ("kind", "data", "code"),
    [
        (PNG, jpeg(), "wrong_type"),
        (PNG, png()[:20], "unreadable"),
        (PNG, png().replace(b"IHDR", b"IHDX"), "unreadable"),
        (PNG, png(255, 512), "picture_size"),
        (PNG, png(4097, 512), "picture_size"),
        (PNG, png(2**31, 2**31), "picture_size"),
        (JPEG, png(), "wrong_type"),
        (JPEG, jpeg(512, 0), "picture_size"),
        (JPEG, b"\xff\xd8\xff\xda" + b"\0" * 40, "unreadable"),
        (JPEG, b"\xff\xd8" + b"\xff\xe0\x00\x02" * 2000, "unreadable"),
        (VIDEO, png(), "wrong_type"),
        (VIDEO, mp4(b"heic"), "wrong_type"),
        (VIDEO, mp4(b"qt  "), "wrong_type"),
        (VIDEO, mp4()[:-1], "unreadable"),
        (VIDEO, box(b"ftyp", b"isom\0\0\0\0") + box(b"mdat"), "unreadable"),
        (VIDEO, mp4() + box(b"moov"), "unreadable"),
        (VIDEO, mp4() + b"\0\0\0\x04free", "unreadable"),
        (VIDEO, mp4() + b"\0\0\0\x01free" + b"\xff" * 8, "unreadable"),
        (VIDEO, mp4() + box(b"free") * 2000, "unreadable"),
    ],
    # The files themselves would be the test names, too long for the environment.
    ids=[f"bad-{number}" for number in range(19)],
)
def test_a_file_with_the_wrong_structure_is_refused_and_deleted(up, kind, data, code) -> None:
    body, _started = declare(up, data, purpose=kind[0], media_type=kind[1])
    send(up, body["upload_id"], data)
    for _again in range(2):
        refused = up.phone.post(f"/api/uploads/{body['upload_id']}/finish")
        assert (refused.status_code, refused.json()["error"]) == (422, code)
    assert held(up) == [] and up.outbox()["records"] == []
    assert state(up, body["upload_id"]) == "rejected"


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        (JPEG, jpeg()),
        (VIDEO, mp4()),
        (("mask_video", "video/quicktime"), mp4(b"qt  ")),
        (VIDEO, box(b"ftyp", b"isom\0\0\0\0") + box(b"moov") + b"\0\0\0\0mdatrest"),
    ],
    ids=["jpeg", "mp4", "quicktime", "last-box-to-the-end"],
)
def test_each_type_passes(up, kind, data) -> None:
    assert complete(up, data, purpose=kind[0], media_type=kind[1])[1]["state"] == "finished"


def test_other_bytes_than_declared_are_refused(up) -> None:
    data = png()
    body, _started = declare(up, data, sha256="0" * 64)
    send(up, body["upload_id"], data)
    refused = up.phone.post(f"/api/uploads/{body['upload_id']}/finish")
    assert refused.json()["error"] == "hash_mismatch" and held(up) == []


def test_an_unfinished_upload_goes_24_hours_after_its_last_piece(up) -> None:
    upload_id = declare(up, png())[0]["upload_id"]
    up.clock.advance(hours=23)
    send(up, upload_id, png()[:10])
    up.clock.advance(hours=23)
    assert up.gateway.retention()["phone_uploads_expired"] == 0 and held(up) == [upload_id]
    up.clock.advance(hours=1)
    assert up.gateway.retention()["phone_uploads_expired"] == 1
    assert held(up) == [] and state(up, upload_id) == "expired"
    assert send(up, upload_id, png()[10:], 10).json()["error"] == "not_open"


def test_a_finished_upload_waits_seven_days_for_the_pc(up) -> None:
    upload_id, done = complete(up)
    up.clock.advance(days=6, hours=23)
    up.gateway.retention()
    assert held(up) == [upload_id]
    up.clock.advance(hours=1)
    up.gateway.retention()
    assert held(up) == [] and up.outbox()["records"] == []
    answer = up.phone.get(f"/api/actions/{done['record_id']}").json()
    assert (answer["state"], answer["reason_code"]) == ("refused", "request_expired")
    assert up.acknowledge(done["record_id"]).json() == {"status": "already_acknowledged"}


def test_a_refusal_or_a_cancelled_record_deletes_the_file(up) -> None:
    refused, first = complete(up)
    cancelled, second = complete(up, png(extra=1))
    assert held(up) == sorted([refused, cancelled])
    # What a PC put back to an older version answers.
    up.acknowledge(first["record_id"], "refused", reason_code="invalid_record")
    late = up.phone.delete(f"/api/uploads/{cancelled}")
    assert (late.status_code, late.json()["error"]) == (409, "already_finished")
    assert up.phone.post(f"/api/actions/{second['record_id']}/cancel").status_code == 200
    assert held(up) == []
    assert (state(up, refused), state(up, cancelled)) == ("refused", "cancelled")


def test_a_file_that_could_not_be_deleted_goes_with_the_next_sweep(up, monkeypatch) -> None:
    upload_id, done = complete(up)
    with monkeypatch.context() as busy:
        busy.setattr(
            "pathlib.Path.unlink", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError())
        )
        assert up.acknowledge(done["record_id"]).status_code == 200
    assert held(up) == [upload_id]
    assert up.gateway.retention()["phone_upload_files_removed"] == 1
    assert held(up) == []


def test_revoking_a_phone_deletes_its_uploads_only(up) -> None:
    body, _started = declare(up, png())
    send(up, body["upload_id"], png()[:10])
    upload_id, _done = complete(up)
    other = up.new_phone()
    up.pair(other, "H3KM7PQR", scopes=SCOPES)
    kept = declare(up, png(), phone=other)[0]["upload_id"]
    send(up, kept, png(), phone=other)
    assert up.gateway.store.revoke_device(up.device)
    assert held(up) == [kept]
    assert up.sync.get(f"/sync/v1/uploads/{upload_id}").status_code == 404
    assert send(up, body["upload_id"], png()[10:], 10).status_code == 401


def test_a_piece_on_its_way_when_the_phone_is_revoked_leaves_no_file(up, monkeypatch) -> None:
    from review_gateway.errors import GatewayError

    upload_id = declare(up, png())[0]["upload_id"]
    files = up.gateway.store.phone_files
    write = files.write

    def revoked_meanwhile(*args):
        up.gateway.store.revoke_device(up.device)
        return write(*args)

    monkeypatch.setattr(files, "write", revoked_meanwhile)
    with pytest.raises(GatewayError, match="not_enrolled"):
        up.gateway.uploads.write_piece(up.device, upload_id, 0, png())
    assert held(up) == []


def test_an_old_pc_gets_no_upload_and_works_as_before(rig) -> None:
    rig.pair(scopes=SCOPES)
    refused = declare(rig, png())[1]
    assert (refused.status_code, refused.json()["error"]) == (409, "pc_unsupported")
    assert rig.phone.get("/api/catalog/uploads").status_code == 404
    assert "phone_upload" in rig.sync.get("/sync/v1/health").json()["features"]
    item = rig.publish()
    assert rig.decide(item).status_code == 200
    assert len(rig.outbox()["records"]) == 1


def test_the_pc_reads_only_finished_uploads(up) -> None:
    body, _started = declare(up, png())
    send(up, body["upload_id"], png())
    assert up.sync.get(f"/sync/v1/uploads/{body['upload_id']}").status_code == 404
    assert up.sync.get("/sync/v1/uploads/not-an-id").status_code == 404


def test_a_file_removed_after_the_lookup_is_a_plain_404(up, monkeypatch) -> None:
    """A cancel can remove the file between finding it and answering (UPLOAD-CANCEL-FLAKE)."""

    from review_gateway.upload_store import UploadStore

    upload_id, _done = complete(up)
    found = UploadStore.for_pc

    def cancelled_meanwhile(store, asked):
        path = found(store, asked)
        path.unlink()
        return path

    monkeypatch.setattr(UploadStore, "for_pc", cancelled_meanwhile)
    answer = up.sync.get(f"/sync/v1/uploads/{upload_id}")
    assert answer.status_code == 404
    assert answer.json()["error"] == "not_found"


def test_nothing_from_the_phone_reaches_a_log(up, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    declare(up, png(), name="holiday.png")
    upload_id, done = complete(up)
    bad = b"secret-content" * 10
    body, _started = declare(up, bad)
    send(up, body["upload_id"], bad)
    up.phone.post(f"/api/uploads/{body['upload_id']}/finish")
    up.acknowledge(done["record_id"])
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("review_gateway")]
    assert any(upload_id[:8] in line for line in lines)
    assert any("wrong_type" in line for line in lines)
    everything = "\n".join(lines)
    for private in (
        "holiday",
        "secret",
        "picture-content",
        upload_id,
        sha(png()),
        sha(bad),
        "uploads/",
    ):
        assert private not in everything


def test_status_has_its_own_lines_for_uploads(up) -> None:
    complete(up)
    status = up.gateway.store.status()
    assert (status["phone_uploads"], status["phone_upload_bytes"]) == (1, len(png()))
