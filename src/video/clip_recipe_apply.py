"""RECIPES-3 RC-2: what a clip recipe does to a Video Workflow form, and what a form gives a recipe. Pure.

One rule, as RECIPES-2 for the phone: **set what the recipe holds and the form can use; leave everything else; say what
was not applied.** :func:`plan` turns a stored recipe, the form it is going into and the PC's installed engines into
the writes the form should make (``sets``) and a named reason for everything it will not (``skipped``): an engine,
helper, preset or length this PC does not offer is *named*, never silently dropped, and a recipe made for another clip
form applies what fits (design 6.2: a Continue recipe in Make a clip fills prompt, negative, motion, length and
helpers, and says the hand-off was skipped).

RC-3 adds the two row forms (:data:`MODE_SHOT`, one Multi-shot shot, and :data:`MODE_ROW`, one Storyboard Continue row)
to the same planner: a row has one prompt (the recipe's motion words are added to it as ``compose_prompt`` does), its
seed and, for a shot, a length; everything else is named as not applied.

Applying never blocks, never queues and never records consent: the experimental and licence confirmations stay at
Queue. The writes come in the order the form needs them (engine, then the preset, which fills its own suggestions,
then explicit values over it) so a value is not overwritten by the suggestion that follows it.

:func:`values_to_save` is the other direction (*Save as recipe*): what the form holds, in the terms of the three recipe
forms, and what it holds that no recipe key can keep. :func:`recipe_record` and :func:`normalize_recipe_record` are the
provenance a queued job carries (``video_workflow.recipe``: which recipe filled the form and which keys were edited
afterwards). It is provenance only: admission and replay never read it, and a malformed one is dropped, never a refusal.

Nothing here reads Tk, a file, a store or a clock. The Tk side is ``src/gui/views/video_workflow_recipe_host.py``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Final, NamedTuple

from src.video.finishing_controls import (
    CHOICE_DEFAULTS,
    CHOICE_TABLES,
    DEFAULT_DEFLICKER,
    DEFAULT_SMOOTH_FACTOR,
    DEFAULT_SMOOTH_METHOD,
    DEFAULT_UPSCALE,
    FINISHING_LABELS,
    NUMBER_KNOB_RANGES,
    NUMBER_KNOBS,
    RECIPE_FINISHING_KEYS,
    SMOOTH_FACTOR_CHOICES,
    SMOOTH_METHOD_CHOICES,
    knob_value,
)
from src.video.ltx25_loras import (
    LTX_LORA_RECIPE_KEYS,
    LTX_LORA_RECIPE_NAME,
    LTX_LORA_RECIPE_SHA,
    LTX_LORA_RECIPE_STRENGTH,
    accepts_ltx_loras,
    ltx_lora_text,
    resolve_ltx_loras,
)
from src.video.motion_intent import (
    MOTION_PHRASE_MAX,
    MOTION_RECORD_MAX,
    compose_prompt,
    frames_for_duration,
    length_policy,
)
from src.video.motion_presets import NO_PRESET_ID, NO_PRESET_LABEL, ladder_step, preset_by_id
from src.video.motion_rerun import PROMPT_MAX
from src.video.sequence_plan import MAX_SEED_WORKFLOW
from src.video.wan_helper_loras import (
    HALVES,
    MAX_HELPER_SLOTS,
    helper_by_id,
    helper_lora_projection,
    resolve_helper_loras,
)
from src.video.workflow_picker import TIER_EXPERIMENTAL_ONLY, TIER_RETIRED, picker_tier
from src.video.workflow_tasks import (
    TASK_ANIMATE,
    TASK_BATCH,
    TASK_BETWEEN,
    TASK_CONTINUE,
    TASK_FOLLOW_CLIP,
    TASK_SEQUENCE,
    eligible_workflows,
)

#: The key of the provenance record in the form state, and its member of the frozen ``video_workflow`` metadata.
RECIPE_FIELD: Final = "recipe"

#: The longest text each form takes (the same bounds the recipe forms publish; a test keeps them equal).
ANIMATE_LIMITS: Final[Mapping[str, int]] = {
    "prompt": PROMPT_MAX,
    "negative": PROMPT_MAX,
    "motion": MOTION_PHRASE_MAX,
}
CONTINUE_LIMITS: Final[Mapping[str, int]] = {
    "prompt": 4000,
    "negative": 4000,
    "motion": MOTION_RECORD_MAX,
}

FRAME_PICKS: Final = ("sharpest", "last")

#: RC-3: the two row-level forms (not Video Workflow modes): one Multi-shot shot and one Storyboard Continue row.
MODE_SHOT: Final = "shot"
MODE_ROW: Final = "storyboard_row"
ROW_MODES: Final = (MODE_SHOT, MODE_ROW)
#: The largest seed a row takes (the same bound the sequence plan and the Storyboard rows enforce).
ROW_SEED_MAX: Final = MAX_SEED_WORKFLOW

#: Where each write goes, in the order the form needs them.
WRITE_ORDER: Final = (
    "show_experimental",
    "engine",
    "preset",
    "length",
    "motion",
    "prompt",
    "negative",
    "seed",
    "smooth",
    "smooth_method",
    "smooth_factor",
    "upscale",
    "deflicker",
    "deflicker_direction",
    "knob",  # every number knob; the recipe key is on the write
    "helpers",
    "ltx_loras",
    "frame",
)

_RECIPE_KEYS: Final = frozenset(
    {
        "workflow_id",
        "duration_seconds",
        "preset",
        "motion",
        "prompt",
        "negative",
        "seed",
        "smooth",
        "smooth_method",
        "smooth_factor",
        *RECIPE_FINISHING_KEYS,
        "more_motion",
        "less_motion",
        "frame",
        *LTX_LORA_RECIPE_KEYS,
    }
)
_HELPER_KEY = re.compile(r"^helper_(\d+)(?:_(high|low))?$")
_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_EDITED_MAX: Final = 40

#: How the recipe keys are named to a person.
LABELS: Final[Mapping[str, str]] = {
    "workflow_id": "Engine",
    "duration_seconds": "Length",
    "preset": "Movement",
    "motion": "Motion words",
    "prompt": "Prompt",
    "negative": "Avoid",
    "seed": "Seed",
    "smooth": "Smooth playback",
    **FINISHING_LABELS,
    "more_motion": "More motion",
    "less_motion": "Less motion",
    "frame": "Start frame",
    "helpers": "Helper LoRAs",
    LTX_LORA_RECIPE_NAME: "LTX LoRA",
    LTX_LORA_RECIPE_STRENGTH: "LTX LoRA strength",
    LTX_LORA_RECIPE_SHA: "LTX LoRA file",
}

_NO_FIELD: Final = "this form has no such setting"


class Skipped(NamedTuple):
    """One thing a recipe holds that was not applied: what, its stored value and why."""

    label: str
    value: Any
    reason: str


@dataclass(frozen=True)
class Write:
    """One write into the form. ``key`` is a ``WRITE_ORDER`` name; ``recipe_key`` the recipe key it came from."""

    key: str
    value: Any
    label: str
    recipe_key: str = ""
    #: How the form shows it, for the summary line ("5.1 s", "Walk").
    shown: str = ""
    #: What differs from the recipe's own value ("moved from 5.2 s", "cut to 2000 characters").
    note: str = ""
    #: Extra facts the host needs (a length's requested seconds).
    detail: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FormFacts:
    """What the receiving form is: its mode and the choices it holds that the recipe's meaning depends on."""

    mode: str
    engine_id: str = ""
    preset_id: str = NO_PRESET_ID
    show_experimental: bool = False
    #: The form is a Re-run with tweaks (a ``seed`` of ``keep`` is then the earlier clip's).
    rerun: bool = False
    parent_seed: int | None = None
    #: The Finish panel's smoothing method now (VIDEO-13-RECIPE-RESET: a recipe without the key puts it back).
    smooth_method: str = DEFAULT_SMOOTH_METHOD
    #: And its factor (VIDEO-13-RECIPE-FACTOR), for the same reason.
    smooth_factor: str = DEFAULT_SMOOTH_FACTOR

    @property
    def task(self) -> str:
        """The mode as the table knows it: Several images is Prompt-only motion with a list."""

        return TASK_ANIMATE if self.mode == TASK_BATCH else self.mode


