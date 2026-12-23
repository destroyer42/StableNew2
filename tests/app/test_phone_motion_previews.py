"""PHONE-MOTION PM-2 on the PC: the ``motions`` section, the CPU-FFmpeg previews and their upload to the real gateway app.

Real FFmpeg on clips of a few KB (the tests that need it are skipped where it is not installed), a real Motion Library
store, the real gateway sync app in process behind the client's transport interface. No network, GPU, ComfyUI or Tk.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path
from threading import Event
from typing import Any, BinaryIO

import pytest
from PIL import Image

from src.app import review_gateway_motions
from src.app.phone_control.sections import MAX_SECTION_BYTES, SectionPublisher, envelope
from src.app.phone_control.sections_motions import (
    MAX_MOTIONS,
    candidates,
    digests,
    entry,
    motions_section,
)
from src.app.review_gateway_client import GatewayClient, Response
from src.app.review_gateway_motions import FEATURE, MotionMediaSync, library_of
from src.app.review_gateway_protocol import SECTION_NAME, encode_json
from src.video.motion_library import phone_preview
from src.video.motion_library.importer import import_video
from src.video.motion_library.models import HarvestRecord
from src.video.motion_library.phone_preview import (
    PhonePreview,
    PreviewFailed,
    cached_preview,
    make_preview,
    preview_paths,
)
from tests.helpers.motion_library_353 import (
    FFMPEG,
    FFPROBE,
    FakeInspector,
    facts,
    make_clip,
    needs_ffmpeg,
    new_store,
    write_clip,
)
from tests.helpers.review_gateway_fakes import validate_def
from tests.review_gateway_service.conftest import SECRET, FakeClock, Rig


@pytest.fixture(autouse=True)
def _library_clips_only(monkeypatch, request) -> None:
    """These tests count the library's clips; the ready-made movements before them have a test of their own."""

    if "ready_made" not in request.node.name:
        monkeypatch.setattr(review_gateway_motions, "ready_made", list)


def _record(**changes: Any) -> HarvestRecord:
    base: dict[str, Any] = {
        "original_sha256": "a" * 64,
        "start_frame": 0,
        "end_frame": 24,
        "original_path": "C:/private/folder/original.mp4",
        "original_name": "original.mp4",
        "derivative_frames": 24,
    }
    return HarvestRecord(**{**base, **changes})


def _add(
    store, tmp_path: Path, name: str, *, harvested=False, good=None, clip=None, **notes
) -> str:
    clip = clip or write_clip(tmp_path / "clips" / f"{name}.mp4", name.encode())
    found = import_video(
        store,
        clip,
        annotations={"display_name": name, **notes},
        inspect=FakeInspector(facts(width=480, height=832, fps=24.0, frames=46, seconds=1.917)),
    )
    if harvested:
        store.attach_harvest(found.asset_id, _record())
    if good is not None:
        store.annotate(found.asset_id, {"good_for_motion": good})
    return found.asset_id


