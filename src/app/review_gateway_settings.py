"""PHONE-REWORK-KNOBS: the settings a phone may adjust on a rework, and what each one does.

One table is the whole authority: it names, per rework action, what the phone may change, its technical bounds, and
where the value goes in the stage config the existing builders compile. The phone renders these descriptors without
knowing any key, so a new control is a table entry. A request is untrusted input, checked by the shared validator
(``phone_control.validate``) against this table's own bounds. Nothing here builds or edits a job: it describes the
overrides the compilers are given and reads back what a compiled job will run with.

Pure functions; no I/O.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.validate import (
    SEED_MAX,
    TEXT_MAX,
    SettingError,
    unsafe_file_tag,
    validate_settings,
)
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.phone_settings_provenance import (
    PHONE_SETTINGS_CHANGES_KEY,
    PHONE_SETTINGS_KEY,
    PHONE_SETTINGS_VERSION_KEY,
)
from src.pipeline.sampling_lock import LOCK_METADATA_KEY, lock_manifest_block
from src.utils.picker_order import in_picker_order

#: The version of the descriptor set. It is recorded on every adjusted job, so History and Learning can tell which
#: bounds and bindings a value was chosen under.
SETTINGS_VERSION = 1
PROMPT_EXTRA_MAX = TEXT_MAX
MAX_CHOICE_ITEMS = 100
MAX_CHOICE_LENGTH = 80


@dataclass(frozen=True)
class Setting:
    key: str
    label: str
    kind: str  # number | integer | choice | seed | text
    help: str = ""
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    #: The stage block the value goes in, its key there, and the flat config key the builder reads first.
    block: str = ""
    config_key: str = ""
    flat_key: str = ""
    #: What the backend uses when the job names no value.
    fallback: Any = None


def _img2img(key: str, config_key: str, **options: Any) -> Setting:
    return Setting(
        key, block="img2img", config_key=config_key, flat_key=f"img2img_{config_key}", **options
    )


_REWORK_IMG2IMG: tuple[Setting, ...] = (
    _img2img(
        "denoise",
        "denoising_strength",
        label="Denoise",
        kind="number",
        minimum=0.05,
        maximum=1.0,
        step=0.05,
        help="How much the picture may change. Higher means more change.",
        fallback=0.3,
    ),
    _img2img(
        "cfg",
        "cfg_scale",
        label="CFG",
        kind="number",
        minimum=1,
        maximum=15,
        step=0.5,
        help="How closely to follow the prompt.",
        fallback=7.0,
    ),
    _img2img(
        "steps",
        "steps",
        label="Steps",
        kind="integer",
        minimum=4,
        maximum=80,
        step=1,
        help="More steps take longer and can add detail.",
        fallback=15,
    ),
    _img2img(
        "sampler",
        "sampler_name",
        label="Sampler",
        kind="choice",
        help="The sampling method, from Forge's list.",
        fallback="",
    ),
    Setting(
        "seed",
        label="Seed",
        kind="seed",
        help="Keep leaves the seed as today; a number repeats a result exactly.",
        block="img2img",
        config_key="seed",
        fallback=-1,
    ),
    Setting(
        "prompt_extra",
        label="Add to prompt",
        kind="text",
        help="Words added to the prompt for this rework only.",
    ),
)


def _adetailer(
    prefix: str, label: str, confidence: float, cfg: float, steps: int
) -> tuple[Setting, ...]:
    """One ADetailer pass: ``prefix`` is ``adetailer`` (face) or ``adetailer_hands``."""

    short = "ad" if prefix == "adetailer" else "ad_hands"
    named = (lambda name: f"{label} {name.lower()}") if label else (lambda name: name)
    return (
        Setting(
            f"{short}_denoise",
            named("Denoise"),
            "number",
            "How much the redrawn area may change.",
            0.05,
            1.0,
            0.05,
            "adetailer",
            f"{prefix}_denoise",
            "adetailer_denoising_strength" if short == "ad" else "",
            0.32 if short == "ad" else 0.25,
        ),
        Setting(
            f"{short}_cfg",
            named("CFG"),
            "number",
            "How closely the redraw follows the prompt.",
            1,
            15,
            0.5,
            "adetailer",
            f"{prefix}_cfg",
            "adetailer_cfg_scale" if short == "ad" else "",
            cfg,
        ),
        Setting(
            f"{short}_steps",
            named("Steps"),
            "integer",
            "More steps take longer and can add detail.",
            4,
            80,
            1,
            "adetailer",
            f"{prefix}_steps",
            "adetailer_steps" if short == "ad" else "",
            steps,
        ),
        Setting(
            f"{short}_confidence",
            named("Confidence"),
            "number",
            "How sure the detector must be. Lower finds more.",
            0.05,
            0.95,
            0.01,
            "adetailer",
            f"{prefix}_confidence",
            "",
            confidence,
        ),
    )


_FACE = _adetailer("adetailer", "", 0.35, 5.5, 14)
_HANDS = _adetailer("adetailer_hands", "", 0.30, 5.0, 12)

SETTINGS: Mapping[str, tuple[Setting, ...]] = {
    "another_model": _REWORK_IMG2IMG,
    "aspect_ratio": _REWORK_IMG2IMG,
    "fix_face": _FACE,
    "fix_hands": _HANDS,
    "fix_both": (
        *_adetailer("adetailer", "Face", 0.35, 5.5, 14),
        *_adetailer("adetailer_hands", "Hands", 0.30, 5.0, 12),
    ),
}

#: One plain line under the fields: what to try next. Static text; no AI.
HINTS: Mapping[str, str] = {
    "another_model": "Not enough change? Raise Denoise. Lost the face or pose? Lower Denoise or raise Steps.",
    "aspect_ratio": "New space looks wrong? Try a new seed or add words about it. Visible seam? Raise Steps.",
    "fix_face": "Barely changed? Raise Denoise. Not the same face? Lower Denoise. Face missed? Lower Confidence.",
    "fix_hands": "Barely changed? Raise Denoise. Hands look worse? Lower Denoise. Hand missed? Lower Confidence.",
    "fix_both": "Barely changed? Raise Denoise. Looks worse? Lower Denoise. Something missed? Lower Confidence.",
}


# -- descriptors ------------------------------------------------------------------------------------------------------


def listed_samplers(samplers: Sequence[Any]) -> tuple[str, ...]:
    """Sampler names the phone may pick: bounded, plain, without separators that would make one look like a path."""

    names = (str(getattr(entry, "name", entry) or "").strip() for entry in samplers)
    return tuple(
        dict.fromkeys(
            name
            for name in names
            if 0 < len(name) <= MAX_CHOICE_LENGTH and name.isprintable() and "\\" not in name
        )
    )[:MAX_CHOICE_ITEMS]


#: The stage keys a model's sampling lock fixes; denoise, confidence and seed stay the owner's.
_LOCKABLE_SUFFIXES = ("sampler_name", "steps", "cfg_scale", "_cfg")


def locked_settings(action: str, record: NormalizedJobRecord) -> dict[str, str]:
    """``{setting key: why}`` for the settings ``record``'s sampling lock fixes (Z-Image Turbo)."""

    table = SETTINGS.get(action, ())
    found = lock_manifest_block(record.extra_metadata).get(LOCK_METADATA_KEY)
    if not table or not found or table[0].block not in found.get("stages", ()):
        return {}
    why = f"{str(found.get('note', ''))[:1].upper()}{str(found.get('note', ''))[1:]}."
    return {
        setting.key: why for setting in table if setting.config_key.endswith(_LOCKABLE_SUFFIXES)
    }


