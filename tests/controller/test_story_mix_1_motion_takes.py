"""STORY-MIX-1: a Continue whose rows are prompt-driven or motion-driven, from the request to the graphs it sends.

The submission service runs over the real NJR builder, registry and storyboard store. Preparing a driving window (FFmpeg)
and RIFE are faked; the runner tests send the one NJR through the real ``PipelineRunner.run_njr`` with a fake Comfy that
compiles every request with the real ``WorkflowCompiler``, so they assert the graph that would be queued. No GPU.
"""

from __future__ import annotations

import functools
from dataclasses import replace
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.continue_clip import branch_take, branch_view, inspect_continuation
from src.controller.storyboard_submission_service import ContinueRequest, ContinueRow
from src.pipeline import video_sequence_executor
from src.pipeline.njr_core_v26 import thaw_json
from src.queue.job_model import JobStatus
from src.video import join_camera_step, storyboard_mix, storyboard_root
from src.video.join_camera import Movement
from src.video.licence_attestation import workflow_ids_of
from src.video.sequence_assembly import convert_segment_frame_rate
from src.video.sequence_ledger import sha256_of
from src.video.sequence_plan import ROOT_PARENT, SequencePlan
from src.video.storyboard_cut import read_cut_manifest
from src.video.storyboard_motion import (
    DEFAULT_MOTION_CONTROLS,
    PROMPT_ENGINE_FOR_DRIVEN_ROOT,
    MotionTake,
    prepare_driver_window,
)
from src.video.storyboard_original import OriginalPictureError
from src.video.storyboard_tree import StoryboardTree, StoryboardTreeError
from src.video.workflow_catalog_wan_a14b import WAN_A14B_ID
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_CONTINUE_ID,
    WAN_ANIMATE2_CONTINUE_VERSION,
)
from tests.controller.test_pr_vid_story_380_submission import (
    RecordingJobService,
    RecordingRepository,
    RecordingService,
)
from tests.helpers.storyboard_380 import (
    A14B_SIZE,
    ANIMATE2_DRIVE_ID,
    REG,
    FakeDecoder,
    builder,
    finish_take,
    frames_out_job,
    png,
)
from tests.pipeline import test_pr_vid_seq_330_runner
from tests.pipeline.test_pr_vid_seq_330_runner import _runner, needs_ffmpeg
from tests.video.test_lim_seq_helper_loras import CompilingComfy
from tests.video.test_vux9b_driven_segments import driver_file, prepared_record
from tests.video.test_vux9c_frame_rate_join import _fake_rife

MOTION = (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION)
HELPERS = ({"helper": "dr34ml4y-i2v-v2", "high": 0.6, "low": 0.4},)


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RecordingService:
    """The real service over fakes; ``service.prepared`` records each driving window asked for."""

    repository = RecordingRepository()
    job_service = RecordingJobService(repository)
    draws = count(500)
    built = RecordingService(
        njr_builder=builder(tmp_path),
        workflow_registry=REG,
        job_service=lambda: job_service,
        repository=lambda: repository,
        output_root=lambda: str(tmp_path),
        draw_seed=lambda: next(draws),
        store=_store(tmp_path),
    )
    built.fake_repository = repository
    built.fake_job_service = job_service
    built.prepared = []

    def prepare(spec: Any, form: Any, request: Any, root: Any, cancel: Any = None) -> Any:
        built.prepared.append((dict(form), dict(request)))
        record = prepared_record(
            tmp_path,
            Path(form["pose_video_path"]),
            int(form["frame_count"]),
            start=round(float(request["start"]) * 24),
            workflow=(spec.workflow_id, spec.workflow_version),
        )
        return SimpleNamespace(prepared=True, record=record, message="")

    monkeypatch.setattr(
        storyboard_mix,
        "prepare_driver_window",
        functools.partial(prepare_driver_window, prepare=prepare),
    )
    return built


def _store(tmp_path: Path) -> Any:
    from src.video.storyboard_tree_store import StoryboardTreeStore

    return StoryboardTreeStore(tmp_path / "trees")


@pytest.fixture
def clip_tree(service: RecordingService, tmp_path: Path) -> StoryboardTree:
    """A Storyboard whose root is an 81-frame, 16 fps, 832x480 clip made from ``sources/source.png``."""

    repo, job_id, _frames = frames_out_job(tmp_path, count=81)
    service.fake_repository.merge(repo)
    return service.create_from_clip(job_id, "Scene")


