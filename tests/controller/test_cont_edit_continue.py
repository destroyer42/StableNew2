"""CONT-EDIT: the phone's Continue edits all the prompts, and the continuation starts from a chosen frame.

The real builder, registry, Storyboard service and tree store over the PR-VID-STORY-380 job fakes. No GPU, Comfy,
FFmpeg or network.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import numpy as np
import pytest
from PIL import Image

from src.app.phone_control.continue_sets import ContinueAsk
from src.app.review_gateway_protocol import parse_record
from src.app.review_gateway_store import SyncLedger
from src.app.runtime_stack import _gateway_actions
from src.app.site_phone_continue import ContinueNeedsPrompt, compile_continuation
from src.controller.continue_clip import inspect_continuation
from src.controller.job_service import JobService
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.video import handoff_frame
from src.video.handoff_frame import (
    HANDOFF_FIELD,
    HandoffError,
    choose,
    frame_at_time,
    sharpest_index,
    sharpness,
)
from src.video.motion_intent import MOTION_INTENT_FIELD, compose_prompt
from src.video.sequence_ledger import sha256_of
from tests.controller.test_cont_1_continue_keeps_identity import (
    MOTION,
    NEGATIVE,
    SCENE,
    _setup,
    _source_form,
    _stage,
)
from tests.helpers.storyboard_380 import (
    A14B_SIZE,
    FakeDecoder,
    encoded_only_job,
    finish_take,
    png,
    unsmoothed_mp4,
)

# ------------------------------------------------------------------------------------------------ choosing a frame


def _checkerboard(path: Path, cell: int) -> str:
    grid = (np.indices((64, 64)) // cell).sum(axis=0) % 2
    Image.fromarray((grid * 255).astype(np.uint8)).save(path)
    return str(path)


def test_sharpness_ranks_detail_over_a_flat_frame(tmp_path: Path) -> None:
    flat = str(png(tmp_path / "flat.png", (64, 64)))
    coarse = _checkerboard(tmp_path / "coarse.png", 16)
    fine = _checkerboard(tmp_path / "fine.png", 2)
    assert sharpness(flat) == 0.0
    assert sharpness(flat) < sharpness(coarse) < sharpness(fine)


def test_the_sharpest_of_the_last_eight_wins_and_a_tie_goes_to_the_later() -> None:
    scores = [100.0, 1, 2, 3, 9, 4, 5, 9, 1, 2]  # index 0 is outside the window of 8
    frames = [str(number) for number in range(len(scores))]
    found = sharpest_index(frames, measure=lambda path: scores[int(path)])
    assert found == 7
    assert sharpest_index(frames[:3], measure=lambda path: 1.0) == 2  # fewer than the window


@pytest.mark.parametrize(
    ("seconds", "trim", "index"),
    [
        (0.0, 0.0, 0),
        (1.0, 0.0, 16),
        (1.03125, 0.0, 16),  # a smoothed in-between belongs to the generated frame before it
        (0.9999, 0.0, 16),  # a hair early still names the frame shown
        (1.0, 0.5, 24),
        (60.0, 0.0, 80),
        (-1.0, 0.0, 0),
    ],
)
def test_a_moment_of_the_video_maps_to_its_generated_frame(
    seconds: float, trim: float, index: int
) -> None:
    assert frame_at_time(seconds, 16, 81, trim_start=trim) == index


def test_a_looped_clip_or_unread_frames_refuse_only_the_moment_asked() -> None:
    frames = ["a", "b"]
    with pytest.raises(HandoffError, match="looped"):
        choose(frames, "at", fps=16, at_seconds=0.1, looped=True)
    with pytest.raises(HandoffError, match="could not be read"):
        choose([], "at", fps=16, at_seconds=0.1)
    unread = choose(["missing-1.png", "missing-2.png"], "sharpest")
    assert unread.index is None and unread.record() is None
    assert unread.describe() == (
        "the clip's last frame (its frames could not be read to choose a sharper one)"
    )
    assert choose([], "last").describe() == "the clip's last frame"
    assert choose(frames, "last").describe() == "frame 2 of 2 (the last frame)"


# ------------------------------------------------------------------------------------------------ the phone's Continue


def _prefer(monkeypatch: pytest.MonkeyPatch, number: int) -> None:
    """Frame ``..._<number>_.png`` (1-based) is the sharpest one."""

    monkeypatch.setattr(
        handoff_frame, "sharpness", lambda path: float(path.endswith(f"_{number:05d}_.png"))
    )


def _compile(env: Any, ask: ContinueAsk | None = None, words: str = "", job_id: str = "") -> Any:
    job_id = job_id or env.job_id
    path = env.clip if job_id == env.job_id else unsmoothed_mp4(env.repository, job_id)
    return compile_continuation(
        env.service,
        env.tmp,
        path,
        sha256_of(path),
        words,
        7,
        video=lambda *_a, **_k: pytest.fail("a take does not use Make Video"),
        ask=ask,
    )


def _queued(env: Any, compiled: Any) -> Any:
    assert compiled.build is not None
    compiled.build(env.admit)
    return env.queued[-1]


def test_by_default_the_take_starts_from_the_sharpest_frame_and_records_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _setup(tmp_path)
    _prefer(monkeypatch, 115)

    compiled = _compile(env)

    assert compiled.lines[0] == (
        "Continues from frame 115 of 121 (sharpest of the last 8; 6 later frames left out), "
        "in a new Storyboard."
    )
    assert compiled.changes == () and compiled.values == {}
    assert not (tmp_path / "storyboards").exists() and env.queued == []
    njr = _queued(env, compiled)
    assert njr.extra_metadata[HANDOFF_FIELD] == {
        "schema": "stablenew.continue_handoff.v1",
        "pick": "sharpest",
        "index": 114,
        "frame_count": 121,
        "window": 8,
    }
    ((storyboard_id, _title, _updated),) = env.service.store.list_trees()
    tree = env.service.store.load(storyboard_id)
    (take,) = tree.takes
    assert take.handoff_index == 114
    frames = env.service.parent_cut(tree, "root").frames
    assert sha256_of(Path(njr.input_image_paths[0])) == frames[114].sha256


def test_the_clips_own_words_fill_the_sheet_and_sent_back_change_nothing(tmp_path: Path) -> None:
    env = _setup(tmp_path)

    plain = _compile(env)
    assert plain.own == {"prompt": SCENE, "negative": NEGATIVE, "motion": MOTION}
    echoed = _compile(env, ContinueAsk(dict(plain.own)))

    assert echoed.identity == plain.identity
    assert echoed.changes == () and echoed.values == {}
    assert echoed.lines == plain.lines


def test_edited_scene_negative_and_motion_reach_the_take(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    motion = "turns around, " * 40 + "then waits"  # longer than the old 300 character record
    ask = ContinueAsk(
        {"prompt": f"{SCENE}, wearing a hat", "negative": "grainy", "motion": motion}, "last"
    )

    compiled = _compile(env, ask, words="ignored when motion is sent")

    assert (
        compiled.lines[0]
        == "Continues from frame 121 of 121 (the last frame), in a new Storyboard."
    )
    assert [change["key"] for change in compiled.changes] == [
        "prompt",
        "negative",
        "negative_removed",
        "motion",
        "frame",
    ]
    assert set(compiled.values) == {"prompt", "negative", "motion", "frame"}
    carried = next(line for line in compiled.lines if line.startswith("Carried"))
    assert "scene prompt" not in carried and "negative prompt" not in carried
    njr = _queued(env, compiled)
    stage = _stage(njr)
    segment = stage["sequence_metadata"]["segments"][-1]
    assert segment["prompt"] == compose_prompt(f"{SCENE}, wearing a hat", motion)
    assert segment["negative_prompt"] == "grainy"
    recorded = njr.extra_metadata["video_workflow"][MOTION_INTENT_FIELD]["motion_phrase"]
    assert recorded == motion and len(recorded) > 300

    # The next continuation can still take the long phrase off the scene again.
    job_id = next(job for job in reversed(env.repository.jobs) if job != env.job_id)
    finish_take(env.repository, tmp_path, job_id)
    again = inspect_continuation(env.service, job_id)
    assert (again.prompt, again.motion_phrase) == (f"{SCENE}, wearing a hat", motion)


def test_an_emptied_motion_box_means_no_motion_words_and_an_empty_scene_the_clips_own(
    tmp_path: Path,
) -> None:
    env = _setup(tmp_path)

    compiled = _compile(env, ContinueAsk({"prompt": "", "negative": "  ", "motion": ""}))

    assert compiled.changes == ({"key": "motion", "label": "Motion", "from": MOTION, "to": "none"},)
    segment = _stage(_queued(env, compiled))["sequence_metadata"]["segments"][-1]
    assert (segment["prompt"], segment["negative_prompt"]) == (SCENE, NEGATIVE)


def test_a_clip_with_no_words_at_all_asks_for_some_and_fills_the_sheet(tmp_path: Path) -> None:
    env = _setup(tmp_path, _source_form(prompt=MOTION, negative_prompt=NEGATIVE))

    with pytest.raises(ContinueNeedsPrompt) as refused:
        _compile(env, ContinueAsk({"motion": ""}))

    assert refused.value.own["negative"] == NEGATIVE


def test_the_moment_on_screen_is_the_hand_off(tmp_path: Path) -> None:
    env = _setup(tmp_path)

    compiled = _compile(env, ContinueAsk(pick="at", at_seconds=3.2))

    assert compiled.lines[0].startswith(
        "Continues from frame 52 of 121 (the frame you were viewing; 69 later frames left out)"
    )
    assert compiled.values == {"frame": "at", "frame_s": 3.2}
    assert compiled.identity != _compile(env).identity
    assert _queued(env, compiled).extra_metadata[HANDOFF_FIELD]["index"] == 51


def test_a_clip_with_no_frames_on_disk_is_read_for_the_summary_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, job_id, _small = encoded_only_job(tmp_path)
    decoder = FakeDecoder(17, A14B_SIZE)  # the take's source must be the workflow's own size
    env = _setup(tmp_path / "other")
    env.repository.jobs.update(source.jobs)
    env.repository.files.update(source.files)
    env.tmp = tmp_path
    monkeypatch.setattr("src.video.storyboard_root.decode_clip_to_frames", decoder)
    monkeypatch.setattr(handoff_frame, "sharpness", lambda path: float(path.endswith("000012.png")))
    path = unsmoothed_mp4(source, job_id)

    def compile_here() -> Any:
        return compile_continuation(
            env.service, tmp_path, path, sha256_of(path), "", 7, video=pytest.fail
        )

    compiled = compile_here()

    assert compiled.lines[0].startswith("Continues from frame 12 of 17 (sharpest of the last 8;")
    assert not (tmp_path / "storyboards").exists()
    assert decoder.calls == 1 and not Path(decoder.decoded_path or "").parent.name.startswith(
        "root"
    )
    assert compile_here().identity == compiled.identity
    assert _queued(env, compiled).extra_metadata[HANDOFF_FIELD]["index"] == 11


# ------------------------------------------------------------------------------------------------ through the gateway


def test_the_sheet_is_filled_by_a_prepare_and_what_is_confirmed_is_queued(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _setup(tmp_path)
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    runner = Mock(is_running=lambda: True)
    runner.run_njr.side_effect = AssertionError("a phone job reached the runner directly")
    jobs = JobService(JobQueue(repository=repository), runner=runner)
    monkeypatch.setattr(
        "src.app.phone_control.clips.phone_storyboard_service", lambda *_args: env.service
    )
    ledger = SyncLedger(tmp_path / "ledger.sqlite3")
    actions = _gateway_actions(
        SimpleNamespace(job_service=jobs), ledger, tmp_path, tmp_path / "learning.jsonl"
    )

    def record(params: Mapping[str, Any]) -> Any:
        return parse_record(
            {
                "record_id": str(uuid4()),
                "idempotency_key": uuid4().hex,
                "device_id": "phone-device-01",
                "created_at": "2026-12-02T12:00:00Z",
                "target": {"library_id": "a" * 32, "sha256": sha256_of(env.clip)},
                "kind": "action_request",
                "action_request": {"action": "continue_clip", "params": dict(params)},
            }
        )

    opened = actions.handle(record({"step": "prepare"}), env.clip)
    assert opened.outcome == "applied", (opened.reason, opened.receipt)
    shown = {item["key"]: item for item in opened.receipt["settings"]["settings"]}
    assert (shown["prompt"]["value"], shown["negative"]["value"]) == (SCENE, NEGATIVE)
    assert shown["motion"]["value"] == MOTION and shown["motion"]["max_length"] == 1000
    assert [choice["id"] for choice in shown["frame"]["choices"]] == ["sharpest", "last", "at"]
    assert repository.list_recent_jobs(limit=5) == []

    unplaced = actions.handle(record({"step": "prepare", "settings": {"frame": "at"}}), env.clip)
    assert unplaced.receipt["detail"] == "setting_invalid"
    assert unplaced.receipt["settings"]["hint"] == "Say which moment of the clip to continue from."

    prepare = record(
        {"step": "prepare", "settings": {"motion": "bows politely", "frame": "at", "frame_s": 5.0}}
    )
    summary = actions.handle(prepare, env.clip).receipt["action_summary"]
    outcome = actions.handle(
        record(
            {
                "step": "confirm",
                "prepared_record": prepare.record_id,
                "summary_revision": summary["revision"],
            }
        ),
        env.clip,
    )

    assert outcome.outcome == "applied", (outcome.reason, outcome.receipt)
    (job,) = repository.list_recent_jobs(limit=5)
    stored = repository.get_job_model(job.job_id)._normalized_record
    metadata = stored.provenance.metadata
    assert metadata[HANDOFF_FIELD]["index"] == 80
    assert metadata["phone_control"]["settings"] == {
        "motion": "bows politely",
        "frame": "at",
        "frame_s": 5.0,
    }
    segment = _stage(stored)["sequence_metadata"]["segments"][-1]
    assert segment["prompt"] == compose_prompt(SCENE, "bows politely")
    ledger.close()