@dataclass(frozen=True)
class ApplyContext:
    """What this PC has: its installed workflow records (as the tab's picker reads them), by workflow id."""

    records: Mapping[str, Mapping[str, Any]]


@dataclass(frozen=True)
class ApplyPlan:
    recipe_id: str
    revision: int
    name: str
    target: str
    sets: tuple[Write, ...]
    skipped: tuple[Skipped, ...]

    def get(self, key: str) -> Write | None:
        return next((item for item in self.sets if item.key == key), None)

    @property
    def recipe_keys(self) -> tuple[str, ...]:
        """The recipe keys that were applied (for the provenance's ``edited`` comparison)."""

        found: list[str] = []
        for item in self.sets:
            if item.recipe_key and item.recipe_key not in found:
                found.append(item.recipe_key)
        return tuple(found)

    def summary(self) -> str:
        """*Filled from "Rain walk": prompt, motion words, length (5.1 s). Not applied: start frame (…).*"""

        if not self.sets:
            text = f"Nothing was filled from “{self.name}”."
        else:
            parts = []
            for item in self.sets:
                extra = "; ".join(part for part in (item.shown, item.note) if part)
                parts.append(item.label.lower() + (f" ({extra})" if extra else ""))
            text = f"Filled from “{self.name}”: " + ", ".join(parts) + "."
        if self.skipped:
            text += " Not applied: " + "; ".join(
                f"{item.label.lower()} ({item.reason})" for item in self.skipped
            )
            text += "."
        return text

    def details(self) -> tuple[str, ...]:
        """One line per write and per skipped value, for the bar's Details."""

        lines = [
            f"{item.label}: " + "; ".join(part for part in (item.shown, item.note) if part)
            if (item.shown or item.note)
            else f"{item.label}: filled."
            for item in self.sets
        ]
        lines += [
            f"Not applied, {item.label}: {item.reason}"
            + (f" (the recipe has {_plain(item.value)})" if _plain(item.value) else "")
            for item in self.skipped
        ]
        return tuple(lines)


def _plain(value: Any) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, str):
        return f"“{value if len(value) <= 40 else value[:37] + '...'}”" if value else ""
    return "" if value is None else str(value)


def _seconds(value: float) -> str:
    return f"{value:.1f} s"


# -- the apply rules, per form --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Rules:
    prompt_label: str
    engine: str  # "" when the recipe's engine is chosen; else why it is not
    preset: str
    motion: str
    length: str  # "legal", "driver" or "" (skipped, with ``length_reason``)
    length_reason: str
    seed: str
    smooth: str
    negative_label: str
    helpers: str
    frame: str
    steps: str
    limits: Mapping[str, int]
    #: RC-3: a row has one prompt, so the recipe's motion words are added to it as ``compose_prompt`` does.
    compose: bool = False
    #: Why a recipe's Avoid is not applied here ("" when it is).
    negative_skip: str = ""
    #: Why a recipe's upscale, Deflicker and their settings are not applied here ("" when they are): the finishing
    #: of a take belongs to the whole take, not to one shot or row.
    finishing: str = ""
    #: Why a recipe's LTX LoRA is not applied here ("" when it is).
    ltx_lora: str = ""


