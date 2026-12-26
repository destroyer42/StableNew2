"""COMPOSE-SCENE-FORM: the still in the setting first, then its clip. No GPU, ComfyUI or network."""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller import scene_clip_service as scene
from src.controller.qwen_edit_job import prepare_qwen_edit
from src.image_backends import comfy_qwen_edit as qwen
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.queue.job_model import JobStatus
from src.video.motion_alignment_support import OUTCOME_FIELD, OUTCOME_OFF

pytestmark = pytest.mark.usefixtures("isolated_cwd")

WINDOW = {"start": 0, "end": None, "unit": "frames", "fps_conversion": "none"}
FORM = {
    "workflow_id": "w",
    "prompt": "walks",
    "prepared_motion_source": {"schema": "plain"},
    "source_lineage": {"source_job_id": "old"},
}


@pytest.fixture(autouse=True)
def _files(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qwen, "qwen_edit_files_problem", lambda *_a: None)


def _picture(path: Path, color: str = "red") -> Path:
    Image.new("RGB", (768, 1024), color).save(path)
    return path


class Video:
    """The video controller's side: what was asked of it."""

    def __init__(self) -> None:
        self.checked: list[Any] = []
        self.clips: list[dict[str, Any]] = []
        self.wholes: list[dict[str, Any]] = []
        self.refuse: Exception | None = None

    def check_video_workflow_job(self, **asked: Any) -> None:
        self.checked.append(asked)
        if self.refuse:
            raise self.refuse

    def submit_video_workflow_job(self, **asked: Any) -> str:
        if self.refuse:
            raise self.refuse
        self.clips.append(asked)
        return "clip-1"

    def whole_driver_plan(self, frames: int, **asked: Any) -> Any:
        return (frames, asked)

    def submit_whole_driver_job(self, **asked: Any) -> str:
        self.wholes.append(asked)
        return "clip-2"


class App:
    """The app around the service: a queue that only records, and threads that run at once."""

    def __init__(self, stored: dict[str, Any] | None = None, *, threads_run: bool = True) -> None:
        self.video, self.jobs, self.said, self.handlers = Video(), [], [], []
        self.stored = {} if stored is None else stored  # the job repository's settings
        self.kept: dict[str, Any] = {}  # finished jobs it can give back
        self.threads_run = threads_run
        repository = SimpleNamespace(
            get_setting=self.stored.get,
            set_setting=self.stored.__setitem__,
            get_job_model=lambda job_id: self.kept.get(job_id),
        )
        self.service = SimpleNamespace(
            register_completion_handler=self.handlers.append, history_store=repository
        )

    def start(self) -> None:
        scene.attach_scene_clips(self.service, lambda: self.video, self.spawn, self.said.append)

    def spawn(self, target: Any, *, args: tuple = (), **_named: Any) -> None:
        if self.threads_run:
            target(*args)

    def extract_reprocess_baseline(self, _path: Any) -> dict[str, Any]:
        return {"model": "sdxl"}

    def submit_review_reprocess_batch(self, preview: Any) -> int:
        preview.require_queueable()
        self.jobs.extend(preview.jobs)
        return len(preview.jobs)

    def end(self, status: JobStatus, still: Path | None = None, *, record: Any = None) -> Any:
        njr = record or self.jobs[-1]
        job = SimpleNamespace(
            job_id=njr.job_id,
            created_at=datetime(2026, 1, 1),
            _normalized_record=njr,
            status=status,
            result=None if still is None else {"variants": [{"path": str(still)}]},
        )
        self.kept[njr.job_id] = job
        for handler in self.handlers:
            handler(job, {"success": status is JobStatus.COMPLETED, "status": status})
        return job


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> App:
    lined: list[Any] = []

    def line_up(_video: Any, form: Any, window: Any, *, cancel: Any = None) -> Any:
        lined.append((form["source_image_path"], dict(window)))
        return SimpleNamespace(fields=lambda: {"prepared_motion_source": {"schema": "lined up"}})

    monkeypatch.setattr(scene, "line_up", line_up)
    monkeypatch.setattr(
        scene,
        "resolve_result_images",
        lambda _id, _status, _at, result: SimpleNamespace(
            images=tuple(Path(v["path"]) for v in result.get("variants", ()))
        ),
    )
    built = App()
    built.start()
    built.lined = lined
    return built


