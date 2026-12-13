"""V1-6: the phone's ``continue_clip`` compile (the real builder, Storyboard service and job fakes).

No GPU, Comfy, FFmpeg or network.
"""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest

from src.app.review_gateway_protocol import parse_record
from src.app.review_gateway_store import SyncLedger
from src.app.review_gateway_sync import ReviewGatewaySync
from src.app.runtime_stack import _gateway_actions
from src.app.site_media_files import SiteOutputError
from src.app.site_phone_continue import compile_continuation
from src.controller.job_service import JobService
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.video.frame_retention import MARKER_NAME
from src.video.sequence_ledger import sha256_of
from src.video.storyboard_root import prepare_clip_root
from src.video.storyboard_tree_store import StoryboardTreeStore
from src.video.workflow_catalog_wan_a14b import WAN_A14B_ID
from tests.helpers.storyboard_380 import (
    A14B_SIZE,
    REG,
    FakeDecoder,
    FakeJob,
    FakeRepository,
    builder,
    frames_out_job,
    refused_job,
    unsmoothed_mp4,
)


class _Repository(FakeRepository):
    def list_recent_jobs(self, *, limit: int = 50, statuses: Any = None) -> list[Any]:
        return [
            SimpleNamespace(job_id=job.job_id, result=job.result)
            for job in reversed(list(self.jobs.values()))
            if not statuses or job.status in statuses
        ][:limit]


def _setup(tmp_path: Path, *, smoothed_fps: int | None = None) -> SimpleNamespace:
    source, job_id, frames = frames_out_job(tmp_path, count=17, smoothed_fps=smoothed_fps)
    repository = _Repository(jobs=dict(source.jobs), files=dict(source.files))
    submitted: list[Any] = []
    service = StoryboardSubmissionService(
        njr_builder=builder(tmp_path),
        workflow_registry=REG,
        job_service=lambda: SimpleNamespace(submit_njrs=lambda *a: pytest.fail("not the phone")),
        repository=lambda: repository,
        store=StoryboardTreeStore(tmp_path / "trees"),
        output_root=lambda: str(tmp_path),
        draw_seed=lambda: 1,
    )
    clip = unsmoothed_mp4(source, job_id)
    return SimpleNamespace(
        service=service,
        repository=repository,
        job_id=job_id,
        frames=frames,
        clip=clip,
        digest=sha256_of(clip),
        submitted=submitted,
    )


def _no_video(*_args: Any) -> Any:
    raise AssertionError("a Storyboard take does not use Make Video")


def test_preparing_writes_and_queues_nothing(tmp_path: Path) -> None:
    env = _setup(tmp_path)

    compiled = compile_continuation(
        env.service, tmp_path, env.clip, env.digest, "she turns", 7, video=_no_video
    )

    assert compiled.build is not None and compiled.video is None
    # CONT-EDIT: the sharpest of the last 8; these frames are alike, so the latest of them.
    assert compiled.lines[0] == (
        "Continues from frame 17 of 17 (sharpest of the last 8), in a new Storyboard."
    )
    # CONT-1: the words are what happens next; the clip's scene prompt stays.
    assert "Prompt: the person waves, she turns" in compiled.lines
    assert env.service.store.list_trees() == []
    assert not (tmp_path / "storyboards").exists()


