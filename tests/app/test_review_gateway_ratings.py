"""RG-170 on the PC: registered rating sets out, submitted ratings back, against the real gateway app in process.

The gateway runs over an ASGI test client and the video encoder is a stub (Linux CI has no FFmpeg): no network, GPU or
display. All names and text are placeholders.
"""

from __future__ import annotations

import csv
import io
import json
import os
import uuid
from collections.abc import Mapping
from pathlib import Path
from threading import Event
from typing import Any, BinaryIO

import pytest
from PIL import Image, PngImagePlugin

from src.app import review_gateway_ratings
from src.app.review_gateway_client import GatewayClient, Response
from src.app.review_gateway_ratings import (
    HEARTBEAT_SECONDS,
    THUMB_EDGE,
    RatingTaskSync,
    encode_rating_image,
    encode_rating_video,
    verify_rating_video,
)
from src.app.review_gateway_store import SyncLedger
from src.video.video_eval_rating_task import register_rating_task
from tests.review_gateway_service.conftest import SECRET, FakeClock, Rig
from tools import rating_inbox

NOW = "2026-11-27T12:00:00Z"


class AppTransport:
    """The gateway's sync app behind the client's transport interface."""

    def __init__(self, rig: Rig) -> None:
        self.client = rig.client(rig.gateway.sync_app())
        self.calls: list[tuple[str, str]] = []
        self.fail: set[str] = set()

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
        if path in self.fail:
            self.fail.remove(path)
            return Response(500, b"")
        data = body if body is None or isinstance(body, bytes) else body.read()
        reply = self.client.request(method, path, headers=dict(headers), content=data)
        return Response(reply.status_code, reply.content)


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.clock = FakeClock()
        self.rig = Rig(tmp_path / "gateway", self.clock)
        self.ledger = SyncLedger(tmp_path / "state" / "ledger.sqlite3")
        self.folder = tmp_path / "state" / "rating_tasks"
        self.root = tmp_path / "private-eval" / "blind"
        self.root.mkdir(parents=True)
        self.encoded: list[Path] = []
        self.time = 0.0
        self.transport = AppTransport(self.rig)
        self.client = GatewayClient(self.transport, SECRET)
        #: Linux CI has no FFmpeg either: what the decode check says about a copy, and which copies it was asked about.
        self.verdicts: dict[str, bool | None] = {}
        self.verified: list[Path] = []
        self.ratings = RatingTaskSync(
            self.folder,
            self.ledger,
            video_encoder=self._encode,
            video_verifier=self._verify,
            monotonic=lambda: self.time,
        )
        self.client.health()

    def _verify(self, path: Path, cancelled: Any) -> bool | None:
        self.verified.append(path)
        return self.verdicts.get(path.name, True)

    def _encode(self, source: Path, target: Path, cancelled: Any) -> bool:
        self.encoded.append(source)
        target.write_bytes(b"stripped:" + source.name.encode())
        return True

    def step(self, *, busy: bool = False) -> None:
        self.ratings.step(self.client, busy=busy, cancel=Event())

    def phone(self) -> str:
        """Pair a phone on the gateway and bind it in the PC ledger, as a sync cycle would."""

        device_id = self.rig.pair()
        offer_id = str(uuid.uuid4())
        self.ledger.add_offer(offer_id, ("review",), "Pixel", "2027-01-01T00:00:00Z", "{}")
        assert self.ledger.bind_device(device_id, offer_id, "Pixel", NOW)
        return device_id

    def tasks(self) -> list[dict[str, Any]]:
        return self.rig.phone.get("/api/rating/tasks").json()["tasks"]

    def task(self, task_id: str) -> dict[str, Any]:
        return self.rig.phone.get(f"/api/rating/tasks/{task_id}").json()

    def answer_and_submit(self, task_id: str, answers: list[tuple[str, str, dict]]) -> None:
        for item_id, clip_id, values in answers:
            reply = self.rig.phone.post(
                f"/api/rating/tasks/{task_id}/answers",
                json={"item_id": item_id, "clip_id": clip_id, "values": values, "notes": ""},
            )
            assert reply.status_code == 200, reply.text
        reply = self.rig.phone.post(
            f"/api/rating/tasks/{task_id}/submit", json={"idempotency_key": uuid.uuid4().hex}
        )
        assert reply.status_code == 200, reply.text

    # -- a two-pair A/B set shaped like the desktop's folder -------------------------------------------------------

    def register_pairs(self, task_id: str = "demo-pairs", **changes: Any) -> Path:
        sheet = self.root / f"{task_id}.csv"
        sheet.write_text(
            "pair,case_id,motion_better,notes\np01,caseone,,\np02,casetwo,,\n", encoding="utf-8"
        )
        key = {
            "key": {c: {"A": "arm-secret-x", "B": "arm-secret-y"} for c in ("caseone", "casetwo")}
        }
        (self.root / "key.json").write_text(json.dumps(key), encoding="utf-8")
        clips = {}
        for name in ("p01_A", "p01_B", "p02_A", "p02_B"):
            (self.root / f"{name}.mp4").write_bytes(b"original-with-metadata:" + name.encode())
            clips[name] = f"{name}.mp4"
        Image.new("RGB", (40, 30), "#224466").save(self.root / "source.png")
        spec = {
            "schema": "stablenew.rating-set.v1",
            "task_id": task_id,
            "title": "Demo A/B",
            "kind": "pairs",
            "created_at": NOW,
            "root": str(self.root),
            "criteria": [
                {
                    "criterion_id": "motion_better",
                    "label": "Better motion",
                    "type": "choice",
                    "required": True,
                }
            ],
            "items": [
                {
                    "item_id": item,
                    "context": "a request",
                    "reference": "source.png",
                    "clips": [
                        {"clip_id": c, "label": c, "path": clips[f"{item}_{c}"]} for c in "AB"
                    ],
                }
                for item in ("p01", "p02")
            ],
            "result": {"adapter": "pairwise_csv", "sheet": sheet.name, "key": "key.json"},
        }
        spec.update(changes)
        return register_rating_task(spec, self.folder)

    def rows(self, task_id: str = "demo-pairs") -> list[dict[str, str]]:
        with (self.root / f"{task_id}.csv").open(newline="", encoding="utf-8") as stream:
            return list(csv.DictReader(stream))


