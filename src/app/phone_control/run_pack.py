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
from collections.abc import Mapping, Sequence
from operator import itemgetter
from pathlib import PureWindowsPath
from typing import Any

from src.app.phone_control import (
    klein_face,
    pack_settings,
    pack_stages,
    picture_loras,
    recipe_extras,
    refpack,
)
from src.app.phone_control.descriptors import MAX_CHOICES, choice_entry, entry, setting_set
from src.app.phone_control.pack_stages import stages_line
from src.app.phone_control.pack_summary import job_count, run_only, slot_changes, word_changes
from src.app.phone_control.pack_variations import RowVariations, row_variations
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.phone_control.run_words import for_model, row_edits
from src.app.phone_control.sections_packs import (
    Pack,
    find_pack,
    row_words,
    section_sources,
)
from src.app.phone_control.validate import SEED_MAX, SettingError, validate_settings
from src.app.review_gateway_protocol import ActionRequest, ControlRequest
from src.app.review_gateway_setting_lines import pack_sources
from src.app.site_media_files import SiteOutputError
from src.app.site_pack_catalog import PreparePack
from src.app.site_phone_queue import MAX_PHONE_JOBS
from src.assets.hidden_checkpoints import is_hidden
from src.controller.app_controller_services.pack_run_settings import with_values
from src.gui_v2.adaptation_notice import negative_left_out
from src.image_backends.operation_compatibility import OperationNotSupportedError
from src.pipeline import adetailer_character_lora
from src.pipeline.batch_extras_fit import describe_left_out
from src.pipeline.card_settings import HIRES_MODEL_KEY
from src.pipeline.global_prompt_policy import frozen_global_positive_policy
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.recipe_extras import record_extras_lines
from src.pipeline.site_create_settings import NUMBERS, option_names
from src.pipeline.site_create_settings import validate_settings as site_settings
from src.prompting.pack_model_settings import not_applied_text
from src.utils import review_gateway_flags as gateway_flags
from src.utils.picker_order import in_picker_order

log = logging.getLogger(__name__)

CONTROL = "run_pack"
#: PMF-2: the gateway feature for the ``pack_settings`` section (an older gateway would refuse its name).
SETTINGS_FEATURE = gateway_flags.PACK_SETTINGS
#: QWEN20-STEPS-CHOICE: the gateway feature and section of the two step choices.
STEPS_FEATURE = gateway_flags.STEP_CHOICES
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
    klein_face.KEY: klein_face.LABEL,
    **pack_stages.CARD_LABELS,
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
#: The choices that need one of the backend's lists.
_LISTED = (*_CHOICES, "upscaler", HIRES_MODEL_KEY)
_MAX_CHANGES = 40
_HINT = "Every row runs with these. Batch runs repeat each row; leave a value as it is to keep the desktop's."


def _choice_id(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


def _file_label(name: str) -> str:
    return (PureWindowsPath(name).name or name)[:80]


def _named(resources: Mapping[str, Any], key: str) -> dict[str, str]:
    """``{choice id: name}`` for ``key``; checkpoints and VAEs go by an opaque id, as their names may be paths."""

    if key == "upscaler":
        return {name: name for name in pack_stages.upscaler_names(resources)}
    key = "model" if key == HIRES_MODEL_KEY else key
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
        listed = [
            choice_entry(choice, _file_label(name) if key in ("model", "vae") else name)
            for choice, name in named.items()
        ]
        return in_picker_order(listed[:MAX_CHOICES], key=itemgetter("label"))  # cut first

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
        klein_face.form_entry(),
        entry("upscale", "Upscale", "toggle", help="Upscale each picture."),
        *(_policy_entries(policy) if policy is not None else ()),
        entry("scheduler", "Scheduler", "choice", choices=choices("scheduler"), group="advanced"),
        entry("vae", "VAE", "choice", choices=choices("vae"), group="advanced"),
        _number("subseed", "Variation seed", "integer", "-1: random.", group="advanced"),
        _number(
            "subseed_strength", "Variation strength", "number", "0: no variation.", group="advanced"
        ),
        *pack_stages.card_entries(found, choices("model")),
    ]
    return setting_set(CONTROL, shown, version=SETTINGS_VERSION, hint=_HINT)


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
        "adetailer": pack_stages.face_pass_ran(record),
        FACE_LORA: bool(
            (record.provenance.metadata or {}).get(adetailer_character_lora.PROVENANCE_KEY)
        ),
        klein_face.KEY: klein_face.ran(record),
        "upscale": "upscale" in labels,
        **pack_stages.card_values(record),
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
    if value is None:  # a card setting whose stage is off
        return "off"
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


def _fingerprint(records: Sequence[NormalizedJobRecord]) -> str:
    """What the jobs run (rows, model, numbers, stages), without what each compile draws afresh: ids, seeds, and the
    prompt text a pack's randomizer may pick. The pack's digest and the row edits are in the request already."""

    digest = hashlib.sha256()
    for record in records:
        values = _values(record)
        line = (record.prompt_pack_row_index, stages_line([record]), sorted(values.items()))
        digest.update(repr(line).encode("utf-8"))
    return digest.hexdigest()