def _probe(path: Path) -> dict[str, Any]:
    result = subprocess.run(
        [str(FFPROBE), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        timeout=60,
        check=True,
    )
    return json.loads(result.stdout)


# --- the section ------------------------------------------------------------------------------------------------


def test_the_section_lists_harvested_and_marked_clips_newest_first(tmp_path: Path) -> None:
    store = new_store(tmp_path)
    plain = _add(store, tmp_path, "plain")  # imported, neither harvested nor marked
    cut = _add(store, tmp_path, "cut", harvested=True)
    marked = _add(store, tmp_path, "marked", good=True)
    unmarked = _add(store, tmp_path, "unmarked", good=False)
    found = candidates(store)

    listed = [item.asset.asset_id for item in found]
    assert set(listed) == {cut, marked}
    assert plain not in listed and unmarked not in listed
    assert [item.asset.imported_at for item in found] == sorted(
        (item.asset.imported_at for item in found), reverse=True
    )
    section = motions_section(found)
    assert section.name == "motions" and SECTION_NAME.fullmatch(section.name)
    by_id = {item["id"]: item for item in section.body["motions"]}
    assert by_id[cut]["harvested"] is True and by_id[marked]["harvested"] is False
    assert section.body["total"] == 2 and section.body["truncated"] is False
    validate_def(section.body, "section_body_motions")


def test_a_clip_that_is_missing_or_changed_is_left_out(tmp_path: Path) -> None:
    store = new_store(tmp_path)
    gone = _add(store, tmp_path, "gone", harvested=True)
    resized = _add(store, tmp_path, "resized", harvested=True)
    fine = _add(store, tmp_path, "fine", harvested=True)
    store.asset_path(store.require(gone)).unlink()
    with store.asset_path(store.require(resized)).open("ab") as stream:
        stream.write(b"more")

    assert [item.asset.asset_id for item in candidates(store)] == [fine]


def test_an_entry_carries_no_path_original_name_or_note(tmp_path: Path) -> None:
    store = new_store(tmp_path)
    asset_id = _add(
        store,
        tmp_path,
        "wavefile",
        harvested=True,
        display_name="C:\\Users\\private\\wave",
        provenance_notes="from the owner's own folder",
        quality_notes="a private note",
        source_url="https://example.invalid/secret",
        motion_label="wave/hello",
    )
    (item,) = candidates(store)
    section = motions_section([item], {})
    text = json.dumps(section.body)
    shown = section.body["motions"][0]

    assert shown["id"] == asset_id and shown["name"] == "wave"  # a path is cut to its last part
    assert "/" not in shown["label"] and "\\" not in shown["label"]
    for private in (
        "Users",
        "private",
        "C:",
        "original",
        "note",
        "example.invalid",
        "wavefile",
        ".mp4",
    ):
        assert private not in text
    assert set(shown) <= {
        "id", "sha256", "name", "label", "seconds", "fps", "frames", "w", "h", "harvested",
        "preview", "poster",
    }  # fmt: skip
    validate_def(section.body, "section_body_motions")


def test_bad_facts_are_left_out_not_sent(tmp_path: Path) -> None:
    store = new_store(tmp_path)
    _add(store, tmp_path, "odd", harvested=True)
    asset = store.assets()[0]
    broken = asset.with_changes(fps=float("nan"), width=0, frame_count=-4, duration_seconds=None)

    found = entry(broken, None)

    assert {"fps", "w", "frames", "seconds"}.isdisjoint(found)
    assert found["h"] == 832
    validate_def({"motions": [found], "total": 1, "truncated": False}, "section_body_motions")


def test_the_section_never_exceeds_sixty_kib_and_says_it_is_cut(tmp_path: Path) -> None:
    store = new_store(tmp_path)
    for index in range(MAX_MOTIONS + 5):
        name = (
            f"{index:03d}" + "\U0001f600" * 77
        )  # the name is long; the file's own name stays short
        clip = write_clip(tmp_path / "clips" / f"long-{index:03d}.mp4", name.encode())
        _add(store, tmp_path, name, harvested=True, clip=clip, motion_label="x" * 40)
    found = candidates(store)
    assert len(found) == MAX_MOTIONS + 5
    # No file the test or the library made is named after the long text (Linux refuses names over 255 bytes).
    assert max(len(p.name.encode()) for p in tmp_path.rglob("*")) < 255
    # A preview and a poster for every one: the largest entries there can be.
    previews = {
        item.asset.sha256: PhonePreview(
            tmp_path / "v.mp4", f"{n:032x}" * 2, 10, tmp_path / "p.jpg", f"{n + 1:032x}" * 2, 10
        )
        for n, item in enumerate(found)
    }

    section = motions_section(found, previews)
    payload = envelope(section, __import__("datetime").datetime(2026, 12, 4))

    assert len(encode_json(payload)) <= MAX_SECTION_BYTES
    assert section.truncated is True and section.body["truncated"] is True
    assert 0 < len(section.body["motions"]) < MAX_MOTIONS
    assert section.body["total"] == MAX_MOTIONS + 5
    names = [item["id"] for item in section.body["motions"]]
    assert names == [item.asset.asset_id for item in found[: len(names)]]  # the oldest went
    validate_def(section.body, "section_body_motions")


def test_the_list_is_capped_at_a_hundred_newest_first(tmp_path: Path) -> None:
    store = new_store(tmp_path)
    for index in range(MAX_MOTIONS + 3):
        _add(store, tmp_path, f"m{index:03d}", harvested=True)
    section = motions_section(candidates(store))

    assert len(section.body["motions"]) == MAX_MOTIONS
    assert section.body["total"] == MAX_MOTIONS + 3 and section.truncated is True


def test_digests_name_each_preview_and_poster_once() -> None:
    from src.app.phone_control.plan import Section

    body = {
        "motions": [
            {"preview": "a" * 64, "poster": "b" * 64},
            {"preview": "a" * 64},
            {"poster": "c" * 64},
            {},
        ],
        "total": 4,
        "truncated": False,
    }

    assert digests(Section("motions", body)) == ["a" * 64, "b" * 64, "c" * 64]


# --- the previews -----------------------------------------------------------------------------------------------


@needs_ffmpeg
def test_a_preview_is_small_silent_looping_h264_within_its_caps_and_plays(tmp_path: Path) -> None:
    source = make_clip(tmp_path, "long.mp4", frames=24 * 12, rate=24, size="320x568")
    # A clip with an audio track and a title naming a PC folder: neither may reach the preview.
    tagged = tmp_path / "tagged.mp4"
    subprocess.run(
        [str(FFMPEG), "-v", "error", "-y", "-i", str(source), "-f", "lavfi", "-i", "sine=d=12",
         "-c:v", "copy", "-c:a", "aac", "-shortest", "-metadata", "title=C:/private/place/secret",
         str(tmp_path / "tagged.mp4")],
        check=True, capture_output=True, timeout=120,
    )  # fmt: skip
    folder = tmp_path / "previews"

    made = make_preview(tagged, folder, "ab" * 32)

    probe = _probe(made.preview)
    (video,) = probe["streams"]  # no audio stream
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p")
    assert max(video["width"], video["height"]) <= phone_preview.PREVIEW_EDGE
    assert video["avg_frame_rate"] == "12/1"
    assert float(probe["format"]["duration"]) <= phone_preview.PREVIEW_SECONDS + 0.2
    assert "secret" not in json.dumps(probe)
    assert 0 < made.preview_bytes <= phone_preview.PREVIEW_MAX_BYTES
    assert made.preview_sha256 and made.preview.name == f"{'ab' * 32}-{phone_preview.RECIPE}.mp4"
    # It plays: every frame decodes.
    decoded = subprocess.run(
        [str(FFMPEG), "-v", "error", "-i", str(made.preview), "-f", "null", "-"],
        capture_output=True,
        timeout=60,
    )
    assert decoded.returncode == 0 and decoded.stderr == b""
    # The poster is a JPEG within its cap and edge.
    assert made.poster is not None and 0 < made.poster_bytes <= phone_preview.POSTER_MAX_BYTES
    with Image.open(made.poster) as poster:
        assert poster.format == "JPEG" and max(poster.size) <= phone_preview.POSTER_EDGE
    assert not list(folder.glob("part-*"))


@needs_ffmpeg
def test_a_preview_is_made_once_per_clip_and_recipe(tmp_path: Path, monkeypatch) -> None:
    source = make_clip(tmp_path, "one.mp4", frames=24)
    folder = tmp_path / "previews"
    first = make_preview(source, folder, "cd" * 32)
    stamp = first.preview.stat().st_mtime_ns

    def never(*_args: Any, **_kwargs: Any) -> bool:
        raise AssertionError("the preview was made again")

    monkeypatch.setattr(phone_preview, "_encode_preview", never)
    again = make_preview(source, folder, "cd" * 32)

    assert again == first and again.preview.stat().st_mtime_ns == stamp
    assert cached_preview(folder, "cd" * 32) == first
    monkeypatch.setattr(phone_preview, "RECIPE", "p2")  # a new recipe makes new ones
    assert cached_preview(folder, "cd" * 32) is None


@needs_ffmpeg
def test_a_preview_over_its_cap_is_encoded_once_coarser_and_then_refused(
    tmp_path: Path, monkeypatch
) -> None:
    source = make_clip(tmp_path, "noisy.mp4", frames=48, size="320x240")
    folder = tmp_path / "previews"
    fine_size = len(make_preview(source, folder, "01" * 32).preview.read_bytes())
    for path in folder.glob("*"):
        path.unlink()

    # A cap between the two settings: the first is too big, the coarser one fits.
    monkeypatch.setattr(phone_preview, "PREVIEW_MAX_BYTES", fine_size - 1)
    coarse = make_preview(source, folder, "02" * 32)
    assert coarse.preview_bytes <= fine_size - 1

    monkeypatch.setattr(phone_preview, "PREVIEW_MAX_BYTES", 200)
    with pytest.raises(PreviewFailed) as refused:
        make_preview(source, folder, "03" * 32)
    assert refused.value.code == "encode_failed"
    assert not [path for path in folder.glob("03*") if path.exists()]
    assert not list(folder.glob("part-*"))


def test_no_ffmpeg_is_a_failure_that_names_no_path(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(phone_preview, "resolve_ffmpeg_executable", lambda: None)

    with pytest.raises(PreviewFailed) as refused:
        make_preview(write_clip(tmp_path / "x.mp4"), tmp_path / "previews", "ef" * 32)

    assert refused.value.code == "ffmpeg_unavailable" and str(tmp_path) not in str(refused.value)


# --- the sync step against the real gateway app -------------------------------------------------------------------


class AppTransport:
    def __init__(self, rig: Rig) -> None:
        self.client = rig.client(rig.gateway.sync_app())
        self.calls: list[tuple[str, str]] = []

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str],
        body: bytes | BinaryIO | None,
        timeout: float,
        limit: int,
    ) -> Response:
        self.calls.append((method, path))
        data = body if body is None or isinstance(body, bytes) else body.read()
        reply = self.client.request(method, path, headers=dict(headers), content=data)
        return Response(reply.status_code, reply.content)


