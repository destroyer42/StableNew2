"""PHONE-CONTROL P3 (CTL-PACKS): the ``run_pack`` control, running rows of one of the PC's packs from the phone.

The request names a pack by its opaque id and file digest (``sections_packs``), the rows (numbered from 1), the words
the owner changed for this run (``row_edits``) and the run's settings. The compile is the Operator Site's
(``PhonePreviewHost.compile_pack``: the desktop's current pack settings, the pack's saved config, the native Preview
compiler) with the Site's typed overrides (``site_create_settings``), the stages switched on or off and the edited rows
handed to the pack builder as this run's rows, with a run-only Matrix for a row whose variations the owner changed
(``row_slots``, ``pack_variations``). Equal values give the Site's jobs. The pack file is never written (owner
decision Q2) and the desktop's saved settings are never changed (Q3).

Numbers outside their bounds are clamped and shown; a size is moved to the next multiple of 8. A setting the model's
compile policy decides is shown "set by this model". Nothing here admits: ``GatewayActions`` does, once, through
``admit_phone_records``.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any

from src.app.phone_control import refpack
from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.pack_variations import MAX_ROW_VARIATIONS, RowVariations, row_variations
from src.app.phone_control.plan import (
    ActionRefused,
    Section,
    CompiledAction,
    ControlContext,
    ControlHandler,
    SectionSource,
)
from src.app.phone_control.sections_packs import (
    LIMITS,
    Pack,
    find_pack,
    plain,
    row_words,
    section_sources,
)
from src.app.phone_control.validate import SEED_MAX, SettingError, plain_words, validate_settings
from src.app.review_gateway_protocol import ActionRequest, ControlRequest
from src.app.site_media_files import SiteOutputError
from src.app.site_pack_catalog import PreparePack
from src.app.site_phone_queue import MAX_PHONE_JOBS
from src.assets.hidden_checkpoints import is_hidden
from src.pipeline import adetailer_character_lora
from src.pipeline.global_prompt_policy import frozen_global_positive_policy
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.site_create_settings import NUMBERS, option_names
from src.pipeline.site_create_settings import validate_settings as site_settings
from src.prompting.pack_model_settings import not_applied_text

log = logging.getLogger(__name__)

CONTROL = "run_pack"
#: PMF-2: the gateway feature for the ``pack_settings`` section (an older gateway would refuse its name).
SETTINGS_FEATURE = "pack_settings"
SETTINGS_VERSION = 2  # 2: the run's global prompts (PHONE-HELPER-GLOBALS)
MAX_RUN_ROWS = 200
#: The image stages a run may switch on or off over the desktop's (txt2img always runs).
STAGES = {"adetailer": "ADetailer", "upscale": "Upscale"}
#: LORA-ID-08: a run setting (not a stage): the face pass carries the picture's character LoRA tag(s).
FACE_LORA = "face_lora"
_LABELS = {
    "model": "Checkpoint",
    "sampler": "Sampler",
    "scheduler": "Scheduler",
    "vae": "VAE",
    "steps": "Steps",
    "cfg_scale": "CFG",
    "width": "Width",
    "height": "Height",
    "loop_count": "Batch runs",
    "seed": "Seed",
    "subseed": "Variation seed",
    "subseed_strength": "Variation strength",
    **STAGES,
    FACE_LORA: "Face pass keeps the character LoRA",
    "global_positive_prompt": "Global positive prompt",
    "apply_global_positive_txt2img": "Add global positive",
    "global_negative_prompt": "Global negative prompt",
    "apply_global_negative_txt2img": "Add global negative",
}
#: PHONE-HELPER-GLOBALS: the run's global prompts, phone key -> the desktop policy's own name for it
#: (``global_prompt_policy_service.read_current_policy``). They change this run only; the desktop's are never written.
POLICY = {
    "global_positive_prompt": "positive_text",
    "apply_global_positive_txt2img": "positive_enabled",
    "global_negative_prompt": "negative_text",
    "apply_global_negative_txt2img": "negative_enabled",
}
POLICY_TEXT_MAX = 2000
_DEFAULT_SHOWN = 80  # the descriptor's ``default`` is at most this long on the wire
_SIZE = ("width", "height")
_CHOICES = ("model", "sampler", "scheduler", "vae")
_MAX_CHANGES = 40
_HINT = "Every row runs with these. Batch runs repeat each row; leave a value as it is to keep the desktop's."


def _choice_id(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


def _file_label(name: str) -> str:
    return (PureWindowsPath(name).name or name)[:80]


def _named(resources: Mapping[str, Any], key: str) -> dict[str, str]:
    """``{choice id: name}`` for ``key``; checkpoints and VAEs go by an opaque id, as their names may be paths."""

    names = option_names(resources, key)
    if key == "model":  # one choice a checkpoint, by its name (the list also holds display names)
        listed = {str(getattr(item, "name", item) or "") for item in resources.get("models") or ()}
        names = [name for name in names if name in listed] or names
    if key in ("model", "vae"):
        return {_choice_id(name): name for name in names}
    return {
        name: name for name in names if len(name) <= 80 and "\\" not in name and "/" not in name
    }


def _number(
    key: str, label: str, kind: str, help_text: str, group: str = "", unit: str = ""
) -> dict[str, Any]:
    minimum, maximum, step = NUMBERS[key]
    step = 0.5 if key == "cfg_scale" else step
    return entry(
        key,
        label,
        kind,
        minimum=minimum,
        maximum=maximum,
        step=step,
        help=help_text,
        group=group,
        unit=unit,
    )


def _policy_entries(policy: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The run's global prompts, each with what the desktop has now as its default."""

    def words(label_key: str, source: str, help_text: str) -> dict[str, Any]:
        text = " ".join(str(policy.get(source) or "").split())
        shown = text if len(text) <= _DEFAULT_SHOWN else text[: _DEFAULT_SHOWN - 1] + "…"
        made = entry(
            label_key, _LABELS[label_key], "text", max_length=POLICY_TEXT_MAX, help=help_text
        )
        if shown:
            made["default"] = shown
        return made

    return [
        words(
            "global_positive_prompt",
            "positive_text",
            "Blank keeps the desktop's. This run only.",
        ),
        entry(
            "apply_global_positive_txt2img",
            _LABELS["apply_global_positive_txt2img"],
            "toggle",
            default=bool(policy.get("positive_enabled", False)),
        ),
        words(
            "global_negative_prompt",
            "negative_text",
            "Blank keeps the desktop's. This run only.",
        ),
        entry(
            "apply_global_negative_txt2img",
            _LABELS["apply_global_negative_txt2img"],
            "toggle",
            default=bool(policy.get("negative_enabled", True)),
        ),
    ]


