"""PHONE-UPLOAD-PC-PULL: the PC fetches, checks and files what a phone sent, against a fake gateway.

Hermetic: temp folders, the real ledger, applier, sync worker and picture checker; videos use a stand-in for the
checker and the inspector (``test_phone_upload_media.py`` covers the real one).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import shutil
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.phone_control import file_upload, registry, sections_uploads
from src.app.phone_control.plan import ControlContext
from src.app.phone_upload_media import CleanMedia, UploadRefused
from src.app.review_gateway_actions import GatewayActions
from src.app.review_gateway_apply import RecordApplier
from src.app.review_gateway_client import (
    DOWNLOAD_BLOCK,
    GatewayError,
    GatewayUnavailable,
    PinnedHttpsTransport,
    SinkFailed,
)
from src.app.review_gateway_store import GatewaySettings
from src.app.site_phone_queue import gateway_owner
from src.video.motion_library import importer
from src.video.motion_library.store import MotionLibraryStore
from tests.app.test_phone_control_flow import ControlEnv
from tests.helpers.review_gateway_fakes import validate_def


def _png(colour: str = "#336699") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (320, 256), colour).save(out, "PNG")
    return out.getvalue()


class UploadEnv(ControlEnv):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        (tmp_path / "motions").mkdir()
        self.store = MotionLibraryStore(tmp_path / "motions")
        self.files: dict[str, bytes] = {}
        self.fetched: list[str] = []
        self.fetch_error: Exception | None = None
        self.gateway.download = self._download
        self.actions = GatewayActions(
            self.ledger,
            self.compiler,
            lambda *_args: pytest.fail("an upload admitted a job"),
            owner_of=gateway_owner,
            clock=self.clock,
            controls=registry.CONTROLS,
            context=ControlContext(
                ledger=self.ledger,
                output_root=self.root,
                video=SimpleNamespace(motion_library=lambda: self.store),
            ),
        )
        self.sync._applier = RecordApplier(
            self.ledger,
            self.root,
            tmp_path / "learning.jsonl",
            active_inputs=set,
            actions=self.actions,
        )

    def _download(self, path, sink, *, headers, timeout, limit, cancelled) -> int:
        assert headers["Authorization"].startswith("Bearer ")
        if self.fetch_error is not None:
            raise self.fetch_error
        upload_id = path.rsplit("/", 1)[1]
        self.fetched.append(upload_id)
        if upload_id not in self.files:
            return 404
        if len(self.files[upload_id]) > limit:
            raise GatewayError("response_too_large")
        sink.write(self.files[upload_id])
        return 200

    def send(self, body: bytes, purpose="start_picture", media_type="image/png", **other) -> dict:
        upload_id = other.pop("upload_id", str(uuid.uuid4()))
        key = other.pop("key", upload_id)
        self.files.setdefault(upload_id, body)
        params = {
            "step": "queue",
            "upload_id": upload_id,
            "purpose": purpose,
            "media_type": media_type,
            "size": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
        } | other
        return self.control("file_upload", {}, key=key, **params)

    def cycle(self) -> None:
        self.sync.run_cycle()
        self.sync.uploads.join(60)

    def acked(self, record: dict) -> dict | None:
        found = [a for a in self.gateway.acks if a["record_id"] == record["record_id"]]
        assert len(found) <= 1
        return found[0] if found else None

    def finish(self, record: dict) -> dict:
        for _ in range(3):
            self.cycle()
        ack = self.acked(record)
        assert ack is not None
        return ack

    def pictures(self) -> list[Path]:
        return [p for p in (self.root / "phone_uploads").rglob("*") if p.is_file()]

    def left(self) -> list[Path]:
        folder = file_upload.staging(self.ledger)
        return list(folder.iterdir()) if folder.is_dir() else []


@pytest.fixture
def env(tmp_path):
    environment = UploadEnv(tmp_path)
    environment.pair()
    yield environment
    environment.sync.uploads.join(60)
    environment.close()


@pytest.fixture
def videos(env, monkeypatch):
    def check(data, purpose, media_type, destination, *, cancel=None):
        Path(destination).write_bytes(b"clean " + data[:])
        sha = hashlib.sha256(b"clean " + data[:]).hexdigest()
        source = hashlib.sha256(data).hexdigest()
        return CleanMedia(Path(destination), "video/mp4", source, sha, 1, 640, 480)

    facts = SimpleNamespace(
        duration_seconds=1.0, display_width=640, display_height=480, reported_fps=16.0
    )
    facts.frame_count = 16
    looked = SimpleNamespace(status="ok", facts=facts, frames=())
    defaults = dict(importer.import_video.__kwdefaults__, inspect=lambda *_a: looked)
    monkeypatch.setattr(importer.import_video, "__kwdefaults__", defaults)
    env.sync.uploads._check = check


def _code(ack: dict) -> str:
    assert ack["outcome"] == "refused"
    return ack["receipt"]["result"]["file_upload"]["code"]


def test_a_start_picture_is_filed_and_the_publisher_sends_it_like_any_output(env):
    body = _png()
    ack = env.finish(env.send(body))
    result = ack["receipt"]["result"]["file_upload"]
    (picture,) = env.pictures()
    assert ack["outcome"] == "applied" and not ack["receipt"].get("job_ids")
    assert result["source_sha256"] == hashlib.sha256(body).hexdigest()
    assert result["sha256"] == hashlib.sha256(picture.read_bytes()).hexdigest()
    assert not env.left() and env.submitted == []
    # The publisher needs no change: the item arrives under the id the receipt named.
    env.library.start(refresh=True)
    for _ in range(200):
        env.sync.run_cycle()
        if result["library_id"] in env.gateway.manifests:
            break
        threading.Event().wait(0.05)
    assert result["library_id"] in env.gateway.manifests


@pytest.mark.parametrize(
    ("purpose", "media_type", "tag"),
    [("drag_video", "video/mp4", "ttm-drag"), ("mask_video", "video/quicktime", "ttm-mask")],
)
def test_a_video_goes_to_the_motion_library_under_its_tag(env, videos, purpose, media_type, tag):
    ack = env.finish(env.send(b"a video", purpose, media_type))
    asset = env.store.get(ack["receipt"]["result"]["file_upload"]["motion_id"])
    assert asset is not None and tag in asset.tags
    assert env.store.asset_path(asset).read_bytes() == b"clean a video"
    assert not env.pictures() and not env.left()


@pytest.mark.parametrize("sent", [b"\x89PNG other bytes", _png() + b"more"])
def test_other_bytes_than_declared_are_refused(env, sent):
    body = _png()
    upload_id = str(uuid.uuid4())
    env.files[upload_id] = sent.ljust(len(body), b"x") if len(sent) < len(body) else sent
    assert _code(env.finish(env.send(body, upload_id=upload_id))) == "hash_mismatch"
    assert not env.pictures() and not env.left()


def test_a_checker_refusal_and_a_missing_file_reach_the_phone_as_closed_codes(env):
    assert _code(env.finish(env.send(b"\x89PNG\r\n\x1a\nnot a picture"))) == "unreadable"
    gone = env.send(_png())
    env.files.clear()
    assert _code(env.finish(gone)) == "file_gone"
    assert not env.pictures() and not env.left()


def test_a_replay_repeats_the_receipt_and_stores_nothing_twice(env):
    body, upload_id = _png(), str(uuid.uuid4())
    first = env.finish(env.send(body, upload_id=upload_id))
    again = env.finish(env.send(body, upload_id=upload_id))
    assert again["outcome"] == "duplicate" and again["receipt"] == first["receipt"]
    assert len(env.pictures()) == 1 and env.fetched == [upload_id]


def test_an_id_used_again_for_another_file_is_refused(env):
    upload_id = str(uuid.uuid4())
    env.finish(env.send(_png(), upload_id=upload_id))
    other = env.send(_png("#ff0000"), upload_id=upload_id, key=uuid.uuid4().hex)
    assert env.finish(other)["outcome"] == "refused"
    assert len(env.pictures()) == 1


@pytest.mark.parametrize("purpose", ["start_picture", "drag_video"])
def test_a_stop_after_filing_loses_and_doubles_nothing(env, videos, monkeypatch, purpose):
    if purpose == "start_picture":
        record = env.send(_png())
        env.sync.uploads._check = file_upload.media.clean_upload
    else:
        record = env.send(b"a video", purpose, "video/mp4")
    real = env.ledger.set_upload

    def stop(upload_id, state, result, *, was):
        if state == "filed":
            raise file_upload.StillWorking  # the app stopped here: no row, no answer
        return real(upload_id, state, result, was=was)

    monkeypatch.setattr(env.ledger, "set_upload", stop)
    env.cycle()
    env.cycle()
    assert env.acked(record) is None  # filed, but neither recorded nor answered
    assert len(env.pictures()) + len(env.store.assets()) == 1
    monkeypatch.setattr(env.ledger, "set_upload", real)
    assert env.finish(record)["outcome"] == "applied"
    assert len(env.pictures()) + len(env.store.assets()) == 1 and not env.left()


def test_a_phone_revoked_while_its_file_waits_gets_nothing_filed(env):
    record = env.send(_png())
    env.cycle()
    assert env.left()  # checked, not filed
    env.sync.revoke("phone-device-01")
    assert env.finish(record)["outcome"] == "refused"
    assert not env.pictures() and not env.left()


def test_a_full_disk_is_tried_again_and_then_told(env, monkeypatch):
    now = [0.0]
    env.sync.uploads._monotonic = lambda: now[0]
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: SimpleNamespace(free=0))
    record = env.send(_png())
    for _ in range(file_upload.TRIES + 1):
        assert env.acked(record) is None
        env.cycle()
        now[0] += file_upload.RETRY_SECONDS
    assert _code(env.finish(record)) == "write_failed"
    assert env.fetched == [] and not env.left()


def test_a_size_over_the_cap_is_never_fetched(env):
    record = env.send(_png(), size=sections_uploads.max_bytes("start_picture") + 1)
    assert _code(env.finish(record)) == "too_many_bytes" and env.fetched == []


@pytest.mark.parametrize(
    "error", [GatewayUnavailable("gateway_unreachable"), SinkFailed()], ids=["offline", "disk"]
)
def test_a_passing_failure_is_tried_again(env, error):
    now = [0.0]
    env.sync.uploads._monotonic = lambda: now[0]
    record = env.send(_png())
    env.fetch_error = error
    env.cycle()
    env.cycle()
    assert env.acked(record) is None and not env.left()
    env.fetch_error, now[0] = None, file_upload.RETRY_SECONDS
    assert env.finish(record)["outcome"] == "applied"


def test_a_decision_is_answered_while_a_large_file_is_being_checked(env):
    started, release = threading.Event(), threading.Event()

    def slow(*_args: Any, **_kwargs: Any):
        started.set()
        assert release.wait(60)
        raise UploadRefused("unreadable")

    env.sync.uploads._check = slow
    upload = env.send(_png())
    env.sync.run_cycle()
    try:
        assert started.wait(60)
        decision = env.gateway.decide(env.library_id, env.sha, "keep")
        env.sync.run_cycle()
        assert env.acked(decision) is not None and env.acked(upload) is None
    finally:
        release.set()
    env.sync.uploads.join(60)
    assert _code(env.finish(upload)) == "unreadable"


def test_the_section_holds_the_checkers_limits_and_needs_the_gateways_feature():
    for videos, count in ((True, 3), (False, 1)):
        body = sections_uploads.section(videos=videos).body
        validate_def(body, "section_body_uploads")
        assert len(body["purposes"]) == count
    (source,) = registry.CONTROLS["file_upload"].section_sources(ControlContext())
    assert source.feature == "phone_upload"


def test_a_download_holds_one_block_at_a_time_and_stops_at_the_limit_or_when_closing(monkeypatch):
    asked: list[int] = []

    class Answer(io.BytesIO):
        status = 200

        def read(self, size: int = -1) -> bytes:
            asked.append(size)
            return super().read(size)

    size = 3 * DOWNLOAD_BLOCK + 5
    transport = PinnedHttpsTransport(GatewaySettings("192.168.1.50", 8443, "ab" * 32, "s" * 43))
    monkeypatch.setattr(
        transport, "_answer", lambda *_a: contextlib.nullcontext(Answer(b"x" * size))
    )

    def get(limit: int, cancelled: bool = False) -> int:
        sink = io.BytesIO()
        transport.download(
            "/x", sink, headers={}, timeout=1, limit=limit, cancelled=lambda: cancelled
        )
        return len(sink.getvalue())

    assert get(size) == size and set(asked) == {DOWNLOAD_BLOCK}
    with pytest.raises(GatewayError, match="response_too_large"):
        get(size - 1)
    with pytest.raises(GatewayUnavailable):
        get(size, cancelled=True)
