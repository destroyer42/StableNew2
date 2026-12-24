"""PHONE-RERUN: the ``replay_job`` action, running a finished picture's job again from the phone.

Two ways, through the desktop's own replay path. With no settings it is a **Replay**: the stored recipe (the job's NJR)
as a new job linked to the original (``compile_replay_intent``, which is what History's Replay button compiles), with
every frozen value, stage and seed as recorded. With settings (``steps``, ``cfg``, ``seed``) it is a **Variation**: the
same recipe through ``compile_history_variation``, which marks the new job as a variation of its source. A recipe that
is more than one plain text-to-image stage can only be replayed.

A job that cannot be admitted today is refused at the prepare, with the reason in the PC's words (``receipt.result.
replay_job.why``): the check is the queue's own (``require_execution_admission``), so a recorded model, backend or
workflow version that is no longer registered is told before anything is queued. There is no fallback to the current
version; that is the owner's decision. An upscaler Forge does not list is refused too (``model_unavailable``, in the
desktop's words). Nothing here admits a job: ``GatewayActions`` does, through the phone's one
admission.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
from src.app.phone_control.prompt_edit import shown_words
from src.app.phone_control.validate import SEED_MAX, SettingError, validate_settings
from src.app.review_gateway_protocol import ActionInput
from src.app.review_gateway_settings import change_line
from src.app.site_media_files import SiteOutputError, open_scoped
from src.controller.pipeline_controller_services.upscaler_admission import missing_upscaler_message
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.phone_settings_provenance import (
    PHONE_SETTINGS_CHANGES_KEY,
    PHONE_SETTINGS_KEY,
    PHONE_SETTINGS_VERSION_KEY,
)
from src.utils import review_gateway_flags as gateway_flags
from src.utils import shared_ranges as ranges

log = logging.getLogger(__name__)

ACTION = "replay_job"
#: The gateway feature (``sync_app.FEATURES``): a PC offers Run again only to a gateway that lists it.
FEATURE = gateway_flags.REPLAY_JOB
SECTION = "replay"
SETTINGS_VERSION = 1
#: What a Variation may change.
VARIATION_KEYS = ("steps", "cfg", "seed")
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_SOURCE_BYTES = 256 * 1024 * 1024
_WHY_BYTES = 300
_NOT_REGISTERED = (
    "This picture's model or workflow version is no longer registered on this PC, so its job "
    "cannot be run again as it was recorded."
)


@dataclass(frozen=True)
class _Source:
    record: NormalizedJobRecord
    snapshot: str


def _descriptor_set(
    *,
    values: Mapping[str, Any] | None = None,
    seed: int | None = None,
    locked: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """What a Variation may change: steps, CFG and the seed (kept, a new random one, or a number)."""

    current = values or {}
    steps = entry(
        "steps",
        "Steps",
        "integer",
        minimum=ranges.MIN_STEPS,
        maximum=ranges.MAX_STEPS,
        step=1,
        help="More steps take longer and can add detail.",
        **({"default": current["steps"]} if "steps" in current else {}),
    )
    cfg = entry(
        "cfg",
        "CFG",
        "number",
        minimum=ranges.MIN_CFG,
        maximum=ranges.MAX_CFG,
        step=0.5,
        help="How closely to follow the prompt.",
        **({"default": current["cfg"]} if "cfg" in current else {}),
    )
    seed_field = entry("seed", "Seed", "seed", default="keep")
    if seed is not None:
        seed_field["default_label"] = str(seed)
    shown = [steps, cfg, seed_field]
    for index, item in enumerate(shown):
        if locked and item["key"] in locked:
            shown[index] = entry(
                item["key"],
                item["label"],
                "fixed",
                default=current.get(item["key"]),
                help=locked[item["key"]],
            )
    return setting_set(
        ACTION,
        shown,
        version=SETTINGS_VERSION,
        hint="Change a setting to make a variation. Leave all as they are to run it exactly again.",
        action=ACTION,
    )


def _words(error: BaseException) -> str:
    """Why the queue would refuse, as the phone is told: one line, no drive or share path."""

    text = " ".join(str(error).split())
    said = shown_words(f"{_NOT_REGISTERED} {text}" if text else _NOT_REGISTERED, _WHY_BYTES)
    return said.replace("/", " ").replace("\\", " ")


def _model(record: NormalizedJobRecord) -> str:
    return PureWindowsPath(str(record.base_model or "")).name or "the recorded checkpoint"


def missing_upscaler(context: ControlContext, jobs: Sequence[NormalizedJobRecord]) -> str | None:
    """Why these jobs name an upscaler Forge does not list, in the desktop's words, or ``None``."""

    return missing_upscaler_message(jobs, getattr(context.app, "app_state", None))


