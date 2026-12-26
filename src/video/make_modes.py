"""The shared table of Make modes: what the desktop Video Workflow and the phone show for each (VIDEO-UX, VUX-1).

``docs/work_packages/VIDEO-UX_video_workflow_redesign.md`` section 4.3 (cards and controls per mode), 4.14 (words) and
4.15 (phone tokens and descriptor keys).  One table so both surfaces agree:

* :data:`MAKE_MODES` is the table itself: five modes, each with its cards, controls, labels and fold placement;
* :func:`cards_for` is the same table narrowed to what one engine's catalog record declares;
* :func:`engines_for` / :func:`excluded_engines` say which catalog engines a mode allows (``workflow_tasks`` decides
  eligibility and ``workflow_picker`` decides what is retired; nothing here names a workflow);
* :func:`build_mode_catalog` is the JSON form for a consumer that cannot import this module.

"Several images" is a switch on the Source card, not a mode (D2): the saved ``batch`` task id resolves to prompt-only
motion.  There is no Experiment mode (D1), and the controls D7 removed are not listed.

Pure data and functions over the plain records ``VideoWorkflowController.list_workflow_specs`` returns.  Nothing here
reads Tk, a file or a clock, and nothing here is submitted: task ids, forms, NJRs and replay are unchanged.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any, Final

from src.video.motion_intent import DurationOption, duration_options, length_policy
from src.video.workflow_contracts import WORKFLOW_GOVERNANCE_APPROVED
from src.video.workflow_picker import TIER_RETIRED, is_offered, picker_tier
from src.video.workflow_tasks import (
    TASK_ANIMATE,
    TASK_BATCH,
    TASK_BETWEEN,
    TASK_CONTINUE,
    TASK_FOLLOW_CLIP,
    TASK_SEQUENCE,
    eligible_workflows,
    needs_motion_paths,
)

#: Raise when a mode, control, key or token is removed or changes meaning.
MAKE_MODES_VERSION: Final = 1
MAKE_MODES_SCHEMA: Final = "stablenew.make-modes.v1"

#: Where a control sits: on its card, or under the card's closed Finish or Advanced fold.
SHOWN: Final = "shown"
FINISH: Final = "finish"
ADVANCED: Final = "advanced"

#: The one vocabulary of settable values (4.15); a recipe carrying them replays on the desktop or the phone.
DESCRIPTOR_KEYS: Final[tuple[str, ...]] = (
    "prompt",
    "motion",
    "preset",
    "duration_seconds",
    "seed",
    "workflow_id",
    "aspect",
    "smooth",
    "finish.loop",
    "finish.trim_start_s",
    "finish.trim_end_s",
    "finish.upscale",
    "driver.asset_id",
    "driver.length_mode",
    "driver.start_s",  # a position in the driver's own video
    "driver.lead_in_s",  # lead_in: when in the clip the driver starts
    "two_shot.order",  # VUX-9f: only "driven_then_prompt" is offered (``two_shot_plan.OFFERED_PAIRINGS``)
    "two_shot.prompt_engine",
    "two_shot.prompt",
    "align.move_x_pct",
    "align.move_y_pct",
    "align.size_pct",
    "align.mirror",
)

#: ``driver.length_mode`` values and their labels (4.5).  VUX-6 gives them their frame plans.
DRIVER_LENGTH_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("fit_driver", "Make the clip as long as the driver"),
    ("hold", "Hold the last pose"),
    ("loop", "Loop the driver"),
    ("ping_pong", "Play it back and forth"),
    ("slow", "Slow the driver to fit"),
    ("lead_in", "Hold still, then start the driver"),
)
#: ``finish.loop`` values (``clip_finishing.FINISH_LOOP_MODES``) and their labels.
FINISH_LOOP_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("off", "Off"),
    ("ping_pong", "Back and forth"),
    ("crossfade", "Crossfade"),
)

#: Declared engine controls that no mode shows, and why.
OPERATOR_CONTROLS_NOT_SHOWN: Final[Mapping[str, str]] = {
    "pose_prompt": "Filled by the Movement chips (4.3: the driver mode shows the chips only).",
}

_PHONE_SUPPORT_ORDER: Final = ("prompt", "end_image", "driver", "continue", "variants")
_REQUIRES_CONTROL: Final = "control:"


@dataclass(frozen=True)
class MakeControl:
    control_id: str
    label: str
    placement: str = SHOWN
    descriptor_key: str = ""  # empty: a button, a note, or a value with no shared key
    read_only: bool = False
    #: What the engine record must declare: "", "seed", "negative_prompt", "frame_count" or "control:<name>".
    requires: str = ""


@dataclass(frozen=True)
class MakeCard:
    card_id: str
    title: str
    controls: tuple[MakeControl, ...]


@dataclass(frozen=True)
class MakeMode:
    task_id: str
    label: str
    description: str
    phone_token: str  # empty: not on the phone
    cards: tuple[MakeCard, ...]

    @property
    def descriptor_keys(self) -> tuple[str, ...]:
        """The values this mode lets the operator set (read-only ones are inherited, not set)."""

        return tuple(
            control.descriptor_key
            for card in self.cards
            for control in card.controls
            if control.descriptor_key and not control.read_only
        )


# ---------------------------------------------------------------- the table

_C = MakeControl


def _source(title: str, *controls: MakeControl) -> MakeCard:
    return MakeCard("source", title, controls)


_SEVERAL: Final = _C("several_images", "Several images")
_MOVEMENT: Final = _C("movement", "Movement", descriptor_key="preset")
_WORDS: Final = (
    _C("motion_words", "Motion words", descriptor_key="motion"),
    _C("suggest", "Suggest"),
)


def _what_happens(title: str, *controls: MakeControl, prompt_label: str = "") -> MakeCard:
    prompt = _C("prompt", prompt_label or title, descriptor_key="prompt")
    return MakeCard("what_happens", title, (prompt, *controls))


_LENGTH: Final = _C("length", "Length", descriptor_key="duration_seconds", requires="frame_count")
_SHAPE: Final = _C("shape", "Shape", descriptor_key="aspect")
_SMOOTH: Final = _C("smooth", "Smooth playback", descriptor_key="smooth")
_FINISH_FOLD: Final = (
    _C("loop", "Loop", FINISH, "finish.loop"),
    _C("trim_start", "Trim start (s)", FINISH, "finish.trim_start_s"),
    _C("trim_end", "Trim end (s)", FINISH, "finish.trim_end_s"),
    _C("upscale", "Upscale ×2 (experimental)", FINISH, "finish.upscale"),
)
_ENGINE: Final = _C("engine", "Engine", ADVANCED, "workflow_id")
_SEED: Final = _C("seed", "Seed", ADVANCED, "seed", requires="seed")
_ADVANCED_FOLD: Final = (
    _ENGINE,
    _C("show_experimental", "Show experimental", ADVANCED),
    _SEED,
    _C("avoid", "Avoid", ADVANCED, requires="negative_prompt"),
)


def _engine_control(control_id: str, label: str, name: str) -> MakeControl:
    return _C(control_id, label, ADVANCED, requires=_REQUIRES_CONTROL + name)


_DRIVER_STRENGTHS: Final = (
    _engine_control("follow_strength", "Follow strength", "pose_strength"),
    _engine_control("likeness_strength", "Likeness strength", "reference_image_strength"),
    _engine_control("follow_starts", "When following starts", "pose_start_percent"),
    _engine_control("follow_ends", "When following ends", "pose_end_percent"),
)


#: UNI3C-MORE-MOVES: shown only for the engine that declares them.
_CAMERA_CONTROLS: Final = (
    _engine_control("camera_move", "Camera move", "camera_move"),
    _engine_control("camera_distance", "How far", "camera_distance"),
    _engine_control("camera_speed", "How fast", "camera_speed"),
)


def _length_and_size(*controls: MakeControl, title: str = "Length and size") -> MakeCard:
    return MakeCard("length_size", title, controls)


_STANDARD_LENGTH_CARD: Final = _length_and_size(
    _LENGTH, _SHAPE, _SMOOTH, *_FINISH_FOLD, *_ADVANCED_FOLD
)
_TRY_VARIANTS: Final = MakeCard("try_variants", "Try variants", (_C("vary", "Vary"),))
_QUEUE: Final = _C("queue", "Queue")
_RUN: Final = MakeCard("run", "", (_C("preview_plan", "Preview plan"), _QUEUE))

_DRIVING_VIDEO: Final = MakeCard(
    "driver_video",
    "Driving video",
    (
        _C("driving_video", "Driving video", descriptor_key="driver.asset_id"),
        _C("driver_length", "When the driver runs out", descriptor_key="driver.length_mode"),
        _C("driver_lead_in", "Start the driver at (s)", descriptor_key="driver.lead_in_s"),
        _C("driver_start", "Start the driver from (s)", ADVANCED, "driver.start_s"),
        _C("driver_end", "Stop the driver at (s)", ADVANCED),
        _C("motion_timing", "Motion timing", ADVANCED),
        _C("two_shot_order", "Add a prompt-only shot after", descriptor_key="two_shot.order"),
        _C("two_shot_engine", "Prompt shot engine", descriptor_key="two_shot.prompt_engine"),
        _C("two_shot_prompt", "Prompt shot words", descriptor_key="two_shot.prompt"),
        _C("two_shot_length", "Prompt shot length"),
    ),
)
_LINE_UP: Final = MakeCard(
    "line_up",
    "Line up the movement",
    (
        _C("alignment_overlay", "Drag to line up"),
        _C("centre", "Centre"),
        _C("mirror", "Mirror", descriptor_key="align.mirror"),
        _C("crop_driver", "Crop driver…"),
        _C("reset_alignment", "Reset"),
        _C("move_right", "Move right", ADVANCED, "align.move_x_pct"),
        _C("move_down", "Move down", ADVANCED, "align.move_y_pct"),
        _C("size", "Size", ADVANCED, "align.size_pct"),
    ),
)

MAKE_MODES: Final[tuple[MakeMode, ...]] = (
    MakeMode(
        TASK_ANIMATE,
        "Prompt-only motion",
        "One image, moved by the prompt and a movement preset.",
        "prompt",
        (
            _source("Source image", _C("source_image", "Source image"), _SEVERAL),
            _what_happens("What happens", _MOVEMENT, *_WORDS),
            replace(
                _STANDARD_LENGTH_CARD,
                controls=(*_STANDARD_LENGTH_CARD.controls, *_CAMERA_CONTROLS),
            ),
            _TRY_VARIANTS,
            _RUN,
        ),
    ),
    MakeMode(
        TASK_FOLLOW_CLIP,
        "Follow a driving video",
        "Copy the movement of a short video onto the person in your image.",
        "driver",
        (
            _source("Source image", _C("source_image", "Source image"), _SEVERAL),
            _DRIVING_VIDEO,
            _LINE_UP,
            _what_happens("Scene and look", _MOVEMENT),
            replace(
                _STANDARD_LENGTH_CARD,
                controls=(*_STANDARD_LENGTH_CARD.controls, *_DRIVER_STRENGTHS),
            ),
            _TRY_VARIANTS,
            _RUN,
        ),
    ),
    MakeMode(
        TASK_BETWEEN,
        "Start & end image",
        "The clip that goes from one picture to another.",
        "end_image",
        (
            _source("Start and end images", _C("start_end_images", "Start and end images")),
            _what_happens("What happens between the pictures"),
            _STANDARD_LENGTH_CARD,
            _TRY_VARIANTS,
            _RUN,
        ),
    ),
    MakeMode(
        TASK_CONTINUE,
        "Continue a clip",
        "Take a finished clip further from its last frame. It joins the clip's Storyboard.",
        "continue",
        (
            _source("Clip to continue", _C("continue_from", "Continue from")),
            _what_happens("What happens next", _MOVEMENT, *_WORDS),
            _length_and_size(
                replace(_LENGTH, label="Add"),
                replace(_SHAPE, read_only=True),
                _SMOOTH,
                *_FINISH_FOLD,
                replace(_ENGINE, read_only=True),
                _SEED,
                title="Length",
            ),
            MakeCard("run", "", (_QUEUE,)),
        ),
    ),
    MakeMode(
        TASK_SEQUENCE,
        "Multi-shot",
        "Several shots chained into one longer clip, each with its own words and length.",
        "",
        (
            _source("First shot's image", _C("source_image", "First shot's image")),
            MakeCard("shots", "Shots", (_C("shots", "Shots"),)),
            _what_happens("Style", prompt_label="Shared words"),
            _length_and_size(
                # each shot sets its own length; the card shows the total
                _C("length", "Total length", read_only=True, requires="frame_count"),
                _SHAPE,
                _SMOOTH,
                *_FINISH_FOLD,
                *_ADVANCED_FOLD,
            ),
            _RUN,
        ),
    ),
)

_MODES_BY_TASK: Final = {mode.task_id: mode for mode in MAKE_MODES}


# ---------------------------------------------------------------- lookups


def mode_for_task(task_id: str) -> MakeMode:
    """The mode of a saved or handed-off task id; ``batch`` is prompt-only motion with Several images on."""

    return _MODES_BY_TASK[TASK_ANIMATE if task_id == TASK_BATCH else task_id]


def mode_for_phone_token(token: str) -> MakeMode:
    for mode in MAKE_MODES:
        if token and mode.phone_token == token:
            return mode
    raise KeyError(token)


def _declares(record: Mapping[str, Any], requirement: str) -> bool:
    if not requirement:
        return True
    if requirement == "frame_count":
        return bool(record.get("frame_count"))
    if requirement.startswith(_REQUIRES_CONTROL):
        name = requirement.removeprefix(_REQUIRES_CONTROL)
        return any(control.get("name") == name for control in record.get("operator_controls") or ())
    visible = record.get("form_visibility")
    return bool(visible.get(requirement)) if isinstance(visible, Mapping) else False


def cards_for(task_id: str, record: Mapping[str, Any]) -> tuple[MakeCard, ...]:
    """The mode's cards, without the controls the engine ``record`` does not declare (an empty card is dropped)."""

    cards = (
        replace(
            card,
            controls=tuple(c for c in card.controls if _declares(record, c.requires)),
        )
        for card in mode_for_task(task_id).cards
    )
    return tuple(card for card in cards if card.controls)