def descriptor_set(
    resources: Mapping[str, Any] | None = None, policy: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The run's settings: the Operator Site's Create settings (F4) plus batch runs, two stages and, when the PC can
    read its global prompts (``policy``: the desktop's now), the run's global prompts (PHONE-HELPER-GLOBALS)."""

    found = resources or {}

    def choices(key: str) -> list[dict[str, Any]]:
        named = _named(found, key)
        if key == "model":  # DATA-HOLES: offered choices only; a chosen id still resolves
            named = {choice: name for choice, name in named.items() if not is_hidden(name)}
        return [
            choice_entry(choice, _file_label(name) if key in ("model", "vae") else name)
            for choice, name in named.items()
        ]

    shown = [
        entry(
            "model",
            "Checkpoint",
            "choice",
            choices=choices("model"),
            help="The checkpoint for every row.",
        ),
        _number("steps", "Steps", "integer", "More steps take longer and can add detail."),
        _number("cfg_scale", "CFG", "number", "How closely to follow the prompt."),
        _number("width", "Width", "integer", "Moved to a multiple of 8.", unit="px"),
        _number("height", "Height", "integer", "Moved to a multiple of 8.", unit="px"),
        _number("loop_count", "Batch runs", "integer", "How many times each row runs."),
        entry("seed", "Seed", "seed", default="keep", help="Keep: as the desktop has it."),
        entry("sampler", "Sampler", "choice", choices=choices("sampler")),
        entry("adetailer", "ADetailer", "toggle", help="The face pass after each picture."),
        entry(
            FACE_LORA,
            _LABELS[FACE_LORA],
            "toggle",
            help="The face pass gets the same LoRA tag and weight; face denoise 0.3. Off: as before.",
        ),
        entry("upscale", "Upscale", "toggle", help="Upscale each picture."),
        *(_policy_entries(policy) if policy is not None else ()),
        entry("scheduler", "Scheduler", "choice", choices=choices("scheduler"), group="advanced"),
        entry("vae", "VAE", "choice", choices=choices("vae"), group="advanced"),
        _number("subseed", "Variation seed", "integer", "-1: random.", group="advanced"),
        _number(
            "subseed_strength", "Variation strength", "number", "0: no variation.", group="advanced"
        ),
    ]
    return setting_set(CONTROL, shown, version=SETTINGS_VERSION, hint=_HINT)


def settings_body(
    form: Mapping[str, Any],
    families: Sequence[tuple[str, Any, str]],
    resources: Mapping[str, Any],
) -> dict[str, Any]:
    """PMF-2, the ``pack_settings`` section: per model family (``pack_fit.family_policies``) the run settings of
    ``form`` it does not use and its fixed values, from its ``ModelPolicy`` alone (``pack_model_settings``), and the
    Checkpoint choice ids of that family. A phone page without it shows the whole list, as before."""

    from src.prompting.pack_model_settings import settings_fit

    shown = form["settings"]
    keys = [item["key"] for item in shown]
    labels = {item["key"]: item["label"] for item in shown}
    found: dict[str, Any] = {}
    resolve = _family_of(resources)
    for family, model_policy, _checkpoint in families:
        fit = settings_fit(model_policy, keys)
        found[family] = {
            "label": str(model_policy.display_name or family)[:60],
            "hidden": list(fit.hidden),
            "fixed": [
                {"key": key, "label": labels[key], "value": _shown(value)[:40]}
                for key, value in fit.fixed
            ],
            "checkpoints": [choice for choice, name in resolve.items() if name == family],
        }
    return {"settings_version": form["settings_version"], "models": found}


def _family_of(resources: Mapping[str, Any]) -> dict[str, str]:
    """Checkpoint choice id -> its family (identified ones only), through the same resolver as the pack marks."""

    from src.app.phone_control.pack_fit import _resolve
    from src.image_backends.model_policy import FAMILY_UNKNOWN

    found: dict[str, str] = {}
    for choice, name in _named(resources, "model").items():
        if is_hidden(name):
            continue
        try:
            family = str(_resolve(name).family or "")
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            LookupError,
            AttributeError,
            RuntimeError,
        ):
            continue
        if family and family != FAMILY_UNKNOWN:
            found[choice] = family
    return found


# -- the request ---------------------------------------------------------------------------------------------------


def _rows(raw: Any, pack: Pack) -> tuple[int, ...]:
    """The 1-based rows asked for, in order; each once and in the pack."""

    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_RUN_ROWS:
        raise ActionRefused("setting_invalid")
    if any(type(row) is not int for row in raw) or len(set(raw)) != len(raw):
        raise ActionRefused("setting_invalid")
    if any(not 1 <= row <= len(pack.rows) for row in raw):
        raise ActionRefused("choice_unavailable")
    return tuple(raw)


def _edits(
    raw: Any, rows: tuple[int, ...], pack: Pack
) -> dict[int, tuple[str | None, str | None, bool]]:
    """``{row: (positive, negative, cut)}`` for the rows whose words differ from the pack's (``None``: as authored)."""

    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ActionRefused("setting_invalid")
    found: dict[int, tuple[str | None, str | None, bool]] = {}
    for name, words in raw.items():
        if not (isinstance(name, str) and name.isdigit()) or int(name) not in rows:
            raise ActionRefused("setting_invalid")
        if not isinstance(words, dict) or not words.keys() <= set(LIMITS):
            raise ActionRefused("setting_invalid")
        number = int(name)
        authored = dict(zip(LIMITS, row_words(pack.rows[number - 1]), strict=True))
        edited: dict[str, str | None] = {}
        cut = False
        for part, limit in LIMITS.items():
            sent = words.get(part)
            if sent is None or plain(_text(sent)) == authored[part][:limit].rstrip():
                edited[part] = None
                continue
            try:
                text, was_cut = plain_words(sent, limit)
            except SettingError as error:
                raise ActionRefused(error.code) from error
            cut = cut or was_cut
            edited[part] = text
        if edited["positive"] == "":
            raise ActionRefused("prompt_required")
        if edited["positive"] is not None or edited["negative"] is not None:
            found[number] = (edited["positive"], edited["negative"], cut)
    return found


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise ActionRefused("setting_invalid")
    return value


def _step_size(value: int) -> tuple[int, bool]:
    minimum, maximum, step = NUMBERS["width"]
    moved = int(minimum + round((value - minimum) / step) * step)
    moved = int(min(max(moved, minimum), maximum))
    return moved, moved != value


# -- what the job runs with ------------------------------------------------------------------------------------------


def _values(record: NormalizedJobRecord) -> dict[str, Any]:
    """What one compiled job runs with, under the descriptor keys."""

    labels = set(record.stage_chain_labels)
    txt2img = dict(record.config.get("txt2img") or {})
    return {
        "model": _file_label(record.base_model or "") or "the desktop's",
        "steps": record.steps,
        "cfg_scale": record.cfg_scale,
        "width": record.width,
        "height": record.height,
        "loop_count": record.batch_total,
        "sampler": record.sampler_name,
        "scheduler": record.scheduler,
        "vae": _file_label(record.vae or "") or "Automatic",
        "subseed": txt2img.get("subseed", record.config.get("subseed", -1)),
        "subseed_strength": txt2img.get(
            "subseed_strength", record.config.get("subseed_strength", 0)
        ),
        "adetailer": "adetailer" in labels,
        FACE_LORA: bool(
            (record.provenance.metadata or {}).get(adetailer_character_lora.PROVENANCE_KEY)
        ),
        "upscale": "upscale" in labels,
        **_policy_values(record),
    }


def _policy_values(record: NormalizedJobRecord) -> dict[str, Any]:
    """The global prompts a job froze (a model that cannot take the positive terms freezes none), as plain words."""

    config = dict(record.config or {})
    positive, positive_on = frozen_global_positive_policy(config)
    pipeline = config.get("pipeline")
    pipeline = pipeline if isinstance(pipeline, Mapping) else {}
    return {
        "global_positive_prompt": " ".join(positive.split()),
        "apply_global_positive_txt2img": positive_on,
        "global_negative_prompt": " ".join(str(config.get("global_negative_prompt") or "").split()),
        "apply_global_negative_txt2img": bool(pipeline.get("apply_global_negative_txt2img", True)),
    }


def _shown(value: Any) -> str:
    if value is True:
        return "on"
    if value is False:
        return "off"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)[:200]


def _reached(key: str, asked: Any, value: Any) -> bool:
    if key in ("model", "vae"):
        return str(value).casefold() == _file_label(str(asked)).casefold()
    if isinstance(asked, int | float) and not isinstance(asked, bool):
        return isinstance(value, int | float) and abs(float(value) - float(asked)) < 1e-6
    return bool(value == asked)


def _terms(text: str) -> list[str]:
    return [term.strip() for term in text.split(",") if term.strip()]


def _brief(terms: list[str]) -> str:
    text = ", ".join(terms)
    return text if len(text) <= 200 else text[:199].rstrip() + "…"


def _word_changes(number: int, part: str, old: str, new: str, cut: bool) -> list[dict[str, str]]:
    """Which words a row gains and loses for this run (design 5.5's short diff line)."""

    before, after = Counter(_terms(old)), Counter(_terms(new))
    added, removed = list((after - before).elements()), list((before - after).elements())
    label = f"Row {number} {'prompt' if part == 'positive' else 'negative'}"
    key = f"row_{number}" if part == "positive" else f"row_{number}_negative"
    found = []
    if added:
        found.append({"key": key, "label": label, "from": "", "to": _brief(added)})
    if removed:
        found.append(
            {"key": f"{key}_removed", "label": label, "from": _brief(removed), "to": "removed"}
        )
    if not found:
        found.append({"key": key, "label": label, "from": "same words", "to": "reordered"})
    if cut:
        found[0]["note"] = "clamped"
    return found


def _fingerprint(records: Sequence[NormalizedJobRecord]) -> str:
    """What the jobs run (rows, model, numbers, stages), without what each compile draws afresh: ids, seeds, and the
    prompt text a pack's randomizer may pick. The pack's digest and the row edits are in the request already."""

    digest = hashlib.sha256()
    for record in records:
        values = _values(record)
        line = (record.prompt_pack_row_index, sorted(values.items()))
        digest.update(repr(line).encode("utf-8"))
    return digest.hexdigest()


class RunPackHandler(ControlHandler):
    def ready(
        self, context: ControlContext, request: ControlRequest | ActionRequest | None
    ) -> bool:
        """A waiting run that names a backend choice waits until the backend's lists are loaded."""

        settings = dict(getattr(request, "settings", ()) or ())
        if context.host is None or not set(settings) & set(_CHOICES):
            return True
        resources = context.host.gateway_resources()
        return all(_named(resources, key) for key in _CHOICES if key in settings)

    def setting_sets(self, context: ControlContext) -> list[dict[str, Any]]:
        if context.host is None:
            return []
        try:
            resources = context.host.gateway_resources()
        except Exception as error:  # noqa: BLE001 - without the backend's lists the form has no choices
            log.debug("No backend lists for the pack form (%s)", type(error).__name__)
            resources = {}
        return [descriptor_set(resources, _policy(context))]

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        if context.host is None:
            return ()
        return (
            *section_sources(context),
            *refpack.section_sources(),
            SectionSource(
                lambda: (self._settings_section(context),), 60.0, feature=SETTINGS_FEATURE
            ),
        )

    def _settings_section(self, context: ControlContext) -> Section:
        try:
            resources = context.host.gateway_resources()
        except Exception as error:  # noqa: BLE001 - without the backend's lists no family is known
            log.debug("No backend lists for the pack settings (%s)", type(error).__name__)
            resources = {}
        form = descriptor_set(resources, _policy(context))
        return Section("pack_settings", settings_body(form, _model_families(context), resources))

    def compile(
        self, context: ControlContext, request: ControlRequest, item: Any, seeds: Any
    ) -> CompiledAction:
        if context.host is None:
            raise ActionRefused("control_unavailable")
        target = dict(request.target)
        pack = find_pack(context, str(target.get("pack") or ""))
        if pack is None:
            raise ActionRefused("choice_unavailable")
        if pack.digest != target.get("digest"):
            raise ActionRefused("source_changed")
        rows = _rows(request.params.get("rows"), pack)
        edits = _edits(request.params.get("row_edits"), rows, pack)
        variations = row_variations(request.params.get("row_slots"), rows, pack, edits)
        units = refpack.row_units(request.params.get("row_units"), rows)
        resources = context.host.gateway_resources()
        form = descriptor_set(resources, _policy(context))
        requested = dict(request.settings)
        for key in _CHOICES:
            if key in requested and not _named(resources, key):
                raise ActionRefused("app_busy")  # the backend's lists are not loaded yet
        try:
            outcome = validate_settings(form, requested, request.settings_version)
        except SettingError as error:
            raise ActionRefused(error.code, settings=form) from error
        # Blank global words keep the desktop's; leaving a global prompt out is its switch.
        values = {
            key: value
            for key, value in outcome.values.items()
            if not (key in POLICY and value == "")
        }
        clamped = set(outcome.clamped)
        not_applied, plain_record = self._not_applied(context, pack, resources, values)
        for key in not_applied:  # PMF-2: never sent, never recorded as used
            values.pop(key, None)
        overrides: dict[str, Any] = {}
        stages: dict[str, bool] = {}
        keep_face_lora: bool | None = None
        words: dict[str, Any] = {}
        for key, value in values.items():
            if key == FACE_LORA:
                keep_face_lora = bool(value)
            elif key in STAGES:
                stages[key] = value
            elif key in POLICY:
                words[POLICY[key]] = value
            elif key in ("model", "vae"):
                overrides[key] = _named(resources, key)[value]
            elif key == "seed":
                overrides[key] = -1 if value == "random" else min(int(value), SEED_MAX)
            elif key in _SIZE:
                overrides[key], moved = _step_size(int(value))
                values[key] = overrides[key]
                clamped |= {key} if moved else set()
            else:
                overrides[key] = value
        try:
            typed = site_settings(overrides, resources)
        except ValueError as error:
            raise ActionRefused("setting_invalid") from error
        slots = tuple(row - 1 for row in rows)
        if variations:  # refused before the compiler makes more jobs than one run takes
            each = sum(
                variations[row].count if row in variations else pack.plain_count for row in rows
            )
            if each * values.get("loop_count", 1) > MAX_PHONE_JOBS:
                raise ActionRefused("size_unsupported")
        command = PreparePack(
            secrets.token_hex(16),
            pack.info,
            pack.digest,
            slots,
            tuple(typed.items()),
            row_edits=tuple(
                (number - 1, words[0], words[1]) for number, words in sorted(edits.items())
            ),
            stages=tuple(sorted(stages.items())),
            keep_face_lora=keep_face_lora,
            global_policy=tuple(sorted(words.items())),
            row_matrices=tuple((row - 1, found.matrix) for row, found in variations.items()),
            row_units=tuple((row - 1, found) for row, found in sorted(units.items())),
        )
        draft = self._compiled(context, command)
        records = tuple(draft.records)
        if len(records) > MAX_PHONE_JOBS:
            raise ActionRefused(
                "size_unsupported"
            )  # one phone admission takes at most this many jobs
        before = _values(records[0])
        if values or stages or words or keep_face_lora is not None:
            if plain_record is None or slots[0] != 0:
                plain_run = PreparePack(command.request_id, pack.info, pack.digest, slots[:1])
                plain_record = self._compiled(context, plain_run).records[0]
            before = _values(plain_record)
        return self._summary(
            context,
            pack,
            rows,
            edits,
            variations,
            values,
            clamped,
            before,
            records,
            draft,
            form,
            not_applied,
        )

    def _not_applied(
        self,
        context: ControlContext,
        pack: Pack,
        resources: Mapping[str, Any],
        values: Mapping[str, Any],
    ) -> tuple[tuple[str, ...], NormalizedJobRecord | None]:
        """The asked settings the run's model does not use (its policy decides; an unidentified one uses all), and
        the first row's plain job when it had to be compiled to know the model."""

        from src.app.phone_control.pack_fit import _resolve
        from src.prompting.pack_model_settings import settings_fit

        if not values:
            return (), None
        record = None
        if "model" in values:
            name = _named(resources, "model")[values["model"]]
        else:  # the checkpoint the desktop and the pack's saved settings give this run
            plain_run = PreparePack(secrets.token_hex(16), pack.info, pack.digest, (0,))
            record = self._compiled(context, plain_run).records[0]
            name = str(record.base_model or "")
        try:
            model_policy = _resolve(name)
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            LookupError,
            AttributeError,
            RuntimeError,
        ):
            return (), record
        return settings_fit(model_policy, list(values)).hidden, record

    @staticmethod
    def _compiled(context: ControlContext, command: PreparePack) -> Any:
        try:
            return context.host.compile_pack(command)
        except SiteOutputError as error:
            code = str(error)
            if code == "image_preview_required":  # txt2img is off on the desktop
                raise ActionRefused("operation_unsupported") from error
            if code == "promptpack_changed":
                raise ActionRefused("source_changed") from error
            raise

    def _summary(
        self,
        context: ControlContext,
        pack: Pack,
        rows: tuple[int, ...],
        edits: Mapping[int, tuple[str | None, str | None, bool]],
        variations: Mapping[int, RowVariations],
        values: Mapping[str, Any],
        clamped: set[str],
        before: Mapping[str, Any],
        records: tuple[NormalizedJobRecord, ...],
        draft: Any,
        form: Mapping[str, Any],
        not_applied: Sequence[str] = (),
    ) -> CompiledAction:
        from src.image_backends.model_policy_warnings import shown_model_warnings

        after = _values(records[0])
        changes: list[dict[str, str]] = []
        owned: list[str] = []
        names = {
            key: {c["id"]: c["label"] for c in item.get("choices", ())}
            for key, item in _table(form).items()
        }
        for key, value in values.items():
            asked = names.get(key, {}).get(value, value) if key in _CHOICES else value
            if key == "seed":
                asked = "random" if value == "random" else value
                found = {
                    "key": key,
                    "label": _LABELS[key],
                    "from": "as the desktop has it",
                    "to": _shown(asked),
                }
            elif not _reached(key, asked, after[key]):
                owned.append(_LABELS[key])
                found = {
                    "key": key,
                    "label": _LABELS[key],
                    "from": _shown(before[key]),
                    "to": _shown(asked),
                }
                found["note"] = "policy_owned"
            elif _reached(key, after[key], before[key]) and key not in clamped:
                continue  # what the desktop would use anyway
            else:
                found = {
                    "key": key,
                    "label": _LABELS[key],
                    "from": _shown(before[key]),
                    "to": _shown(after[key]),
                }
            if key in clamped and "note" not in found:
                found["note"] = "clamped"
            changes.append(found)
        changes += _slot_changes(pack, rows, variations)
        for number, (positive, negative, cut) in sorted(edits.items()):
            authored = row_words(pack.rows[number - 1])
            if positive is not None:
                changes += _word_changes(number, "positive", authored[0], positive, cut)
            if negative is not None:
                changes += _word_changes(number, "negative", authored[1], negative, cut)
        runs = after["loop_count"]
        counted = f"{len(rows)} row{'s' if len(rows) != 1 else ''}"
        if any(record.matrix_slot_values for record in records):
            first = f"{_job_count(counted, records, runs)} of {pack.label}."
        else:
            first = f"{counted} of {pack.label}" + (f", each {runs} times." if runs > 1 else ".")
        lines = [
            first,
            f"Checkpoint {after['model']} · {after['width']}×{after['height']} · {after['steps']} steps.",
        ]
        if edits:
            lines.append(
                f"Your words in {len(edits)} row{'s' if len(edits) != 1 else ''}, for this run only."
            )
        if owned:
            lines.append(("Set by this model: " + ", ".join(owned) + ".")[:200])
        if not_applied:
            lines.append(not_applied_text([_LABELS[key] for key in not_applied])[:200])
        if variations:
            lines.append(
                f"Your variations in {len(variations)} row{'s' if len(variations) != 1 else ''}, "
                "for this run only."
            )
        lines.append("The pack file is not changed.")
        settings = dict(values)
        resolved = {
            key: {
                "value": value
                if isinstance(value, int | float) and not isinstance(value, bool)
                else _shown(value)[:80],
                "source": "desktop",
            }
            for key, value in before.items()
        }
        return CompiledAction(
            records,
            tuple(lines),
            tuple(shown_model_warnings(records[0])),
            (CONTROL, pack.id, pack.digest, ",".join(map(str, rows)), _fingerprint(records)),
            reprocess=False,
            kind="promptpack",
            require_current=draft.require_current,
            title=f"Run {pack.label}",
            changes=tuple(changes[:_MAX_CHANGES]),
            settings=settings,
            settings_version=SETTINGS_VERSION,
            adjustable=_with_defaults(form, before),
            resolved=resolved,
            provenance_extra={
                **_run_only(variations),
                **({"not_applied": list(not_applied)} if not_applied else {}),
            },
        )


