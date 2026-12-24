"""MOTION-SCENE-1: a motion scene is one job whose every segment follows its own clip from the NEW picture.

No GPU, ComfyUI or FFmpeg: the catalog, the builder and admission run on temporary files.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.motion_scene_service import MotionSceneService, SceneDraft
from src.controller.video_workflow_controller import VideoWorkflowController
from src.video.motion_library.scenes import MotionSceneError, MotionSceneStore, ScenePart
from src.video.sequence_admission import verify_segment_drivers
from src.video.sequence_plan import ROOT_PARENT, SequencePlan
from src.video.storyboard_cut import CutFrame, CutManifest, CutRange
from src.video.storyboard_tree import StoryboardTreeError
from src.video.workflow_catalog_wan_animate2 import WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_DRIVE_ID
from tests.controller.test_pr_vid_story_380_submission import (
    RecordingService,
    _plan,
)
from tests.controller.test_pr_vid_story_380_submission import (
    service as storyboards,  # noqa: F401 - a fixture
)
from tests.video.test_vux9b_driven_segments import driver_file, prepared_record

WORDS = ("walks to the window", "turns around", "sits down")


class Jobs:
    def __init__(self) -> None:
        self.njrs: list[Any] = []
        self.history_store = None

    def submit_njrs(self, njrs: list[Any], _policy: Any) -> list[str]:
        self.njrs.append(list(njrs))
        return [str(njr.job_id) for njr in njrs]


class Library:
    def __init__(self, root: Path, clips: dict[str, Path]) -> None:
        self.root, self.clips = root, clips

    def find_by_sha(self, digest: str) -> Any:
        return SimpleNamespace(sha256=digest) if digest in self.clips else None

    def asset_path(self, asset: Any) -> Path:
        return self.clips[asset.sha256]


@pytest.fixture
def scene(tmp_path: Path) -> Any:
    """The service, three driver clips in a library, a saved scene and a new picture."""

    jobs = Jobs()
    video = VideoWorkflowController(
        app_controller=SimpleNamespace(job_service=None, output_dir=str(tmp_path / "output"))
    )
    clips: dict[str, Path] = {}
    parts = []
    for number, words in enumerate(WORDS):
        path = driver_file(tmp_path / f"part{number}.mp4", f"clip {number}".encode())
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        clips[digest] = path
        parts.append(ScenePart(sha256=digest, frames=81, fps=16.0, words=words))
    parts[1] = replace(parts[1], join_blend_frames=4)
    library = Library(tmp_path / "library", clips)
    cuts: list[tuple[str, float]] = []

    def prepare(form: Any, request: Any, _cancel: Any) -> Any:
        cuts.append((form["pose_video_path"], request["start"]))
        record = prepared_record(
            tmp_path,
            Path(form["pose_video_path"]),
            form["frame_count"],
            start=round(request["start"] * 24),
            workflow=(form["workflow_id"], form["workflow_version"]),
        )
        return SimpleNamespace(status="prepared", record=record)

    video._job_service = lambda: jobs  # type: ignore[method-assign]
    video.motion_library = lambda: library  # type: ignore[assignment,method-assign,return-value]
    video.prepare_motion_source = prepare  # type: ignore[assignment,method-assign]
    video.motion_alignment_support = lambda _form: SimpleNamespace(  # type: ignore[assignment,method-assign,return-value]
        supported=False, reason="no detector"
    )
    picture = tmp_path / "new.png"
    Image.new("RGB", (480, 832), (9, 8, 7)).save(picture)
    saved = MotionSceneStore(library.root).save("Walk", parts)
    return SimpleNamespace(
        service=MotionSceneService(video),
        video=video,
        jobs=jobs,
        library=library,
        saved=saved,
        picture=str(picture),
        paths=[str(path) for path in clips.values()],
        cuts=cuts,
    )


def _frozen(jobs: Jobs) -> SequencePlan:
    ((njr,),) = jobs.njrs
    return SequencePlan.from_dict(njr.workload.config["video_workflow"]["sequence_metadata"])


def test_a_saved_scene_is_one_job_with_its_own_driver_per_part(scene: Any) -> None:
    job_id = scene.service.submit_scene(
        scene.saved.scene_id, scene.picture, experimental_opt_in=True, seed="5"
    )

    ((njr,),) = scene.jobs.njrs
    assert job_id == njr.job_id
    frozen = _frozen(scene.jobs)
    assert [s.workflow_id for s in frozen.segments] == [
        WAN_ANIMATE2_DRIVE_ID,
        WAN_ANIMATE2_CONTINUE_ID,
        WAN_ANIMATE2_CONTINUE_ID,
    ]
    assert scene.cuts == [(path, 0.0) for path in scene.paths]
    assert [
        s.driver.prepared_motion_source["original"]["path"] for s in frozen.segments
    ] == scene.paths
    assert [(s.driver.window_start, s.driver.window_end) for s in frozen.segments] == [
        (0, 121),
        (120, 241),
        (240, 361),
    ]
    assert [s.prompt for s in frozen.segments] == list(WORDS)
    assert [s.overlap_frames for s in frozen.segments] == [0, 1, 1]
    assert [s.seam_blend_frames for s in frozen.segments] == [0, 4, 0]
    assert [s.seed for s in frozen.segments] == [5, 6, 7]
    # Every part re-reads segment 0's source, which is the new picture.
    stage = njr.workload.config["video_workflow"]
    assert Path(stage["source_preparation"]["original_source_path"]) == Path(scene.picture)
    assert list(njr.input_image_paths) == [stage["source_preparation"]["prepared_image_path"]]
    assert frozen.identity is None
    assert frozen.plan_origin["kind"] == "motion_scene"
    assert frozen.plan_origin["scene_id"] == scene.saved.scene_id
    verify_segment_drivers(frozen)


def test_the_screen_is_told_parts_seconds_and_time(scene: Any) -> None:
    plan = scene.service.plan(scene.saved.parts)

    assert plan.pictures == ("", "", "")
    assert plan.minutes == (21, 30)
    assert plan.summary() == "3 parts, 15.0 s of film, about 21 to 30 minutes."


def test_a_long_part_is_split_and_a_window_starts_inside_its_clip(scene: Any) -> None:
    first, second, _third = scene.saved.parts
    plan = scene.service.plan((replace(first, frames=161, start_frame=8), second))

    assert [(s.part, s.start) for s in plan.segments] == [(0, 0.5), (0, 5.5), (1, 0.0)]
    assert [s.frame_count for s in plan.whole.segments] == [121, 121, 121]
    assert plan.whole.total_frames == 361
    assert [s.blend_frames for s in plan.whole.segments] == [0, 0, 4]


def test_a_scene_too_long_for_one_job_says_how_many_parts_fit(scene: Any) -> None:
    part = scene.saved.parts[0]

    assert scene.service.plan((part,) * 8).parts == 8
    with pytest.raises(MotionSceneError, match="9 parts .* the first 8 fit"):
        scene.service.plan((part,) * 9)
    with pytest.raises(MotionSceneError, match="Part 2 holds 0.1 s"):
        scene.service.plan((part, replace(part, frames=2)))
    assert scene.service.max_lines() == 8


def test_refusals_queue_nothing(scene: Any, tmp_path: Path) -> None:
    def refused(match: str, picture: str = scene.picture, **choices: Any) -> None:
        with pytest.raises(MotionSceneError, match=match):
            scene.service.submit_scene(
                scene.saved.scene_id, picture, **{"experimental_opt_in": True, **choices}
            )

    refused("experimental", experimental_opt_in=False)
    refused("Choose a picture", picture=str(tmp_path / "gone.png"))
    refused("not possible yet", pictures=("", str(tmp_path / "side.png"), ""))
    Path(scene.paths[1]).write_bytes(b"another clip")
    refused("part 2 changed")
    Path(scene.paths[1]).unlink()
    refused("part 2 is missing")
    scene.library.clips.pop(scene.saved.parts[2].sha256)
    refused("part 3 is not in the Motion Library")
    assert scene.jobs.njrs == [] and scene.cuts == []


def test_make_scene_is_one_chained_job_of_word_made_clips(scene: Any) -> None:
    calls: list[Any] = []
    tree = SimpleNamespace(storyboard_id="s1", revision=3)
    boards = SimpleNamespace(
        create_from_image=lambda path, settings, title: calls.append((path, settings, title))
        or tree,
        submit=lambda request: request,
    )
    service = MotionSceneService(
        SimpleNamespace(_workflow_registry=scene.video._workflow_registry, storyboards=boards)
    )

    request = service.make_scene(
        "me.png", [WORDS[0], "  ", WORDS[1]], title="Walk", experimental_opt_in=True
    )
    assert (request.mode, request.parent_id, request.handoff_index) == (
        "sequential",
        ROOT_PARENT,
        None,
    )
    assert [row.prompt for row in request.rows] == list(WORDS[:2])
    assert all(row.motion is None for row in request.rows)
    assert calls[0][0] == "me.png" and len(calls) == 1
    for lines, consent, words in (
        (WORDS, False, "experimental"),
        (WORDS[:1], True, "two or more lines"),
        (WORDS * 3, True, "at most 8"),
    ):
        with pytest.raises(MotionSceneError, match=words):
            service.make_scene("me.png", lines, title="Walk", experimental_opt_in=consent)
    assert len(calls) == 1


def test_the_made_scene_reaches_the_queue_as_one_job(
    storyboards: RecordingService,  # noqa: F811
    scene: Any,
) -> None:
    service = MotionSceneService(
        SimpleNamespace(_workflow_registry=scene.video._workflow_registry, storyboards=storyboards)
    )
    service.make_scene(scene.picture, WORDS, title="Walk", experimental_opt_in=True)

    assert storyboards.job_service_calls == [1]
    frozen = _plan(storyboards.fake_job_service.njrs[0])
    assert [segment.prompt for segment in frozen.segments] == list(WORDS)
    assert all(segment.driver is None for segment in frozen.segments)


def _boards(
    paths: list[str], *, kind: str = "image", state: str = "completed", job_id: str = ""
) -> Any:
    """A finished row of three; with ``kind="clip"`` its first part is the clip the Storyboard starts from."""

    first = kind == "clip"
    names = [ROOT_PARENT, "t1", "t2"] if first else ["t0", "t1", "t2"]
    takes = tuple(
        SimpleNamespace(take_id=name, parent_id=before, prompt=words)
        for name, before, words in zip(names, [ROOT_PARENT, *names], WORDS, strict=False)
    )[first:]
    # The third take continued from frame 71 of the second one's clip.
    ranges = ((names[0], 0, 80, 0), ("t1", 81, 150, 1), ("t2", 151, 230, 1))
    cut = CutManifest(
        fps=16,
        width=480,
        height=832,
        frames=tuple(CutFrame(f"{n}.png", "a" * 64) for n in range(231)),
        ranges=tuple(CutRange(o, s, e, "native", t) for o, s, e, t in ranges),
        lead_in_frames=151 if first else 0,  # the last take was its own job
        job_id="j",
    )
    root_job = SimpleNamespace(
        result={"metadata": {"video_workflow_artifact": {"primary_path": paths[0]}}},
        _normalized_record=SimpleNamespace(
            stage_chain=(SimpleNamespace(stage_type="video_workflow", extra={"prompt": WORDS[0]}),)
        ),
    )

    def original(_tree: Any) -> Any:
        if first:
            raise StoryboardTreeError("no original picture")
        return SimpleNamespace(path="original.png")

    return SimpleNamespace(
        store=SimpleNamespace(
            load=lambda _id: SimpleNamespace(
                root=SimpleNamespace(kind=kind, job_id=job_id), takes=takes
            )
        ),
        project=lambda _tree: {
            name: SimpleNamespace(clip_path=path, state=state)
            for name, path in zip(names, paths, strict=True)
            if name != ROOT_PARENT
        },
        parent_cut=lambda _tree, _take: cut,
        job_repository=lambda: SimpleNamespace(get_job_model=lambda _id: root_job),
        original_picture=original,
    )


def _drafting(scene: Any, boards: Any, **video: Any) -> MotionSceneService:
    return MotionSceneService(
        SimpleNamespace(storyboards=boards, motion_library=scene.video.motion_library, **video),
        inspect=lambda _path: SimpleNamespace(
            facts=SimpleNamespace(reported_fps=16.0, frame_count=81)
        ),
    )


def test_a_finished_row_becomes_parts_as_far_as_the_cut_plays_them(scene: Any) -> None:
    draft = _drafting(scene, _boards(scene.paths)).draft_from_take("s1", "t2")

    assert [part.frames for part in draft.parts] == [81, 71, 81]
    assert [part.words for part in draft.parts] == list(WORDS)
    assert list(draft.clips.values()) == scene.paths
    assert draft.picture == "original.png"
    # "Put the person back in": the same submission from the original picture, without saving first.
    scene.service.submit(draft, scene.picture, experimental_opt_in=True)
    assert [s.frame_count for s in _frozen(scene.jobs).segments] == [121, 105, 121]


def test_a_row_that_continued_a_clip_keeps_that_clip_as_part_one(scene: Any) -> None:
    # What every Continue on the phone makes: the first clip is the Storyboard's root, each later one its own job.
    boards = _boards(scene.paths, kind="clip", job_id="first")
    draft = _drafting(scene, None).draft_from_take("s1", "t2", boards=boards)

    assert [part.frames for part in draft.parts] == [81, 71, 81]
    assert [part.words for part in draft.parts] == list(WORDS)
    assert list(draft.clips.values()) == scene.paths
    assert draft.picture == ""  # keeping the movement does not need the old picture


def test_a_scene_saved_twice_under_one_id_is_kept_once(scene: Any) -> None:
    clips = {part.sha256: "" for part in scene.saved.parts}
    draft = SceneDraft(scene.saved.parts, clips, "")
    first = scene.service.save_draft("Phone", draft, scene_id="f" * 32)

    assert scene.service.save_draft("Phone", draft, scene_id="f" * 32) == first
    assert [item.name for item in scene.service.scenes()] == ["Walk", "Phone"]


def test_a_row_that_cannot_be_kept_says_why(scene: Any) -> None:
    for boards, words in (
        (_boards(scene.paths, kind="clip"), "a clip StableNew did not make"),
        (_boards(scene.paths, state="running"), "not finished"),
        (_boards(["", *scene.paths[1:]]), "clip of part 1 is missing"),
    ):
        with pytest.raises(MotionSceneError, match=words):
            _drafting(scene, boards).draft_from_take("s1", "t2")


def test_saving_copies_only_the_clips_the_library_lacks(scene: Any) -> None:
    missing = scene.saved.parts[1].sha256
    path = scene.library.clips.pop(missing)
    copied: list[tuple[str, str]] = []

    def keep(source: str, *, mode: str) -> Any:
        copied.append((source, mode))
        scene.library.clips[missing] = Path(source)
        return SimpleNamespace(ok=True, reason="")

    service = _drafting(scene, None, import_motion_video=keep)
    draft = SceneDraft(
        scene.saved.parts,
        {part.sha256: where for part, where in zip(scene.saved.parts, scene.paths, strict=True)},
        "",
    )
    saved = service.save_draft("Again", draft)

    assert copied == [(str(path), "managed")]
    assert path.is_file()
    assert [item.name for item in service.scenes()] == ["Walk", "Again"]
    assert saved.parts == scene.saved.parts