class RunPackHandler(ControlHandler):
    explains = True

    def ready(
        self, context: ControlContext, request: ControlRequest | ActionRequest | None
    ) -> bool:
        """A waiting run that names a backend choice waits until the backend's lists are loaded."""

        settings = dict(getattr(request, "settings", ()) or ())
        if context.host is None or not set(settings) & set(_LISTED):
            return True
        resources = context.host.gateway_resources()
        return all(_named(resources, key) for key in _LISTED if key in settings)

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
            SectionSource(lambda: (self._steps_section(context),), 60.0, feature=STEPS_FEATURE),
        )

    def _settings_section(self, context: ControlContext) -> Section:
        resources = pack_settings.resources_of(context)
        form = descriptor_set(resources, _policy(context))
        return Section("pack_settings", pack_settings.settings_body(form, resources, context))

    def _steps_section(self, context: ControlContext) -> Section:
        body = pack_settings.step_choices(pack_settings.resources_of(context), context)
        return Section(STEPS_FEATURE, body)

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
        pack, family, own_words = for_model(
            pack, rows, lambda: self._run_model(context, pack, dict(request.settings))
        )
        edits = row_edits(request.params.get("row_edits"), rows, pack)
        variations = row_variations(request.params.get("row_slots"), rows, pack, edits)
        units = refpack.row_units(request.params.get("row_units"), rows)
        resources = context.host.gateway_resources()
        form = descriptor_set(resources, _policy(context))
        requested = dict(request.settings)
        for key in _LISTED:
            if key in requested and not _named(resources, key):
                raise ActionRefused("app_busy")  # the backend's lists are not loaded yet
        # MODEL-RECIPE-EXTRAS-PHONE: this run's own switch; ``None`` follows the desktop's. It is always named, so
        # that a recipe the model cannot run with is a refusal here and not an empty preview.
        extras_on = request.params.get("recipe_extras")
        extras_policy = (("recipe_extras", None if extras_on is None else bool(extras_on)),)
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
        plain_stages = klein_face.plain_stages(values)
        plain_record = None  # the first row's job as the desktop and the pack's settings give it
        if values and "model" not in values:
            plain_run = PreparePack(
                secrets.token_hex(16),
                pack.info,
                pack.digest,
                (0,),
                stages=plain_stages,
                global_policy=extras_policy,
            )
            plain_record = self._compiled(context, plain_run).records[0]
        named = _named(resources, "model")
        model = (
            named[values["model"]] if "model" in values else getattr(plain_record, "base_model", "")
        )
        not_applied = pack_settings.not_applied(str(model or ""), values) if values else ()
        for key in not_applied:  # PMF-2: never sent, never recorded as used
            values.pop(key, None)
        # A model that does not use Klein's face switch keeps the face pass the pack gives it, now and "before".
        if klein_face.KEY in not_applied:
            plain_stages, plain_record = (), None
        overrides: dict[str, Any] = {}
        stages: dict[str, bool] = {}
        keep_face_lora: bool | None = None
        words: dict[str, Any] = {}
        cards = pack_stages.card_choices(values, named, str(model or ""))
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
            elif key not in (*pack_stages.CARD_LABELS, klein_face.KEY):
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
            stages=tuple(sorted({**stages, **klein_face.own_stage(values)}.items())),
            keep_face_lora=keep_face_lora,
            klein_face_pass=values.get(klein_face.KEY),
            card_choices=tuple(sorted(cards.items())),
            global_policy=(*sorted(words.items()), *extras_policy),
            row_matrices=tuple((row - 1, found.matrix) for row, found in variations.items()),
            row_units=tuple((row - 1, found) for row, found in sorted(units.items())),
            section_family=family,
            explain=context.explain,
        )
        draft = self._compiled(context, command)
        records = tuple(draft.records)
        if len(records) > MAX_PHONE_JOBS:
            raise ActionRefused(
                "size_unsupported"
            )  # one phone admission takes at most this many jobs
        slots_asked = request.params.get("row_slots")
        picture_loras.check_run(pack, edits, slots_asked, SETTINGS_VERSION, records)
        before = ran = _values(records[0])
        unused = pack_stages.drop_unused(values, cards, ran)
        if values or stages or words or keep_face_lora is not None:
            if plain_record is None or slots[0] != 0:
                plain_run = PreparePack(
                    command.request_id,
                    pack.info,
                    pack.digest,
                    slots[:1],
                    stages=plain_stages,
                    global_policy=extras_policy,
                )
                plain_record = self._compiled(context, plain_run).records[0]
            before = _values(plain_record)
        if (
            draft.settings_note
        ):  # from the model's own settings on, so only the owner's changes show as changes
            model_run = PreparePack(
                command.request_id,
                pack.info,
                pack.digest,
                slots[:1],
                tuple((key, value) for key, value in typed.items() if key == "model"),
                stages=plain_stages,
                global_policy=extras_policy,
            )
            of_model = _values(self._compiled(context, model_run).records[0])
            before = {**of_model, "model": before["model"]}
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
            own_words,
            sorted(units),
            unused,
        )

    def _run_model(self, context: ControlContext, pack: Pack, settings: Mapping[str, Any]) -> str:
        """The checkpoint the run asks for, else the one the PC's own settings give it."""

        if "model" in settings:  # an unknown choice is refused with the other settings
            named = _named(context.host.gateway_resources(), "model")
            return named.get(str(settings["model"]), "")
        stages = klein_face.plain_stages(settings)  # as in ``compile``
        plain_run = PreparePack(secrets.token_hex(16), pack.info, pack.digest, (0,), stages=stages)
        return str(getattr(self._compiled(context, plain_run).records[0], "base_model", ""))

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
        except (
            recipe_extras.RecipeExtrasError,
            OperationNotSupportedError,
            klein_face.KleinComfyProfileError,
        ) as error:
            # Only a phone that sent the switch (so a gateway that knows ``why``) is told the reason.
            if dict(command.global_policy).get("recipe_extras") is not None:
                raise recipe_extras.refused(error) from error
            # Not every model can redraw in the upscale stage.
            if dict(command.card_choices).get(pack_stages.MODE) == "img2img":
                raise ActionRefused("operation_unsupported") from error
            raise ActionRefused("setting_invalid") from error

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
        own_words: str = "",
        units: Sequence[int] = (),
        unused: Sequence[str] = (),
    ) -> CompiledAction:
        from src.image_backends.model_policy_warnings import shown_model_warnings

        after = _values(records[0])
        changes: list[dict[str, str]] = []
        owned: list[str] = []
        names = {
            key: {c["id"]: c["label"] for c in item.get("choices", ())}
            for key, item in _table(form).items()
            if item["kind"] == "choice"
        }
        for key, value in values.items():
            asked = names.get(key, {}).get(value, value) if key in names else value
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
        changes += refpack.face_changes(units, records)
        changes += slot_changes(pack, rows, variations)
        for number, (positive, negative, cut) in sorted(edits.items()):
            authored = row_words(pack.rows[number - 1])
            if positive is not None:
                changes += word_changes(number, "positive", authored[0], positive, cut)
            if negative is not None:
                changes += word_changes(number, "negative", authored[1], negative, cut)
        runs = after["loop_count"]
        counted = f"{len(rows)} row{'s' if len(rows) != 1 else ''}"
        if any(record.matrix_slot_values for record in records):
            first = f"{job_count(counted, records, runs)} of {pack.label}."
        else:
            first = f"{counted} of {pack.label}" + (f", each {runs} times." if runs > 1 else ".")
        lines = [
            first,
            f"Checkpoint {after['model']} · {after['width']}×{after['height']} · {after['steps']} steps. "
            f"{stages_line(records)}"[:200],
        ]
        if draft.settings_note:
            lines.append(with_values(draft.settings_note, records)[:200])
        if draft.left_out:
            lines.append(f"Left out: {describe_left_out(draft.left_out)}."[:200])
        if own_words:
            lines.append(own_words)
        if edits:
            lines.append(
                f"Your words in {len(edits)} row{'s' if len(edits) != 1 else ''}, for this run only."
            )
        if owned:
            lines.append(("Set by this model: " + ", ".join(owned) + ".")[:200])
        if not_applied:
            lines.append(not_applied_text([_LABELS[key] for key in not_applied])[:200])
        if unused:
            lines.append(pack_stages.unused_line(unused)[:200])
        if variations:
            lines.append(
                f"Your variations in {len(variations)} row{'s' if len(variations) != 1 else ''}, "
                "for this run only."
            )
        lines.append("The pack file is not changed.")
        added = dict.fromkeys(
            line
            for record in records
            for line in (negative_left_out(record), *record_extras_lines(record))
            if line
        )
        lines.extend(line[:200] for line in [*added][: 8 - len(lines)])
        settings = dict(values)
        resolved = {
            key: {
                "value": value
                if isinstance(value, int | float) and not isinstance(value, bool)
                else _shown(value)[:80],
                "source": "desktop",
            }
            for key, value in before.items()
            if value is not None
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
            sources=pack_sources(context.app, draft.sources) if context.explain else None,
            provenance_extra={
                **run_only(variations),
                **({"not_applied": list(not_applied)} if not_applied else {}),
                **(
                    {
                        "extras_left_out": [
                            {"kind": kind, "name": name, "reason": reason}
                            for (kind, name), reason in draft.left_out.items()
                        ]
                    }
                    if draft.left_out
                    else {}
                ),
            },
        )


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