class Env:
    def __init__(self, tmp_path: Path, *, features: bool = True) -> None:
        self.tmp = tmp_path
        self.clock = FakeClock()
        self.rig = Rig(tmp_path / "gateway", self.clock)
        self.store = new_store(tmp_path)
        self.time = 0.0
        self.made: list[str] = []
        self.sync = MotionMediaSync(
            tmp_path / "state" / "motion_previews",
            library_of(_Video(self.store)),
            maker=self._make,
            monotonic=lambda: self.time,
        )
        self.transport = AppTransport(self.rig)
        self.client = GatewayClient(self.transport, SECRET)
        if features:
            self.client.health()
        self.device = self.rig.pair(scopes=("review", "queue"))

    def _make(self, source: Path, folder: Path, sha: str, *, cancel: Any = None) -> PhonePreview:
        """The real preview paths and caps with stub bytes: no FFmpeg for the sync tests."""

        self.made.append(sha)
        video, picture = preview_paths(folder, sha)
        folder.mkdir(parents=True, exist_ok=True)
        video.write_bytes(b"preview:" + sha.encode())
        picture.write_bytes(b"poster:" + sha.encode())
        return cached_preview(folder, sha)  # type: ignore[return-value]

    def step(self, *, busy: bool = False) -> None:
        self.sync.step(self.client, busy=busy, cancel=Event())
        self.time += 20.0  # past the section's build interval

    def clip(self, name: str, **options: Any) -> str:
        """A harvested clip whose bytes are what the library recorded."""

        return _add(self.store, self.tmp, name, harvested=True, **options)

    def shown(self) -> list[dict[str, Any]]:
        found = self.rig.phone.get("/api/catalog/motions")
        return [] if found.status_code == 404 else found.json()["body"]["motions"]

    def put(self, name: str) -> list[tuple[str, str]]:
        return [call for call in self.transport.calls if call[0] == "PUT" and "/motion/" in call[1]]