def _job_count(counted: str, records: Sequence[NormalizedJobRecord], runs: int) -> str:
    """ "2 rows × 6 variations × 1 batch run = 12 jobs", from the jobs as compiled."""

    per_row = Counter(record.prompt_pack_row_index for record in records)
    each = [number // runs for _row, number in sorted(per_row.items())]
    if len(set(each)) == 1:
        middle = f" × {each[0]} variation{'s' if each[0] != 1 else ''}"
    else:
        middle = f", ({' + '.join(map(str, each))}) variations"
    batch = f"{runs} batch run{'s' if runs != 1 else ''}"
    jobs = f"{len(records)} job{'s' if len(records) != 1 else ''}"
    return f"{counted}{middle} × {batch} = {jobs}"


def _slot_changes(
    pack: Pack, rows: Sequence[int], variations: Mapping[int, RowVariations]
) -> list[dict[str, str]]:
    """Every slot's values for this run, as the summary's change lines: a new slot has no ``from``, a slot left as the
    pack has it has ``from`` equal to ``to``."""

    if not variations:
        return []
    own = {name: tuple(str(value) for value in values) for name, values in pack.slots}
    found: dict[tuple[str, tuple[str, ...]], list[int]] = {}
    for row in rows:
        slots = variations[row].slots if row in variations else tuple(own.items())
        for slot in slots:
            found.setdefault(slot, []).append(row)
    changes: list[dict[str, str]] = []
    for index, ((name, values), used) in enumerate(found.items()):
        label = f"[[{plain(name)}]]"
        if len(used) != len(rows):
            label += " row " + ", ".join(map(str, used))
        before = own.get(name)
        for part, text in enumerate(_chunks(values)):
            change = {"key": f"row_slot_{index}_{part}", "label": label[:60], "to": text}
            if before is None:
                change["from"] = ""
            elif before == values:
                change["from"] = text
            else:
                change["from"] = _brief([plain(value) for value in before])
            changes.append(change)
    return changes


def _chunks(values: Sequence[str]) -> list[str]:
    """Every value, in texts of at most 200 characters (one change line each): none is cut away."""

    found: list[str] = []
    for value in map(plain, values):
        if found and len(found[-1]) + len(value) + 2 <= 200:
            found[-1] += f", {value}"
        else:
            found.append(value[:200])
    return found


def _run_only(variations: Mapping[int, RowVariations]) -> dict[str, Any]:
    """What the job's ``phone_control`` record says of the variations: run-only, and which rows' slots changed."""

    if not variations:
        return {}
    rows = [{"row": row, "slots": list(found.changed)} for row, found in sorted(variations.items())]
    return {"variations": {"run_only": True, "max_per_row": MAX_ROW_VARIATIONS, "rows": rows}}


def _model_families(context: ControlContext) -> list[tuple[str, Any, str]]:
    """The PC's model families, as the pack marks list them (``pack_fit``); none when they cannot be read."""

    from src.app.phone_control.pack_fit import _checkpoints, _resolve, family_policies

    try:
        return family_policies(_checkpoints(context), _resolve)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        LookupError,
        AttributeError,
        RuntimeError,
    ) as error:
        log.debug("No model families for the pack form (%s)", type(error).__name__)
        return []