_SHOTS = "Multi-shot takes the shared words and Avoid from a recipe; each shot has its own"
_RULES: Final[Mapping[str, _Rules]] = {
    TASK_ANIMATE: _Rules(
        "Prompt",
        "",
        "",
        "",
        "legal",
        "",
        "",
        "",
        "Avoid",
        "",
        "this form has no start frame",
        "",
        ANIMATE_LIMITS,
    ),  # fmt: skip
    TASK_CONTINUE: _Rules(
        "Scene prompt",
        "a continuation keeps the clip's engine",
        "",
        "",
        "legal",
        "",
        "",
        "",
        "Avoid",
        "",
        "",
        "only Prompt-only motion and Re-run move the movement by a step",
        CONTINUE_LIMITS,
    ),
    TASK_FOLLOW_CLIP: _Rules(
        "Scene and look",
        "not a driving-video engine",
        "",
        "this mode's words box is the driving-video engine's own",
        "driver",
        "",
        "",
        "",
        "Avoid",
        "",
        "this form has no start frame",
        "only Prompt-only motion and Re-run move the movement by a step",
        ANIMATE_LIMITS,
    ),
    TASK_BETWEEN: _Rules(
        "Prompt",
        "not a start-and-end-image engine",
        "this form has no Movement chip",
        "this form has no motion words",
        "legal",
        "",
        "",
        "",
        "Avoid",
        "",
        "this form has no start frame",
        "this form has no Movement chip",
        ANIMATE_LIMITS,
    ),
    TASK_SEQUENCE: _Rules(
        "Shared words",
        _SHOTS + " engine",
        _SHOTS + " movement",
        _SHOTS + " words",
        "",
        _SHOTS + " length",
        _SHOTS + " seed",
        _SHOTS + " smoothing",
        "Avoid",
        _SHOTS + " helpers",
        "this form has no start frame",
        _SHOTS + " movement",
        ANIMATE_LIMITS,
        finishing="finishing is the form's: it is done to the whole sequence, not one shot",
        ltx_lora=_SHOTS + " LoRA",
    ),
    MODE_SHOT: _Rules(
        prompt_label="Shot prompt",
        engine="the engine is the form's, not per shot",
        preset="a shot has no Movement chip of its own",
        motion="",
        length="legal",
        length_reason="",
        seed="",
        smooth="smoothing is the form's: it sets the cuts of the whole sequence, not one shot",
        negative_label="Avoid",
        negative_skip="a shot has no Avoid of its own: the form's Avoid covers every shot",
        helpers="helper LoRAs are the form's, not per shot",
        frame="a shot starts from its keyframe or the shot before, not a hand-off pick",
        steps="a shot has no Movement chip of its own",
        limits=ANIMATE_LIMITS,
        compose=True,
        finishing="finishing is the form's: it is done to the whole sequence, not one shot",
        ltx_lora="the LTX LoRA is the form's, not per shot",
    ),
    MODE_ROW: _Rules(
        prompt_label="Row prompt",
        engine="a Storyboard row keeps the take's engine",
        preset="a Storyboard row has no Movement chip",
        motion="",
        length="",
        length_reason="a Storyboard row has no length of its own",
        seed="",
        smooth="smoothing is not per row: a joined clip's cut smoothing is the take's",
        negative_label="Row negative prompt",
        helpers="helper LoRAs are not per row",
        frame="the hand-off frame is chosen on the take's frame slider, not per row",
        steps="a Storyboard row has no Movement chip",
        limits=CONTINUE_LIMITS,
        compose=True,
        finishing="finishing is not per row: a joined clip is finished as the take",
        ltx_lora="the LTX LoRA is not per row",
    ),
}