class _Video:
    def __init__(self, store: Any) -> None:
        self._store = store

    def motion_library(self) -> Any:
        return self._store


@pytest.fixture
def env(tmp_path: Path):
    instance = Env(tmp_path)
    yield instance
    instance.rig.close()


def test_a_harvested_clip_reaches_the_phone_with_its_preview_and_poster(env: Env) -> None:
    asset = env.clip("wave")

    env.step()

    (shown,) = env.shown()
    assert shown["id"] == asset and shown["name"] == "wave" and shown["harvested"] is True
    phone = env.rig.phone
    video = phone.get(f"/motion-media/{shown['preview']}")
    assert video.status_code == 200 and video.content.startswith(b"preview:")
    assert phone.get(f"/motion-media/{shown['poster']}").content.startswith(b"poster:")
    validate_def(env.rig.phone.get("/api/catalog/motions").json()["body"], "section_body_motions")


def test_a_second_cycle_sends_nothing_again(env: Env) -> None:
    env.clip("wave")
    env.step()
    sent = len(env.put(""))
    heads = len([call for call in env.transport.calls if call[0] == "HEAD"])

    env.step()
    env.step()

    assert len(env.put("")) == sent and len(env.made) == 1
    assert len([call for call in env.transport.calls if call[0] == "HEAD"]) == heads