def _policy(context: ControlContext) -> dict[str, Any] | None:
    """The desktop's global prompt policy now, or ``None`` when this host cannot read it (then the run offers no
    global prompt settings and refuses any: nothing is dropped silently)."""

    read = getattr(context.host, "global_prompt_policy", None)
    if not callable(read):
        return None
    try:
        found = read()
    except Exception as error:  # noqa: BLE001 - without it the form simply has no global prompts
        log.debug("No global prompt policy for the pack form (%s)", type(error).__name__)
        return None
    return dict(found) if isinstance(found, Mapping) else None


def _table(form: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {item["key"]: item for item in form["settings"]}


def _with_defaults(form: Mapping[str, Any], before: Mapping[str, Any]) -> dict[str, Any]:
    """The set with what the run would use now as each number's ``default`` (shown "Default 30")."""

    found = []
    for item in form["settings"]:
        value = before.get(item["key"])
        if (
            item["kind"] in ("number", "integer")
            and isinstance(value, int | float)
            and not isinstance(value, bool)
        ):
            item = {**item, "default": value}
        found.append(item)
    return {**form, "settings": found}


HANDLER = RunPackHandler()

__all__ = ["CONTROL", "HANDLER", "SETTINGS_VERSION", "STAGES", "RunPackHandler", "descriptor_set"]