class _Plan:
    """The state of one planning pass."""

    def __init__(self, recipe: Any, form: FormFacts, context: ApplyContext) -> None:
        self.recipe = recipe
        self.form = form
        self.context = context
        self.rules = _RULES.get(form.task, _RULES[TASK_ANIMATE])
        self.sets: list[Write] = []
        self.skipped: list[Skipped] = []
        self.engine_id = form.engine_id
        self.preset_id = form.preset_id

    # -- helpers -------------------------------------------------------------------------------------------------

    @property
    def record(self) -> Mapping[str, Any]:
        return self.context.records.get(self.engine_id, {})

    def _visible(self, name: str) -> bool:
        visible = self.record.get("form_visibility")
        return bool(visible.get(name, True)) if isinstance(visible, Mapping) and visible else True

    def add(self, write: Write) -> None:
        self.sets.append(write)

    def skip(self, key: str, value: Any, reason: str, label: str = "") -> None:
        self.skipped.append(Skipped(label or LABELS.get(key, key), value, reason))

    # -- the keys ------------------------------------------------------------------------------------------------

    def engine(self, value: Any) -> None:
        if self.rules.engine:
            self.skip("workflow_id", value, self.rules.engine)
            return
        workflow_id = str(value or "")
        record = self.context.records.get(workflow_id)
        if record is None:
            self.skip("workflow_id", value, f"engine “{workflow_id}” is not installed on this PC")
            return
        name = str(record.get("display_name") or workflow_id)
        tier = picker_tier(record).tier
        if tier == TIER_RETIRED:
            self.skip("workflow_id", value, f"“{name}” is retired from the picker")
            return
        if not eligible_workflows(TASK_ANIMATE, [record]):
            self.skip(
                "workflow_id",
                value,
                f"“{name}” needs a driving video or an end image, which this form does not take",
            )
            return
        if tier == TIER_EXPERIMENTAL_ONLY and not self.form.show_experimental:
            self.add(
                Write(
                    "show_experimental",
                    True,
                    "Show experimental",
                    "workflow_id",
                    "on",
                    f"“{name}” is only offered with it",
                )
            )
        self.engine_id = workflow_id
        self.add(Write("engine", workflow_id, "Engine", "workflow_id", name))

    def preset(self, value: Any) -> None:
        if self.rules.preset:
            self.skip("preset", value, self.rules.preset)
            return
        if str(value) == NO_PRESET_ID:
            self.preset_id = NO_PRESET_ID
            self.add(Write("preset", NO_PRESET_ID, "Movement", "preset", NO_PRESET_LABEL))
            return
        found = preset_by_id(value)
        if found is None:
            self.skip("preset", value, f"motion preset “{value}” is not offered on this PC")
            return
        self.preset_id = found.preset_id
        self.add(Write("preset", found.preset_id, "Movement", "preset", found.label))

    def steps(self, values: Mapping[str, Any]) -> None:
        more, less = values.get("more_motion") is True, values.get("less_motion") is True
        if not (more or less):
            return
        if self.rules.steps:
            for key, asked in (("more_motion", more), ("less_motion", less)):
                if asked:
                    self.skip(key, True, self.rules.steps)
            return
        if more and less:
            self.skip("less_motion", True, "More motion was also set, and it wins")
        base = self.preset_id
        moved, note = ladder_step(base, 1 if more else -1)
        label = LABELS["more_motion" if more else "less_motion"]
        if note:
            self.skip("more_motion" if more else "less_motion", True, note.rstrip(".").lower())
            return
        self.sets = [item for item in self.sets if item.key != "preset"]
        preset = preset_by_id(moved)
        self.preset_id = moved
        self.add(
            Write(
                "preset",
                moved,
                "Movement",
                "more_motion" if more else "less_motion",
                preset.label if preset else NO_PRESET_LABEL,
                f"{label.lower()}: one step from {_preset_name(base)}",
            )
        )

    def length(self, value: Any) -> None:
        if not self.rules.length:
            self.skip("duration_seconds", value, self.rules.length_reason)
            return
        if isinstance(value, bool) or not isinstance(value, int | float):
            self.skip("duration_seconds", value, "not a length in seconds")
            return
        seconds = float(value)
        policy = length_policy(self.record.get("frame_count")) if self.record else None
        if not math.isfinite(seconds) or seconds <= 0:
            self.skip("duration_seconds", value, "a length must be more than 0 seconds")
            return
        if policy is None:
            self.skip("duration_seconds", value, "this engine has a fixed length")
            return
        choice = frames_for_duration(seconds, policy)
        target = seconds * policy.fps
        note = ""
        if target < policy.minimum:
            note = f"moved from {_seconds(seconds)} to {_seconds(choice.seconds)}, the engine's shortest"
        elif target > policy.maximum:
            note = f"moved from {_seconds(seconds)} to {_seconds(choice.seconds)}, the engine's longest"
        elif abs(choice.seconds - seconds) > 0.05:
            note = f"moved from {_seconds(seconds)} to the nearest length the engine offers"
        if self.rules.length == "driver":
            note = note or "the driving video decides how much fits"
        self.add(
            Write(
                "length",
                choice.frames,
                "Length",
                "duration_seconds",
                _seconds(choice.seconds),
                note,
                {"seconds": seconds},
            )
        )

    def text(self, key: str, value: Any) -> None:
        if key == "motion" and self.rules.motion:
            self.skip(key, value, self.rules.motion)
            return
        if key == "negative" and self.rules.negative_skip:
            self.skip(key, value, self.rules.negative_skip)
            return
        if key == "negative" and not self._visible("negative_prompt"):
            self.skip(key, value, "this engine does not read a negative prompt")
            return
        if not isinstance(value, str):
            self.skip(key, value, "not text")
            return
        limit = self.rules.limits[key]
        text = " ".join(value.split())
        if not text:
            return
        note = ""
        if len(text) > limit:
            text, note = text[:limit].rstrip(), f"cut to {limit} characters"
        label = self.rules.prompt_label if key == "prompt" else LABELS[key]
        if key == "negative":
            label = self.rules.negative_label
        write_key = {"prompt": "prompt", "negative": "negative", "motion": "motion"}[key]
        self.add(Write(write_key, text, label, key, "", note))

    def row_prompt(self, values: Mapping[str, Any]) -> None:
        """RC-3: a row has one prompt, so the motion words are added to the scene prompt as ``compose_prompt`` does."""

        parts: dict[str, str] = {}
        for key in ("prompt", "motion"):
            if key not in values:
                continue
            if not isinstance(values[key], str):
                self.skip(key, values[key], "not text")
                continue
            parts[key] = " ".join(values[key].split())
        scene, motion = parts.get("prompt", ""), parts.get("motion", "")
        text = compose_prompt(scene, motion)
        if not text:
            return
        notes = []
        if scene and motion:
            notes.append("the motion words were added to it")
        elif motion:
            notes.append("the recipe's motion words are its prompt")
        limit = self.rules.limits["prompt"]
        if len(text) > limit:
            text = text[:limit].rstrip()
            notes.append(f"cut to {limit} characters")
        self.add(
            Write(
                "prompt",
                text,
                self.rules.prompt_label,
                "prompt" if scene else "motion",
                "",
                "; ".join(notes),
            )
        )

    def seed(self, value: Any) -> None:
        if self.rules.seed:
            self.skip("seed", value, self.rules.seed)
            return
        row = self.form.task in ROW_MODES
        if not row and not self._visible("seed"):
            self.skip("seed", value, "this engine takes no seed")
            return
        if value == "random":
            self.add(Write("seed", "", "Seed", "seed", "new", "a new random seed"))
        elif value == "keep":
            if self.form.rerun and self.form.parent_seed is not None:
                self.add(
                    Write(
                        "seed",
                        str(self.form.parent_seed),
                        "Seed",
                        "seed",
                        str(self.form.parent_seed),
                        "the earlier clip's seed",
                    )
                )
            else:
                self.skip("seed", value, "there is no earlier clip whose seed to keep")
        elif row and type(value) is int and value > ROW_SEED_MAX:
            self.skip("seed", value, f"a row's seed is at most {ROW_SEED_MAX}")
        elif type(value) is int and value >= 0:
            self.add(Write("seed", str(value), "Seed", "seed", str(value)))
        else:
            self.skip("seed", value, "not a seed this form can read")

    def smooth(self, value: Any) -> None:
        if self.rules.smooth:
            self.skip("smooth", value, self.rules.smooth)
        elif isinstance(value, bool):
            self.add(Write("smooth", value, "Smooth playback", "smooth", "on" if value else "off"))
        else:
            self.skip("smooth", value, "not on or off")

    def smooth_choice(self, key: str, value: Any, choices: tuple[tuple[str, str], ...]) -> None:
        """VIDEO-13-RECIPE-METHOD: the smoothing method or factor, written like the smoothing box beside it."""

        label = LABELS[key]
        names = dict(choices)
        text = str(value).strip().lower() if isinstance(value, (str, int)) else ""
        if self.rules.smooth:
            self.skip(key, value, self.rules.smooth)
        elif isinstance(value, bool) or text not in names:
            self.skip(key, value, "not a choice this form has")
        else:
            self.add(Write(key, text, label, key, names[text]))

    def smoothing(self, values: Mapping[str, Any]) -> None:
        if "smooth" in values:
            self.smooth(values["smooth"])
        for key, choices in (
            ("smooth_method", SMOOTH_METHOD_CHOICES),
            ("smooth_factor", SMOOTH_FACTOR_CHOICES),
        ):
            if key in values:
                self.smooth_choice(key, values[key], choices)
        # VIDEO-13-RECIPE-RESET and -FACTOR: a recipe saved before the key (or on the default) resets them too.
        for key, held, default, choices in (
            (
                "smooth_method",
                self.form.smooth_method,
                DEFAULT_SMOOTH_METHOD,
                SMOOTH_METHOD_CHOICES,
            ),
            (
                "smooth_factor",
                self.form.smooth_factor,
                DEFAULT_SMOOTH_FACTOR,
                SMOOTH_FACTOR_CHOICES,
            ),
        ):
            if key not in values and not self.rules.smooth and held != default:
                self.add(Write(key, default, LABELS[key], key, dict(choices)[default]))

    def finishing(self, values: Mapping[str, Any]) -> None:
        """RECIPE-FINISHING-KEYS: upscale, Deflicker, its direction and the number knobs, written like the Finish fold's
        own boxes. A recipe that does not name one leaves the form's alone, and a value this form does not offer is
        named, never replaced."""

        for key in RECIPE_FINISHING_KEYS:
            if key not in values:
                continue
            value, label = values[key], LABELS[key]
            if self.rules.finishing:
                self.skip(key, value, self.rules.finishing)
            elif key in CHOICE_TABLES:
                names = dict(CHOICE_TABLES[key])
                text = str(value).strip().lower() if isinstance(value, str) else ""
                if text in names:
                    self.add(Write(key, text, label, key, names[text]))
                else:
                    self.skip(key, value, "not a choice this form has")
            elif key == "deflicker":
                if isinstance(value, bool):
                    self.add(Write(key, value, label, key, "on" if value else "off"))
                else:
                    self.skip(key, value, "not on or off")
            else:
                number = knob_value(key, value)
                if number is None:
                    low, high = NUMBER_KNOB_RANGES[key]
                    self.skip(key, value, f"not a number from {low:g} to {high:g}")
                else:
                    self.add(Write("knob", number, label, key, f"{number:g}", detail={"key": key}))

    def frame(self, value: Any) -> None:
        if self.rules.frame:
            self.skip("frame", value, self.rules.frame)
        elif value in FRAME_PICKS:
            self.add(Write("frame", value, "Start frame", "frame", str(value)))
        else:
            self.skip("frame", value, "not a hand-off this form offers")

    def helpers(self, values: Mapping[str, Any]) -> None:
        given = {key: value for key, value in values.items() if _HELPER_KEY.match(key)}
        if not given:
            return
        if self.rules.helpers:
            for key, value in given.items():
                self.skip(key, value, self.rules.helpers, _helper_label(key))
            return
        record = self.record
        projection = helper_lora_projection(SimpleNamespace(**record)) if record else None
        if projection is None:
            slots_named = (f"helper_{number}" for number in range(1, MAX_HELPER_SLOTS + 1))
            if all(given.get(key, "none") in ("none", None, "") for key in slots_named):
                return  # "no helpers" is already so on an engine that takes none
            self.skip("helpers", "", "this engine takes no helper LoRAs")
            return
        spec = SimpleNamespace(**record)
        slots: list[dict[str, Any]] = []
        for number in range(1, MAX_HELPER_SLOTS + 1):
            helper_id = given.get(f"helper_{number}", "none")
            if helper_id in ("none", None, ""):
                continue
            slot: dict[str, Any] = {"helper": helper_id}
            slot.update(
                {
                    half: given[f"helper_{number}_{half}"]
                    for half in HALVES
                    if f"helper_{number}_{half}" in given
                }
            )
            label = f"Helper {number}"
            if helper_by_id(helper_id) is None:
                self.skip(
                    f"helper_{number}",
                    helper_id,
                    f"helper “{helper_id}” is not one of this PC's pinned helpers",
                    label,
                )
                continue
            try:
                resolve_helper_loras(spec, [slot])
            except ValueError as why:
                self.skip(f"helper_{number}", helper_id, str(why).rstrip("."), label)
                continue
            slots.append(slot)
        beyond = sorted(
            key
            for key in given
            if (found := _HELPER_KEY.match(key)) and int(found.group(1)) > MAX_HELPER_SLOTS
        )
        for key in beyond:
            self.skip(key, given[key], "this form has only two helper slots", _helper_label(key))
        try:
            resolve_helper_loras(spec, slots)
        except ValueError as why:
            self.skip("helpers", "", str(why).rstrip("."))
            return
        shown = ", ".join(
            f"{helper.label}" for slot in slots if (helper := helper_by_id(slot["helper"]))
        )
        self.add(
            Write(
                "helpers",
                [_panel_slot(slot) for slot in slots],
                "Helper LoRAs",
                "helpers",
                shown or "none",
                "" if slots else "both slots cleared",
            )
        )

    def ltx_lora(self, values: Mapping[str, Any]) -> None:
        """The recipe's LoRA with its strength and file hash, or why it is not used here."""

        if LTX_LORA_RECIPE_NAME not in values:
            return
        name = str(values[LTX_LORA_RECIPE_NAME] or "none")
        if self.rules.ltx_lora:
            self.skip(LTX_LORA_RECIPE_NAME, name, self.rules.ltx_lora)
            return
        slots: list[dict[str, Any]] = []
        if name != "none":
            spec = SimpleNamespace(**self.record)
            if not accepts_ltx_loras(spec):
                self.skip(LTX_LORA_RECIPE_NAME, name, "this engine takes no LTX LoRA")
                return
            slot = {
                "name": name,
                "strength": values.get(LTX_LORA_RECIPE_STRENGTH),
                "sha256": values.get(LTX_LORA_RECIPE_SHA),
            }
            slots = [{key: value for key, value in slot.items() if value not in (None, "")}]
            try:
                resolve_ltx_loras(spec, slots)
            except ValueError as why:
                self.skip(LTX_LORA_RECIPE_NAME, name, str(why).rstrip("."))
                return
        shown = ltx_lora_text(slots) or "none"
        self.add(Write("ltx_loras", slots, "LTX LoRA", LTX_LORA_RECIPE_NAME, shown))