def _again(record: Any) -> Any:
    """The still run again from History."""

    return compile_replay_intent(ReplayIntent(record))


def _restarted(before: App) -> App:
    after = App(before.stored)
    after.kept = before.kept
    after.start()
    return after


def _queue(app: App, tmp_path: Path, **asked: Any) -> str:
    request = scene.scene_clip_request(asked.pop("form", FORM), **{"window": WINDOW, **asked})
    return scene.queue_scene_clip(
        app, app.video, _picture(tmp_path / "me.png"), _picture(tmp_path / "place.png"), request
    )


def test_with_a_setting_only_the_still_is_queued_and_it_carries_the_clip(app, tmp_path) -> None:
    job_id = _queue(app, tmp_path)

    [still] = app.jobs
    assert still.job_id == job_id and still.positive_prompt == scene.SCENE_INSTRUCTION
    assert [Path(p).name for p in still.input_image_paths] == ["me.png"]
    assert app.video.clips == [] and app.lined == []
    carried = thaw_json(still.extra_metadata[scene.SCENE_CLIP_KEY])
    assert carried["form"]["prompt"] == "walks" and "source_lineage" not in carried["form"]
    assert carried["window"] == WINDOW


def test_a_finished_still_queues_one_clip_lined_up_with_it(app, tmp_path) -> None:
    job_id = _queue(app, tmp_path)
    made = _picture(tmp_path / "made.png", "green")
    app.end(JobStatus.COMPLETED, made)
    app.end(JobStatus.COMPLETED, made)  # told twice: still one clip

    [clip] = app.video.clips
    assert clip["source_image_path"] == str(made)
    assert app.lined == [(str(made), WINDOW)]
    form = clip["form_data"]
    assert form["prepared_motion_source"] == {"schema": "lined up"}
    digest = hashlib.sha256(made.read_bytes()).hexdigest()
    assert form["source_lineage"] == {
        "source_job_id": job_id,
        "source_artifact_id": f"sha256:{digest}",
    }
    assert made.is_file() and "clip-1" in app.said[-1]


@pytest.mark.parametrize(
    ("status", "word"), [(JobStatus.FAILED, "failed"), (JobStatus.CANCELLED, "cancelled")]
)
def test_a_failed_or_cancelled_still_makes_no_clip_and_says_so(app, tmp_path, status, word) -> None:
    _queue(app, tmp_path)
    app.end(status)
    assert app.video.clips == [] and len(app.jobs) == 1
    assert [s.startswith("No clip was made:") and word in s for s in app.said] == [True]


def test_a_picture_job_without_a_setting_is_left_alone(app, tmp_path) -> None:
    plain = prepare_qwen_edit(app, _picture(tmp_path / "me.png"), "make it red").jobs[0]
    app.end(JobStatus.COMPLETED, tmp_path / "me.png", record=plain)
    assert app.video.clips == [] and app.said == []


def test_a_clip_that_cannot_run_is_refused_before_the_still(app, tmp_path) -> None:
    app.video.refuse = ValueError("The clip is too long.")
    with pytest.raises(ValueError, match="too long"):
        _queue(app, tmp_path)
    assert app.jobs == []


def test_a_clip_refused_after_the_still_says_why_and_keeps_the_still(app, tmp_path) -> None:
    _queue(app, tmp_path)
    made = _picture(tmp_path / "made.png")
    app.video.refuse = ValueError("The driving video is gone.")
    app.end(JobStatus.COMPLETED, made)
    assert "The driving video is gone." in app.said[-1] and "is kept" in app.said[-1]
    assert made.is_file()


def test_a_missing_setting_picture_queues_nothing(app, tmp_path) -> None:
    request = scene.scene_clip_request(FORM, window=WINDOW)
    with pytest.raises(scene.SceneClipError, match="setting picture was not found"):
        scene.queue_scene_clip(
            app, app.video, _picture(tmp_path / "me.png"), tmp_path / "no.png", request
        )
    assert app.jobs == []


