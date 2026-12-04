"""REVIEW-LANES F on the PC: Rate these N registers an RG-170 ``scores`` sitting, and its answers become review ratings.

Hermetic: the phone request goes through the real RG-140 steps (``GatewayActions`` and ``RecordApplier``) against a
fake gateway that checks every payload against the schema, and the sitting goes out and comes back through the real
gateway app in process (the RG-170 rig). No network, GPU or display; the test pictures are plain colour fields.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.app.phone_control import lane_ops, registry
from src.app.phone_control.lane_ops import LaneOpHandler, SittingBuilder
from src.app.phone_control.plan import ControlContext
from src.app.review_gateway_actions import GatewayActions
from src.app.review_gateway_apply import RecordApplier
from src.app.site_phone_queue import gateway_owner
from src.review import review_scores
from src.review.review_evidence import (
    IDENTITY_DIGEST,
    RATING_KIND,
    RATING_SOURCE,
    EvidenceIndex,
    file_sha256,
)
from src.review.review_lanes import LaneIndex
from src.review.review_lists import default_lists
from src.video.video_eval_rating_task import apply_answers, is_rated, load_rating_specs
from tests.app.test_phone_control_flow import ControlEnv
from tests.app.test_review_gateway_ratings import Env as RatingEnv

CRITERIA = ["overall", "face", "hands", "composition", "prompt_match"]


class LaneEnv(ControlEnv):
    """The phone-control rig with the real ``lane_op`` handler and a context that names the output and records."""

    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        self.records = tmp_path / "learning.jsonl"
        self.context = ControlContext(
            ledger=self.ledger, output_root=self.root, records_path=self.records
        )
        controls = {**registry.CONTROLS, "lane_op": LaneOpHandler(default_lists)}
        self.actions = GatewayActions(
            self.ledger,
            self.compiler,
            lambda *_args: pytest.fail("a Rate sitting admitted a job"),
            owner_of=gateway_owner,
            clock=self.clock,
            controls=controls,
            context=self.context,
        )
        self.applier = RecordApplier(
            self.ledger, self.root, self.records, active_inputs=set, actions=self.actions
        )
        self.sync._applier = self.applier

    @property
    def folder(self) -> Path:
        return lane_ops.rating_folder(self.ledger)

    def target(self, lane: str = "rate") -> dict[str, Any]:
        return {"lane": lane, "items": [{"library_id": self.library_id, "sha256": self.sha}]}

    def ask(self, lane: str = "rate", **params: Any) -> tuple[dict, dict]:
        record = self.control("lane_op", self.target(lane), **{"op": "rate_sitting", **params})
        return record, self.answer(record)


@pytest.fixture
def env(tmp_path):
    environment = LaneEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


def refused(ack: dict) -> str:
    assert ack["outcome"] == "refused", ack
    return ack["receipt"]["detail"]


# -- the lane_op control ------------------------------------------------------------------------------------------


def test_the_real_registry_handles_lane_op() -> None:
    assert isinstance(registry.CONTROLS["lane_op"], LaneOpHandler)


def test_rate_these_n_registers_one_scores_sitting_with_the_items_and_criteria(env):
    before = env.image.read_bytes()
    prepared, ack = env.ask()

    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Rate these 1"
    assert (summary["job_count"], summary["queue_position"]) == (0, "none")
    assert load_rating_specs(env.folder) == [], "a prepare registers nothing"

    confirmed = env.answer(env.confirm_control(prepared, summary["revision"], op="rate_sitting"))

    assert confirmed["outcome"] == "applied", confirmed
    result = confirmed["receipt"]["result"]["lane_op"]
    [(_path, spec, _error)] = load_rating_specs(env.folder)
    assert spec is not None
    assert result == {"task_id": spec.task_id, "item_count": 1}
    assert (spec.kind, spec.adapter) == ("scores", review_scores.ADAPTER)
    assert [c["criterion_id"] for c in spec.criteria] == CRITERIA
    assert spec.required() == ["overall"]
    assert all(c["type"] == "score" for c in spec.criteria)
    [item] = review_scores.sitting_items(spec)
    assert (item.path, item.sha256, item.library_id) == (
        env.image,
        file_sha256(env.image),
        env.library_id,
    )
    assert env.submitted == [], "nothing is queued"
    assert env.image.read_bytes() == before, "no picture is changed"
    # The lane index knows the sitting lists the item, so the lane shows it as started.
    assert LaneIndex(env.ledger.path).sittings_since(item.sha256, "") == [""]

    again = env.answer(env.confirm_control(prepared, summary["revision"], op="rate_sitting"))
    assert again["outcome"] == "duplicate"
    assert len(load_rating_specs(env.folder)) == 1


def test_a_rate_request_made_while_the_pc_was_away_registers_on_arrival(env):
    _record, ack = env.ask(step="queue")

    assert ack["outcome"] == "applied", ack
    assert ack["receipt"]["result"]["lane_op"]["item_count"] == 1
    assert len(load_rating_specs(env.folder)) == 1


def test_registering_is_idempotent_by_the_receipt_id(tmp_path):
    env = LaneEnv(tmp_path)
    try:
        item = review_scores.SittingItem("", "", env.image, file_sha256(env.image) or "", "lib")
        builder = SittingBuilder(
            env.context,
            [item],
            [{"criterion_id": "overall", "label": "Overall", "type": "score", "required": True}],
            "Rate",
        )
        first = builder("ab" * 16)
        second = builder("ab" * 16)
        assert first == second == {"task_id": "lane-rate-" + "ab" * 16, "item_count": 1}
        assert len(load_rating_specs(env.folder)) == 1
    finally:
        env.close()


@pytest.mark.parametrize(
    "lane, params, detail",
    [
        ("rate", {"op": "fix_all_summary"}, "operation_unsupported"),  # reserved
        ("gallery", {}, "choice_unavailable"),  # a lane that does not offer rate_sitting
        ("nowhere", {}, "choice_unavailable"),
        ("rate", {"action": "fix_face"}, "setting_unknown"),
    ],
)
def test_what_a_sitting_cannot_be_made_from_is_refused(env, lane, params, detail):
    _record, ack = env.ask(lane, **params)

    assert refused(ack) == detail
    assert load_rating_specs(env.folder) == []


def test_a_picture_changed_since_it_was_published_is_refused(env):
    Image.new("RGB", (64, 48), "#000000").save(env.image)

    _record, ack = env.ask()

    assert refused(ack) in {"source_changed", "choice_unavailable"}
    assert load_rating_specs(env.folder) == []


def test_an_item_the_pc_did_not_publish_is_refused(env):
    record = env.control(
        "lane_op",
        {
            "lane": "rate",
            "items": [{"library_id": env.library_id[:-4] + "0000", "sha256": env.sha}],
        },
        op="rate_sitting",
    )
    assert refused(env.answer(record)) == "choice_unavailable"


def test_without_a_records_file_the_control_is_unavailable(tmp_path):
    handler = LaneOpHandler(default_lists)
    from src.app.review_gateway_protocol import ControlRequest

    request = ControlRequest(
        "lane_op", "prepare", {"lane": "rate", "items": []}, {"op": "rate_sitting"}
    )
    with pytest.raises(lane_ops.ActionRefused) as refusal:
        handler.compile(ControlContext(), request, None, lambda: 1)
    assert refusal.value.detail == "control_unavailable"


# -- the sitting out and back (RG-170) ------------------------------------------------------------------------------


@pytest.fixture
def rating(tmp_path):
    environment = RatingEnv(tmp_path)
    yield environment
    environment.rig.close()


def _pictures(tmp_path: Path, count: int) -> list[review_scores.SittingItem]:
    folder = tmp_path / "output" / "run"
    folder.mkdir(parents=True)
    found = []
    for number in range(count):
        path = folder / f"picture_{number}.png"
        Image.new("RGB", (48, 32), (40 * number, 90, 120)).save(path)
        found.append(
            review_scores.SittingItem("", "", path, file_sha256(path) or "", f"lib{number}")
        )
    return found


def _sitting(rating: RatingEnv, tmp_path: Path, count: int = 2) -> tuple[str, list, Path]:
    items = _pictures(tmp_path, count)
    records = tmp_path / "learning" / "learning_records.jsonl"
    context = ControlContext(
        ledger=rating.ledger, output_root=tmp_path / "output", records_path=records
    )
    handler = LaneOpHandler(default_lists)
    criteria = lane_ops._criteria(handler._lists())
    result = SittingBuilder(context, items, criteria, "Rate lane: 2 pictures")("cd" * 16)
    return str(result["task_id"]), items, records


def _ratings(records: Path) -> list[dict]:
    if not records.is_file():
        return []
    rows = [json.loads(line) for line in records.read_text(encoding="utf-8").splitlines() if line]
    return [row for row in rows if row["metadata"].get("record_kind") == RATING_KIND]


def test_the_sitting_reaches_the_rate_tab_and_its_scores_land_as_review_ratings(rating, tmp_path):
    task_id, items, records = _sitting(rating, tmp_path)
    rating.step()
    rating.phone()

    [listed] = rating.tasks()
    assert (listed["task_id"], listed["state"], listed["total"]) == (task_id, "open", 2)
    shown = rating.task(task_id)
    assert shown["kind"] == "scores"
    assert [c["criterion_id"] for c in shown["criteria"]] == CRITERIA
    text = json.dumps(shown)
    for secret in ("picture_", ".png", "learning_records", "output", str(tmp_path)):
        assert secret not in text, secret
    assert shown["items"][0]["clips"][0]["media"]["content_type"] == "image/webp"

    rating.answer_and_submit(
        task_id,
        [
            (
                "i01",
                "c1",
                {
                    "overall": "4",
                    "face": "5",
                    "hands": "2",
                    "composition": "3",
                    "prompt_match": "4",
                },
            ),
            ("i02", "c1", {"overall": "2"}),
        ],
    )
    rating.step()

    rows = _ratings(records)
    assert len(rows) == 2
    first, second = (row["metadata"] for row in rows)
    assert first["source"] == RATING_SOURCE and first["artifact_sha256"] == items[0].sha256
    assert first["user_rating_raw"] == 4
    assert first["subscores"] == {"anatomy": 2, "composition": 3, "prompt_adherence": 4}
    assert first["review_scores"] == {
        "overall": 4,
        "face": 5,
        "hands": 2,
        "composition": 3,
        "prompt_match": 4,
    }
    assert first[review_scores.SCORES_TASK] == task_id
    assert second["user_rating_raw"] == 2 and second["site_review_basic_rating"] is True
    # The desktop's own reader finds them, bound to the bytes.
    index = EvidenceIndex.read(records)
    assert index.rating(items[0].path, items[0].sha256).identity == IDENTITY_DIGEST
    # The sitting is done on the phone and in the lane index, so the items leave the Rate lane.
    assert rating.task(task_id)["state"] == "done"
    lanes = LaneIndex(rating.ledger.path)
    assert all(lanes.sittings_since(item.sha256, "")[0] for item in items)
    [(_path, spec, _error)] = load_rating_specs(rating.folder)
    assert spec is not None and is_rated(spec)
    for item in items:
        assert file_sha256(item.path) == item.sha256, "a rating never rewrites the picture"


def test_writing_the_same_answers_again_changes_nothing_and_other_scores_are_refused(
    rating, tmp_path
):
    task_id, _items, records = _sitting(rating, tmp_path, 1)
    [(_path, spec, _error)] = load_rating_specs(rating.folder)
    assert spec is not None
    answers = [{"item_id": "i01", "clip_id": "c1", "values": {"overall": "3"}, "notes": ""}]

    apply_answers(spec, answers)
    before = records.read_bytes()
    apply_answers(spec, answers)
    assert records.read_bytes() == before

    from src.video.video_eval_rating_task import RatingConflict

    with pytest.raises(RatingConflict) as conflict:
        apply_answers(spec, [{**answers[0], "values": {"overall": "5"}}])
    assert conflict.value.reason == "already_rated"
    assert records.read_bytes() == before


def test_changed_bytes_refuse_the_whole_submission_and_write_nothing(rating, tmp_path):
    _task_id, items, records = _sitting(rating, tmp_path)
    [(_path, spec, _error)] = load_rating_specs(rating.folder)
    assert spec is not None
    Image.new("RGB", (48, 32), "#ffffff").save(items[1].path)

    from src.video.video_eval_rating_task import RatingConflict

    with pytest.raises(RatingConflict) as conflict:
        apply_answers(
            spec,
            [
                {"item_id": "i01", "clip_id": "c1", "values": {"overall": "3"}, "notes": ""},
                {"item_id": "i02", "clip_id": "c1", "values": {"overall": "3"}, "notes": ""},
            ],
        )
    assert conflict.value.reason == "clip_changed"
    assert _ratings(records) == []


def test_a_partial_write_is_completed_by_the_retry(rating, tmp_path, monkeypatch):
    _task_id, _items, records = _sitting(rating, tmp_path)
    [(_path, spec, _error)] = load_rating_specs(rating.folder)
    assert spec is not None
    answers = [
        {"item_id": "i01", "clip_id": "c1", "values": {"overall": "3"}, "notes": ""},
        {"item_id": "i02", "clip_id": "c1", "values": {"overall": "4"}, "notes": ""},
    ]
    from src.learning.learning_record import LearningRecordWriter

    real = LearningRecordWriter.append_record
    calls = {"count": 0}

    def flaky(self, record):
        calls["count"] += 1
        return False if calls["count"] == 2 else real(self, record)

    monkeypatch.setattr(LearningRecordWriter, "append_record", flaky)
    with pytest.raises(OSError):
        apply_answers(spec, answers)
    assert len(_ratings(records)) == 1

    apply_answers(spec, answers)

    assert [row["metadata"]["user_rating_raw"] for row in _ratings(records)] == [3, 4]


# -- RATE-N-CLIPS: Rate these N is a picture sitting; a clip is never written as a picture rating ---------------


def _compile(env, monkeypatch, *paths: Path):
    from src.app.review_gateway_protocol import ControlRequest

    items = [
        review_scores.SittingItem("", "", path, file_sha256(path) or "", f"lib{n}")
        for n, path in enumerate(paths)
    ]
    found = iter(items)
    monkeypatch.setattr(lane_ops, "_resolve", lambda *_args: next(found))
    target = {
        "lane": "rate",
        "items": [{"library_id": f"lib{n}", "sha256": item.sha256} for n, item in enumerate(items)],
    }
    request = ControlRequest("lane_op", "prepare", target, {"op": "rate_sitting"})
    return LaneOpHandler(default_lists).compile(env.context, request, None, lambda: 1)


def _clip(env, name: str = "shot.mp4") -> Path:
    video = env.image.with_name(name)
    video.write_bytes(b"ftypmp42" + name.encode() * 8)
    return video


def test_a_mixed_rate_selection_becomes_a_sitting_of_its_pictures_and_lists_the_clips(
    env, monkeypatch
):
    compiled = _compile(env, monkeypatch, env.image, _clip(env))

    assert compiled.title == "Rate these 1"
    assert "Makes one rating sitting of 1 picture in the Rate tab." in compiled.lines
    assert "1 clip left out: clips are not rated here." in compiled.lines
    assert compiled.identity.count(file_sha256(env.image)) == 1
    result = compiled.apply("ab" * 16)
    assert result["item_count"] == 1 and result["skipped_clips"] == 1
    [(_path, spec, _error)] = load_rating_specs(env.folder)
    assert spec is not None
    assert [item.path for item in review_scores.sitting_items(spec)] == [env.image]


def test_rate_these_n_of_only_clips_is_refused_and_registers_nothing(env, monkeypatch):
    with pytest.raises(lane_ops.ActionRefused) as refusal:
        _compile(env, monkeypatch, _clip(env, "a.mp4"), _clip(env, "b.mp4"))

    assert refusal.value.detail == "not_an_image"
    assert load_rating_specs(env.folder) == []


def test_an_already_registered_sitting_with_a_clip_writes_no_rating_at_all(rating, tmp_path):
    pictures = _pictures(tmp_path, 1)
    video = pictures[0].path.with_name("clip.mp4")
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * 64)
    items = [pictures[0], review_scores.SittingItem("", "", video, file_sha256(video) or "", "v")]
    records = tmp_path / "learning" / "learning_records.jsonl"
    context = ControlContext(
        ledger=rating.ledger, output_root=tmp_path / "output", records_path=records
    )
    criteria = lane_ops._criteria(LaneOpHandler(default_lists)._lists())
    SittingBuilder(context, items, criteria, "Rate lane: 2 items")("ef" * 16)
    [(_path, spec, _error)] = load_rating_specs(rating.folder)
    assert spec is not None
    answers = [
        {"item_id": i, "clip_id": "c1", "values": {"overall": "4"}, "notes": ""}
        for i in ("i01", "i02")
    ]

    from src.video.video_eval_rating_task import RatingConflict

    with pytest.raises(RatingConflict):
        apply_answers(spec, answers)
    assert _ratings(records) == [], "all or nothing: the picture is not written either"