def _helper_label(key: str) -> str:
    found = _HELPER_KEY.match(key)
    if not found:
        return key
    return f"Helper {found.group(1)}" + (f" {found.group(2)}" if found.group(2) else "")


def _preset_name(preset_id: str) -> str:
    preset = preset_by_id(preset_id)
    return preset.label if preset else NO_PRESET_LABEL


def _panel_slot(slot: Mapping[str, Any]) -> dict[str, Any]:
    """The Helper LoRAs panel's own form of one slot (``restore`` fills a default for a half left out)."""

    return {"helper": slot["helper"], **{half: slot.get(half) for half in HALVES}}


def plan(recipe: Any, form: FormFacts, context: ApplyContext) -> ApplyPlan:
    """The writes ``recipe`` makes into ``form`` and what it leaves out, each with its reason (see the module doc)."""

    values = dict(recipe.values)
    run = _Plan(recipe, form, context)
    if "workflow_id" in values:
        run.engine(values["workflow_id"])
    if "preset" in values:
        run.preset(values["preset"])
    run.steps(values)
    if "duration_seconds" in values:
        run.length(values["duration_seconds"])
    if run.rules.compose:
        run.row_prompt(values)
        if "negative" in values:
            run.text("negative", values["negative"])
    else:
        for key in ("motion", "prompt", "negative"):
            if key in values:
                run.text(key, values[key])
    if "seed" in values:
        run.seed(values["seed"])
    run.smoothing(values)
    run.finishing(values)
    run.helpers(values)
    run.ltx_lora(values)
    if "frame" in values:
        run.frame(values["frame"])
    for key, value in values.items():
        if key not in _RECIPE_KEYS and not _HELPER_KEY.match(key):
            run.skip(
                key, value, "this PC's clip form no longer has this setting", key.replace("_", " ")
            )
    order = {name: index for index, name in enumerate(WRITE_ORDER)}
    sets = tuple(sorted(run.sets, key=lambda item: order[item.key]))
    return ApplyPlan(
        str(recipe.recipe_id),
        int(recipe.revision),
        str(recipe.name),
        str(recipe.target),
        sets,
        tuple(run.skipped),
    )