def length_options(record: Mapping[str, Any]) -> tuple[DurationOption, ...]:
    """The Length chips for an engine: about 2, 3 and 5 s and its longest, as legal lengths."""

    policy = length_policy(record.get("frame_count"))
    return () if policy is None else duration_options(policy)


# ---------------------------------------------------------------- engines


@dataclass(frozen=True)
class ModeEngine:
    workflow_id: str
    workflow_version: str
    label: str
    approved: bool
    experimental: bool
    needs_show_experimental: bool  # N13: offered only once Show experimental is ticked


@dataclass(frozen=True)
class ExcludedEngine:
    workflow_id: str
    reason: str


NEEDS_PATHS_REASON = "needs drawn movement paths; there is no drawing screen yet"


def _is_retired(record: Mapping[str, Any]) -> bool:
    return picker_tier(record).tier == TIER_RETIRED


def _engine(record: Mapping[str, Any]) -> ModeEngine:
    experimental = bool(record.get("experimental"))
    return ModeEngine(
        workflow_id=str(record["workflow_id"]),
        workflow_version=str(record.get("workflow_version") or ""),
        label=str(record.get("display_name") or record["workflow_id"]),
        approved=not experimental
        and record.get("governance_state") == WORKFLOW_GOVERNANCE_APPROVED,
        experimental=experimental,
        needs_show_experimental=not is_offered(record, show_experimental=False),
    )


