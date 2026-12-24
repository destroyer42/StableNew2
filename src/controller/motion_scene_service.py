"""Make, save and run motion scenes (MOTION-SCENE-1): the one Tk-free surface the PC and the phone call.

It adds no path of its own. A scene is made by the Storyboard's submission service as one chained job; its parts run
through the whole-driver builder with a driver clip per segment, and end in one ``JobService.submit_njrs`` call. Every
method may hash, probe or cut video files, so call it off the UI thread. A refusal queues nothing and says why.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from src.controller.submission_policy_v26 import SubmissionPolicy
from src.controller.whole_driver_clip import (
    build_whole_driver_njr,
    prepare_driver_windows_lined_up,
    workflows_for,
)
from src.video.driver_intent import working_cover
from src.video.driving_video_inspection import inspect_driving_video
from src.video.follow_clip import source_orientation
from src.video.motion_intent import length_policy
from src.video.motion_library.models import LOCATOR_MANAGED
from src.video.motion_library.scenes import (
    MotionScene,
    MotionSceneError,
    MotionSceneStore,
    ScenePart,
)
from src.video.motion_scene_plan import MotionScenePlan, plan_motion_scene
from src.video.motion_source_preparation import sha256_file
from src.video.sequence_plan import ROOT_PARENT, STAGE_VIDEO_WORKFLOW
from src.video.storyboard_motion import DEFAULT_MOTION_CONTROLS, PROMPT_ENGINE_FOR_DRIVEN_ROOT
from src.video.storyboard_requests import ContinueRequest, ContinueResult, ContinueRow
from src.video.storyboard_tree import StoryboardTreeError
from src.video.video_workflow_intent import EXPERIMENTAL_OPT_IN_FIELD
from src.video.whole_driver_plan import SegmentClip
from src.video.workflow_catalog_wan_animate2 import WAN_ANIMATE2_DRIVE_ID
from src.video.workflow_controls import OPERATOR_CONTROLS_KEY
from src.video.workflow_frame_count import frame_count_policy
from src.video.workflow_registry import latest_spec_per_workflow

PLAN_ORIGIN_KIND: Final = "motion_scene"
CLIP_NAME: Final = "motion_scene"
CONSENT_NEEDED: Final = (
    "Motion scenes are experimental. Tick the box to allow this job. Nothing was queued."
)


@dataclass(frozen=True, slots=True)
class SceneDraft:
    """A finished row that is not saved yet: its parts, where their clips are, and the picture it was made from."""

    parts: tuple[ScenePart, ...]
    clips: Mapping[str, str]
    picture: str


@dataclass(frozen=True, slots=True)
class PreparedScene:
    """A scene ready to become one job: its plan and form, and every part's cut and lined-up driver window."""

    plan: MotionScenePlan
    form: Mapping[str, Any]
    clips: Mapping[int, SegmentClip]
    prepared: Mapping[int, Mapping[str, Any] | None]
    origin: Mapping[str, Any]
    #: What the lining up fell back to (empty when every part was lined up).
    fallback: Mapping[str, Any]

    def job_inputs(self) -> dict[str, Any]:
        """The keywords ``build_whole_driver_njr`` and the phone's ``build_phone_sequence`` share."""

        return {
            "driver_path": self.clips[0].path,
            "prepared": self.prepared,
            "clip_name": CLIP_NAME,
            "clips": self.clips,
            "origin": self.origin,
        }