# -- Save as recipe -----------------------------------------------------------------------------------------------


#: The keys of the three recipe forms (``recipe_forms.clip_form``; a test keeps them equal), helpers apart.
TARGET_KEYS: Final[Mapping[str, frozenset[str]]] = {
    "make_video": frozenset(
        {
            "workflow_id", "duration_seconds", "preset", "motion", "prompt", "negative", "seed", "smooth",
            "smooth_method", "smooth_factor", *RECIPE_FINISHING_KEYS,
        }
    ),
    "rerun_clip": frozenset(
        {"preset", "duration_seconds", "motion", "prompt", "negative", "seed", "more_motion", "less_motion"}
    ),
    "continue_clip": frozenset(
        {"prompt", "negative", "motion", "frame", "duration_seconds", "smooth"}
    ),
}  # fmt: skip
TARGET_LABELS: Final[Mapping[str, str]] = {
    "make_video": "Make a clip",
    "rerun_clip": "Again with changes",
    "continue_clip": "Continue clip",
}


@dataclass(frozen=True)
class SaveFacts:
    """What the form holds, read by the tab (see ``VideoRecipeHost.save_facts``)."""

    mode: str
    rerun: bool = False
    engine_id: str = ""
    #: The workflow ids the Make a clip recipe form offers (``recipe_forms.clip_form("make_video")``).
    engine_choices: Collection[str] = ()
    #: The length in seconds when the operator chose it (a length the engine suggested is not saved).
    length_seconds: float | None = None
    preset_id: str = NO_PRESET_ID
    motion: str = ""
    #: The scene prompt as typed, never the composed one.
    prompt: str = ""
    negative: str = ""
    seed: str = ""
    smooth: bool | None = None
    #: The smoothing method and factor as the form holds them (``rife`` and ``auto`` are the defaults, left out).
    smooth_method: str = DEFAULT_SMOOTH_METHOD
    smooth_factor: str = DEFAULT_SMOOTH_FACTOR
    #: RECIPE-FINISHING-KEYS: the Finish fold's upscale choice (``off``, ``seedvr2``, ``relayvsr``), Deflicker box and
    #: the typed knob texts (blank = the pass's own value) with the direction key, as the form holds them.
    upscale: str = DEFAULT_UPSCALE
    deflicker: bool = DEFAULT_DEFLICKER
    finishing_knobs: Mapping[str, Any] = field(default_factory=dict)
    #: The helper slots in the panel's form (``[{"helper", "high", "low"}]``).
    helpers: Sequence[Mapping[str, Any]] = ()
    #: The form offers helper slots, so an empty choice is "none" and is kept: a new clip starts with two.
    helpers_offered: bool = False
    #: The LTX LoRA panel's slot (``[{"name", "strength", "sha256"}]``; no hash when it was just picked).
    ltx_loras: Sequence[Mapping[str, Any]] = ()
    #: ``sharpest`` or ``last`` when the Continue hand-off is one of those; empty otherwise (a chosen frame).
    frame: str = ""
    #: Settings the form holds that no recipe key can keep, by name ("Loop", "Driving video").
    unsaved: Sequence[str] = ()