def mode_engine(record: Mapping[str, Any]) -> ModeEngine:
    """One record as the pickers show it (approved or experimental, and whether Show experimental is needed): the one
    reading the desktop and the phone share."""

    return _engine(record)


def engines_for(task_id: str, records: Iterable[Mapping[str, Any]]) -> tuple[ModeEngine, ...]:
    """The catalog engines the mode allows, in catalog order.  Offering is not authorization: an experimental engine
    still needs the job's own opt-in."""

    return tuple(
        _engine(record)
        for record in eligible_workflows(mode_for_task(task_id).task_id, records)
        if not _is_retired(record)
    )


def excluded_engines(records: Iterable[Mapping[str, Any]]) -> tuple[ExcludedEngine, ...]:
    """Catalog engines deliberately in no mode, each with its reason."""

    excluded = []
    for record in records:
        if not record.get("workflow_id"):
            continue
        if _is_retired(record):
            excluded.append(ExcludedEngine(str(record["workflow_id"]), picker_tier(record).reason))
        elif needs_motion_paths(record):
            excluded.append(ExcludedEngine(str(record["workflow_id"]), NEEDS_PATHS_REASON))
    return tuple(excluded)


def phone_supports(record: Mapping[str, Any]) -> tuple[str, ...]:
    """The PHONE-CONTROL ``engines[].supports`` tokens of one catalog record."""

    modes = [mode for mode in MAKE_MODES if engines_for(mode.task_id, [record])]
    tokens = {mode.phone_token for mode in modes}
    if any(card.card_id == _TRY_VARIANTS.card_id for mode in modes for card in mode.cards):
        tokens.add("variants")
    return tuple(token for token in _PHONE_SUPPORT_ORDER if token in tokens)


