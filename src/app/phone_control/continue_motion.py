"""STORY-MIX-2 (phone): a continuation as a motion-driven take (``docs/work_packages/STORY-MIX_prompt_and_motion_takes.md``).

The phone chooses the kind, a Motion Library movement (by id and digest, never a path), where to start in it and the
length. ``site_phone_continue`` compiles the take through the Storyboard service; this module holds what is the phone's:
the settings, the movement's lookup, the length choices and the words. The strength controls stay at the tested defaults
(``DEFAULT_MOTION_CONTROLS``); the phone has no control for them.

A PC from before this does not know these keys and refuses them (``setting_unknown``), so it never answers a
motion-driven ask with a prompt-driven clip. The phone offers Motion-driven only where a prepare's settings say so.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final, cast

from PIL import Image

from src.app.phone_control.continue_sets import FRAME_S_MAX
from src.app.phone_control.descriptors import choice_entry, entry
from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections_follow import MAX_ID
from src.app.phone_control.validate import SettingError
from src.app.review_gateway_protocol import scrub_text
from src.controller.continue_clip import ClipContinuation
from src.controller.storyboard_submission_service import (
    ContinueRequest,
    ContinueRow,
    StoryboardSubmissionService,
)
from src.video.ltx25_loras import LTX_LORAS_KEY
from src.video.sequence_plan import ROOT_PARENT
from src.video.storyboard_mix import checked_shots
from src.video.storyboard_motion import (
    DEFAULT_MOTION_FRAMES,
    MOTION_FPS,
    MotionTake,
    MotionTakeError,
    default_length_on_cut,
    lengths_on_cut,
    new_take_workflow,
)
from src.video.storyboard_original import OriginalPictureError, resolve_original_picture
from src.video.storyboard_tree import StoryboardTreeError
from src.video.wan_helper_loras import HELPER_LORAS_KEY

KEY_KIND: Final = "kind"
KIND_PROMPT: Final = "prompt"
KIND_MOTION: Final = "motion"
KEY_ASSET: Final = "motion_asset"
KEY_SHA: Final = "motion_sha256"
KEY_START: Final = "driver_start"
KEY_FRAMES: Final = "driver_frames"
_KEYS: Final = (KEY_KIND, KEY_ASSET, KEY_SHA, KEY_START, KEY_FRAMES)
#: The owner's words for the two kinds.
KIND_LABELS: Final[Mapping[str, str]] = {KIND_PROMPT: "Prompt-driven", KIND_MOTION: "Motion-driven"}
_ID: Final = re.compile(rf"[A-Za-z0-9_.-]{{1,{MAX_ID}}}")
_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_NAME_LIMIT: Final = 80

GONE: Final = "That movement is not in the PC's Motion Library any more. Choose another."
CHANGED: Final = "That movement changed on the PC since you chose it. Choose it again."
NOT_CHOSEN: Final = "Choose a movement for a motion-driven clip."
NO_LIBRARY: Final = "The PC has no Motion Library, so there is no movement to follow."
NO_ENGINE: Final = "The motion-driven engine is not available on this PC."
NO_STORYBOARD: Final = (
    "This clip's engine cannot continue in a Storyboard, so it cannot be motion-driven."
)
NO_HELPERS: Final = "A motion-driven take follows the movement without helper LoRAs."
NO_FRAMES: Final = "This clip's frames cannot be read on the PC, so nothing can continue from them."
NO_PICTURE_LEFT: Final = (
    "The original picture is missing or was changed on the PC. A motion-driven take needs it."
)
NOT_AGAIN: Final = "The movement this take follows is missing or changed on the PC. Continue the clip and choose one."
#: How the engine's sentences that carry a PC path begin, with what the phone is told instead.
_WITH_A_PATH: Final = (
    ("The driving clip is missing", "choice_unavailable", GONE),
    ("The driving clip changed", "source_changed", CHANGED),
    ("The original picture is missing", "operation_unsupported", NO_PICTURE_LEFT),
)


@dataclass(frozen=True, slots=True)
class MotionAsk:
    """What the phone asked of a motion-driven take."""

    asset_id: str
    sha256: str
    start: float = 0.0
    #: ``None``: the tested length, or the nearest that fits the clip's frame rate.
    frames: int | None = None

    def values(self) -> dict[str, Any]:
        """The settings recorded with the job."""

        found: dict[str, Any] = {
            KEY_KIND: KIND_MOTION,
            KEY_ASSET: self.asset_id,
            KEY_SHA: self.sha256,
            KEY_START: self.start,
        }
        if self.frames is not None:
            found[KEY_FRAMES] = str(self.frames)
        return found


@dataclass(frozen=True, slots=True)
class Movement:
    """One Motion Library movement, checked to be the one the phone chose."""

    name: str
    path: str
    asset_id: str
    sha256: str
    #: As the library reports it; ``None`` when it does not.
    seconds: float | None = None


class MotionRefused(ActionRefused):
    """A refusal that reaches the owner as ``why``: the sheet's settings carry it as their hint."""

    def __init__(self, detail: str, why: str) -> None:
        super().__init__(detail)
        self.why = why