@dataclass(frozen=True)
class SavePlan:
    target: str
    values: dict[str, Any]
    #: ``(label, reason)`` for what the form holds that the recipe does not keep.
    not_saved: tuple[tuple[str, str], ...]

    def not_saved_text(self) -> str:
        if not self.not_saved:
            return ""
        return (
            "Not saved in recipes: "
            + "; ".join(
                f"{label.lower()} ({reason})" if reason else label.lower()
                for label, reason in self.not_saved
            )
            + "."
        )


def save_target(mode: str, rerun: bool) -> str:
    """``continue_clip`` in Continue and for a Storyboard row, ``rerun_clip`` during a re-run, else ``make_video``
    (which a Multi-shot shot is too)."""

    if mode in (TASK_CONTINUE, MODE_ROW):
        return "continue_clip"
    return "rerun_clip" if rerun and mode in (TASK_ANIMATE, TASK_BATCH) else "make_video"


def _keep_smoothing(facts: SaveFacts, keep: Callable[[str, Any], None]) -> None:
    """The smoothing keys of a save. Only a method or factor off the default is kept, so a RIFE/auto recipe is the
    one it always was."""

    if facts.smooth is not None:
        keep("smooth", bool(facts.smooth))
    if facts.smooth_method and facts.smooth_method != DEFAULT_SMOOTH_METHOD:
        keep("smooth_method", facts.smooth_method)
    if facts.smooth_factor and facts.smooth_factor != DEFAULT_SMOOTH_FACTOR:
        keep("smooth_factor", facts.smooth_factor)


def _keep_finishing(
    facts: SaveFacts, keep: Callable[..., None], left: list[tuple[str, str]], why: str = ""
) -> None:
    """RECIPE-FINISHING-KEYS: the finishing keys of a save, each only when off its default so a recipe made with the
    Finish fold untouched is the one it always was. A knob counts only while its pass is on (the job ignores it
    otherwise). ``why`` is given where the form's finishing is not the recipe's to keep (a shot or a row): what is
    chosen is then named as not saved, and nothing is kept."""

    chosen: list[tuple[str, Any]] = []
    if facts.upscale and facts.upscale != DEFAULT_UPSCALE:
        chosen.append(("upscale", facts.upscale))
    if facts.deflicker:
        chosen.append(("deflicker", True))
        direction = facts.finishing_knobs.get("deflicker_direction")
        if direction and direction != CHOICE_DEFAULTS["deflicker_direction"]:
            chosen.append(("deflicker_direction", direction))
    for row in NUMBER_KNOBS:
        key = row[0]
        text = str(facts.finishing_knobs.get(key) or "").strip()
        on = facts.deflicker if key.startswith("deflicker_") else facts.upscale == "relayvsr"
        if not text or not on:
            continue
        number = knob_value(key, text)
        if number is None:
            low, high = NUMBER_KNOB_RANGES[key]
            left.append((LABELS[key], f"not a number from {low:g} to {high:g}"))
        elif number != row[5]:
            chosen.append((key, number))
    for key, value in chosen:
        if why:
            left.append((LABELS[key], why))
        else:
            keep(key, value)