@pytest.fixture
def env(tmp_path: Path):
    environment = Env(tmp_path)
    yield environment
    environment.rig.close()


PAIR_ANSWERS = [("p01", "", {"motion_better": "A"}), ("p02", "", {"motion_better": "B"})]


def test_a_registered_set_reaches_the_phone_without_paths_names_or_arms(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.phone()

    [listed] = env.tasks()
    assert (listed["task_id"], listed["state"], listed["total"]) == ("demo-pairs", "open", 2)
    shown = env.task("demo-pairs")
    text = json.dumps(shown)
    for secret in ("private-eval", "arm-secret", "caseone", ".mp4", "source.png", "key.json"):
        assert secret not in text, secret

    clip = shown["items"][0]["clips"][0]["media"]
    body = env.rig.phone.get(f"/rating-media/demo-pairs/{clip['sha256']}").content
    assert body == b"stripped:p01_A.mp4"  # the rendition, never the original bytes
    assert clip["content_type"] == "video/mp4"
    assert shown["items"][0]["reference"]["content_type"] == "image/webp"


def test_an_unchanged_set_is_not_sent_again_until_the_heartbeat(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.transport.calls.clear()

    env.step()
    assert [call for call in env.transport.calls if call[0] != "GET"] == []

    env.time += HEARTBEAT_SECONDS
    env.step()
    assert ("POST", "/sync/v1/rating-tasks") in env.transport.calls
    assert not any(method == "PUT" for method, _path in env.transport.calls)
    assert len(env.encoded) == 4  # renditions are cached


def test_a_set_goes_out_while_a_job_runs_one_clip_per_step(env: Env) -> None:
    env.register_pairs()
    env.phone()
    note = env.folder / "waiting" / "demo-pairs.json"

    for made in (1, 2, 3):
        env.step(busy=True)
        assert len(env.encoded) == made
        assert env.tasks() == []
        waiting = json.loads(note.read_bytes())
        assert (waiting["reason"], waiting["files_left"]) == ("busy", 4 - made)
    env.step(busy=True)

    assert len(env.tasks()) == 1 and len(env.encoded) == 4
    assert not note.exists()


@pytest.mark.parametrize("outcome", ["failed", "cancelled"])
def test_a_failed_or_cancelled_encode_leaves_nothing_half_made(env: Env, outcome: str) -> None:
    env.register_pairs()
    cancel = Event()

    def half(source: Path, target: Path, cancelled: Any) -> bool:
        target.write_bytes(b"half")
        if outcome == "cancelled":
            cancel.set()
        return False

    env.ratings._video_encoder = half
    env.ratings.step(env.client, busy=True, cancel=cancel)

    assert [path.suffix for path in (env.folder / "cache").iterdir()] in ([], [".webp"])
    assert not (env.folder / "state" / "demo-pairs.json").exists()


def test_sets_of_pictures_are_prepared_first(env: Env) -> None:
    env.register_pairs("a-clips")
    picture = env.root / "one.png"
    Image.new("RGB", (8, 8), "#000000").save(picture)
    register_rating_task(
        {
            "schema": "stablenew.rating-set.v1",
            "task_id": "b-pictures",
            "title": "Pictures",
            "kind": "choice",
            "created_at": NOW,
            "root": str(env.root),
            "criteria": [
                {
                    "criterion_id": "pick",
                    "label": "Pick",
                    "type": "enum",
                    "required": True,
                    "options": [{"value": v, "label": v} for v in ("x", "y")],
                }
            ],
            "items": [{"item_id": "p", "reference": "one.png"}],
            "result": {"adapter": "answer_file", "path": "pick.txt"},
        },
        env.folder,
    )
    env.phone()

    env.step(busy=True)

    assert [task["task_id"] for task in env.tasks()] == ["b-pictures"]


def test_a_gateway_without_rating_tasks_is_sent_nothing(env: Env) -> None:
    env.register_pairs()
    env.client.features = frozenset({"item_batch"})
    env.transport.calls.clear()
    env.step()
    assert env.transport.calls == []


def test_submitted_ratings_fill_the_sheet_and_the_phone_gets_the_reveal(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.phone()
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    assert [row["motion_better"] for row in env.rows()] == ["", ""]

    env.step()

    assert [row["motion_better"] for row in env.rows()] == ["A", "B"]
    shown = env.task("demo-pairs")
    assert shown["state"] == "done"
    assert shown["reveal"][0]["columns"] == ["Criterion", "arm-secret-x", "arm-secret-y", "Same"]


def test_the_inbox_reads_what_the_phone_answered(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.phone()
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    env.step()
    rating_inbox.write_sidecar(
        env.folder,
        "demo-pairs",
        key_map={item: {"A": "first", "B": "second"} for item in ("p01", "p02")},
    )

    assert "Better motion\n  first 1, second 1" in rating_inbox.report(env.folder, "demo-pairs")


def test_a_lost_acknowledgement_is_answered_again_without_a_second_write(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.phone()
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    env.transport.fail.add("/sync/v1/rating-acknowledgements")
    with pytest.raises(review_gateway_ratings.GatewayError):
        env.step()
    before = (env.root / "demo-pairs.csv").stat().st_mtime_ns

    env.step()

    assert (env.root / "demo-pairs.csv").stat().st_mtime_ns == before
    assert env.task("demo-pairs")["state"] == "done"


def test_a_desk_judgment_refuses_the_submission_with_its_reason(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.phone()
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    sheet = env.root / "demo-pairs.csv"
    sheet.write_text(sheet.read_text(encoding="utf-8").replace("caseone,,", "caseone,B,"), "utf-8")

    env.step()

    shown = env.task("demo-pairs")
    assert (shown["state"], shown["reason_code"]) == ("refused", "already_rated")
    assert [row["motion_better"] for row in env.rows()] == ["B", ""]


def test_a_phone_the_pc_revoked_cannot_write_ratings(env: Env) -> None:
    env.register_pairs()
    env.step()
    device_id = env.phone()
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    env.ledger.revoke_device(device_id, NOW)

    env.step()

    assert env.task("demo-pairs")["reason_code"] == "revoked_device"
    assert [row["motion_better"] for row in env.rows()] == ["", ""]


def test_a_set_rated_at_the_desk_shows_done_and_never_appears_if_not_yet_sent(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.register_pairs("demo-late")
    for task_id in ("demo-pairs", "demo-late"):
        (env.root / f"{task_id}.csv").write_text(
            "pair,case_id,motion_better,notes\np01,caseone,A,\np02,casetwo,A,\n", encoding="utf-8"
        )
    env.time += HEARTBEAT_SECONDS
    env.step()
    env.phone()

    [only] = env.tasks()
    assert (only["task_id"], only["state"]) == ("demo-pairs", "done")
    assert "PC" in only["note"]


def test_removing_a_registration_withdraws_the_task(env: Env) -> None:
    path = env.register_pairs()
    env.step()
    env.phone()
    path.unlink()

    env.step()

    assert env.tasks() == []


def test_a_follow_up_pick_is_registered_only_after_the_reveal(env: Env) -> None:
    env.register_pairs(
        follow_up={
            "task_id": "demo-pick",
            "title": "Which runs next?",
            "context": "Pick the next arm.",
            "options": [{"value": "x", "label": "X"}, {"value": "y", "label": "Y"}],
            "result": {"adapter": "answer_file", "path": "pick.txt"},
        }
    )
    env.step()
    env.phone()
    assert [task["task_id"] for task in env.tasks()] == ["demo-pairs"]
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)

    env.step()

    assert (env.folder / "demo-pick.json").is_file()
    assert {task["task_id"]: task["state"] for task in env.tasks()} == {
        "demo-pairs": "done",
        "demo-pick": "open",
    }
    env.answer_and_submit("demo-pick", [("q1", "", {"pick": "y"})])
    env.step()
    assert (env.root / "pick.txt").read_text(encoding="utf-8") == "y\n"


def test_a_broken_registration_or_missing_clip_does_not_stop_the_others(env: Env) -> None:
    # "demo-gone" sorts first, so the working set is only reached if its failure is contained.
    path = env.register_pairs("demo-gone")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["items"][0]["clips"][0]["path"] = "gone.mp4"
    path.write_text(json.dumps(data), encoding="utf-8")
    (env.folder / "broken.json").write_text("{", encoding="utf-8")
    env.register_pairs()

    env.step()
    env.phone()

    assert [task["task_id"] for task in env.tasks()] == ["demo-pairs"]


def test_a_set_whose_key_cannot_reveal_it_never_reaches_the_phone(env: Env) -> None:
    # A registration file dropped straight into the folder skips register_rating_task's check.
    env.register_pairs()
    (env.root / "key.json").write_text(json.dumps({"caseone": {}}), encoding="utf-8")

    env.step()
    env.phone()

    assert env.tasks() == []


def test_a_key_broken_after_publishing_refuses_the_submission_and_writes_nothing(env: Env) -> None:
    env.register_pairs()
    env.step()
    env.phone()
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    (env.root / "key.json").write_text(json.dumps({"key": {}}), encoding="utf-8")

    env.step()

    shown = env.task("demo-pairs")
    assert (shown["state"], shown["reason_code"]) == ("refused", "write_failed")
    assert [row["motion_better"] for row in env.rows()] == ["", ""]


# --- renditions -----------------------------------------------------------------------------------------------------


def test_a_reference_picture_loses_its_embedded_metadata(tmp_path: Path) -> None:
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "arm-secret prompt")
    source = tmp_path / "source.png"
    Image.new("RGB", (2000, 1000), "#101010").save(source, pnginfo=info)
    target = tmp_path / "rendition.webp"

    assert encode_rating_image(source, target)

    assert b"arm-secret" not in target.read_bytes()
    with Image.open(target) as image:
        assert max(image.size) == 1280 and "parameters" not in image.info


def test_a_clip_is_always_re_encoded_with_its_metadata_dropped(tmp_path, monkeypatch) -> None:
    from src.pipeline import video as pipeline_video
    from src.utils import managed_process

    commands: list[list[str]] = []

    def run(command, **options):
        commands.append([str(part) for part in command])
        Path(command[-1]).write_bytes(b"mp4")
        return managed_process.ProcessOutcome(returncode=0)

    monkeypatch.setattr(pipeline_video, "resolve_ffmpeg_executable", lambda: Path("ffmpeg"))
    monkeypatch.setattr(managed_process, "run_bounded", run)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")

    assert encode_rating_video(source, tmp_path / "out.mp4", lambda: False)

    [command] = commands
    for pair in (
        ("-map_metadata", "-1"),
        ("-map_chapters", "-1"),
        ("-crf", "18"),
        ("-c:v", "libx264"),
    ):
        assert command[command.index(pair[0]) + 1] == pair[1]
    assert "copy" not in command


def test_without_ffmpeg_a_clip_set_is_not_published(tmp_path, monkeypatch) -> None:
    from src.pipeline import video as pipeline_video

    monkeypatch.setattr(pipeline_video, "resolve_ffmpeg_executable", lambda: None)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    assert not encode_rating_video(source, tmp_path / "out.mp4", lambda: False)


# --- APP-SINGLE: renditions are safe against a second writer and against damaged copies -------------------------------


def _clip(tmp_path: Path, name: str = "clip.mp4") -> Path:
    source = tmp_path / name
    source.write_bytes(b"original:" + name.encode())
    return source


def _partials(sync: RatingTaskSync) -> list[Path]:
    return sorted((sync.folder / "cache").glob("part-*"))


def test_concurrent_writers_use_distinct_partial_names_and_the_first_finished_copy_is_kept(
    env: Env, tmp_path: Path
) -> None:
    source = _clip(tmp_path)
    names: list[str] = []
    other = RatingTaskSync(
        env.folder,
        env.ledger,
        video_encoder=lambda s, t, c: _write(t, b"second"),
        video_verifier=lambda p, c: True,
    )

    def _write(target: Path, data: bytes) -> bool:
        names.append(target.name)
        target.write_bytes(data)
        return True

    def first(src: Path, target: Path, cancelled: Any) -> bool:
        _write(target, b"first")
        # While this writer is still encoding, the other one finishes the same rendition.
        other._encodes_left = 4
        other._rendition(src, False, Event())
        return True

    env.ratings._video_encoder = first
    env.ratings._encodes_left = 4
    target, _variant = env.ratings._rendition(source, False, Event())

    assert len(names) == 2 and len(set(names)) == 2  # two writers, two partial files
    assert all(name.startswith("part-") and str(os.getpid()) in name for name in names)
    assert target.read_bytes() == b"second"  # the copy already in place was kept, ours was dropped
    assert _partials(env.ratings) == []


def test_a_damaged_encode_is_rejected_and_nothing_replaces_the_target(
    env: Env, tmp_path: Path
) -> None:
    source = _clip(tmp_path)
    env.ratings._video_verifier = lambda path, cancelled: False  # every encode comes out damaged
    env.ratings._encodes_left = 4

    with pytest.raises(OSError, match="does not decode"):
        env.ratings._rendition(source, False, Event())

    assert list((env.folder / "cache").glob("*")) == []  # no target, and the partial is gone

    # A finished copy that appears while a damaged one is being checked is never touched either.
    def encode_while_another_writer_finishes(src: Path, target: Path, cancelled: Any) -> bool:
        target.write_bytes(b"damaged")
        final = target.with_name(target.name.split("-", 2)[2])  # part-<pid>-<token>-<name>
        final.write_bytes(b"finished by the other writer")
        return True

    env.ratings._video_encoder = encode_while_another_writer_finishes
    env.ratings._encodes_left = 4
    with pytest.raises(OSError, match="does not decode"):
        env.ratings._rendition(source, False, Event())
    [kept] = list((env.folder / "cache").glob("*"))
    assert kept.read_bytes() == b"finished by the other writer"


def test_a_set_with_a_damaged_encode_waits_and_is_published_on_a_later_cycle(env: Env) -> None:
    env.register_pairs()
    env.ratings._video_verifier = lambda path, cancelled: False
    env.step()
    env.phone()
    assert env.tasks() == []  # nothing damaged reached the phone

    env.ratings._video_verifier = lambda path, cancelled: True
    env.step()
    assert len(env.tasks()) == 1
    assert _partials(env.ratings) == []


def test_a_picture_that_does_not_open_is_rejected(env: Env, tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "pic.png"
    Image.new("RGB", (20, 20), "#123456").save(source)
    monkeypatch.setattr(
        review_gateway_ratings,
        "encode_rating_image",
        lambda s, t: t.write_bytes(b"not a webp") or True,
    )

    with pytest.raises(OSError, match="does not decode"):
        env.ratings._rendition(source, False, Event())

    assert list((env.folder / "cache").glob("*")) == []


def test_a_damaged_cached_copy_is_dropped_and_made_again_once_per_process(
    env: Env, tmp_path: Path
) -> None:
    source = _clip(tmp_path)
    env.ratings._encodes_left = 4
    target, _variant = env.ratings._rendition(source, False, Event())
    assert len(env.encoded) == 1

    # A new process (nothing remembered) finds the copy damaged: it is deleted and encoded again.
    restarted = RatingTaskSync(
        env.folder, env.ledger, video_encoder=env._encode, video_verifier=env._verify
    )
    env.verdicts = {target.name: False}
    restarted._checks_left = 4
    restarted._encodes_left = 4
    again, _variant = restarted._rendition(source, False, Event())
    assert again == target and len(env.encoded) == 2
    assert target.name in [path.name for path in env.verified]  # the cached copy itself was decoded

    # The fresh copy was written by this process, so it is not decoded again; neither is a copy that passed.
    env.verdicts = {target.name: False}  # would fail if asked
    seen = len(env.verified)
    restarted._rendition(source, False, Event())
    assert len(env.encoded) == 2 and len(env.verified) == seen


def test_a_cached_copy_that_could_not_be_checked_is_kept_and_checked_again_later(
    env: Env, tmp_path: Path
) -> None:
    source = _clip(tmp_path)
    env.ratings._encodes_left = 4
    target, _variant = env.ratings._rendition(source, False, Event())
    restarted = RatingTaskSync(
        env.folder, env.ledger, video_encoder=env._encode, video_verifier=env._verify
    )
    env.verdicts = {target.name: None}
    restarted._checks_left = 4
    restarted._rendition(source, False, Event())
    restarted._rendition(source, False, Event())

    assert target.is_file() and len(env.encoded) == 1
    assert (
        len([p for p in env.verified if p.name == target.name]) == 2
    )  # asked again, not marked as verified


def test_cached_copies_are_checked_a_few_per_cycle_and_the_rest_wait(
    env: Env, tmp_path: Path
) -> None:
    sources = [_clip(tmp_path, f"c{number}.mp4") for number in range(3)]
    env.ratings._encodes_left = 10
    for source in sources:
        env.ratings._rendition(source, False, Event())
    restarted = RatingTaskSync(
        env.folder, env.ledger, video_encoder=env._encode, video_verifier=env._verify
    )
    restarted._checks_left = 2

    restarted._rendition(sources[0], False, Event())
    restarted._rendition(sources[1], False, Event())
    with pytest.raises(Exception) as waiting:  # _Waiting: this cycle's checks are used up
        restarted._rendition(sources[2], False, Event())
    assert type(waiting.value).__name__ == "_Waiting"
    assert len(env.encoded) == 3  # nothing was encoded again


def test_the_decode_check_treats_any_ffmpeg_error_output_as_damage(tmp_path, monkeypatch) -> None:
    from src.pipeline import video as pipeline_video
    from src.utils import managed_process

    commands: list[list[str]] = []
    outcome = {"value": managed_process.ProcessOutcome(returncode=0)}

    def run(command, **options):
        commands.append([str(part) for part in command])
        return outcome["value"]

    monkeypatch.setattr(pipeline_video, "resolve_ffmpeg_executable", lambda: Path("ffmpeg"))
    monkeypatch.setattr(managed_process, "run_bounded", run)
    clip = tmp_path / "copy.mp4"
    clip.write_bytes(b"x")

    assert verify_rating_video(clip, lambda: False) is True
    assert commands[0][-3:] == ["-f", "null", "-"] and "error" in commands[0]

    outcome["value"] = managed_process.ProcessOutcome(returncode=0, stderr=b"Invalid NAL unit size")
    assert verify_rating_video(clip, lambda: False) is False
    outcome["value"] = managed_process.ProcessOutcome(returncode=1)
    assert verify_rating_video(clip, lambda: False) is False
    outcome["value"] = managed_process.ProcessOutcome(returncode=None, timed_out=True)
    assert verify_rating_video(clip, lambda: False) is None  # not evidence of damage
    monkeypatch.setattr(pipeline_video, "resolve_ffmpeg_executable", lambda: None)
    assert verify_rating_video(clip, lambda: False) is None


# --- the sync worker and composition --------------------------------------------------------------------------------


def test_a_sync_cycle_publishes_registered_sets(env: Env, tmp_path: Path) -> None:
    from src.app.review_gateway_apply import RecordApplier
    from src.app.review_gateway_store import GatewaySettingsStore
    from src.app.review_gateway_sync import ReviewGatewaySync

    def xor(data: bytes) -> bytes:
        return bytes(byte ^ 0x5A for byte in data)

    worker = ReviewGatewaySync(
        settings_store=GatewaySettingsStore(tmp_path / "settings.bin", protect=xor, unprotect=xor),
        ledger=env.ledger,
        publisher_factory=lambda: None,
        applier=RecordApplier(env.ledger, tmp_path, tmp_path / "records.jsonl", active_inputs=set),
        transport_factory=lambda _settings: env.transport,
    )
    worker.attach_rating_tasks(env.ratings)
    worker.configure("gateway.lan", "ab" * 32, SECRET)
    env.register_pairs()

    worker.run_cycle()

    assert worker.status().state == "idle"
    assert (worker.status().ratings_waiting, worker.status().ratings_applied_at) == (0, "")
    env.phone()
    assert [task["task_id"] for task in env.tasks()] == ["demo-pairs"]


def test_the_pc_counts_the_sets_waiting_and_says_when_one_was_applied(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env.register_pairs()
    env.step()
    assert (env.ratings.waiting, env.ratings.last_applied_at) == (0, "")
    env.phone()
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)

    # Fetched but not written: it still waits, here and on the phone.
    def locked(*_args: Any) -> None:
        raise PermissionError("open in another program")

    with monkeypatch.context() as patch:
        patch.setattr(review_gateway_ratings, "apply_answers", locked)
        env.step()
    assert (env.ratings.waiting, env.ratings.last_applied_at) == (1, "")
    [task] = env.tasks()
    assert (task["state"], task["received"]) == ("submitted", False)

    env.step()
    assert env.ratings.waiting == 0
    applied = env.ratings.last_applied_at
    assert applied
    [task] = env.tasks()
    assert (task["state"], task["received"]) == ("done", True)

    restarted = RatingTaskSync(env.folder, env.ledger)
    restarted.step(env.client, busy=False, cancel=Event())
    assert restarted.last_applied_at == applied


def test_a_set_stays_waiting_until_the_gateway_took_the_acknowledgement(env: Env) -> None:
    from src.app.review_gateway_client import GatewayError

    env.register_pairs()
    env.step()
    env.phone()
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    env.transport.fail.add("/sync/v1/rating-acknowledgements")
    with pytest.raises(GatewayError):
        env.step()
    assert env.ratings.waiting == 1
    assert [task["received"] for task in env.tasks()] == [False]
    env.step()
    assert env.ratings.waiting == 0
    assert [task["received"] for task in env.tasks()] == [True]


@pytest.mark.parametrize("total", [None, True, -1, "2", 0])
def test_a_missing_or_impossible_total_is_not_known(
    env: Env, monkeypatch: pytest.MonkeyPatch, total: Any
) -> None:
    """An older gateway sends no total; 0 beside a waiting set cannot be right. The sets are applied all the same."""

    env.register_pairs()
    env.step()
    env.phone()
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    send = env.transport.request

    def older(method: str, path: str, **given: Any) -> Response:
        reply = send(method, path, **given)
        if path != "/sync/v1/rating-submissions":
            return reply
        page = json.loads(reply.data)
        page.pop("pending_total")
        if total is not None:
            page["pending_total"] = total
        return Response(reply.status, json.dumps(page).encode())

    monkeypatch.setattr(env.transport, "request", older)
    env.step()
    assert env.ratings.waiting is None
    assert [task["state"] for task in env.tasks()] == ["done"]


def test_the_app_composes_the_rating_folder_beside_the_ledger(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from src.app.runtime_stack import build_review_gateway_sync

    app = SimpleNamespace(_config_manager=None, job_service=SimpleNamespace(runner=None))
    sync = build_review_gateway_sync(
        app, state_dir=tmp_path / "state", records_path=tmp_path / "records.jsonl"
    )

    assert sync._ratings.folder == tmp_path / "state" / "rating_tasks"


def test_phone_copies_on_the_pc_are_removed_once_a_set_is_finished_or_withdrawn(env: Env) -> None:
    def cached() -> int:
        return len(list((env.folder / "cache").glob("*")))

    env.register_pairs()
    other = env.register_pairs("demo-other")  # the same clips and picture, so the same copies
    env.step()
    env.step()
    assert cached() == 5  # four clips and one picture
    env.phone()
    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)

    env.step()
    assert cached() == 5  # still needed by the other set

    other.unlink()
    env.step()
    assert cached() == 0


@pytest.mark.parametrize("takes_thumbs", [True, False])
def test_a_ranking_grid_of_pictures_is_sent_with_small_copies(env: Env, takes_thumbs: bool) -> None:
    for name in ("one", "two"):
        Image.new("RGB", (900, 600), "#335577" if name == "one" else "#775533").save(
            env.root / f"{name}.png"
        )
    register_rating_task(
        {
            "schema": "stablenew.rating-set.v1",
            "task_id": "grid",
            "title": "Grid",
            "kind": "ranking",
            "created_at": NOW,
            "root": str(env.root),
            "criteria": [
                {"criterion_id": "rank", "label": "Best first", "type": "rank", "required": True},
                {
                    "criterion_id": "reject",
                    "label": "Reject",
                    "type": "enum",
                    "required": False,
                    "scope": "clip",
                    "options": [{"value": "bad", "label": "Bad"}],
                },
            ],
            "items": [
                {
                    "item_id": "s01",
                    "clips": [
                        {"clip_id": c, "label": c, "path": f"{name}.png"}
                        for c, name in (("A", "one"), ("B", "two"))
                    ],
                }
            ],
            "result": {"adapter": "ranking_csv", "sheet": "order.csv"},
        },
        env.folder,
    )
    env.phone()
    if not takes_thumbs:  # an older gateway's schema refuses the member
        env.client.features = env.client.features - {"rating_thumbs"}

    env.step()

    [first, _second] = env.task("grid")["items"][0]["clips"]
    assert ("thumb" in first) is takes_thumbs
    if takes_thumbs:
        reply = env.rig.phone.get(f"/rating-media/grid/{first['thumb']['sha256']}")
        assert reply.status_code == 200
        with Image.open(io.BytesIO(reply.content)) as small:
            assert max(small.size) == THUMB_EDGE
        assert first["thumb"]["bytes"] == len(reply.content)


@pytest.mark.parametrize("pictures,small", [(8, True), (6, False)])
def test_a_large_probe_sitting_is_sent_with_small_copies(
    env: Env, pictures: int, small: bool
) -> None:
    clips = []
    for number in range(pictures):
        Image.new("RGB", (900, 600), (number * 30, 80, 120)).save(env.root / f"{number}.png")
        clips.append({"clip_id": f"c{number}", "label": f"c{number}", "path": f"{number}.png"})
    register_rating_task(
        {
            "schema": "stablenew.rating-set.v1",
            "task_id": "probe",
            "title": "Probe",
            "kind": "choice",
            "form": "probe",
            "created_at": NOW,
            "root": str(env.root),
            "criteria": [
                {
                    "criterion_id": "best",
                    "label": "Best",
                    "type": "enum",
                    "required": True,
                    "options": [
                        {"value": "yes", "label": "Yes"},
                        {"value": "no", "label": "No"},
                    ],
                }
            ],
            "items": [{"item_id": "s01", "clips": clips}],
            "result": {"adapter": "answer_file", "path": "answers.json"},
        },
        env.folder,
    )
    env.phone()

    env.step()

    [item] = env.task("probe")["items"]
    assert [("thumb" in clip) for clip in item["clips"]] == [small] * pictures


@pytest.mark.parametrize("takes_thumbs", [True, False])
def test_a_ranking_items_source_picture_is_sent_with_a_small_copy(
    env: Env, takes_thumbs: bool
) -> None:
    for name in ("source", "one", "two"):
        colour = {"source": "#113355", "one": "#335577", "two": "#775533"}[name]
        Image.new("RGB", (900, 600), colour).save(env.root / f"{name}.png")
    register_rating_task(
        {
            "schema": "stablenew.rating-set.v1",
            "task_id": "ranked",
            "title": "Ranked",
            "kind": "ranking",
            "created_at": NOW,
            "root": str(env.root),
            "criteria": [
                {"criterion_id": "rank", "label": "Best first", "type": "rank", "required": True}
            ],
            "items": [
                {
                    "item_id": "s01",
                    "reference": "source.png",
                    "clips": [
                        {"clip_id": "A", "label": "A", "path": "one.png"},
                        {"clip_id": "B", "label": "B", "path": "two.png"},
                    ],
                }
            ],
            "result": {"adapter": "answer_file", "path": "answers.json"},
        },
        env.folder,
    )
    env.phone()
    if not takes_thumbs:  # an older gateway's schema refuses the member
        env.client.features = env.client.features - {"rating_reference_thumbs"}

    env.step()

    [item] = env.task("ranked")["items"]
    assert ("reference_thumb" in item) is takes_thumbs
    if takes_thumbs:
        reply = env.rig.phone.get(f"/rating-media/ranked/{item['reference_thumb']['sha256']}")
        assert reply.status_code == 200
        with Image.open(io.BytesIO(reply.content)) as small:
            assert max(small.size) == THUMB_EDGE