def test_not_lining_up_is_kept_as_the_owners_choice(app, tmp_path) -> None:
    off = {OUTCOME_FIELD: {"outcome": OUTCOME_OFF}}
    _queue(app, tmp_path, form={**FORM, **off})
    app.end(JobStatus.COMPLETED, _picture(tmp_path / "made.png"))
    form = app.video.clips[0]["form_data"]
    assert app.lined == [] and form[OUTCOME_FIELD] == off[OUTCOME_FIELD]
    assert form["prepared_motion_source"] == {"schema": "plain"}


def test_the_whole_movement_is_planned_again_for_the_still(app, tmp_path) -> None:
    whole = {
        "driver_frames": 241, "start": 0.0, "convert": True, "cover": [480, 832],
        "join_blend_frames": 4, "use_cache": True, "engine": ["w", "1"],
    }  # fmt: skip
    _queue(app, tmp_path, whole=whole)
    made = _picture(tmp_path / "made.png")
    app.end(JobStatus.COMPLETED, made)
    [clip] = app.video.wholes
    assert clip["source_image_path"] == str(made) and clip["cover"] == (480, 832)
    assert clip["plan"] == (241, {"join_blend_frames": 4, "use_cache": True, "engine": ("w", "1")})
    assert app.video.checked == [] and app.lined == []


def test_a_clip_cut_off_by_closing_the_app_is_queued_at_the_next_start(app, tmp_path) -> None:
    job_id = _queue(app, tmp_path)
    app.threads_run = False  # the app closes before the clip's thread gets anywhere
    made = _picture(tmp_path / "made.png", "green")
    app.end(JobStatus.COMPLETED, made)
    assert app.video.clips == []

    after = _restarted(app)

    [clip] = after.video.clips
    assert clip["source_image_path"] == str(made)
    assert clip["form_data"]["source_lineage"]["source_job_id"] == job_id
    assert _restarted(after).video.clips == []  # once only


def test_a_start_with_nothing_waiting_queues_and_says_nothing(app, tmp_path) -> None:
    _queue(app, tmp_path)
    app.end(JobStatus.COMPLETED, _picture(tmp_path / "made.png"))
    after = _restarted(app)
    assert after.video.clips == [] and after.said == []


def test_a_refused_clip_is_tried_once_more_and_then_dropped(app, tmp_path) -> None:
    _queue(app, tmp_path)
    app.video.refuse = RuntimeError("The queue is closing.")
    app.end(JobStatus.COMPLETED, _picture(tmp_path / "made.png"))
    assert "once more" in app.said[-1]

    second = App(app.stored)
    second.kept, second.video.refuse = app.kept, app.video.refuse
    second.start()

    assert "queue is closing" in second.said[-1] and "once more" not in second.said[-1]
    assert _restarted(second).video.clips == []


def test_a_still_run_again_after_its_clip_makes_only_the_picture(app, tmp_path) -> None:
    _queue(app, tmp_path)
    made = _picture(tmp_path / "made.png")
    app.end(JobStatus.COMPLETED, made)
    again = _again(app.jobs[-1])

    app.end(JobStatus.COMPLETED, made, record=again)
    assert len(app.video.clips) == 1 and "Only the picture" in app.said[-1]
    app.end(JobStatus.COMPLETED, made, record=_again(again))  # a run of that run
    assert len(app.video.clips) == 1


@pytest.mark.parametrize("status", [JobStatus.FAILED, JobStatus.CANCELLED])
def test_a_still_that_never_made_its_clip_makes_it_when_run_again(app, tmp_path, status) -> None:
    _queue(app, tmp_path)
    app.end(status)
    again = _again(app.jobs[-1])

    app.end(JobStatus.COMPLETED, _picture(tmp_path / "made.png"), record=again)

    [clip] = app.video.clips
    assert clip["form_data"]["source_lineage"]["source_job_id"] == again.job_id