def values_to_save(facts: SaveFacts) -> SavePlan:
    """The recipe values the form stands for (RECIPES-2's terms) and what no recipe key keeps."""

    task = TASK_ANIMATE if facts.mode == TASK_BATCH else facts.mode
    target = save_target(task, facts.rerun)
    allowed = TARGET_KEYS[target]
    form = TARGET_LABELS[target]
    values: dict[str, Any] = {}
    left: list[tuple[str, str]] = []

    def keep(key: str, value: Any, label: str = "") -> None:
        if key in allowed:
            values[key] = value
        else:
            left.append((label or LABELS[key], f"a {form} recipe has no such setting"))

    if task in ROW_MODES:
        return _row_values(facts, task, target, values, keep, left)
    if task == TASK_SEQUENCE:
        # The shared words and Avoid only: each shot has its own words, length and seed.
        if facts.prompt.strip():
            values["prompt"] = _flat(facts.prompt)
        if facts.negative.strip():
            values["negative"] = _flat(facts.negative)
        left.append(("Shots", "each shot has its own words, length and seed"))
        _keep_finishing(facts, keep, left, _rules_for(task).finishing)
        return SavePlan(target, values, (*left, *((name, "") for name in facts.unsaved)))

    if task == TASK_ANIMATE and target == "make_video":
        if facts.engine_id and facts.engine_id in set(facts.engine_choices):
            values["workflow_id"] = facts.engine_id
        elif facts.engine_id:
            left.append(("Engine", "not an engine Make a clip recipes offer"))
    elif facts.engine_id and task in (TASK_FOLLOW_CLIP, TASK_BETWEEN):
        left.append(("Engine", "not an engine Make a clip recipes offer"))
    if facts.length_seconds is not None:
        keep("duration_seconds", round(float(facts.length_seconds), 1), "Length")
    if facts.preset_id and facts.preset_id != NO_PRESET_ID:
        if task == TASK_BETWEEN:
            left.append(("Movement", "this form has no Movement chip"))
        else:
            keep("preset", facts.preset_id)
    if facts.motion.strip():
        if task == TASK_FOLLOW_CLIP:
            left.append(("Motion words", "this box is the driving-video engine's own prompt"))
        elif task == TASK_BETWEEN:
            left.append(("Motion words", "this form has no motion words"))
        else:
            keep("motion", _flat(facts.motion))
    if facts.prompt.strip():
        keep("prompt", _flat(facts.prompt))
    if facts.negative.strip():
        keep("negative", _flat(facts.negative))
    if facts.seed.strip().isdigit():
        keep("seed", int(facts.seed.strip()))
    _keep_smoothing(facts, keep)
    if facts.frame:
        keep("frame", facts.frame)
    for number, slot in enumerate(facts.helpers[:MAX_HELPER_SLOTS], start=1):
        values[f"helper_{number}"] = str(slot["helper"])
        for half in HALVES:
            strength = _number(slot.get(half))
            if strength is not None:
                values[f"helper_{number}_{half}"] = strength
    _keep_ltx_lora(facts, values)
    _keep_finishing(facts, keep, left)
    left.extend((name, "") for name in facts.unsaved)
    if values and facts.helpers_offered and not facts.helpers:
        values["helper_1"] = "none"
    return SavePlan(target, values, tuple(left))


def _keep_ltx_lora(facts: SaveFacts, values: dict[str, Any]) -> None:
    for slot in facts.ltx_loras[:1]:
        values[LTX_LORA_RECIPE_NAME] = str(slot["name"])
        weight = _number(slot.get("strength"))
        if weight is not None:
            values[LTX_LORA_RECIPE_STRENGTH] = weight
        # Empty for a fresh pick: the save then freezes the file as it is now.
        values[LTX_LORA_RECIPE_SHA] = str(slot.get("sha256") or "")


def _row_values(
    facts: SaveFacts,
    task: str,
    target: str,
    values: dict[str, Any],
    keep: Callable[..., None],
    left: list[tuple[str, str]],
) -> SavePlan:
    """RC-3: what one Multi-shot shot or one Storyboard row stands for. A shot is saved as a Make a clip recipe (prompt,
    length, seed); a Storyboard row as a Continue clip recipe (prompt, Avoid), which has no seed key."""

    if facts.prompt.strip():
        keep("prompt", _flat(facts.prompt))
    if task == MODE_ROW and facts.negative.strip():
        keep("negative", _flat(facts.negative))
    if facts.length_seconds is not None and task == MODE_SHOT:
        keep("duration_seconds", round(float(facts.length_seconds), 1), "Length")
    if facts.seed.strip().isdigit():
        keep("seed", int(facts.seed.strip()))
    _keep_finishing(facts, keep, left, _rules_for(task).finishing)
    left.extend((name, "") for name in facts.unsaved)
    return SavePlan(target, values, tuple(left))


def _rules_for(task: str) -> _Rules:
    return _RULES.get(task, _RULES[TASK_ANIMATE])


def _flat(text: str) -> str:
    return " ".join(text.split())


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


# -- provenance ----------------------------------------------------------------------------------------------------


def recipe_record(recipe_id: str, revision: int, edited: Iterable[str] = ()) -> dict[str, Any]:
    """The form state's ``recipe`` member: which revision filled the form, and which applied keys were edited since."""

    return {"id": str(recipe_id), "revision": int(revision), "edited": sorted(set(edited))}


def edited_keys(applied: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    """The applied recipe keys whose value in the form is no longer the one that was applied."""

    return sorted(key for key, value in applied.items() if current.get(key) != value)


def normalize_recipe_record(value: Any) -> dict[str, Any] | None:
    """The record as the NJR freezes it (id, revision, edited keys), or ``None``. Never raises, never refuses a job."""

    if not isinstance(value, Mapping):
        return None
    recipe_id, revision = value.get("id"), value.get("revision")
    if not isinstance(recipe_id, str) or not _TOKEN.match(recipe_id):
        return None
    if type(revision) is not int or revision < 1:
        return None
    edited = value.get("edited")
    keys = (
        sorted({key for key in edited if isinstance(key, str) and _TOKEN.match(key)})[:_EDITED_MAX]
        if isinstance(edited, list | tuple)
        else []
    )
    return {"id": recipe_id, "revision": revision, "edited": keys}


__all__ = [
    "ANIMATE_LIMITS",
    "CONTINUE_LIMITS",
    "FRAME_PICKS",
    "LABELS",
    "MODE_ROW",
    "MODE_SHOT",
    "ROW_MODES",
    "ROW_SEED_MAX",
    "RECIPE_FIELD",
    "TARGET_KEYS",
    "TARGET_LABELS",
    "WRITE_ORDER",
    "ApplyContext",
    "ApplyPlan",
    "FormFacts",
    "SaveFacts",
    "SavePlan",
    "Skipped",
    "Write",
    "edited_keys",
    "normalize_recipe_record",
    "plan",
    "recipe_record",
    "save_target",
    "values_to_save",
]