def test_one_preview_is_made_per_cycle_and_none_while_a_job_runs(env: Env) -> None:
    for name in ("one", "two", "three"):
        env.clip(name)

    env.step(busy=True)
    assert env.made == [] and [item.get("preview") for item in env.shown()] == [None] * 3

    env.step()
    assert len(env.made) == 1
    env.step()
    env.step()
    assert len(env.made) == 3 and all("preview" in item for item in env.shown())


def test_a_harvest_that_just_saved_appears_without_waiting_for_the_resend(env: Env) -> None:
    env.clip("first")
    env.step()
    env.time -= 19.0  # less than the build interval since the last build
    env.clip("second")  # the store's revision moved, as a harvest's save does

    env.sync.step(env.client, busy=False, cancel=Event())

    assert {item["name"] for item in env.shown()} == {"first", "second"}


def test_a_gateway_without_the_feature_gets_nothing(tmp_path: Path) -> None:
    env = Env(tmp_path, features=False)
    try:
        env.clip("wave")
        env.client.features = frozenset({"catalog_sections"})  # an older gateway's list

        env.step()

        assert env.transport.calls == [] or all("health" in call[1] for call in env.transport.calls)
        assert env.made == [] and env.shown() == []
        assert FEATURE not in env.client.features
    finally:
        env.rig.close()


def test_a_library_that_cannot_open_sends_nothing_and_keeps_the_phones_list(env: Env) -> None:
    env.clip("wave")
    env.step()
    env.sync._library = lambda: None  # the folder is on a drive that is off

    env.step()

    assert [item["name"] for item in env.shown()] == ["wave"]


def test_a_clip_that_changed_is_left_out_and_has_no_preview_made(env: Env) -> None:
    asset = env.clip("swapped")
    path = env.store.asset_path(env.store.require(asset))
    stat = path.stat()
    path.write_bytes(path.read_bytes()[::-1])  # same size, other bytes
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    env.step()

    assert env.made == []  # the bytes are not the recorded ones
    (shown,) = env.shown()
    assert (
        "preview" not in shown
    )  # listed (the record is fine) but with no preview of someone else's bytes


def test_a_clip_no_longer_listed_loses_its_preview_files(env: Env) -> None:
    keep = env.clip("keep")
    marked = _add(env.store, env.tmp, "marked", good=True)
    env.step()
    env.step()
    folder = env.sync.folder
    assert len(list(folder.glob("*"))) == 4

    env.store.annotate(marked, {"good_for_motion": False})  # no longer listed
    env.step()

    kept = {path.name.split("-")[0] for path in folder.glob("*")}
    assert kept == {env.store.require(keep).sha256}
    assert [item["id"] for item in env.shown()] == [keep]


