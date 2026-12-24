"""MOTION-SCENE on the phone: save a clip's whole movement, and run a saved movement with a new picture.

Both go through ``MotionSceneService``, the PC's own: nothing about a scene is decided here.

* ``motion_scene_save`` is a control about one clip. The clip's Storyboard row (what every Continue makes) is read back
  as parts on a prepare; the confirm, or a ``queue`` step made while the PC was away, copies the clips the Motion Library
  lacks and saves the scene under an id taken from the receipt, so an answer lost to a restart saves nothing twice.
* ``motion_scene`` is an action on a picture: one job of the whole scene. Cutting and lining up the driver clips is CPU
  work of unmeasured length, so it runs on the slot Harvest and Follow share and is kept by picture and scene: Prepare
  and Confirm prepare once. The job is frozen by ``build_phone_sequence`` and admitted like any phone clip.
* Consent: ``experimental`` must be ``true`` (the phone's own box). Without it nothing is prepared.
* A refusal carries one plain sentence, ``why``, without a path.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from src.app.phone_control import follow, motion_harvest
from src.app.phone_control.clip_assembly import Clip, assemble, short
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.phone_control.prep_worker import PrepWorker
from src.app.phone_control.validate import SEED_MAX
from src.app.review_gateway_protocol import ActionInput, ControlRequest
from src.app.site_media_files import SiteOutputError
from src.app.site_phone_continue import phone_storyboard_service, published_clip_job
from src.app.site_phone_video import build_phone_sequence
from src.controller.continue_clip import find_clip_in_storyboards
from src.controller.motion_scene_service import (
    CONSENT_NEEDED,
    MotionSceneService,
    PreparedScene,
    SceneDraft,
)
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.utils import review_gateway_flags as gateway_flags
from src.video.motion_library.scenes import MotionScene, MotionSceneError, ScenePart
from src.video.motion_library.store import LibraryError
from src.video.sequence_plan import ROOT_PARENT
from src.video.workflow_warnings import accepted_workflow_warnings

log = logging.getLogger(__name__)

FEATURE: Final = gateway_flags.MOTION_SCENE
ACTION: Final = "motion_scene"
CONTROL: Final = "motion_scene_save"
SECTION: Final = "motion_scenes"
MAX_LISTED: Final = 100
MAX_NAME: Final = 120
#: Finished preparations and drafts kept by their inputs (Prepare, then Confirm, asks again for the same ones).
KEEP: Final = 8
_ID_SPACE: Final = uuid.uuid5(uuid.NAMESPACE_URL, "stablenew:phone-motion-scene")
_IMAGE_SUFFIXES: Final = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_VIDEO_SUFFIXES: Final = frozenset({".mp4", ".webm"})
_ONE_CLIP: Final = (
    "This is one clip on its own. Continue it first to save two or more clips as one movement, "
    "or use Harvest."
)
_NOT_READ: Final = "The PC could not read the clips of this row."
_NOT_PREPARED: Final = "The PC could not prepare the clips of this movement."
_LIBRARY: Final = "The Motion Library on the PC could not be opened."


def _words(why: str) -> str:
    return follow._scrubbed(why)


def _refuse(detail: str, why: str) -> ActionRefused:
    return ActionRefused(detail, result={"why": _words(why)})


def _scene_id(receipt_id: str) -> str:
    return uuid.uuid5(_ID_SPACE, receipt_id).hex


def _seconds(parts: Sequence[ScenePart]) -> float:
    return round(sum(part.frames / part.fps for part in parts), 1)


def _shown(scene: MotionScene) -> dict[str, Any]:
    return {
        "id": scene.scene_id,
        "name": motion_harvest.shown_name(scene.name),
        "parts": len(scene.parts),
        "seconds": _seconds(scene.parts),
    }


class MotionSceneHandler(ControlHandler):
    def __init__(self, worker: PrepWorker | None = None) -> None:
        self._worker = worker or PrepWorker("PhoneMotionScene")
        self._lock = threading.Lock()
        self._kept: OrderedDict[str, Any] = OrderedDict()

    # -- what the phone is told -----------------------------------------------------------------------------------

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        return (SectionSource(lambda: (self.section(context),), build_every=15.0, feature=FEATURE),)

    def section(self, context: ControlContext) -> Section:
        service = MotionSceneService(context.video or follow._catalog_controller())
        try:
            scenes = list(reversed(service.scenes()))
        except (LibraryError, OSError) as error:
            log.warning("The saved movements could not be read (%s)", type(error).__name__)
            scenes = []
        listed = []
        for scene in scenes[:MAX_LISTED]:
            entry = {**_shown(scene), "created_at": scene.created_at[:40]}
            try:
                entry["minutes_low"], entry["minutes_high"] = service.plan(scene.parts).minutes
            except MotionSceneError as error:
                entry["why"] = _words(str(error))
            listed.append(entry)
        return Section(
            SECTION, {"scenes": listed, "total": len(scenes)}, truncated=len(scenes) > MAX_LISTED
        )

    # -- save a clip's movement -----------------------------------------------------------------------------------

    def done_before(self, context: ControlContext, receipt_id: str) -> Mapping[str, Any] | None:
        if context.video is None:
            return None
        wanted = _scene_id(receipt_id)
        try:
            scenes = MotionSceneService(context.video).scenes()
        except (LibraryError, OSError):
            return None
        return next((_shown(scene) for scene in scenes if scene.scene_id == wanted), None)

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if context.video is None or context.output_root is None or item is None:
            raise ActionRefused("control_unavailable")
        if request.settings or request.recipe is not None or request.suggestion:
            raise ActionRefused("setting_unknown")
        path, digest = item
        if path.suffix.lower() not in _VIDEO_SUFFIXES:
            raise ActionRefused("operation_unsupported")
        asked = request.params.get("name")
        name = " ".join(asked.split()) if isinstance(asked, str) else ""
        if not name:
            raise _refuse("setting_invalid", "Give the movement a name.")
        if len(name) > MAX_NAME:
            raise ActionRefused("setting_invalid")
        service = MotionSceneService(context.video)
        draft = self._draft(context, service, path, digest)
        try:
            service.plan(draft.parts)
        except MotionSceneError as error:
            raise _refuse("operation_unsupported", str(error)) from error

        def apply(receipt_id: str) -> Mapping[str, Any]:
            def save(_cancel: threading.Event) -> dict[str, Any]:
                try:
                    return _shown(service.save_draft(name, draft, scene_id=_scene_id(receipt_id)))
                except (LibraryError, OSError) as error:
                    raise _refuse("choice_unavailable", _LIBRARY) from error
                except MotionSceneError as error:
                    raise _refuse("choice_unavailable", str(error)) from error

            return dict(self._worker.run(f"scene-save|{receipt_id}", save))

        return CompiledAction(
            (),
            (
                f"{len(draft.parts)} parts, {_seconds(draft.parts):.1f} s of movement.",
                "The clips are copied into the Motion Library on the PC.",
                "Nothing is queued; the original clips are not changed.",
            ),
            (),
            (CONTROL, digest, name, *(f"{part.sha256}:{part.frames}" for part in draft.parts)),
            reprocess=False,
            kind="followup",
            title="Save this movement",
            result={
                "name": motion_harvest.shown_name(name),
                "parts": len(draft.parts),
                "seconds": _seconds(draft.parts),
            },
            apply=apply,
        )

    def _draft(
        self, context: ControlContext, service: MotionSceneService, path: Path, digest: str
    ) -> SceneDraft:
        assert context.output_root is not None
        boards = phone_storyboard_service(context.repository, context.output_root, lambda: None)
        try:
            job_id = published_clip_job(context.repository, path)
        except SiteOutputError as error:
            raise ActionRefused(str(error)) from error
        found = find_clip_in_storyboards(boards, job_id)
        if found is None or found[1] == ROOT_PARENT:
            raise _refuse("operation_unsupported", _ONE_CLIP)
        tree, take_id = found
        key = f"draft|{digest}|{tree.storyboard_id}|{take_id}|{tree.revision}"
        draft: SceneDraft = self._once(
            key, lambda _cancel: _read_row(service, boards, tree.storyboard_id, take_id)
        )
        if len(draft.parts) < 2:
            raise _refuse("operation_unsupported", _ONE_CLIP)
        return draft

    # -- run a saved movement with this picture --------------------------------------------------------------------

    def compile_action(
        self,
        context: ControlContext,
        action: str,
        path: Path,
        digest: str,
        seeds: tuple[int, ...],
        options: ActionInput,
    ) -> CompiledAction:
        if action != ACTION or options.variants or not seeds:
            raise ActionRefused("control_unavailable")
        if context.video is None or context.output_root is None:
            raise ActionRefused("video_unavailable")
        if path.suffix.lower() not in _IMAGE_SUFFIXES:
            raise ActionRefused("not_an_image")
        asked = dict(options.settings)
        scene_id, consent = asked.pop("scene", None), asked.pop("experimental", False)
        if asked:
            raise ActionRefused("setting_unknown")
        if not isinstance(scene_id, str) or not scene_id:
            raise ActionRefused("setting_invalid")
        if consent is not True:
            raise _refuse("setting_invalid", CONSENT_NEEDED)
        service = MotionSceneService(context.video)
        try:
            draft = service.scene_draft(scene_id, str(path))
            scene = next(item for item in service.scenes() if item.scene_id == scene_id)
        except (LibraryError, OSError) as error:
            raise _refuse("choice_unavailable", _LIBRARY) from error
        except MotionSceneError as error:
            raise _refuse("choice_unavailable", str(error)) from error
        key = f"run|{digest}|{scene_id}"
        ready: PreparedScene = self._once(
            key, lambda cancel: _prepare(service, draft, str(path), scene_id, cancel)
        )
        try:
            built, require_current = build_phone_sequence(
                context.output_root,
                path,
                digest,
                ready.plan.whole,
                {**ready.form, "seed": str(seeds[0] % SEED_MAX)},
                **ready.job_inputs(),
            )
        except SiteOutputError as error:
            with self._lock:
                self._kept.pop(key, None)  # what was prepared no longer verifies: again next time
            raise ActionRefused(str(error)) from error
        engine = ready.plan.whole.segments[0]
        spec = context.video._workflow_registry.get(engine.workflow_id, engine.workflow_version)
        clip = Clip(
            built.njr,
            require_current,
            (ACTION, scene_id, digest, engine.workflow_id, engine.workflow_version),
            {},
            {},
            {},
            accepted_workflow_warnings(spec, opted_in=True),
            ready.plan.summary(),
        )
        lines = [
            f"Movement: {short(motion_harvest.shown_name(scene.name))}.",
            "Every part keeps the person in this picture.",
        ]
        if ready.fallback:
            lines.append("Not every part could be lined up, so those keep their own framing.")
        compiled = assemble([clip], "", lines, title="Use a movement")
        return replace(compiled, settings={"scene": scene_id, "experimental": True})

    # -- the heavy parts, once per inputs --------------------------------------------------------------------------

    def _once(self, key: str, work: Callable[[threading.Event], Any]) -> Any:
        with self._lock:
            found = self._kept.get(key)
            if found is not None:
                self._kept.move_to_end(key)
                return found
        found = self._worker.run(f"scene-{key}", work)  # StillWorking until it answers
        with self._lock:
            self._kept[key] = found
            while len(self._kept) > KEEP:
                self._kept.popitem(last=False)
        return found


def _read_row(
    service: MotionSceneService,
    boards: StoryboardSubmissionService,
    storyboard_id: str,
    take_id: str,
) -> SceneDraft:
    try:
        return service.draft_from_take(storyboard_id, take_id, boards=boards)
    except MotionSceneError as error:
        raise _refuse("operation_unsupported", str(error)) from error
    except (OSError, ValueError, KeyError) as error:
        log.warning("A row of clips could not be read (%s)", type(error).__name__)
        raise _refuse("operation_unsupported", _NOT_READ) from error


def _prepare(
    service: MotionSceneService,
    draft: SceneDraft,
    picture: str,
    scene_id: str,
    cancel: threading.Event,
) -> PreparedScene:
    try:
        return service.prepare(
            draft, picture, experimental_opt_in=True, scene_id=scene_id, cancel=cancel
        )
    except MotionSceneError as error:
        raise _refuse("compile_failed", str(error)) from error
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        log.warning("A movement could not be prepared (%s)", type(error).__name__)
        raise _refuse("compile_failed", _NOT_PREPARED) from error


#: Harvest, Follow and motion scenes share one background slot, so their CPU work never overlaps.
HANDLER = MotionSceneHandler(motion_harvest.HANDLER.worker)

__all__ = ["ACTION", "CONTROL", "FEATURE", "HANDLER", "SECTION", "MotionSceneHandler"]
