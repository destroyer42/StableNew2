"""EYE-REPAIR-PASS on the phone: the ``fix_eyes`` action, and the same settings for a pack run.

``fix_eyes`` repairs only the eyes of one finished picture, with the picture's own checkpoint: Review's job
(``eye_repair_job``). A picture it cannot repair is refused with the reason in the PC's words. A pack run has the same
three settings behind a switch of their own; they go to the run as stage-card choices (``card_settings``).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Any

from src.app.phone_control.descriptors import entry, setting_set
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.phone_control.prompt_words import shown_words
from src.app.phone_control.validate import TEXT_MAX, SettingError, validate_settings
from src.app.review_gateway_protocol import ActionInput
from src.app.review_gateway_settings import change_line
from src.controller.eye_repair_job import EyeRepairRefused
from src.pipeline import eye_repair
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.phone_settings_provenance import (
    PHONE_SETTINGS_CHANGES_KEY,
    PHONE_SETTINGS_KEY,
    PHONE_SETTINGS_VERSION_KEY,
)
from src.prompting.pack_model_settings import (
    EYE_NEGATIVE,
    EYE_PROMPT,
    EYE_REPAIR,
    EYE_STRENGTH,
)
from src.utils import review_gateway_flags as gateway_flags

log = logging.getLogger(__name__)

ACTION = "fix_eyes"
FEATURE = gateway_flags.FIX_EYES
SETTINGS_VERSION = 1
LABELS: Mapping[str, str] = {
    EYE_REPAIR: eye_repair.SWITCH_LABEL,
    EYE_STRENGTH: "Eye repair strength",
    EYE_PROMPT: "Eye repair words",
    EYE_NEGATIVE: "Eye repair, not this",
}
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_WHY_MAX = 300


def _fields(group: str = "") -> list[dict[str, Any]]:
    return [
        entry(
            EYE_STRENGTH,
            LABELS[EYE_STRENGTH],
            "number",
            minimum=eye_repair.MIN_STRENGTH,
            maximum=1,
            step=0.05,
            help="Lower stays closer. A strong repair can change the eye colour.",
            group=group,
        ),
        entry(
            EYE_PROMPT,
            LABELS[EYE_PROMPT],
            "text",
            max_length=TEXT_MAX,
            help="What the eyes should look like. Empty: the standard words.",
            group=group,
        ),
        entry(
            EYE_NEGATIVE,
            LABELS[EYE_NEGATIVE],
            "text",
            max_length=TEXT_MAX,
            help="What to avoid. Empty: the standard words.",
            group=group,
        ),
    ]


# -- a pack run --------------------------------------------------------------------------------------------------------


def pack_entries() -> list[dict[str, Any]]:
    """The run form's entries. None has a default: left alone, the desktop's own value stays."""

    switch = entry(
        EYE_REPAIR,
        LABELS[EYE_REPAIR],
        "toggle",
        help="Redraws only the eyes, after the face pass if that is on. SDXL models, on ComfyUI only.",
    )
    return [switch, *_fields("advanced")]


def pack_values(record: NormalizedJobRecord) -> dict[str, Any]:
    """What a compiled job runs with; the strength and words are ``None`` where it does not repair eyes."""

    args = _arguments(record)
    if args is None:
        return {**dict.fromkeys(LABELS), EYE_REPAIR: False}
    return {
        EYE_REPAIR: True,
        EYE_STRENGTH: args["ad_denoising_strength"],
        EYE_PROMPT: args["ad_prompt"],
        EYE_NEGATIVE: args["ad_negative_prompt"],
    }


def _arguments(record: NormalizedJobRecord) -> dict[str, Any] | None:
    section = eye_repair.record_section(record)
    return eye_repair.eye_arguments(section) if eye_repair.eye_repair_on(section) else None


# -- one finished picture ----------------------------------------------------------------------------------------------


def _form(values: Mapping[str, Any] | None = None) -> dict[str, Any]:
    fields = _fields()
    fields[0]["default"] = (values or {}).get(EYE_STRENGTH, eye_repair.DEFAULT_STRENGTH)
    return setting_set(
        ACTION,
        fields,
        version=SETTINGS_VERSION,
        hint="Barely changed? Raise the strength. Another eye colour? Lower it, or name the colour in the words.",
        action=ACTION,
    )


def _refuse(detail: str, why: str) -> ActionRefused:
    said = shown_words(why, _WHY_MAX).replace("/", " ").replace("\\", " ")
    return ActionRefused(detail, result={"why": said})


def _changes(values: Mapping[str, Any], clamped: frozenset[str]) -> list[dict[str, str]]:
    found = []
    for key, value in values.items():
        number = key == EYE_STRENGTH
        change = {
            "key": key,
            "label": LABELS[key],
            "from": f"{eye_repair.DEFAULT_STRENGTH:g}" if number else "",
            "to": f"{value:g}" if number else str(value),
        }
        if key in clamped:
            change["note"] = "clamped"
        found.append(change)
    return found


class FixEyesHandler(ControlHandler):
    def setting_sets(self, context: ControlContext) -> list[dict[str, Any]]:
        return [_form()]

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        """Said only to a gateway that lists the feature, so a phone offers it only where both ends take it."""

        return (
            SectionSource(
                lambda: (Section(ACTION, {"offered": True}),), build_every=300.0, feature=FEATURE
            ),
        )

    def compile_action(
        self,
        context: ControlContext,
        action: str,
        path: Path,
        digest: str,
        seeds: tuple[int, ...],
        options: ActionInput,
    ) -> CompiledAction:
        if action != ACTION:
            return super().compile_action(context, action, path, digest, seeds, options)
        if context.host is None or options.variants:
            raise ActionRefused("control_unavailable")
        if path.suffix.lower() not in _IMAGE_SUFFIXES:
            raise ActionRefused("not_an_image")
        try:
            outcome = validate_settings(_form(), dict(options.settings), options.settings_version)
        except SettingError as error:
            raise ActionRefused(error.code, settings=_form()) from error
        strength = outcome.values.get(EYE_STRENGTH, eye_repair.DEFAULT_STRENGTH)
        values = {
            key: value
            for key, value in outcome.values.items()
            if key != EYE_STRENGTH or value != eye_repair.DEFAULT_STRENGTH or key in outcome.clamped
        }
        changes = _changes(values, frozenset(outcome.clamped))
        metadata = {
            PHONE_SETTINGS_KEY: dict(values),
            PHONE_SETTINGS_VERSION_KEY: SETTINGS_VERSION,
            PHONE_SETTINGS_CHANGES_KEY: [change_line(change) for change in changes],
        }
        try:
            draft = context.host.compile_gateway_eyes(
                path,
                digest,
                strength=strength,
                prompt=values.get(EYE_PROMPT, ""),
                negative=values.get(EYE_NEGATIVE, ""),
                metadata=metadata if values else {},
            )
        except EyeRepairRefused as error:
            log.info("A phone eye repair was refused")
            raise _refuse("operation_unsupported", str(error)) from error
        [job] = draft.records
        args = _arguments(job)
        if args is None or args["ad_denoising_strength"] != strength:
            log.error("A phone eye repair setting did not reach the compiled job")
            raise ActionRefused("compile_failed")
        model = PureWindowsPath(str(job.base_model or "")).name or "the recorded checkpoint"
        return CompiledAction(
            (job,),
            (
                f"Redraws only the eyes of this exact image, at strength {strength:g}, on ComfyUI.",
                "The original stays as it is; the result is a new image in Reprocess.",
                "Without a face seen from the front, the picture is kept as it is and the job says so.",
                f"Checkpoint {model}.",
            ),
            (),
            (ACTION, model, digest, args["ad_prompt"], args["ad_negative_prompt"], str(strength)),
            reprocess=True,
            kind="rework",
            require_current=draft.require_current,
            title=eye_repair.SWITCH_LABEL,
            changes=tuple(changes),
            settings=values,
            settings_version=SETTINGS_VERSION,
            adjustable=_form(),
        )


HANDLER = FixEyesHandler()

__all__ = [
    "ACTION",
    "FEATURE",
    "HANDLER",
    "LABELS",
    "SETTINGS_VERSION",
    "FixEyesHandler",
    "pack_entries",
    "pack_values",
]