def test_a_preview_that_cannot_be_made_is_skipped_and_the_rest_go_on(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    env.clip("bad")
    env.clip("good")
    real = env._make

    def flaky(source: Path, folder: Path, sha: str, *, cancel: Any = None) -> PhonePreview:
        if source.name.startswith("good"):
            return real(source, folder, sha, cancel=cancel)
        raise PreviewFailed("encode_failed")

    env.sync._maker = flaky
    with caplog.at_level("WARNING"):
        for _ in range(4):
            env.step()

    shown = {item["name"]: item for item in env.shown()}
    assert "preview" not in shown["bad"] and "preview" in shown["good"]
    assert [r.getMessage() for r in caplog.records].count(
        "A movement preview was not made (encode_failed)"
    ) == 1
    assert str(env.tmp) not in caplog.text


def test_nothing_in_any_payload_names_a_path(env: Env) -> None:
    env.clip("wave")
    env.step()

    stored = env.rig.phone.get("/api/catalog/motions").text
    for private in (str(env.tmp), "clips", "original.mp4", "private", ".mp4"):
        assert private not in stored


def test_a_refused_upload_does_not_stop_the_cycle(env: Env, monkeypatch) -> None:
    env.clip("wave")
    refused: list[str] = []
    real = env.client.upload_motion_media

    def full(sha: str, stream: Any, size: int) -> None:
        refused.append(sha)
        from src.app.review_gateway_client import GatewayRejected

        raise GatewayRejected("gateway_rejected_motion_media")

    monkeypatch.setattr(env.client, "upload_motion_media", full)
    env.step()  # does not raise
    count = len(refused)
    env.step()
    assert count == 2 and len(refused) == 2  # not asked again until the next recheck
    monkeypatch.setattr(env.client, "upload_motion_media", real)
    env.time += review_gateway_motions.RECHECK_SECONDS
    env.step()
    assert all(
        env.rig.phone.get(f"/motion-media/{item[key]}").status_code == 200
        for item in env.shown()
        for key in ("preview", "poster")
    )


def test_a_tagged_movement_passes_the_gateway_and_is_read_back(env: Env) -> None:
    plain = env.clip("plain")
    tagged = env.clip("drawn", tags=["ttm-mask", "ttm-drag", "walking"])

    env.step()

    shown = {item["id"]: item for item in env.shown()}
    assert shown[tagged]["tags"] == ["ttm-drag", "ttm-mask"]
    assert "tags" not in shown[plain]  # what a PC from before the tags sends


def test_the_publisher_only_sends_to_a_gateway_that_lists_the_feature(env: Env) -> None:
    sent: list[str] = []

    class Client:
        features = frozenset({"catalog_sections"})

        def send_catalog_section(self, name: str, payload: Any) -> bool:
            sent.append(name)
            return True

    SectionPublisher([env.sync._publisher._sources[0]], timer=lambda: 0.0).step(Client(), 100.0)

    assert sent == []


def test_a_sync_cycle_sends_the_movements_through_the_worker(env: Env, tmp_path: Path) -> None:
    from src.app.review_gateway_apply import RecordApplier
    from src.app.review_gateway_store import GatewaySettingsStore, SyncLedger
    from src.app.review_gateway_sync import ReviewGatewaySync

    def xor(data: bytes) -> bytes:
        return bytes(byte ^ 0x5A for byte in data)

    ledger = SyncLedger(tmp_path / "state" / "ledger.sqlite3")
    # The phone is one this PC paired: the worker revokes any other.
    ledger.add_offer("offer-1", ("review", "queue"), "Pixel", "2099-01-01T00:00:00Z", "")
    ledger.mark_offer_sent("offer-1")
    assert ledger.bind_device(env.device, "offer-1", "Pixel", "2026-12-21T10:00:00Z")
    worker = ReviewGatewaySync(
        settings_store=GatewaySettingsStore(tmp_path / "settings.bin", protect=xor, unprotect=xor),
        ledger=ledger,
        publisher_factory=lambda: None,
        applier=RecordApplier(ledger, tmp_path, tmp_path / "records.jsonl", active_inputs=set),
        transport_factory=lambda _settings: env.transport,
    )
    worker.attach_motion_media(env.sync)
    worker.configure("gateway.lan", "ab" * 32, SECRET)
    env.clip("wave")

    worker.run_cycle()

    assert worker.status().state == "idle"
    (shown,) = env.shown()
    assert shown["name"] == "wave" and "preview" in shown


def test_the_app_composes_the_preview_folder_beside_the_ledger_over_its_one_library(
    tmp_path: Path,
) -> None:
    from types import SimpleNamespace

    from src.app.runtime_stack import build_review_gateway_sync

    store = new_store(tmp_path)
    video = SimpleNamespace(motion_library=lambda: store)
    app = SimpleNamespace(
        _config_manager=None,
        job_service=SimpleNamespace(runner=None),
        get_video_workflow_controller=lambda: video,
    )
    sync = build_review_gateway_sync(
        app, state_dir=tmp_path / "state", records_path=tmp_path / "records.jsonl"
    )

    assert sync._motions.folder == tmp_path / "state" / "motion_previews"
    assert sync._motions._library() is store  # never a second store over the same folder


def test_an_app_without_a_video_controller_sends_no_movements(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from src.app.runtime_stack import build_review_gateway_sync

    app = SimpleNamespace(_config_manager=None, job_service=SimpleNamespace(runner=None))
    sync = build_review_gateway_sync(
        app, state_dir=tmp_path / "state", records_path=tmp_path / "records.jsonl"
    )

    assert sync._motions._library() is None


@needs_ffmpeg
def test_the_ready_made_movements_come_first_with_a_preview_each(env: Env) -> None:
    from src.video.motion_library.ready_made import definition_digest, ready_made_assets

    wanted = [asset.asset_id for asset in ready_made_assets()]
    for _ in range(len(wanted) + 2):
        env.step()

    listed = env.shown()
    assert [one["id"] for one in listed] == wanted
    assert listed[0]["sha256"] == definition_digest(wanted[0])
    assert all(one.get("preview") and one.get("poster") for one in listed)
    assert env.store.assets() == (), "a preview adds nothing to the library"