def test_admission_builds_one_take_with_the_phones_seed(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    compiled = compile_continuation(
        env.service, tmp_path, env.clip, env.digest, "", 7, video=_no_video
    )

    def admit(njrs: list[Any]) -> list[str]:
        env.submitted.extend(njrs)
        return ["phone-1"]

    assert compiled.build is not None
    assert compiled.build(admit) == ["phone-1"]

    (njr,) = env.submitted
    stage = dict(njr.stage_chain[0].extra)
    # No words: the clip's own prompt. The source is its last generated frame.
    assert (stage["prompt"], stage["seed"], stage["frame_count"]) == ("the person waves", 7, 17)
    assert sha256_of(Path(njr.input_image_paths[0])) == sha256_of(env.frames[-1])
    ((storyboard_id, _title, _updated),) = env.service.store.list_trees()
    (take,) = env.service.store.load(storyboard_id).takes
    assert take.attempts == ("phone-1",)


def test_the_same_request_has_the_same_identity_and_new_words_change_it(tmp_path: Path) -> None:
    env = _setup(tmp_path)

    def compile_words(words: str, seed: int) -> Any:
        return compile_continuation(
            env.service, tmp_path, env.clip, env.digest, words, seed, video=_no_video
        )

    assert compile_words("a", 1).identity == compile_words("a", 2).identity
    assert compile_words("a", 1).identity != compile_words("b", 1).identity


def test_a_clip_of_an_engine_with_its_own_controls_is_offered_as_a_video_of_its_last_frame(
    tmp_path: Path,
) -> None:
    env = _setup(tmp_path)
    driven, driven_id = refused_job(tmp_path, "own_controls")
    env.repository.jobs.update(driven.jobs)
    driven_clip = env.clip.with_name(f"{WAN_A14B_ID}_{driven_id}.mp4")
    env.clip.rename(driven_clip)
    result = env.repository.jobs.pop(env.job_id).result
    env.repository.jobs[driven_id].result = _swap(result, str(env.clip), str(driven_clip))
    env.repository.jobs[driven_id].status = JobStatus.COMPLETED
    calls: list[tuple[Any, ...]] = []
    preview = object()

    def video(*args: Any, **carried: Any) -> tuple[Any, Any]:
        calls.append(args)
        assert carried["motion_phrase"] == "on she goes" and carried["negative_prompt"]
        spec = SimpleNamespace(display_name="Make Video", registry_key=("wf", "1"))
        return spec, preview

    compiled = compile_continuation(
        env.service, tmp_path, driven_clip, env.digest, "on she goes", 9, video=video
    )

    assert compiled.video is preview and compiled.build is None
    assert compiled.lines[:2] == (
        "This clip's engine cannot continue in a Storyboard.",
        "Makes a new clip from frame 17 of 17 (sharpest of the last 8) instead.",
    )
    ((root, frame, digest, prompt, seed),) = calls
    assert (Path(frame), prompt, seed) == (env.frames[-1], "the person dances, on she goes", 9)
    assert digest == sha256_of(env.frames[-1])


# ----------------------------------------------------------- BUG-CONTINUE-CLIP: older clips, new names and copies


def _newer_jobs(env: SimpleNamespace, count: int = 1001) -> None:
    """More completed jobs than the phone once searched, all newer than the clip's own (an image batch)."""

    for number in range(count):
        job_id = f"newer-{number:05d}"
        env.repository.jobs[job_id] = FakeJob(job_id, JobStatus.COMPLETED, {"metadata": {}}, None)


def _swap(value: Any, old: str, new: str) -> Any:
    if isinstance(value, dict):
        return {key: _swap(item, old, new) for key, item in value.items()}
    if isinstance(value, list):
        return [_swap(item, old, new) for item in value]
    return new if value == old else value


def _rename_output(env: SimpleNamespace, current: Path, name: str) -> Path:
    """Rename one recorded output, in the job's result and its backend manifest."""

    renamed = current.with_name(name)
    current.rename(renamed)
    job = env.repository.jobs[env.job_id]
    job.result = _swap(job.result, str(current), str(renamed))
    ((manifest),) = job.result["metadata"]["video_workflow_artifact"]["manifest_paths"]
    data = json.loads(Path(manifest).read_text(encoding="utf-8"))
    Path(manifest).write_text(json.dumps(_swap(data, str(current), str(renamed))), "utf-8")
    return renamed


def _no_history_read(**_kwargs: Any) -> list[Any]:
    raise AssertionError("the phone's lookup is by job id, not through the job history")


def _compile(env: SimpleNamespace, root: Path, path: Path) -> Any:
    return compile_continuation(
        env.service, root, path, sha256_of(path), "go on", 1, video=_no_video
    )


@pytest.mark.parametrize(
    "name",
    [
        "{workflow}_{job_id}_smooth.mp4",  # as clips were named before NAME-INFO
        "20261128-1613_clip-A14B_from-x_{short}_smooth.mp4",  # NAME-INFO
        "20261128-1613_clip-A14B_from-x_{short}_smooth_finished.mp4",  # VID-FINISH
    ],
)
def test_an_old_smoothed_clip_without_its_frames_is_still_continued(
    tmp_path: Path, monkeypatch, name: str
) -> None:
    env = _setup(tmp_path, smoothed_fps=32)
    smooth = env.clip.with_name(f"{env.clip.stem}_smooth.mp4")
    name = name.format(workflow=WAN_A14B_ID, job_id=env.job_id, short=env.job_id[:8])
    if name != smooth.name:
        smooth = _rename_output(env, smooth, name)
    # Retention recycled the frames between the first and the last (VID-FRAME / KEEP-SPACE).
    for frame in env.frames[1:-1]:
        frame.unlink()
    (smooth.parent / MARKER_NAME).write_text("{}", encoding="utf-8")
    _newer_jobs(env)
    monkeypatch.setattr(env.repository, "list_recent_jobs", _no_history_read)
    decoder = FakeDecoder(17, A14B_SIZE)
    monkeypatch.setattr(
        "src.controller.storyboard_submission_service.prepare_clip_root",
        partial(prepare_clip_root, decode_clip=decoder),
    )

    compiled = _compile(env, tmp_path, smooth)
    assert compiled.build is not None
    assert compiled.build(lambda njrs: ["phone-1"]) == ["phone-1"]

    # The clip's own generated frames, not the smoothed ones.
    assert decoder.decoded_path == env.clip
    ((storyboard_id, _title, _updated),) = env.service.store.list_trees()
    assert env.service.store.load(storyboard_id).root.job_id == env.job_id


def test_a_copy_in_a_curation_folder_is_continued_while_its_bytes_match(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    folder = tmp_path / "Best Examples"
    folder.mkdir()
    copy = folder / env.clip.name
    original = env.clip.read_bytes()
    copy.write_bytes(original)
    _newer_jobs(env)

    assert _compile(env, tmp_path, copy).identity[1] == env.job_id

    # Same name and size, one byte different: the content decides, not the name.
    copy.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    with pytest.raises(SiteOutputError, match="provenance_unverified"):
        _compile(env, tmp_path, copy)


@pytest.mark.parametrize("status", [JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.RUNNING])
def test_a_clip_whose_job_did_not_finish_says_so(tmp_path: Path, status: JobStatus) -> None:
    env = _setup(tmp_path)
    env.repository.jobs[env.job_id].status = status

    with pytest.raises(SiteOutputError, match="clip_job_unfinished"):
        _compile(env, tmp_path, env.clip)


@pytest.mark.parametrize(
    ("relative", "code"),
    [
        # An evaluation run: named after a job the history never had.
        (f"Reprocess/20261127_081659_{'9f' * 6}-none/hunyuan_{'9f' * 16}.mp4", "clip_job_unknown"),
        # An input or evaluation file, or one added by hand: named after no job.
        (f"prepared_driving_videos/{'1d' * 32}.mp4", "clip_not_generated"),
        ("eval_plans/motion/head_turn.mp4", "clip_not_generated"),
        ("movie_clips/holiday_20261128.mp4", "clip_not_generated"),  # a date is not a job id
    ],
)
def test_each_unrecoverable_video_says_why(tmp_path: Path, relative: str, code: str) -> None:
    env = _setup(tmp_path)
    stray = tmp_path / relative
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_bytes(b"not recorded")

    with pytest.raises(SiteOutputError, match=code):
        _compile(env, tmp_path, stray)


def test_a_gateway_without_the_new_codes_gets_the_old_one() -> None:
    older = SimpleNamespace(_gateway_features=frozenset({"rework_settings"}))
    newer = SimpleNamespace(_gateway_features=frozenset({"rework_settings", "clip_refusals"}))

    for code in ("clip_job_unfinished", "clip_job_unknown", "clip_not_generated"):
        assert ReviewGatewaySync._for_gateway(older, {"detail": code}) == {
            "detail": "provenance_unverified"
        }
        assert ReviewGatewaySync._for_gateway(newer, {"detail": code}) == {"detail": code}


def test_a_confirmed_phone_request_queues_one_take_once(tmp_path: Path, monkeypatch) -> None:
    """The composed path with a real JobService: prepare, confirm, confirm again."""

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

    def record(params: dict[str, Any]) -> Any:
        return parse_record(
            {
                "record_id": str(uuid4()),
                "idempotency_key": uuid4().hex,
                "device_id": "phone-device-01",
                "created_at": "2026-11-27T12:00:00Z",
                "target": {"library_id": "a" * 32, "sha256": env.digest},
                "kind": "action_request",
                "action_request": {"action": "continue_clip", "params": params},
            }
        )

    prepare = record({"step": "prepare", "text": "she turns"})
    summary = actions.handle(prepare, env.clip).receipt["action_summary"]
    assert (summary["title"], summary["job_count"], summary["queue_position"]) == (
        "Continue the clip",
        1,
        "last",
    )
    assert env.service.store.list_trees() == [] and repository.list_recent_jobs(limit=5) == []

    confirm = {
        "step": "confirm",
        "prepared_record": prepare.record_id,
        "summary_revision": summary["revision"],
    }
    first = actions.handle(record(confirm), env.clip)
    assert first.outcome == "applied", (first.reason, first.receipt)
    again = actions.handle(record(confirm), env.clip)

    (job_id,) = first.receipt["job_ids"]
    assert (again.outcome, again.receipt["job_ids"]) == ("duplicate", [job_id])
    assert [entry.job_id for entry in repository.list_recent_jobs(limit=5)] == [job_id]
    ((storyboard_id, _title, _updated),) = env.service.store.list_trees()
    (take,) = env.service.store.load(storyboard_id).takes
    assert take.attempts == (job_id,)
    ledger.close()


def test_a_length_the_phone_asks_for_is_the_takes_length(tmp_path: Path) -> None:
    """PHONE-CONTROL P4: ``duration_seconds`` becomes the engine's nearest legal length."""

    env = _setup(tmp_path)
    compiled = compile_continuation(
        env.service, tmp_path, env.clip, env.digest, "", 7, video=_no_video, seconds=3.0
    )

    def admit(njrs: list[Any]) -> list[str]:
        env.submitted.extend(njrs)
        return ["phone-1"]

    assert compiled.build is not None
    compiled.build(admit)

    (njr,) = env.submitted
    assert njr.stage_chain[0].extra["frame_count"] == 49
    assert (compiled.length, compiled.length_before) == ("3.1 s", "1.1 s")
    assert any("3.1 s" in line for line in compiled.lines)
    same = compile_continuation(env.service, tmp_path, env.clip, env.digest, "", 7, video=_no_video)
    assert same.identity != compiled.identity


def test_continue_with_a_length_goes_through_the_clip_lab(tmp_path: Path, monkeypatch) -> None:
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

    def record(params: dict[str, Any]) -> Any:
        return parse_record(
            {
                "record_id": str(uuid4()),
                "idempotency_key": uuid4().hex,
                "device_id": "phone-device-01",
                "created_at": "2026-11-28T12:00:00Z",
                "target": {"library_id": "a" * 32, "sha256": env.digest},
                "kind": "action_request",
                "action_request": {"action": "continue_clip", "params": params},
            }
        )

    prepare = record({"step": "prepare", "settings": {"duration_seconds": 3}})
    summary = actions.handle(prepare, env.clip).receipt["action_summary"]
    assert summary["changes"] == [
        {"key": "duration_seconds", "label": "Length", "from": "1.1 s", "to": "3.1 s"}
    ]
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
    assert stored.stage_chain[0].extra["frame_count"] == 49
    assert stored.provenance.metadata["phone_control"]["settings"] == {"duration_seconds": 3.0}
    ledger.close()