# ---------------------------------------------------------------- the serialized form


@dataclass(frozen=True)
class ModeEntry:
    mode: MakeMode
    engines: tuple[ModeEngine, ...]


@dataclass(frozen=True)
class ModeCatalog:
    """The table with the engines each mode allows.  It carries ids, labels and flags only, never a path."""

    version: int
    modes: tuple[ModeEntry, ...]
    excluded: tuple[ExcludedEngine, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": MAKE_MODES_SCHEMA,
            "version": self.version,
            "modes": [
                {
                    "task_id": entry.mode.task_id,
                    "label": entry.mode.label,
                    "description": entry.mode.description,
                    "phone_token": entry.mode.phone_token,
                    "descriptor_keys": list(entry.mode.descriptor_keys),
                    "cards": [
                        {
                            "card_id": card.card_id,
                            "title": card.title,
                            "controls": [asdict(control) for control in card.controls],
                        }
                        for card in entry.mode.cards
                    ],
                    "engines": [asdict(engine) for engine in entry.engines],
                }
                for entry in self.modes
            ],
            "driver_length_choices": [
                {"id": value, "label": label} for value, label in DRIVER_LENGTH_CHOICES
            ],
            "finish_loop_choices": [
                {"id": value, "label": label} for value, label in FINISH_LOOP_CHOICES
            ],
            "excluded": [asdict(item) for item in self.excluded],
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> ModeCatalog:
        """Read :meth:`to_dict` back; another schema or version is refused rather than half-read."""

        if (
            document.get("schema") != MAKE_MODES_SCHEMA
            or document.get("version") != MAKE_MODES_VERSION
        ):
            raise ValueError("This is not a version 1 Make modes document.")
        try:
            modes = tuple(
                ModeEntry(
                    MakeMode(
                        task_id=item["task_id"],
                        label=item["label"],
                        description=item["description"],
                        phone_token=item["phone_token"],
                        cards=tuple(
                            MakeCard(
                                card["card_id"],
                                card["title"],
                                tuple(MakeControl(**control) for control in card["controls"]),
                            )
                            for card in item["cards"]
                        ),
                    ),
                    tuple(ModeEngine(**engine) for engine in item["engines"]),
                )
                for item in document["modes"]
            )
            excluded = tuple(ExcludedEngine(**item) for item in document["excluded"])
        except (KeyError, TypeError) as exc:
            raise ValueError("The Make modes document is incomplete.") from exc
        return cls(MAKE_MODES_VERSION, modes, excluded)


def build_mode_catalog(records: Iterable[Mapping[str, Any]]) -> ModeCatalog:
    listed = list(records)
    return ModeCatalog(
        version=MAKE_MODES_VERSION,
        modes=tuple(ModeEntry(mode, engines_for(mode.task_id, listed)) for mode in MAKE_MODES),
        excluded=excluded_engines(listed),
    )


__all__ = [
    "ADVANCED",
    "DESCRIPTOR_KEYS",
    "DRIVER_LENGTH_CHOICES",
    "FINISH",
    "FINISH_LOOP_CHOICES",
    "MAKE_MODES",
    "MAKE_MODES_SCHEMA",
    "MAKE_MODES_VERSION",
    "OPERATOR_CONTROLS_NOT_SHOWN",
    "SHOWN",
    "ExcludedEngine",
    "MakeCard",
    "MakeControl",
    "MakeMode",
    "ModeCatalog",
    "ModeEngine",
    "ModeEntry",
    "build_mode_catalog",
    "cards_for",
    "engines_for",
    "mode_engine",
    "excluded_engines",
    "length_options",
    "mode_for_phone_token",
    "mode_for_task",
    "phone_supports",
]
