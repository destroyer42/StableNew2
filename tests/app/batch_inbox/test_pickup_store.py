"""Atomic pickup and the state store: each file taken once; duplicates, conflicts and refusals filed."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from src.app.batch_inbox import (
    BatchRejected,
    InboxPickup,
    InboxStore,
    PickupResult,
    RejectReason,
    default_inbox_root,
)
from src.app.batch_inbox import pickup as pickup_module
from src.app.batch_inbox.schema import MAX_FILE_BYTES

BATCH_ID = "lim-video-2026-12-08"
NAME = f"{BATCH_ID}.batch.json"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> InboxStore:
    store = InboxStore(tmp_path / "batch-inbox", clock=lambda: NOW)
    store.ensure()
    return store


@pytest.fixture
def pickup(store, inbox) -> InboxPickup:
    return InboxPickup(store, source_roots=[inbox.root])


def hand_over(store: InboxStore, data: bytes, name: str = NAME) -> Path:
    """As a writer does: a temp file, then one rename."""

    temp = store.incoming / f"{name}.tmp"
    temp.write_bytes(data)
    target = store.incoming / name
    os.replace(temp, target)
    return target


def names(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


def reason_file(store: InboxStore, stem: str = BATCH_ID) -> dict:
    return json.loads((store.rejected / f"{stem}.reason.json").read_text(encoding="utf-8"))


def test_a_good_file_moves_to_state_with_its_record(store, pickup, inbox):
    hand_over(store, inbox.encode(inbox.batch()))

    (outcome,) = pickup.scan()

    assert (outcome.batch_id, outcome.result) == (BATCH_ID, PickupResult.ACCEPTED)
    assert names(store.incoming) == []
    assert names(store.state) == [NAME, f"{BATCH_ID}.state.json"]
    record = store.record(BATCH_ID)
    assert record.status == "received" and record.intent_count == 1
    assert record.received_at == "2026-12-08T12:00:00+00:00"
    assert store.records() == ([record], [])
    assert store.load_batch(BATCH_ID, source_roots=[inbox.root]).digest == record.digest
    assert pickup.scan() == []


def test_only_finished_batch_files_are_read(store, pickup, inbox):
    data = inbox.encode(inbox.batch())
    for name in (f"{NAME}.tmp", "notes.txt", "x.json"):
        (store.incoming / name).write_bytes(data)
    (store.incoming / "folder.batch.json").mkdir()

    assert pickup.scan() == []
    assert names(store.incoming) == sorted(
        [f"{NAME}.tmp", "notes.txt", "x.json", "folder.batch.json"]
    )


def test_the_same_file_again_is_a_no_op(store, pickup, inbox):
    hand_over(store, inbox.encode(inbox.batch()))
    pickup.scan()
    before = store.record(BATCH_ID)

    hand_over(store, json.dumps(inbox.batch(), indent=2).encode("utf-8"))
    (outcome,) = pickup.scan()

    assert outcome.result is PickupResult.DUPLICATE
    assert store.record(BATCH_ID) == before
    assert names(store.incoming) == [] and names(store.rejected) == []
    assert names(store.state) == [NAME, f"{BATCH_ID}.state.json"]


def test_the_same_file_again_is_a_no_op_after_it_is_done_and_its_source_gone(store, pickup, inbox):
    data = inbox.encode(inbox.batch())
    hand_over(store, data)
    pickup.scan()
    assert store.mark_done(BATCH_ID).status == "done"
    assert store.mark_done(BATCH_ID).status == "done"
    assert names(store.done) == [NAME]
    inbox.source.unlink()

    hand_over(store, data)
    (outcome,) = pickup.scan()

    assert outcome.result is PickupResult.DUPLICATE
    assert store.record(BATCH_ID).status == "done"
    assert names(store.state) == [f"{BATCH_ID}.state.json"] and names(store.rejected) == []


def test_the_same_id_with_other_content_is_a_conflict(store, pickup, inbox):
    hand_over(store, inbox.encode(inbox.batch()))
    pickup.scan()
    before = store.record(BATCH_ID)
    original = store.batch_path(BATCH_ID).read_bytes()

    hand_over(store, inbox.encode(inbox.batch(label="changed")))
    (outcome,) = pickup.scan()

    assert outcome.reason is RejectReason.BATCH_CONFLICT
    assert reason_file(store)["reason"] == "batch_conflict"
    assert store.record(BATCH_ID) == before
    assert store.batch_path(BATCH_ID).read_bytes() == original


def test_a_refused_file_is_kept_beside_its_reason(store, pickup, inbox):
    bad = inbox.batch(intents=[inbox.video(), inbox.video(sources=[str(inbox.outside)])])
    data = inbox.encode(bad)
    hand_over(store, data)

    (outcome,) = pickup.scan()

    assert outcome.result is PickupResult.REJECTED
    assert (store.rejected / NAME).read_bytes() == data
    reason = reason_file(store)
    assert reason["schema"] == "stablenew.batch-inbox.rejected.v1"
    assert (reason["batch_id"], reason["reason"]) == (BATCH_ID, "source_outside_roots")
    assert reason["intent_index"] == 1 and reason["rejected_at"]
    assert "secret" not in json.dumps(reason)
    assert store.record(BATCH_ID) is None and names(store.state) == []


def test_a_second_refusal_keeps_the_first(store, pickup):
    for data in (b"{", b"["):
        hand_over(store, data)
        pickup.scan()

    kept = names(store.rejected)
    assert len(kept) == 4 and (store.rejected / NAME).read_bytes() == b"{"
    assert all(name.startswith(BATCH_ID) for name in kept)


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b" " * (MAX_FILE_BYTES + 5), RejectReason.FILE_TOO_LARGE),
        (b"\xff\xfe", RejectReason.ENCODING_INVALID),
        (b"{not json", RejectReason.JSON_INVALID),
    ],
    ids=["oversize", "bad-utf8", "bad-json"],
)
def test_hostile_files_are_filed_with_their_reason(store, pickup, data, reason):
    hand_over(store, data)

    (outcome,) = pickup.scan()

    assert outcome.reason is reason
    assert names(store.incoming) == [] and names(store.state) == []


def test_the_file_must_be_named_for_its_batch(store, pickup, inbox):
    hand_over(store, inbox.encode(inbox.batch()), "another.batch.json")

    (outcome,) = pickup.scan()

    assert outcome.reason is RejectReason.BATCH_ID_MISMATCH and store.record(BATCH_ID) is None


def test_a_renamed_copy_cannot_pose_as_the_recorded_batch(store, pickup, inbox):
    hand_over(store, inbox.encode(inbox.batch()))
    pickup.scan()

    hand_over(store, inbox.encode(inbox.batch()), "another.batch.json")
    (outcome,) = pickup.scan()

    assert outcome.reason is RejectReason.BATCH_ID_MISMATCH


@pytest.mark.parametrize("name", ["Bad Name.batch.json", ".batch.json", "nul.x.batch.json"])
def test_a_file_whose_name_is_no_batch_id_is_filed_under_a_safe_name(store, pickup, inbox, name):
    hand_over(store, inbox.encode(inbox.batch()), name)

    (outcome,) = pickup.scan()

    assert outcome.result is PickupResult.REJECTED and outcome.batch_id == "_unnamed"
    assert reason_file(store, "_unnamed")["batch_id"] == ""


def test_a_link_in_incoming_is_refused_and_its_target_left_alone(store, pickup, tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    link = store.incoming / NAME
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target / "keep.txt")

    (outcome,) = pickup.scan()

    assert outcome.reason is RejectReason.NOT_A_REGULAR_FILE
    assert names(store.incoming) == []
    assert (target / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_files_are_taken_in_arrival_order(store, pickup, inbox):
    for stamp, batch_id in ((2_000, "aaa"), (1_000, "zzz")):
        path = hand_over(
            store, inbox.encode(inbox.batch(batch_id=batch_id)), f"{batch_id}.batch.json"
        )
        os.utime(path, (stamp, stamp))

    assert [outcome.batch_id for outcome in pickup.scan()] == ["zzz", "aaa"]


def test_a_file_that_cannot_be_taken_yet_waits(store, pickup, inbox, monkeypatch):
    hand_over(store, inbox.encode(inbox.batch()))

    def locked(*args, **kwargs):
        raise PermissionError("still open")

    with monkeypatch.context() as patch:
        patch.setattr(os, "rename", locked)
        assert pickup.scan() == []
    assert names(store.incoming) == [NAME]

    assert pickup.scan()[0].result is PickupResult.ACCEPTED


def test_a_claim_left_before_the_record_is_finished(store, pickup, inbox):
    (store.state / f"{BATCH_ID}.0123456789ab.claim").write_bytes(inbox.encode(inbox.batch()))

    (outcome,) = pickup.scan()

    assert outcome.result is PickupResult.ACCEPTED
    assert names(store.state) == [NAME, f"{BATCH_ID}.state.json"]


def test_a_claim_left_after_the_record_is_put_in_place(store, pickup, inbox):
    hand_over(store, inbox.encode(inbox.batch()))
    pickup.scan()
    os.replace(store.batch_path(BATCH_ID), store.state / f"{BATCH_ID}.0123456789ab.claim")

    (outcome,) = pickup.scan()

    assert outcome.result is PickupResult.DUPLICATE
    assert names(store.state) == [NAME, f"{BATCH_ID}.state.json"]


def test_a_validator_failure_refuses_the_file_instead_of_looping(store, pickup, inbox, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(pickup_module, "parse_batch_bytes", broken)
    hand_over(store, inbox.encode(inbox.batch()))

    (outcome,) = pickup.scan()

    assert (outcome.reason, outcome.detail) == (RejectReason.VALIDATION_FAILED, "RuntimeError")
    assert names(store.state) == []


@pytest.mark.parametrize("record", [b"{", b"[]", b'"x"', b"{}", b'{"schema": "other"}'])
def test_an_unreadable_record_fails_closed(store, pickup, inbox, record):
    (store.state / f"{BATCH_ID}.state.json").write_bytes(record)
    hand_over(store, inbox.encode(inbox.batch()))

    (outcome,) = pickup.scan()

    assert outcome.reason is RejectReason.STATE_RECORD_UNREADABLE
    assert store.records() == ([], [BATCH_ID])


def test_load_batch_notices_a_changed_stored_file(store, pickup, inbox):
    hand_over(store, inbox.encode(inbox.batch()))
    pickup.scan()
    store.batch_path(BATCH_ID).write_bytes(inbox.encode(inbox.batch(label="edited")))

    with pytest.raises(BatchRejected) as caught:
        store.load_batch(BATCH_ID, source_roots=[inbox.root])

    assert caught.value.reason is RejectReason.BATCH_CONFLICT


def test_load_batch_checks_the_sources_again(store, pickup, inbox):
    hand_over(store, inbox.encode(inbox.batch()))
    pickup.scan()
    inbox.source.unlink()

    with pytest.raises(BatchRejected) as caught:
        store.load_batch(BATCH_ID, source_roots=[inbox.root])

    assert caught.value.reason is RejectReason.SOURCE_UNREADABLE


def test_a_batch_refused_after_receipt_can_be_sent_again(store, pickup, inbox):
    data = inbox.encode(inbox.batch())
    hand_over(store, data)
    pickup.scan()

    store.reject_accepted(
        BATCH_ID, BatchRejected(RejectReason.MODEL_MISSING, "wan.safetensors is not installed")
    )

    assert store.record(BATCH_ID) is None and names(store.state) == []
    assert reason_file(store)["reason"] == "model_missing"
    hand_over(store, data)
    assert pickup.scan()[0].result is PickupResult.ACCEPTED


@pytest.mark.parametrize("batch_id", ["..", "../x", "a/b", ""])
def test_the_store_takes_only_batch_ids(store, batch_id):
    with pytest.raises(BatchRejected):
        store.record(batch_id)


def test_the_default_root_is_per_user_local_data(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_inbox_root() == tmp_path / "StableNew" / "batch-inbox"

    monkeypatch.delenv("LOCALAPPDATA")
    with pytest.raises(OSError):
        default_inbox_root()


def test_scan_creates_the_folders(tmp_path, inbox):
    store = InboxStore(tmp_path / "new")

    assert InboxPickup(store, source_roots=[inbox.root]).scan() == []
    assert names(store.root) == ["done", "incoming", "rejected", "state"]