def refused(detail: str, why: str) -> MotionRefused:
    return MotionRefused(detail, why)


def plain_refusal(error: Exception) -> MotionRefused:
    """The engine's refusal of a take, as a sentence without a PC path."""

    words = str(error)
    for start, detail, sentence in _WITH_A_PATH:
        if words.startswith(start):
            return refused(detail, sentence)
    return refused("operation_unsupported", " ".join(scrub_text(words, 200).split()))


def _number(value: Any, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise SettingError("setting_invalid")
    if not (math.isfinite(value) and 0 <= value <= maximum):
        raise SettingError("setting_invalid")
    return float(value)


def take_ask(requested: dict[str, Any]) -> MotionAsk | None:
    """Takes the motion keys out of ``requested``; ``None`` for a prompt-driven ask. Raises for one that is half made."""

    found = {key: requested.pop(key) for key in _KEYS if key in requested}
    kind = found.pop(KEY_KIND, KIND_PROMPT)
    if kind not in KIND_LABELS or (kind == KIND_PROMPT and found):
        raise SettingError("setting_invalid")  # motion settings are never dropped in silence
    if kind == KIND_PROMPT:
        return None
    if "duration_seconds" in requested:
        raise SettingError("setting_invalid")  # a motion-driven take's length is driver_frames
    asset, sha = found.get(KEY_ASSET), found.get(KEY_SHA)
    if not isinstance(asset, str) or not _ID.fullmatch(asset):
        raise refused("choice_unavailable", NOT_CHOSEN)
    if not isinstance(sha, str) or not _SHA256.fullmatch(sha):
        raise SettingError("setting_invalid")
    start = _number(found.get(KEY_START, 0), FRAME_S_MAX)
    frames = found.get(KEY_FRAMES)
    if frames is None:
        return MotionAsk(asset, sha, start)
    if not isinstance(frames, str) or not frames.isdigit() or len(frames) > 6:
        raise SettingError("setting_invalid")
    return MotionAsk(asset, sha, start, int(frames))


def movement(video: Any, ask: MotionAsk) -> Movement:
    """The library's movement of ``ask``, found by id and held to the digest the phone saw."""

    try:
        store = video.motion_library()
        asset = store.get(ask.asset_id)
    except Exception as exc:  # noqa: BLE001 - no library configured, or one that cannot be read
        raise refused("video_unavailable", NO_LIBRARY) from exc
    if asset is None:
        raise refused("choice_unavailable", GONE)
    if asset.sha256 != ask.sha256:
        raise refused("source_changed", CHANGED)
    try:
        path = store.asset_path(asset)
    except Exception as exc:  # noqa: BLE001 - the library's own file is gone
        raise refused("choice_unavailable", GONE) from exc
    name = " ".join(scrub_text(asset.display_name, _NAME_LIMIT).split()) or "a movement"
    return Movement(name, str(path), ask.asset_id, ask.sha256, asset.duration_seconds)


def motion_spec(registry: Any) -> Any:
    try:
        return registry.get(*new_take_workflow(registry))
    except KeyError as exc:
        raise refused("video_unavailable", NO_ENGINE) from exc


def take(spec: Any, ask: MotionAsk, found: Movement, cut_fps: int) -> MotionTake:
    """The take to queue: the tested controls, the asked window, at a length that lands on the clip's frames."""

    lengths = lengths_on_cut(spec, cut_fps)
    frames = ask.frames
    if frames is None:
        frames = _default(spec, cut_fps) or DEFAULT_MOTION_FRAMES
    if lengths and frames not in lengths:
        raise refused(
            "setting_invalid", "This clip cannot take that length. Choose another from the list."
        )
    wanted = frames / MOTION_FPS
    # Half a driver frame of room: a file's reported length is rounded. The exact cut is checked when the job is built.
    if found.seconds is not None and ask.start + wanted > found.seconds + 0.5 / MOTION_FPS:
        left = max(found.seconds - ask.start, 0.0)
        raise refused(
            "setting_invalid",
            f"This movement has {left:.1f} s from {ask.start:g} s, and this length needs {wanted:.1f} s. "
            "Start earlier, or choose a shorter length or another movement.",
        )
    try:
        built = MotionTake.for_clip(
            found.path,
            asset={"asset_id": found.asset_id, "sha256": found.sha256},
            start=ask.start,
            frame_count=frames,
            workflow_id=spec.workflow_id,
            workflow_version=spec.workflow_version,
        )
    except MotionTakeError as exc:
        raise refused("choice_unavailable", GONE) from exc
    if built.driver_sha256 != found.sha256:
        raise refused("source_changed", CHANGED)
    return built


def preview_notes(
    service: StoryboardSubmissionService,
    clip: ClipContinuation,
    motion: MotionTake,
    *,
    prompt: str,
    negative: str,
    frame_index: int | None,
    frame: str,
    parent_id: str | None = None,
) -> tuple[str, ...]:
    """``ContinuePreview.notes`` for this take; a refusal is the engine's own. Nothing is written.

    A clip that is not in a Storyboard yet has none to preview, so the same checks run over the root its Storyboard
    would have: the clip's frame rate, the size of ``frame`` (one of its frames) and its original picture.
    """

    row = ContinueRow(prompt=prompt, negative_prompt=negative, seed="", motion=motion)
    helpers = clip.helper_loras
    try:
        if clip.storyboard_id:
            tree = service.store.load(clip.storyboard_id)
            parent = clip.parent_id if parent_id is None else parent_id
            cut = service.parent_cut(tree, parent)
            if cut is None and parent != ROOT_PARENT:
                raise refused("operation_unsupported", NO_FRAMES)
            if frame_index is None and cut is not None:
                frame_index = len(cut.frames) - 1
            request = ContinueRequest(
                storyboard_id=tree.storyboard_id,
                expected_revision=tree.revision,
                parent_id=parent,
                handoff_index=frame_index,
                mode="sequential",
                rows=(row,),
                experimental_opt_in=True,  # the summary shows the warning; its Queue is the opt-in
                helper_loras=helpers,
                ltx_loras=clip.ltx_loras,
            )
            return service.preview(request).notes
        try:
            with Image.open(frame) as picture:
                width, height = picture.size
        except OSError as exc:
            raise refused("operation_unsupported", NO_FRAMES) from exc
        root: Any = SimpleNamespace(
            kind="clip",
            origin="job",
            job_id=clip.job_id,
            image_path="",
            image_sha256="",
            fps=int(clip.fps),
            width=width,
            height=height,
        )
        unsaved = ContinueRequest(
            storyboard_id="",
            expected_revision=0,
            parent_id=ROOT_PARENT,
            handoff_index=0,
            mode="sequential",
            rows=(row,),
            experimental_opt_in=True,
        )
        _shots, notes = checked_shots(
            unsaved,
            {
                **({HELPER_LORAS_KEY: helpers} if helpers else {}),
                **({LTX_LORAS_KEY: clip.ltx_loras} if clip.ltx_loras else {}),
            },
            root,
            lambda form: service.registry.get(
                form["workflow_id"], form.get("workflow_version") or None
            ),
            after_still=False,
        )
        picture_note = resolve_original_picture(
            root, service.job_repository(), service.store.load
        ).note
        return (*notes, picture_note) if picture_note else notes
    except (StoryboardTreeError, MotionTakeError, OriginalPictureError) as exc:
        raise plain_refusal(exc) from exc


def _default(spec: Any, cut_fps: int) -> int | None:
    lengths = lengths_on_cut(spec, cut_fps)
    if DEFAULT_MOTION_FRAMES in lengths:
        return DEFAULT_MOTION_FRAMES
    return default_length_on_cut(spec, cut_fps)


def follows(name: str, motion: MotionTake) -> str:
    """The summary's line naming the movement and its window."""

    length = motion.end - motion.start
    return (
        f'Motion-driven: follows the movement "{name}" from {motion.start:g} s, for {length:.1f} s.'
    )


def movement_name(video: Any, motion: MotionTake) -> str:
    """What the owner calls the movement of a queued take; its file's name when the library has no such one."""

    try:
        asset_id = str((motion.asset or {})["asset_id"])
        name = video.motion_library().get(asset_id).display_name
    except Exception:  # noqa: BLE001 - a PC-made take of a plain file, or a movement since removed
        name = Path(motion.driver_path).name
    return " ".join(scrub_text(name, _NAME_LIMIT).split()) or "a movement"


def branch_lines(
    service: StoryboardSubmissionService,
    clip: ClipContinuation,
    take: Any,
    video: Any,
    *,
    prompt: str,
) -> tuple[str, ...]:
    """The summary's lines for another take of a motion-driven ``take``: what it keeps, and the engine's notes.

    ``clip`` is as ``branch_view`` gives it. A movement that is gone or changed is refused: this sheet cannot choose
    another."""

    motion = cast(MotionTake, clip.motion)
    try:
        notes = preview_notes(
            service,
            clip,
            motion,
            prompt=prompt,
            negative=clip.negative_prompt,
            frame_index=take.handoff_index,
            frame="",
            parent_id=take.parent_id,
        )
    except MotionRefused as refusal:
        if refusal.why in (GONE, CHANGED):
            raise refused(refusal.detail, NOT_AGAIN) from refusal
        raise
    return (
        follows(movement_name(video, motion), motion),
        "The same kind, movement, start, length and strength settings as this take.",
        *notes,
    )


def recorded(
    clip: ClipContinuation, ask: MotionAsk, motion: MotionTake
) -> tuple[tuple[dict[str, str], ...], dict[str, Any]]:
    """``(the summary's change of kind; the settings recorded with the job)``."""

    values = MotionAsk(ask.asset_id, ask.sha256, ask.start, motion.frame_count).values()
    if clip.motion is not None:
        return (), values
    change = {
        "key": KEY_KIND,
        "label": "Kind",
        "from": KIND_LABELS[KIND_PROMPT],
        "to": KIND_LABELS[KIND_MOTION],
    }
    return (change,), values


def _why_not(clip: ClipContinuation, library: Any) -> str:
    """Why ``clip`` cannot be offered as motion-driven; empty when it can."""

    if not clip.takes_storyboard:
        return NO_STORYBOARD
    if int(clip.fps) <= 0:
        return NO_FRAMES
    try:
        library.motion_library()
    except Exception:  # noqa: BLE001 - none configured, or one that cannot be opened
        return NO_LIBRARY
    return ""


def offer(registry: Any, clip: ClipContinuation, library: Any) -> list[dict[str, Any]]:
    """The sheet's entries for ``clip``: the kinds it can take, and for motion-driven where to start and how long.

    A kind it cannot take is left out and the entry says why; so for a PC without the engine or a length that fits."""

    spec, cut_fps = None, int(clip.fps)
    lengths: tuple[int, ...] = ()
    why_not = _why_not(clip, library)
    if not why_not:
        try:
            spec = motion_spec(registry)
        except MotionRefused as missing:
            why_not = missing.why
    if spec is not None:
        lengths = lengths_on_cut(spec, cut_fps)
        if not lengths:
            why_not = f"A motion-driven take cannot join a {cut_fps} fps clip."
    kinds = [KIND_PROMPT] if why_not else list(KIND_LABELS)
    entries = [
        entry(
            KEY_KIND,
            "Kind",
            "choice",
            choices=[choice_entry(kind, KIND_LABELS[kind]) for kind in kinds],
            default=KIND_PROMPT,
            help=f"Motion-driven is not offered: {why_not}"[:200] if why_not else "",
        )
    ]
    if why_not:
        return entries
    default = _default(spec, cut_fps)
    entries.append(
        entry(
            KEY_START,
            "Start in the movement",
            "number",
            minimum=0,
            maximum=FRAME_S_MAX,
            step=0.1,
            unit="s",
            default=0,
        )
    )
    entries.append(
        entry(
            KEY_FRAMES,
            "Length",
            "choice",
            choices=[choice_entry(str(n), f"{n / MOTION_FPS:.1f} s") for n in lengths],
            default=str(default),
        )
    )
    return entries


__all__ = [
    "CHANGED",
    "GONE",
    "KEY_ASSET",
    "KEY_FRAMES",
    "KEY_KIND",
    "KEY_SHA",
    "KEY_START",
    "KIND_LABELS",
    "KIND_MOTION",
    "KIND_PROMPT",
    "NOT_AGAIN",
    "NOT_CHOSEN",
    "NO_FRAMES",
    "NO_HELPERS",
    "NO_STORYBOARD",
    "MotionAsk",
    "MotionRefused",
    "Movement",
    "branch_lines",
    "motion_spec",
    "movement",
    "follows",
    "movement_name",
    "offer",
    "plain_refusal",
    "preview_notes",
    "recorded",
    "refused",
    "take",
    "take_ask",
]