class MotionSceneService:
    def __init__(self, video: Any, *, inspect: Callable[..., Any] = inspect_driving_video) -> None:
        #: The ``VideoWorkflowController``.
        self._video = video
        self._inspect = inspect

    # ------------------------------------------------------------------------------------------ make

    def max_lines(self) -> int:
        """How many word-made clips still fit one pass that puts the person back."""

        spec = self._word_spec()
        policy = frame_count_policy(spec)
        assert policy is not None  # the catalog declares it
        part = ScenePart(sha256="0" * 64, frames=int(policy["default"]), fps=float(policy["fps"]))
        count = 2
        while True:
            try:
                self.plan((part,) * (count + 1))
            except MotionSceneError:
                return count
            count += 1

    def make_scene(
        self, picture: str, lines: Sequence[str], *, title: str, experimental_opt_in: bool
    ) -> ContinueResult:
        """A new Storyboard from ``picture`` and one chained job with a word-made clip per line."""

        words = [line.strip() for line in lines if line.strip()]
        if not experimental_opt_in:
            raise MotionSceneError(CONSENT_NEEDED)
        if len(words) < 2:
            raise MotionSceneError("Write two or more lines of motion words, one for each clip.")
        most = self.max_lines()
        if len(words) > most:
            raise MotionSceneError(
                f"A scene of {len(words)} clips is too long for one job later: at most {most} fit. Nothing was queued."
            )
        workflow_id, version = PROMPT_ENGINE_FOR_DRIVEN_ROOT
        boards = self._video.storyboards
        tree = boards.create_from_image(
            picture, {"workflow_id": workflow_id, "workflow_version": version}, title
        )
        result: ContinueResult = boards.submit(
            ContinueRequest(
                storyboard_id=tree.storyboard_id,
                expected_revision=tree.revision,
                parent_id=ROOT_PARENT,
                handoff_index=None,
                mode="sequential",
                rows=tuple(ContinueRow(prompt=line, negative_prompt="", seed="") for line in words),
                experimental_opt_in=True,
            )
        )
        return result

    # ------------------------------------------------------------------------------------------ keep

    def draft_from_take(
        self, storyboard_id: str, take_id: str, *, boards: Any = None
    ) -> SceneDraft:
        """The row that ends at ``take_id``: each take's own clip, as far as the finished cut plays it.

        A Storyboard that starts from a StableNew clip (every Continue on the phone makes one) counts that clip as the
        row's first part. ``boards`` is the Storyboard service to read when it is not the tab's own.
        """

        boards = self._video.storyboards if boards is None else boards
        tree = boards.store.load(storyboard_id)
        from_clip = tree.root.kind == "clip"
        if from_clip and not tree.root.job_id:
            raise MotionSceneError(
                "This Storyboard starts from a clip StableNew did not make. Pick its clips from the Motion Library "
                "instead."
            )
        takes = {take.take_id: take for take in tree.takes}
        row: list[Any] = []
        at = take_id
        while at != ROOT_PARENT:
            if at not in takes:
                raise MotionSceneError("Pick a finished take first.")
            row.append(takes[at])
            at = takes[at].parent_id
        row.reverse()
        views = boards.project(tree)
        cut = boards.parent_cut(tree, take_id)
        if cut is None or views[take_id].state != "completed":
            raise MotionSceneError("This take is not finished yet.")
        owned: dict[str, int] = {}
        for item in cut.ranges:  # with the frames an earlier job of the row made (the lead-in)
            owned[item.owner] = owned.get(item.owner, 0) + item.end - item.start + 1 + item.trimmed
        found = [(take.take_id, views[take.take_id].clip_path, take.prompt) for take in row]
        if from_clip:
            found.insert(0, (ROOT_PARENT, *_root_clip(boards.job_repository(), tree.root.job_id)))
        parts: list[ScenePart] = []
        clips: dict[str, str] = {}
        for number, (owner, path, words) in enumerate(found, start=1):
            if not path or not Path(path).is_file() or owner not in owned:
                raise MotionSceneError(f"The clip of part {number} is missing.")
            fps, frames = self._measure(path, number)
            played = int((owned[owner] - 1) * fps / cut.fps + 1e-6) + 1
            digest = sha256_file(Path(path))
            clips[digest] = str(path)
            parts.append(ScenePart(sha256=digest, frames=min(frames, played), fps=fps, words=words))
        try:
            picture = str(boards.original_picture(tree).path)
        except StoryboardTreeError:
            if not from_clip:
                raise
            picture = ""  # the movement can still be kept; running it asks for a picture
        return SceneDraft(tuple(parts), clips, picture)

    def save_draft(self, name: str, draft: SceneDraft, *, scene_id: str = "") -> MotionScene:
        """Save ``draft``; each driver clip is copied into the Motion Library unless it is there already.

        A caller that may ask twice names the scene's id, so the second call answers the scene the first one saved.
        """

        store = self._scenes()
        if not name.strip():
            raise MotionSceneError("Give the motion scene a name.")
        for number, part in enumerate(draft.parts, start=1):
            if self._video.motion_library().find_by_sha(part.sha256) is not None:
                continue
            outcome = self._video.import_motion_video(
                draft.clips[part.sha256], mode=LOCATOR_MANAGED
            )
            if not outcome.ok:
                raise MotionSceneError(f"The clip of part {number} was not kept: {outcome.reason}")
            if self._video.motion_library().find_by_sha(part.sha256) is None:
                raise MotionSceneError(f"The clip of part {number} changed while it was saved.")
        return store.save(name, draft.parts, scene_id=scene_id)

    def save_library_clips(self, name: str, asset_ids: Sequence[str], words: str) -> MotionScene:
        """Save whole Motion Library clips, in the given order, as a scene; ``words`` are every part's."""

        library = self._video.motion_library()
        parts: list[ScenePart] = []
        for number, asset_id in enumerate(asset_ids, start=1):
            asset = library.require(asset_id)
            fps, frames = asset.fps, asset.frame_count
            if not fps or not frames:
                fps, frames = self._measure(str(library.asset_path(asset)), number)
            parts.append(
                ScenePart(sha256=asset.sha256, frames=frames, fps=fps, words=words.strip())
            )
        return self._scenes().save(name, parts)

    def library_clips(self) -> tuple[tuple[str, str], ...]:
        """The Motion Library's clips as (id, name), to pick a scene's parts from."""

        assets = self._video.motion_library().assets()
        return tuple((asset.asset_id, asset.display_name) for asset in assets)

    def scenes(self) -> tuple[MotionScene, ...]:
        return self._scenes().scenes()

    # ------------------------------------------------------------------------------------------ run

    def plan(self, parts: Sequence[ScenePart], pictures: Sequence[str] = ()) -> MotionScenePlan:
        """What one job would make of ``parts`` (reads no file)."""

        registry = self._video._workflow_registry
        first, later = workflows_for(False, self._drive_engine())
        policy = length_policy(frame_count_policy(registry.get(*first)))
        assert policy is not None  # the catalog declares it
        return plan_motion_scene(parts, policy, first=first, continuation=later, pictures=pictures)

    def scene_draft(self, scene_id: str, picture: str) -> SceneDraft:
        """A saved scene with its driver clips found in the Motion Library, to run from ``picture``."""

        scene = self._scenes().require(scene_id)
        library = self._video.motion_library()
        clips: dict[str, str] = {}
        for number, part in enumerate(scene.parts, start=1):
            asset = library.find_by_sha(part.sha256)
            if asset is None:
                raise MotionSceneError(
                    f"The driver clip of part {number} is not in the Motion Library any more. Nothing was queued."
                )
            clips[part.sha256] = str(library.asset_path(asset))
        return SceneDraft(scene.parts, clips, picture)

    def submit_scene(self, scene_id: str, picture: str, **choices: Any) -> str:
        """Run a saved scene from ``picture`` as one job; the job id."""

        return self.submit(
            self.scene_draft(scene_id, picture), picture, scene_id=scene_id, **choices
        )

    def submit(
        self,
        draft: SceneDraft,
        picture: str,
        *,
        experimental_opt_in: bool,
        pictures: Sequence[str] = (),
        seed: str = "",
        scene_id: str = "",
        cancel: Any = None,
        lineup_report: dict[str, Any] | None = None,
    ) -> str:
        """One plan, one NJR, one queue row: every part from ``picture`` with its own driver clip."""

        ready = self.prepare(
            draft,
            picture,
            experimental_opt_in=experimental_opt_in,
            pictures=pictures,
            scene_id=scene_id,
            cancel=cancel,
        )
        if lineup_report is not None:
            lineup_report.update(ready.fallback)
        built = build_whole_driver_njr(
            njr_builder=self._video._njr_builder,
            registry=self._video._workflow_registry,
            plan=ready.plan.whole,
            source_image_path=picture,
            form_data={**ready.form, "seed": seed},
            **ready.job_inputs(),
        )
        job_ids = self._video._job_service().submit_njrs([built.njr], SubmissionPolicy())
        if not job_ids:
            raise RuntimeError("Failed to enqueue the motion scene job")
        return str(job_ids[0])

    def prepare(
        self,
        draft: SceneDraft,
        picture: str,
        *,
        experimental_opt_in: bool,
        pictures: Sequence[str] = (),
        scene_id: str = "",
        cancel: Any = None,
    ) -> PreparedScene:
        """Everything before the job: the checks, and each part's driver window cut and lined up (CPU work)."""

        if not experimental_opt_in:
            raise MotionSceneError(CONSENT_NEEDED)
        if not picture or not Path(picture).is_file():
            raise MotionSceneError("Choose a picture first. Nothing was queued.")
        plan = self.plan(draft.parts, pictures)
        if any(item and Path(item) != Path(picture) for item in plan.pictures):
            raise MotionSceneError(
                "A different picture for one part is not possible yet. Nothing was queued."
            )
        self._check_clips(draft)
        clips = {
            index: SegmentClip(draft.clips[item.sha256], item.start, item.words)
            for index, item in enumerate(plan.segments)
        }
        registry, builder = self._video._workflow_registry, self._video._njr_builder
        engine = plan.whole.segments[0]
        spec = registry.get(engine.workflow_id, engine.workflow_version)
        cover = working_cover(
            spec.backend_defaults.get("source_preparation"), source_orientation(Path(picture))
        )
        form: dict[str, Any] = {
            "workflow_id": engine.workflow_id,
            "workflow_version": engine.workflow_version,
            "prompt": clips[0].words,
            OPERATOR_CONTROLS_KEY: dict(DEFAULT_MOTION_CONTROLS),
            EXPERIMENTAL_OPT_IN_FIELD: True,
        }
        prepared, fallback = prepare_driver_windows_lined_up(
            plan.whole,
            video=self._video,
            registry=registry,
            form_data={**form, "pose_video_path": clips[0].path},
            source_image_path=picture,
            base_request={"cover": list(cover)} if cover else {},
            output_root=str(builder.output_dir()),
            cancel=cancel,
            clips=clips,
        )
        for index, item in enumerate(plan.segments):
            original = prepared[index].get("original")
            if isinstance(original, Mapping) and original.get("sha256") != item.sha256:
                raise MotionSceneError(
                    f"The driver clip of part {item.part + 1} changed. Nothing was queued."
                )
        return PreparedScene(
            plan=plan,
            form={**form, **fallback},
            clips=clips,
            prepared=prepared,
            # Flat on purpose: a frozen job's nested mappings do not survive the plan's own digest check.
            origin={
                "kind": PLAN_ORIGIN_KIND,
                "scene_id": scene_id,
                "drivers": [item.sha256 for item in plan.segments],
            },
            fallback=dict(fallback),
        )

    # ------------------------------------------------------------------------------------------ helpers

    def _scenes(self) -> MotionSceneStore:
        return MotionSceneStore(self._video.motion_library().root)

    def _word_spec(self) -> Any:
        return self._video._workflow_registry.get(*PROMPT_ENGINE_FOR_DRIVEN_ROOT)

    def _drive_engine(self) -> tuple[str, str] | None:
        """The drive workflow the picker offers, so a scene moves with that default."""

        registry = self._video._workflow_registry
        offerable = (
            getattr(registry, "list_offerable_specs", None) or registry.list_specs_for_backend
        )
        offered = latest_spec_per_workflow(
            [spec for spec in offerable("comfy") if spec.workflow_id == WAN_ANIMATE2_DRIVE_ID]
        )
        return (offered[0].workflow_id, offered[0].workflow_version) if offered else None

    def _measure(self, path: str, number: int) -> tuple[float, int]:
        facts = self._inspect(path).facts
        fps = None if facts is None else facts.reported_fps
        frames = None if facts is None else facts.frame_count
        if not fps or not frames:
            raise MotionSceneError(f"The length of part {number}'s clip could not be read.")
        return float(fps), int(frames)

    @staticmethod
    def _check_clips(draft: SceneDraft) -> None:
        checked: dict[str, str] = {}
        for number, part in enumerate(draft.parts, start=1):
            path = draft.clips[part.sha256]
            if part.sha256 not in checked:
                try:
                    checked[part.sha256] = sha256_file(Path(path))
                except OSError as exc:
                    raise MotionSceneError(
                        f"The driver clip of part {number} is missing: {path}. Nothing was queued."
                    ) from exc
            if checked[part.sha256] != part.sha256:
                raise MotionSceneError(
                    f"The driver clip of part {number} changed since it was saved: {path}. Nothing was queued."
                )


def _root_clip(repository: Any, job_id: str) -> tuple[str, str]:
    """``(file, words)`` of the finished clip a Storyboard starts from."""

    job = repository.get_job_model(job_id)
    result = getattr(job, "result", None)
    metadata = result.get("metadata") if isinstance(result, Mapping) else None
    artifact = metadata.get("video_workflow_artifact") if isinstance(metadata, Mapping) else None
    path = str(artifact.get("primary_path") or "") if isinstance(artifact, Mapping) else ""
    for stage in getattr(getattr(job, "_normalized_record", None), "stage_chain", ()):
        if stage.stage_type == STAGE_VIDEO_WORKFLOW:
            return path, str((stage.extra or {}).get("prompt") or "")
    return path, ""


__all__ = [
    "CONSENT_NEEDED",
    "PLAN_ORIGIN_KIND",
    "MotionSceneService",
    "PreparedScene",
    "SceneDraft",
]