def _motion(tmp_path: Path, **choices: Any) -> MotionTake:
    return MotionTake.for_clip(driver_file(tmp_path / "library" / "walk.mp4"), **choices)


def _words(text: str = "the person turns", **kw: Any) -> ContinueRow:
    return ContinueRow(prompt=text, negative_prompt=kw.pop("negative", ""), seed="", **kw)


def _drives(tmp_path: Path, text: str = "the person walks", **choices: Any) -> ContinueRow:
    return _words(text, motion=_motion(tmp_path, **choices))


def _ask(tree: StoryboardTree, *rows: ContinueRow, **changes: Any) -> ContinueRequest:
    values: dict[str, Any] = {
        "storyboard_id": tree.storyboard_id,
        "expected_revision": tree.revision,
        "parent_id": ROOT_PARENT,
        "handoff_index": 77,
        "mode": "sequential" if len(rows) > 1 else "parallel",
        "rows": rows,
        "experimental_opt_in": True,
        "smooth": False,
        **changes,
    }
    return ContinueRequest(**values)


def _stage(njr: Any) -> dict[str, Any]:
    return dict(thaw_json(njr.stage_chain[0].extra))


def _plan(njr: Any) -> SequencePlan:
    return SequencePlan.from_dict(_stage(njr)["sequence_metadata"])


# ------------------------------------------------------------------------------------------ one motion take