class ReplayJobHandler(ControlHandler):
    def setting_sets(self, context: ControlContext) -> list[dict[str, Any]]:
        """The form a phone draws while the PC is away: no values, which only a picture can give."""

        return [_descriptor_set()]

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        """``replay``: said only to a gateway that lists the feature, so a phone offers Run again only where both
        ends take it."""

        body = {"actions": [ACTION], "variation": list(VARIATION_KEYS)}
        return (
            SectionSource(
                lambda: (Section(SECTION, dict(body)),), build_every=300.0, feature=FEATURE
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
        if context.host is None or context.output_root is None or options.variants:
            raise ActionRefused("control_unavailable")
        if path.suffix.lower() not in _IMAGE_SUFFIXES:
            raise ActionRefused("not_an_image")
        source = self._source(context, path, digest)
        try:
            if options.settings:
                return self._variation(context, path, digest, source, options)
            return self._replay(context, path, digest, source, options)
        except SettingError as error:
            raise ActionRefused(error.code) from error

    # -- the source -----------------------------------------------------------------------------------------------

    def _source(self, context: ControlContext, path: Path, digest: str) -> _Source:
        """The job that made the picture, from the PC's own records. A changed file refuses outright."""

        from src.app.site_phone_followup import verified_history_source, verified_recipe_source

        assert context.output_root is not None
        with open_scoped(context.output_root, path) as stream:
            raw = stream.read(_SOURCE_BYTES + 1)
        if len(raw) > _SOURCE_BYTES or hashlib.sha256(raw).hexdigest() != digest:
            raise ActionRefused("source_changed")
        try:
            try:
                record, snapshot = verified_history_source(context.repository, path, raw)
            except SiteOutputError:
                record, snapshot = verified_recipe_source(context.repository, path, raw)
        except SiteOutputError as error:
            raise ActionRefused(
                "provenance_unverified",
                result={"why": "The PC cannot find the job that made this picture."},
            ) from error
        return _Source(record, snapshot)

    @staticmethod
    def _admissible(job: NormalizedJobRecord) -> None:
        """The queue's own refusal, told now: a model, backend or workflow version no longer registered."""

        from src.pipeline.execution_admission import require_execution_admission

        try:
            require_execution_admission(job)
        except Exception as error:  # noqa: BLE001 - any refusal is told, in words with no path
            log.info("A phone replay was refused at the queue's check (%s)", type(error).__name__)
            raise ActionRefused("not_registered", result={"why": _words(error)}) from error

    @staticmethod
    def _installed(context: ControlContext, job: NormalizedJobRecord) -> None:
        """The desktop's missing-upscaler refusal, in its words; an unknown list never refuses."""

        if refusal := missing_upscaler(context, (job,)):
            why = shown_words(refusal, _WHY_BYTES).replace("/", " ").replace("\\", " ")
            raise ActionRefused("model_unavailable", result={"why": why})

    def _current(self, context: ControlContext, path: Path, digest: str, snapshot: str) -> Any:
        def require_current() -> None:
            if self._source(context, path, digest).snapshot != snapshot:
                raise ActionRefused("source_changed")

        return require_current

    # -- replay ---------------------------------------------------------------------------------------------------

    def _replay(
        self,
        context: ControlContext,
        path: Path,
        digest: str,
        source: _Source,
        options: ActionInput,
    ) -> CompiledAction:
        from src.image_backends.model_policy_warnings import shown_model_warnings
        from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent

        record = source.record
        try:
            job = compile_replay_intent(ReplayIntent(record, parent_artifact_id=f"sha256:{digest}"))
        except (ValueError, RuntimeError) as error:
            raise ActionRefused("not_registered", result={"why": _words(error)}) from error
        self._admissible(job)
        self._installed(context, job)
        variable, form, current = self._form(record)
        return CompiledAction(
            (job,),
            (
                "Runs this picture's job again, exactly as it was recorded.",
                "The new job is linked to the original.",
                f"Checkpoint {_model(job)}.",
                *(() if variable else ("Only a plain text-to-image recipe can be changed.",)),
            ),
            tuple(shown_model_warnings(job)),
            (ACTION, "replay", record.job_id, source.snapshot, digest),
            reprocess=False,
            kind="followup",
            require_current=self._current(context, path, digest, source.snapshot),
            title="Run this again",
            settings_version=SETTINGS_VERSION,
            adjustable=form if variable else None,
            resolved={
                key: {"value": value, "source": "recorded"} for key, value in current.items()
            },
        )

    # -- variation ------------------------------------------------------------------------------------------------

    def _form(self, record: NormalizedJobRecord) -> tuple[bool, dict[str, Any], dict[str, Any]]:
        """``(whether a Variation is possible, its descriptor set, what the job recorded)``."""

        from src.pipeline.history_variation_compiler import variation_lock, variation_refusals

        seed: Any = record.seed
        recorded_seed = seed if type(seed) is int and 0 <= seed <= SEED_MAX else None
        current: dict[str, Any] = {"steps": int(record.steps), "cfg": float(record.cfg_scale)}
        if recorded_seed is not None:
            current["seed"] = recorded_seed
        lock = variation_lock(record)
        locked: dict[str, str] = {}
        if lock is not None:
            current.update(steps=lock.steps, cfg=lock.cfg_scale)
            locked = dict.fromkeys(("steps", "cfg"), f"Locked by the {lock.label}.")
        variable = not variation_refusals(record) and recorded_seed is not None
        return variable, _descriptor_set(values=current, seed=recorded_seed, locked=locked), current

    def _variation(
        self,
        context: ControlContext,
        path: Path,
        digest: str,
        source: _Source,
        options: ActionInput,
    ) -> CompiledAction:
        from src.image_backends.model_policy_warnings import shown_model_warnings
        from src.pipeline.history_variation_compiler import (
            HistoryVariationDraft,
            compile_history_variation,
            variation_refusals,
        )

        record = source.record
        refusals = variation_refusals(record)
        if refusals:
            raise ActionRefused("recipe_not_variable", result={"why": refusals[0]})
        variable, form, current = self._form(record)
        if not variable:
            raise ActionRefused("recipe_not_variable", result={"why": "Its seed was not recorded."})
        requested = {
            key: value
            for key, value in dict(options.settings).items()
            if not any(item["key"] == key and item["kind"] == "fixed" for item in form["settings"])
        }
        outcome = validate_settings(form, requested, options.settings_version)
        values = {
            key: value
            for key, value in outcome.values.items()
            if key in outcome.clamped or (-1 if value == "random" else value) != current[key]
        }
        if not values:  # nothing differs from the recipe: that is a Replay
            return self._replay(context, path, digest, source, options)
        changes: list[dict[str, str]] = []
        lines: list[str] = []
        for key, label in (("steps", "Steps"), ("cfg", "CFG"), ("seed", "Seed")):
            if key not in values:
                continue
            old, new = str(current[key]), str(values[key])
            if key != "seed":
                old, new = f"{current[key]:g}", f"{values[key]:g}"
            found = {"key": key, "label": label, "from": old, "to": new}
            if key in outcome.clamped:
                found["note"] = "clamped"
            changes.append(found)
            lines.append(change_line(found))
        seed = values.get("seed", current["seed"])
        seed = -1 if seed == "random" else seed
        changed: dict[str, Any] = {"seed": seed}
        if "steps" in values:
            changed["steps"] = values["steps"]
        if "cfg" in values:
            changed["cfg_scale"] = values["cfg"]
        settings = dict(values)
        draft = HistoryVariationDraft.from_source(record, parent_artifact_id=f"sha256:{digest}")
        try:
            job = compile_history_variation(
                draft.with_edits(**changed),
                metadata={
                    PHONE_SETTINGS_KEY: settings,
                    PHONE_SETTINGS_VERSION_KEY: SETTINGS_VERSION,
                    PHONE_SETTINGS_CHANGES_KEY: list(lines),
                },
            )
        except (ValueError, RuntimeError) as error:  # HistoryVariationRefused is a ValueError
            raise ActionRefused("recipe_not_variable") from error
        self._admissible(job)
        self._installed(context, job)
        if seed == -1:
            seed_line = "A new random seed."
        elif seed == current["seed"]:
            seed_line = f"The same seed ({seed}), so your changes are what differs."
        else:
            seed_line = f"Seed {seed}."
        return CompiledAction(
            (job,),
            (
                "A variation of this picture's job: the recipe with your changes, marked as a variation.",
                seed_line,
                f"Checkpoint {_model(job)}.",
            ),
            tuple(shown_model_warnings(job)),
            (
                ACTION,
                "variation",
                record.job_id,
                source.snapshot,
                digest,
                repr(sorted(settings.items(), key=lambda item: item[0])),
            ),
            reprocess=False,
            kind="followup",
            require_current=self._current(context, path, digest, source.snapshot),
            title="Run a variation",
            changes=tuple(changes),
            settings=settings,
            settings_version=SETTINGS_VERSION,
            adjustable=form,
            resolved={
                key: {"value": value, "source": "recorded"} for key, value in current.items()
            },
        )


HANDLER = ReplayJobHandler()

__all__ = ["ACTION", "FEATURE", "HANDLER", "SECTION", "SETTINGS_VERSION", "ReplayJobHandler"]