def _sendable(value: float) -> bool:
    """Whether a reply can carry it: the gateway refuses an infinite or absurd number, and with it the answer."""

    return math.isfinite(value) and abs(value) <= 10**12


def _shown_seed(value: Any) -> str:
    text = str(value) if type(value) in (int, str) else ""
    return text if text.isascii() and text.isdigit() and len(text) <= 19 else "random"


def descriptors(
    action: str,
    *,
    samplers: Sequence[str] = (),
    defaults: Mapping[str, Any] | None = None,
    locked: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    """What the phone renders for ``action``; ``None`` when it has nothing to adjust.

    ``defaults`` are the values one compiled job would run with (``effective_values``), so they are per image. The
    catalog published for an absent PC has none: it cannot know which image the owner will ask about. ``locked``
    (``locked_settings``) are shown as fixed, with why, and cannot be edited.
    """

    table = SETTINGS.get(action)
    if table is None:
        return None
    listed = list(listed_samplers(samplers))
    entries: list[dict[str, Any]] = []
    for setting in table:
        if locked and setting.key in locked:
            value = (defaults or {}).get(setting.key)
            shown = {} if value is None else {"default": value}
            entries.append(
                entry(setting.key, setting.label, "fixed", help=locked[setting.key], **shown)
            )
            continue
        if setting.kind == "choice" and not listed:
            continue  # nothing to pick from while the backend lists none
        options: dict[str, Any] = {}
        if setting.kind == "choice":
            # The id is the sampler's own name.
            options["choices"] = [choice_entry(name) for name in in_picker_order(listed)]
        if setting.kind == "text":
            options.update(max_length=PROMPT_EXTRA_MAX, default="")
        elif setting.kind == "seed":
            options["default"] = "keep"
        elif defaults is not None:
            value = defaults.get(setting.key)
            if setting.kind == "choice":
                if isinstance(value, str) and value:
                    options["default"] = value[:MAX_CHOICE_LENGTH]
            elif (
                isinstance(value, int | float) and not isinstance(value, bool) and _sendable(value)
            ):
                options["default"] = round(value, 4) if isinstance(value, float) else value
        built = entry(
            setting.key,
            setting.label,
            setting.kind,
            minimum=setting.minimum,
            maximum=setting.maximum,
            step=setting.step,
            help=setting.help,
            **options,
        )
        if setting.kind == "seed" and defaults is not None:
            built["default_label"] = _shown_seed(defaults.get(setting.key))
        entries.append(built)
    return {
        "action": action,
        "settings_version": SETTINGS_VERSION,
        "hint": HINTS[action],
        "settings": entries,
    }


# -- validation -------------------------------------------------------------------------------------------------------


def clean(
    action: str, requested: Mapping[str, Any], *, samplers: Sequence[str] = ()
) -> tuple[dict[str, Any], frozenset[str]]:
    """``(values, keys moved to a bound)`` of one request. A value that asks for today's behaviour is left out."""

    listed = list(listed_samplers(samplers))
    entries = [
        entry(
            setting.key,
            setting.label,
            setting.kind,
            minimum=setting.minimum,
            maximum=setting.maximum,
            choices=listed if setting.kind == "choice" else None,
            max_length=PROMPT_EXTRA_MAX if setting.kind == "text" else None,
        )
        for setting in SETTINGS.get(action, ())
    ]
    outcome = validate_settings(setting_set(action, entries, version=SETTINGS_VERSION), requested)
    return outcome.values, outcome.clamped


# -- what a compiled job runs with -------------------------------------------------------------------------------------


def _first(*values: Any) -> Any:
    return next((value for value in values if value is not None), None)


def _job_values(action: str, record: NormalizedJobRecord) -> dict[str, Any]:
    """What ``record`` itself names for each setting of ``action``, ``None`` where the backend's default applies.

    The stage's ``extra`` is laid over its fields, then the runner passes the stage's steps, CFG and sampler on top
    (``PipelineRunner._execute_image_backend``); a test holds this equal to the executor config.
    """

    table = SETTINGS.get(action, ())
    if not table:
        return {}
    stage = next(item for item in record.stage_chain if item.stage_type == table[0].block)
    fields = stage.to_dict()
    merged = {**fields, **(fields.pop("extra", None) or {})}
    found: dict[str, Any] = {}
    if stage.stage_type == "img2img":
        for name in ("steps", "cfg_scale", "sampler_name"):
            if fields.get(name):
                merged[name] = fields[name]
    for setting in table:
        if setting.kind == "text":
            continue
        if setting.kind == "seed":
            config = record.config
            nested = config.get("txt2img")
            found[setting.key] = _first(
                record.seed,
                nested.get("seed") if isinstance(nested, Mapping) else None,
                config.get("seed"),
                merged.get("seed"),
            )
            continue
        found[setting.key] = merged.get(setting.config_key)
    return found


def effective_values(action: str, record: NormalizedJobRecord) -> dict[str, Any]:
    """The value of every setting of ``action`` as ``record`` will run, by the runner's own precedence."""

    named = _job_values(action, record)
    return {
        setting.key: _first(named[setting.key], setting.fallback)
        for setting in SETTINGS.get(action, ())
        if setting.key in named
    }


# -- what the source picture was made with ------------------------------------------------------------------------------


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _stages(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The stages recorded in an image, oldest first."""

    history = payload.get("stage_history")
    entries = list(history) if isinstance(history, list) else []
    return [_mapping(entry) for entry in (*entries, payload.get("stage_manifest"))]


def _adetailer_args(config: Mapping[str, Any], position: int) -> Mapping[str, Any]:
    """One pass's recorded arguments (2 face, 3 hands), only when that pass ran."""

    scripts = _mapping(_mapping(config.get("alwayson_scripts")).get("ADetailer")).get("args")
    if not isinstance(scripts, list) or len(scripts) <= position:
        return {}
    args = _mapping(scripts[position])
    return args if args.get("ad_tab_enable") else {}


_ADETAILER_ARGS = {
    "denoise": "ad_denoising_strength",
    "cfg": "ad_cfg_scale",
    "steps": "ad_steps",
    "confidence": "ad_confidence",
}
_PAYLOAD_KEYS = {
    "denoise": "denoising_strength",
    "cfg": "cfg_scale",
    "steps": "steps",
    "sampler": "sampler_name",
}


def recorded_values(action: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """What the picture's own embedded metadata says it was made with, for the settings of ``action``.

    ``payload`` is untrusted file content: only plain values of the right type are taken. The image settings come
    from the latest stage that generated the picture (txt2img or img2img; denoise only from img2img), an ADetailer
    pass's from the latest recorded ADetailer stage.
    """

    stages = _stages(payload)
    generated: Mapping[str, Any] = next(
        (item for item in reversed(stages) if item.get("stage") in ("txt2img", "img2img")), {}
    )
    detailed: Mapping[str, Any] = next(
        (item for item in reversed(stages) if item.get("stage") == "adetailer"), {}
    )
    found: dict[str, Any] = {}
    for setting in SETTINGS.get(action, ()):
        value: Any = None
        if setting.block == "adetailer":
            hands = setting.key.startswith("ad_hands_")
            args = _adetailer_args(_mapping(detailed.get("config")), 3 if hands else 2)
            value = args.get(_ADETAILER_ARGS.get(setting.key.rsplit("_", 1)[-1], ""))
        elif setting.kind == "seed":
            value = _mapping(generated.get("seeds")).get("final_seed")
            value = None if value == -1 else value
        elif setting.key in _PAYLOAD_KEYS and (
            setting.key != "denoise" or generated.get("stage") == "img2img"
        ):
            value = _mapping(generated.get("config")).get(_PAYLOAD_KEYS[setting.key])
        wanted = str if setting.kind == "choice" else (int, float)
        if isinstance(value, wanted) and not isinstance(value, bool):
            found[setting.key] = value
    return found


def resolved_values(
    action: str, record: NormalizedJobRecord, recorded: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    """``settings_resolved``: per setting, the picture's own value (``recorded``), or else what ``record`` will use,
    from the desktop's settings (``desktop``) or the backend's default (``default``)."""

    named = _job_values(action, record)
    found: dict[str, dict[str, Any]] = {}
    for setting in SETTINGS.get(action, ()):
        if setting.key not in named:
            continue
        source = "recorded"
        value = recorded.get(setting.key)
        if value is None:
            source = "desktop" if named[setting.key] is not None else "default"
            value = _first(named[setting.key], setting.fallback)
        if setting.kind == "seed" and value in (None, -1):
            value = "random"
        if isinstance(value, str) and value:
            found[setting.key] = {"value": value[:MAX_CHOICE_LENGTH], "source": source}
        elif isinstance(value, int | float) and not isinstance(value, bool) and _sendable(value):
            shown = round(value, 4) if isinstance(value, float) else value
            found[setting.key] = {"value": shown, "source": source}
    return found


def _same(left: Any, right: Any) -> bool:
    if isinstance(left, int | float) and isinstance(right, int | float):
        return math.isclose(left, right, abs_tol=1e-6)
    return bool(left == right)


def changed_values(
    values: Mapping[str, Any], clamped: frozenset[str], before: Mapping[str, Any]
) -> dict[str, Any]:
    """The values that change something: one equal to today's is dropped (unless it had to be clamped to get there)."""

    return {
        key: value
        for key, value in values.items()
        if key in clamped
        or key not in before
        or not _same(before[key], -1 if value == "random" else value)
    }


def _shown(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def change_entries(
    action: str,
    before: Mapping[str, Any],
    values: Mapping[str, Any],
    clamped: frozenset[str],
) -> tuple[dict[str, str], ...]:
    """The summary's ``changes`` (PHONE-CONTROL 5.5): ``{key, label, from, to, note}``, one a changed setting.

    ``from`` is empty for added words; ``note`` is there only when it says something.
    """

    entries = []
    for setting in SETTINGS.get(action, ()):
        if setting.key not in values:
            continue
        value = values[setting.key]
        old = before.get(setting.key)
        if setting.kind == "text":
            was, now = "", str(value)
        elif setting.kind == "seed":
            was, now = _shown_seed(old), str(value)
        else:
            was, now = _shown(old) or "-", _shown(value)
        entry = {"key": setting.key, "label": setting.label, "from": was, "to": now}
        if setting.key in clamped:
            entry["note"] = "clamped"
        entries.append(entry)
    return tuple(entries)


def change_line(entry: Mapping[str, str]) -> str:
    """ "Denoise 0.35 → 0.55": the line a job records, for More info and the compare view."""

    note = " (clamped)" if entry.get("note") == "clamped" else ""
    if not entry["from"]:
        return f"{entry['label']}{note}: “{entry['to']}”"
    return f"{entry['label']} {entry['from']} → {entry['to']}{note}"


# -- what the compilers are given --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReworkAdjustment:
    """What the phone changed, in the compilers' terms. An unadjusted rework is compiled without one."""

    #: Merged over the source's own config before the builder runs: the stage block and the flat keys it reads first.
    overrides: Mapping[str, Any] = field(default_factory=dict)
    prompt_extra: str = ""
    #: Added to the job's provenance by the builder.
    metadata: Mapping[str, Any] = field(default_factory=dict)
    #: Canvas extension takes its strength as a setting of its own.
    denoise: float | None = None


def adjustment(action: str, values: Mapping[str, Any], lines: Sequence[str]) -> ReworkAdjustment:
    overrides: dict[str, Any] = {}
    extra = ""
    denoise = None
    for setting in SETTINGS.get(action, ()):
        if setting.key not in values:
            continue
        value = values[setting.key]
        if setting.kind == "text":
            extra = value
            continue
        block = overrides.setdefault(setting.block, {})
        if setting.kind == "seed":
            seed = -1 if value == "random" else value
            # The runner reads the seed from txt2img, then the job config, then the stage.
            block["seed"] = overrides["seed"] = seed
            overrides.setdefault("txt2img", {})["seed"] = seed
            continue
        block[setting.config_key] = value
        if setting.flat_key:
            overrides[setting.flat_key] = value
        if setting.key == "denoise":
            denoise = value
    return ReworkAdjustment(
        overrides,
        extra,
        {
            PHONE_SETTINGS_KEY: dict(values),
            PHONE_SETTINGS_VERSION_KEY: SETTINGS_VERSION,
            PHONE_SETTINGS_CHANGES_KEY: list(lines),
        },
        denoise,
    )


def applied(action: str, values: Mapping[str, Any], record: NormalizedJobRecord) -> bool:
    """Whether ``record`` runs with every value asked for. A change the compiler dropped must never be silent."""

    found = effective_values(action, record)
    for key, value in values.items():
        if key == "prompt_extra":
            if value not in record.positive_prompt:
                return False
        elif not _same(found.get(key), -1 if value == "random" else value):
            return False
    return True


__all__ = [
    "HINTS",
    "PROMPT_EXTRA_MAX",
    "SEED_MAX",
    "SETTINGS",
    "SETTINGS_VERSION",
    "ReworkAdjustment",
    "Setting",
    "SettingError",
    "adjustment",
    "applied",
    "change_entries",
    "change_line",
    "changed_values",
    "clean",
    "descriptors",
    "effective_values",
    "listed_samplers",
    "locked_settings",
    "recorded_values",
    "resolved_values",
    "unsafe_file_tag",
]