def test_a_motion_take_follows_its_clip_from_the_hand_off_frame_and_reads_the_original(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    row = _drives(tmp_path, start=1.5)
    result = service.submit(_ask(clip_tree, row))

    (njr,) = service.fake_job_service.njrs
    plan, stage = _plan(njr), _stage(njr)
    assert service.job_service_calls == [1]  # one submit_njrs call, as ever
    (segment,) = plan.segments
    assert (segment.workflow_id, segment.workflow_version) == MOTION
    assert (stage["workflow_id"], stage["workflow_version"]) == MOTION
    assert (segment.frame_count, plan.segment_fps(segment), plan.fps) == (121, 24, 16)
    assert segment.overlap_frames == 1  # the first frame is the hand-off frame, so it is dropped
    # It starts from the hand-off frame, not from the original picture.
    handoff = read_cut_manifest(clip_tree.root.manifest_path).frames[77]
    assert plan.storyboard is not None and plan.storyboard.lead_in is not None
    assert plan.source == {"path": handoff.path, "sha256": handoff.sha256}
    # The identity picture is the one the root clip was made from, pinned by SHA-256.
    original = tmp_path / "sources" / "source.png"
    assert plan.identity is not None
    assert Path(plan.identity["original_path"]) == original
    assert plan.identity["original_sha256"] == sha256_of(original)
    assert plan.identity["sha256"] == sha256_of(Path(plan.identity["path"]))
    assert plan.identity["sha256"] != handoff.sha256
    # The window is cut at the engine's rate, from the second asked for, and the tested settings are recorded.
    ((form, asked),) = service.prepared
    assert form["frame_count"] == 121 and asked["start"] == 1.5 and asked["unit"] == "seconds"
    assert segment.driver is not None
    assert {k: segment.driver.controls[k] for k in DEFAULT_MOTION_CONTROLS} == dict(
        DEFAULT_MOTION_CONTROLS
    )
    # The take records the kind, the clip, the window and the engine.
    (take,) = result.tree.takes
    assert take.motion == row.motion and take.motion is not None
    assert (take.motion.start, take.motion.end) == (1.5, round(1.5 + 121 / 24, 6))
    assert take.attempts == result.job_ids


def test_the_preview_counts_the_take_on_the_cut_and_says_what_it_does(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    asked = _ask(clip_tree, _drives(tmp_path), experimental_opt_in=False, helper_loras=HELPERS)
    seen = service.preview(asked)

    assert (seen.workflow_id, seen.workflow_version) == MOTION
    assert seen.fps == 16 and seen.total_cut_frames == 78 + 81 - 1  # 121 at 24 fps is 81 at 16
    text = " ".join(seen.notes)
    assert "needs your opt-in" in text
    assert "Shot 1 follows a driving clip, so the helper LoRAs are left out there." in text
    assert "121 frames at 24 fps and joins the 16 fps clip as 81" in text
    assert service.prepared == [] and service.fake_job_service.njrs == []
    assert service.opt_in_needed(asked)
    assert not service.opt_in_needed(_ask(clip_tree, _words()))
    assert service.preview(_ask(clip_tree, _words())).notes == ()


def test_parallel_rows_of_both_kinds_are_one_batch_of_jobs(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    rows = (_words("turns"), _drives(tmp_path), _words("sits"))
    asked = _ask(clip_tree, *rows, mode="parallel")
    assert service.preview(asked).jobs == 3
    service.submit(asked)

    assert service.job_service_calls == [3]
    engines = [_plan(njr).segments[0].workflow_id for njr in service.fake_job_service.njrs]
    assert engines == [WAN_A14B_ID, MOTION[0], WAN_A14B_ID]
    # A prompt take beside a motion take is the job it would have been alone.
    prompt_plan = _plan(service.fake_job_service.njrs[0])
    assert prompt_plan.identity is None and prompt_plan.segments[0].driver is None
    assert prompt_plan.segments[0].fps is None


# ------------------------------------------------------------------------------------------ chains that mix kinds


@pytest.mark.parametrize("order", ["words_first", "motion_first", "alternating"])
def test_a_chain_mixes_kinds_in_any_order_in_one_job(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path, order: str
) -> None:
    words, drives = _words(negative="grain"), _drives(tmp_path)
    rows = {
        "words_first": (words, drives),
        "motion_first": (drives, words),
        "alternating": (drives, words, drives),
    }[order]
    asked = _ask(clip_tree, *rows, helper_loras=HELPERS)
    seen = service.preview(asked)
    result = service.submit(asked)

    (njr,) = service.fake_job_service.njrs
    plan = _plan(njr)
    assert service.job_service_calls == [1] and len(plan.segments) == len(rows)
    for row, segment in zip(rows, plan.segments, strict=True):
        driven = row.motion is not None
        assert segment.workflow_id == (MOTION[0] if driven else WAN_A14B_ID)
        assert segment.prompt == row.prompt
        assert (segment.driver is not None) == driven
        assert (segment.helper_loras is None) == driven  # helpers go to the prompt shots only
        assert segment.camera_join == driven  # only a motion shot stops a moving camera
        assert segment.frame_count == (121 if driven else 81)
        assert plan.output_frame_count(segment) == 81
        if not driven:
            assert segment.negative_prompt == "grain"
        else:
            assert "grain" not in segment.negative_prompt  # never another shot's
    assert plan.identity is not None
    assert seen.total_cut_frames == 78 + 80 * len(rows)
    assert [take.motion is not None for take in result.tree.takes] == [
        row.motion is not None for row in rows
    ]
    # The licence record covers every engine the job runs.
    assert set(workflow_ids_of(njr)) >= {WAN_A14B_ID, MOTION[0]}


def test_an_experimental_engine_is_refused_without_the_opt_in_in_either_place(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    for rows in ((_drives(tmp_path),), (_words(), _drives(tmp_path))):
        tree = service.store.load(clip_tree.storyboard_id)
        with pytest.raises(ValueError, match="(?i)experimental"):
            service.submit(_ask(tree, *rows, experimental_opt_in=False))
    assert service.fake_job_service.njrs == []


# ------------------------------------------------------------------------------------------ refusals


def _refused(
    service: RecordingService, asked: ContinueRequest, match: str, *, saved: bool = False
) -> None:
    """Both the preview and the submit refuse, in the same words, and nothing is written or queued."""

    before = service.store.load(asked.storyboard_id)
    with pytest.raises(StoryboardTreeError, match=match):
        service.preview(asked)
    with pytest.raises(StoryboardTreeError, match=match):
        service.submit(asked)
    assert service.store.load(asked.storyboard_id) == before
    assert service.fake_job_service.njrs == []


def test_a_changed_or_missing_driving_clip_is_refused_by_name(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    row = _drives(tmp_path)
    assert row.motion is not None
    clip = Path(row.motion.driver_path)
    clip.write_bytes(b"another clip")
    _refused(service, _ask(clip_tree, row), r"changed since it was chosen: .*walk\.mp4")
    clip.unlink()
    _refused(service, _ask(clip_tree, row), r"The driving clip is missing: .*walk\.mp4")
    unnamed = _words(motion=replace(row.motion, driver_path=""))
    _refused(
        service,
        _ask(clip_tree, _words(), unnamed),
        "Shot 2 follows a driving clip, and none was chosen",
    )


def test_a_length_off_the_grid_names_the_two_nearest(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    _refused(
        service,
        _ask(clip_tree, _drives(tmp_path, frame_count=117)),
        "117 frames at 24 fps do not land on a 16 fps cut. "
        "The nearest lengths that do are 109 and 121",
    )


def test_a_control_outside_its_limits_is_refused(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    row = _drives(tmp_path, operator_controls={**DEFAULT_MOTION_CONTROLS, "pose_strength": 99})
    _refused(service, _ask(clip_tree, row), "(?i)pose")


def test_a_missing_original_picture_is_refused_and_the_hand_off_frame_never_stands_in(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    root_job = service.fake_repository.jobs[clip_tree.root.job_id]._normalized_record
    assert root_job is not None
    (tmp_path / "sources" / "source.png").unlink()
    seen = service.preview(_ask(clip_tree, _drives(tmp_path)))
    assert any("the copy its job kept is used" in note for note in seen.notes)
    for kept in {Path(path) for path in root_job.input_image_paths}:
        kept.unlink()
    _refused(service, _ask(clip_tree, _drives(tmp_path)), "The original picture is missing")
    with pytest.raises(StoryboardTreeError) as caught:
        service.original_picture(clip_tree)
    assert isinstance(caught.value.__cause__, OriginalPictureError)
    service.preview(_ask(clip_tree, _words()))  # a prompt-driven take never needs it


def test_a_still_picture_cannot_be_followed_first_but_a_chain_can_follow_from_its_second_shot(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    still = service.create_from_image(
        str(png(tmp_path / "sources" / "still.png", color=(9, 9, 200))),
        clip_tree.root.to_dict()["settings"],
        "Still",
    )
    sentence = "cannot be the first one after a still picture"
    drives = _drives(tmp_path)
    _refused(service, _ask(still, drives, handoff_index=None), sentence)
    _refused(service, _ask(still, drives, _words(), handoff_index=None), sentence)
    _refused(service, _ask(still, _words(), drives, mode="parallel", handoff_index=None), sentence)

    service.submit(_ask(still, _words(), drives, handoff_index=None))
    plan = _plan(service.fake_job_service.njrs[-1])
    assert plan.storyboard is not None and plan.storyboard.lead_in is None
    assert plan.identity is not None
    assert Path(plan.identity["original_path"]).name == "still.png"


def test_a_size_the_engine_does_not_make_is_refused(
    service: RecordingService, tmp_path: Path
) -> None:
    form = {
        "workflow_id": PROMPT_ENGINE_FOR_DRIVEN_ROOT[0],
        "workflow_version": PROMPT_ENGINE_FOR_DRIVEN_ROOT[1],
        "prompt": "waves",
    }
    square = service.create_from_image(
        str(png(tmp_path / "sources" / "square.png", (624, 624))), form, "Square"
    )
    _refused(
        service,
        _ask(square, _words(), _drives(tmp_path), handoff_index=None),
        "A motion-driven take is made at 480x832 or 832x480, and this Storyboard is 624x624",
    )


# ------------------------------------------------------------------------------------------ driven roots


@pytest.fixture
def driven_tree(
    service: RecordingService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> StoryboardTree:
    """A Storyboard whose root clip followed a driving video: 25 frames at 24 fps."""

    pose = driver_file(tmp_path / "library" / "dance.mp4")
    form = {
        "workflow_id": ANIMATE2_DRIVE_ID,
        "workflow_version": "1.4.0",
        "prompt": "the person dances",
        "frame_count": 25,
        "pose_video_path": str(pose),
        "experimental_opt_in": True,
    }
    repo, job_id, _frames = frames_out_job(tmp_path, count=25, form=form, fps=24)
    # This engine keeps only its video, so the root's frames are decoded from it.
    monkeypatch.setattr(storyboard_root, "decode_clip_to_frames", FakeDecoder(25, A14B_SIZE))
    service.fake_repository.merge(repo)
    return service.create_from_clip(job_id, "Dance")


def test_a_driven_clip_is_a_root_whose_prompt_takes_run_the_prompt_engine(
    service: RecordingService, driven_tree: StoryboardTree, tmp_path: Path
) -> None:
    assert int(driven_tree.root.fps) == 24
    service.submit(_ask(driven_tree, _words(), handoff_index=24, experimental_opt_in=False))
    plan = _plan(service.fake_job_service.njrs[-1])
    (segment,) = plan.segments
    assert (segment.workflow_id, segment.workflow_version) == PROMPT_ENGINE_FOR_DRIVEN_ROOT
    assert segment.driver is None and plan.identity is None
    assert (plan.fps, plan.segment_fps(segment)) == (24, 16)
    assert plan.output_frame_count(segment) == (segment.frame_count - 1) * 24 // 16 + 1


def test_a_motion_take_of_a_driven_root_needs_its_own_clip_and_is_not_converted(
    service: RecordingService, driven_tree: StoryboardTree, tmp_path: Path
) -> None:
    service.submit(_ask(driven_tree, _drives(tmp_path), handoff_index=24))
    plan = _plan(service.fake_job_service.njrs[-1])
    (segment,) = plan.segments
    assert plan.fps == 24 and segment.fps is None and plan.output_frame_count(segment) == 121
    assert segment.driver is not None
    assert service.prepared[-1][0]["pose_video_path"].endswith("walk.mp4")


# ------------------------------------------------------------------------------------------ replay, continue, branch


@pytest.fixture
def moving_camera(monkeypatch: pytest.MonkeyPatch) -> None:
    """The camera pans before every join and stands still after it (made up), and a moved frame is the negative."""

    read = {"tilt": 0.0, "zoom": 0.0, "roll": 0.0, "fitted": 1.0, "agreement": 1.0, "spread": 0.0}
    before, after = (
        Movement(pan=pan, width=A14B_SIZE[0], height=A14B_SIZE[1], **read) for pan in (60.0, 0.0)
    )
    monkeypatch.setattr(join_camera_step, "measure_join", lambda *_args: (before, after))
    monkeypatch.setattr(
        join_camera_step,
        "apply_treatment",
        lambda frames, _plan: [frames[0], *(255 - frame for frame in frames[1:])],
    )


@pytest.fixture
def finished_motion_take(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path, rife: Any
) -> tuple[StoryboardTree, str]:
    """A completed motion take: its cut manifest lists the converted frames, at the Storyboard's rate."""

    result = service.submit(_ask(clip_tree, _drives(tmp_path, frame_count=25)))
    outcome, _backend = _run(service.fake_job_service.njrs[-1], tmp_path)
    job = service.fake_repository.jobs[result.job_ids[0]]
    job.result, job.status = outcome.to_dict(), JobStatus.COMPLETED
    return result.tree, result.job_ids[0]


def _landscape(path: Path, shade: int) -> Path:
    return png(path, A14B_SIZE, (shade % 256, (shade * 5) % 256, 60))


@pytest.fixture
def rife(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        video_sequence_executor,
        "convert_segment_frame_rate",
        functools.partial(
            convert_segment_frame_rate,
            interpolate_frames=_fake_rife(calls),
            find_rife=lambda _path: "rife-ncnn-vulkan.exe",
        ),
    )
    monkeypatch.setattr(
        video_sequence_executor, "decode_clip_to_frames", FakeDecoder(25, A14B_SIZE)
    )
    monkeypatch.setattr(test_pr_vid_seq_330_runner, "_png", _landscape)
    return calls


class _Comfy(CompilingComfy):
    """As the real engines leave them: a prompt-driven shot's own frames, and only the video of a motion-driven one."""

    def execute(self, pipeline: Any, request: Any) -> Any:
        self.frames_out = request.workflow_id != MOTION[0]
        return super().execute(pipeline, request)


def _run(njr: Any, tmp_path: Path) -> tuple[Any, _Comfy]:
    backend = _Comfy()
    result = _runner(tmp_path, backend).run_njr(njr, cancel_token=None)
    assert result.success is True, result.error
    return result, backend


def _graph_images(graph: dict[str, Any]) -> set[str]:
    return {
        str(node["inputs"]["image"])
        for node in graph.values()
        if node.get("class_type") == "LoadImage"
    }


@needs_ffmpeg
@pytest.mark.parametrize("motion_first", [True, False])
def test_the_runner_sends_the_original_picture_to_each_motion_shot(
    service: RecordingService,
    clip_tree: StoryboardTree,
    tmp_path: Path,
    rife: list[dict[str, Any]],
    motion_first: bool,
) -> None:
    drives = _drives(tmp_path, frame_count=25)
    rows = (drives, _words()) if motion_first else (_words(), drives)
    service.submit(_ask(clip_tree, *rows, frame_count=17, helper_loras=HELPERS))
    (njr,) = service.fake_job_service.njrs
    plan = _plan(njr)

    result, backend = _run(njr, tmp_path)

    assert plan.identity is not None
    at = 0 if motion_first else 1
    identity = plan.identity["path"]
    assert identity in _graph_images(backend.payloads[at])
    assert identity not in _graph_images(backend.payloads[1 - at])
    assert not backend.stage_helpers[at] and backend.stage_helpers[1 - at]
    # Both shots start on an exact carried frame: the hand-off frame, then the shot before's last frame.
    assert backend.requests[0]["input_sha"] == plan.source["sha256"]
    ledger_cut = result.metadata["sequence_artifact"]["cut_manifest"]
    cut = read_cut_manifest(ledger_cut["path"], expected_sha256=ledger_cut["sha256"])
    assert cut.fps == 16 and len(cut.frames) == 78 + 16 + 16
    assert cut.frames[77].sha256 == plan.source["sha256"]  # the hand-off frame, once
    assert {Path(frame.path).exists() for frame in cut.frames} == {True}
    assert [call["source_fps"] for call in rife] == [
        24
    ]  # converted once, for the manifest and the movie


@needs_ffmpeg
def test_the_next_take_starts_from_a_converted_frame_and_still_finds_the_original(
    service: RecordingService,
    moving_camera: None,
    finished_motion_take: tuple[StoryboardTree, str],
    tmp_path: Path,
) -> None:
    tree, job_id = finished_motion_take
    (take,) = tree.takes
    parent = service.parent_cut(tree, take.take_id)
    assert take.attempts == (job_id,) and parent is not None
    assert (
        parent.fps == 16 and len(parent.frames) == 78 + 16
    )  # 25 at 24 fps, less the hand-off frame
    # What a take continues is what was shown: the frames with the camera carried on, not the engine's own.
    with Image.open(parent.frames[-1].path) as shown:
        assert shown.convert("RGB").getpixel((0, 0)) == (255 - 25, 255 - 30, 255 - 60)

    service.submit(
        _ask(tree, _drives(tmp_path), parent_id=take.take_id, handoff_index=90)
    )  # an in-between frame
    plan = _plan(service.fake_job_service.njrs[-1])
    assert plan.source["sha256"] == parent.frames[90].sha256
    assert plan.identity is not None
    assert Path(plan.identity["original_path"]).name == "source.png"


def test_branching_a_motion_take_keeps_its_driving_clip(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    row = _drives(tmp_path)
    result = service.submit(_ask(clip_tree, row))
    job_id = result.job_ids[0]
    finish_take(service.fake_repository, tmp_path, job_id)

    clip = inspect_continuation(service, job_id)
    view = branch_view(service, clip, result.tree.takes[0])
    assert view.workflow_id == MOTION[0] and view.experimental and view.motion == row.motion
    branched = branch_take(service, clip, experimental_opt_in=True)
    take = branched.tree.takes[-1]
    assert take.motion == row.motion and take.parent_id == ROOT_PARENT
    assert _plan(service.fake_job_service.njrs[-1]).segments[0].driver is not None


def test_a_replay_of_a_motion_take_keeps_its_driving_clip(
    service: RecordingService, clip_tree: StoryboardTree, tmp_path: Path
) -> None:
    row = _drives(tmp_path)
    result = service.submit(_ask(clip_tree, row))
    job_id = result.job_ids[0]
    service.fake_repository.jobs[job_id].status = JobStatus.COMPLETED
    service.fake_repository.add_replay_of(job_id)

    tree = service.reconcile(result.tree.storyboard_id)
    copies = [take for take in tree.takes if take.replay_of is not None]
    assert len(copies) == 1 and copies[0].motion == row.motion
