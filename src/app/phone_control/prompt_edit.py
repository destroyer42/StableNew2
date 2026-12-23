"""PHONE-CONTROL P2 (CTL-PROMPT): the ``prompt_edit`` action, editing one picture's prompt from the phone.

Three modes. **Edit** (IMG-IDEOGRAM46-EDIT) is Review's Ideogram 4.6 edit of this exact picture: ``positive`` is then
the instruction, and nothing else is set. The other two (owner decision Q1): **Regenerate**, the default when the recipe allows it, is a fresh picture from the
recorded recipe with the same seed (``HistoryVariationDraft`` and ``compile_history_variation``). **Rework** is Review's
img2img re-work of this exact picture with the prompt replaced. A mode left unnamed is the first of these two the
picture allows. Settings on ``prompt_tweak`` and ``more_like_this`` stay refused (``setting_unknown``).

A prepare's ``settings`` carry what the phone's editor starts from, as extra members of the ``mode``, ``positive`` and
``negative`` descriptors (a prompt is longer than a ``default`` may be): ``mode``'s ``default`` is the mode answered,
its ``choices`` the modes the picture allows and ``help`` why Regenerate is not one; ``value`` is the recorded prompt,
``cut`` says only its start fits, ``editable: false`` a negative prompt the model does not take. A prompt is prompt text
only: it is checked for tags that name files, made one line, and shown without paths. Nothing here admits or builds a
job of its own.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Any

from src.app.phone_control import picture_loras
from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
)
from src.app.phone_control.prompt_batch import edited_words, take_edits
from src.app.phone_control.validate import (
    SEED_MAX,
    SettingError,
    plain_words,
    validate_settings,
)
from src.app.review_gateway_protocol import ActionInput, ActionRequest, ControlRequest
from src.app.review_gateway_settings import (
    ReworkAdjustment,
    adjustment,
    applied,
    change_entries,
    change_line,
    changed_values,
    clean,
    descriptors,
    effective_values,
    listed_samplers,
    locked_settings,
    recorded_values,
    resolved_values,
)
from src.app.site_media_files import SiteOutputError, open_scoped
from src.image_backends.comfy_ideogram46_edit import EDIT_LIMITS_TEXT
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.phone_settings_provenance import (
    PHONE_BATCH_KEY,
    PHONE_SETTINGS_CHANGES_KEY,
    PHONE_SETTINGS_KEY,
    PHONE_SETTINGS_VERSION_KEY,
    phone_batch_block,
)
from src.pipeline.reprocess_config import rework_notice_lines
from src.pipeline.sampling_lock import lock_summary
from src.review.prompt_ops import PromptEdits

log = logging.getLogger(__name__)

ACTION = "prompt_edit"
#: The version of this package's descriptor sets (design 5.2).
SETTINGS_VERSION = 1
#: Design section 9: the longest prompts a phone may send, and so be sent.
LIMITS = {"positive": 4000, "negative": 2000}
_LABELS = {"positive": "Prompt", "negative": "Negative prompt"}
EDIT = "edit"
MODES = {
    "regenerate": "Regenerate",
    "rework": "Rework this picture",
    EDIT: "Edit with Ideogram 4.6",
}
#: The rework's own settings are the Review img2img ones, under the same keys and bounds.
_REWORK = "another_model"
_SOURCE_BYTES = 256 * 1024 * 1024
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
#: A drive or share path inside a prompt. A prompt's own ``\(`` escapes are not paths and stay.
_PATH = re.compile(r"(?<!\w)[A-Za-z]:[\\/][^\s,;\"'()]*|\\\\[^\s,;\"'()\\]+\\[^\s,;\"'()]*")
_ESCAPE = re.compile(r"\\([()\[\]{}])")
_HINTS = {
    "regenerate": "A fresh picture from the same recipe. Keep the seed to see what only your words changed.",
    "rework": "Not enough change? Raise Denoise. Lost the face or pose? Lower Denoise or raise Steps.",
    EDIT: f"Say what to change, such as: make the bicycle red. The picture needs {EDIT_LIMITS_TEXT}.",
}


@dataclass(frozen=True)
class _Source:
    """The job that made the picture, when it can be regenerated from it."""

    record: NormalizedJobRecord
    snapshot: str
    seed: int


def unchanged_words(sent: str, recorded: str, limit: int) -> bool:
    """Whether ``sent`` says what the picture recorded, or what the phone was shown of it."""

    def line(text: str) -> str:
        return " ".join(text.split())

    seen = (recorded, shown_words(recorded, len(recorded)), shown_words(recorded, limit))
    return line(sent) in {line(text) for text in seen}


def shown_words(text: str, limit: int) -> str:
    """A recorded prompt as the phone is sent it: no drive or share path, within the transport bound."""

    reduced = _PATH.sub(lambda found: PureWindowsPath(found.group(0)).name, text)
    return reduced[:limit]


def _edit(
    name: str, words: Mapping[str, Any], recorded: str, *, exact: bool = False
) -> tuple[str | None, bool]:
    """``(the replacement prompt, whether it was cut)``; ``None`` keeps the recorded one.

    ``exact`` (PB-3b): the PC made ``words`` itself from the recorded prompt, so they are not phone text to check."""

    if name not in words:
        return None, False
    raw = words[name]
    if not isinstance(raw, str):
        raise ActionRefused("setting_invalid")
    if exact:
        return (None if " ".join(raw.split()) == " ".join(recorded.split()) else raw), False
    if unchanged_words(raw, recorded, LIMITS[name]):
        return None, False
    try:
        text, cut = plain_words(raw, LIMITS[name])
    except SettingError as error:
        raise ActionRefused(error.code) from error
    if name == "positive" and not text:
        raise ActionRefused("prompt_required")
    return text, cut


def _terms(text: str) -> list[str]:
    return [term.strip() for term in re.split(r"[,\n]", text) if term.strip()]


def _brief(terms: list[str]) -> str:
    """Terms as one short diff line; a prompt's escapes read as the characters they stand for."""

    text = _ESCAPE.sub(r"\1", ", ".join(terms))
    return text if len(text) <= 200 else text[:199].rstrip() + "…"


def diff_words(
    name: str, old: str, new: str, note: str = "", *, label: str = ""
) -> list[dict[str, str]]:
    """Which words a changed prompt gains and loses, as summary ``changes`` (design 5.5)."""

    before, after = _terms(shown_words(old, 10**9)), _terms(new)  # what the phone saw, so no path
    added = list((Counter(after) - Counter(before)).elements())
    removed = list((Counter(before) - Counter(after)).elements())
    label = label or _LABELS[name]
    found = []
    if added:
        found.append({"key": name, "label": label, "from": "", "to": _brief(added)})
    if removed:
        found.append(
            {"key": f"{name}_removed", "label": label, "from": _brief(removed), "to": "removed"}
        )
    if not found:
        found.append({"key": name, "label": label, "from": "same words", "to": "reordered"})
    if note:
        found[0]["note"] = note
    return found


def _diff_line(found: Mapping[str, str]) -> str:
    """ "Prompt + in the snow": what the job records, for More info and the compare view."""

    if found["to"] == "removed":
        return f"{found['label']} − {found['from']}"
    if not found["from"]:
        return f"{found['label']} + {found['to']}"
    return f"{found['label']} {found['from']} → {found['to']}"


_NO_REWORK = (
    "Rework this picture is not offered: this picture's model can't rework an existing picture yet."
)


def _img2img_refused(host: Any, path: Path) -> bool:
    from src.review.correction_advice import unavailable_rework

    try:
        return "prompt_tweak" in unavailable_rework(host.image_baseline(path))[1]
    except Exception as error:  # noqa: BLE001 - unknown: the rework compile still refuses when asked
        log.debug("A picture's model could not be judged (%s)", type(error).__name__)
        return False


def _without_rework(compiled: CompiledAction) -> CompiledAction:
    """The editor without the rework mode, and the line saying why."""

    shown = dict(compiled.adjustable or {})
    shown["settings"] = [
        {
            **item,
            "choices": [c for c in item["choices"] if c["id"] != "rework"],
            "help": _NO_REWORK,
        }
        if item["key"] == "mode"
        else item
        for item in shown.get("settings", [])
    ]
    return replace(compiled, adjustable=shown, lines=(*compiled.lines, _NO_REWORK))


def _descriptor_set(
    mode: str,
    *,
    modes: tuple[str, ...] = tuple(MODES),
    values: Mapping[str, Any] | None = None,
    samplers: tuple[str, ...] = (),
    seed: int | None = None,
    target: str = ACTION,
    locked: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """The settings of ``mode``. The phone draws ``mode``, ``positive`` and ``negative`` itself, in its editor."""

    shown = [
        entry("mode", "How", "choice", choices=[choice_entry(name, MODES[name]) for name in modes]),
        entry("positive", _LABELS["positive"], "text", max_length=LIMITS["positive"]),
        entry("negative", _LABELS["negative"], "text", max_length=LIMITS["negative"]),
    ]
    if mode == EDIT:
        shown[1]["label"] = "What to change"
    elif mode == "rework":
        rework = descriptors(_REWORK, samplers=samplers, defaults=values, locked=locked)
        assert rework is not None
        shown += [item for item in rework["settings"] if item["key"] != "prompt_extra"]
    else:
        options = values or {}
        seed_field = entry("seed", "Seed", "seed", default="keep")
        if seed is not None:
            seed_field["default_label"] = str(seed)
        shown += [
            entry(
                "steps",
                "Steps",
                "integer",
                minimum=1,
                maximum=150,
                step=1,
                help="More steps take longer and can add detail.",
                **({"default": options["steps"]} if "steps" in options else {}),
            ),
            entry(
                "cfg",
                "CFG",
                "number",
                minimum=0,
                maximum=30,
                step=0.5,
                help="How closely to follow the prompt.",
                **({"default": options["cfg"]} if "cfg" in options else {}),
            ),
            seed_field,
        ]
        if locked:
            shown = [
                entry(
                    item["key"],
                    item["label"],
                    "fixed",
                    default=options.get(item["key"]),
                    help=locked[item["key"]],
                )
                if item["key"] in locked
                else item
                for item in shown
            ]
    return setting_set(
        target,
        shown,
        version=SETTINGS_VERSION,
        hint=_HINTS[mode],
        action=ACTION if target == ACTION else "",
    )


class PromptEditHandler(ControlHandler):
    def ready(
        self, context: ControlContext, request: ControlRequest | ActionRequest | None
    ) -> bool:
        """A waiting request that names a sampler waits for the backend's list."""

        settings = dict(request.settings) if request is not None else {}
        if "sampler" not in settings or context.host is None:
            return True  # without an application the compile refuses at once
        return bool(context.host.gateway_samplers())

    def setting_sets(self, context: ControlContext) -> list[dict[str, Any]]:
        """The forms a phone draws while the PC is away: no values, which only a picture can give."""

        if context.host is None:
            return []
        try:
            samplers = listed_samplers(context.host.gateway_samplers())
        except Exception as error:  # noqa: BLE001 - without Forge's list the form has no sampler field
            log.debug("No sampler list for the prompt form (%s)", type(error).__name__)
            samplers = ()
        return [
            _descriptor_set("regenerate"),
            _descriptor_set("rework", samplers=samplers, target=f"{ACTION}_rework"),
            _descriptor_set(EDIT, target=f"{ACTION}_{EDIT}"),
        ]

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
        requested = dict(options.settings)
        mode = requested.pop("mode", "")
        if mode not in ("", *MODES):
            raise ActionRefused("setting_invalid")
        words = {name: requested.pop(name) for name in LIMITS if name in requested}
        # PB-3b: edits (replace, remove, add) are applied to this picture's own prompts, so a whole prompt beside them
        # would say two things.
        edits, requested = take_edits(requested)
        if edits is not None and words:
            raise ActionRefused("setting_invalid")
        if mode == EDIT and edits is not None:
            raise ActionRefused("setting_invalid")  # word edits change a prompt, not an instruction
        batch = _Batch.of(options.batch) if edits is not None else None
        source, why_not = self._source(context, path, digest)
        mode = mode or ("regenerate" if source is not None else "rework")
        modes = tuple(MODES) if source is not None else ("rework", EDIT)
        # A model that cannot img2img its own picture is not offered "Rework this picture"; the note says why.
        unreworkable = source is not None and _img2img_refused(context.host, path)
        if unreworkable:
            modes = ("regenerate", EDIT)
        try:
            if mode == EDIT:
                return self._ideogram46_edit(context, path, digest, words, requested, modes)
            if mode == "rework":
                return self._rework(
                    context, path, digest, words, requested, modes, why_not, edits, batch
                )
            if source is None:
                raise ActionRefused("recipe_not_variable")
            compiled = self._regenerate(
                context, path, digest, source, words, requested, options, edits, batch
            )
            return _without_rework(compiled) if unreworkable else compiled
        except SettingError as error:
            raise ActionRefused(error.code) from error

    # -- the source -----------------------------------------------------------------------------------------------

    def _source(
        self, context: ControlContext, path: Path, digest: str
    ) -> tuple[_Source | None, str]:
        """The job to regenerate from, or ``(None, why not)``. A changed file refuses outright."""

        from src.app.site_phone_followup import verified_history_source, verified_recipe_source
        from src.pipeline.history_variation_compiler import variation_refusals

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
        except SiteOutputError:
            return None, "the PC cannot find the job that made it."
        refusals = variation_refusals(record)
        if refusals:
            return None, refusals[0]
        seed: Any = record.seed
        if type(seed) is not int or not 0 <= seed <= SEED_MAX:
            recorded = context.host.gateway_recorded(path)
            seed = recorded_values("another_model", recorded).get("seed")
        if type(seed) is not int or not 0 <= seed <= SEED_MAX:
            return None, "its seed was not recorded."
        return _Source(record, snapshot, seed), ""

    # -- regenerate -----------------------------------------------------------------------------------------------

    def _regenerate(
        self,
        context: ControlContext,
        path: Path,
        digest: str,
        source: _Source,
        words: Mapping[str, Any],
        requested: Mapping[str, Any],
        options: ActionInput,
        edits: PromptEdits | None = None,
        batch: _Batch | None = None,
    ) -> CompiledAction:
        from src.image_backends.model_policy_warnings import shown_model_warnings
        from src.pipeline.history_variation_compiler import (
            HistoryVariationDraft,
            compile_history_variation,
            negative_prompt_editable,
            variation_lock,
        )

        record = source.record
        recorded = {
            "positive": str(record.positive_prompt or ""),
            "negative": str(record.negative_prompt or ""),
        }
        lock = variation_lock(record)
        locked = (
            {} if lock is None else dict.fromkeys(("steps", "cfg"), f"Locked by the {lock.label}.")
        )
        current = {"steps": int(record.steps), "cfg": float(record.cfg_scale), "seed": source.seed}
        if lock is not None:
            current.update(steps=lock.steps, cfg=lock.cfg_scale)
            requested = {key: value for key, value in requested.items() if key not in locked}
        form = _descriptor_set("regenerate", values=current, seed=source.seed, locked=locked)
        outcome = validate_settings(
            {
                **form,
                "settings": [i for i in form["settings"] if i["key"] not in ("mode", *LIMITS)],
            },
            requested,
            options.settings_version,
        )
        values = {
            key: value
            for key, value in outcome.values.items()
            if key in outcome.clamped or (-1 if value == "random" else value) != current[key]
        }
        editable = negative_prompt_editable(record)
        notes: list[str] = []
        if edits is not None:
            words, notes = edited_words(edits, recorded, editable)
        changes: list[dict[str, str]] = []
        prompts: dict[str, str] = {}
        for name in LIMITS:
            text, cut = _edit(name, words, recorded[name], exact=edits is not None)
            if text is None:
                continue
            if name == "negative" and not editable:
                changes.append(
                    {
                        "key": name,
                        "label": _LABELS[name],
                        "from": "",
                        "to": _brief(_terms(text)) or "empty",
                        "note": "policy_owned",
                    }
                )
                continue
            prompts[name] = text
            changes += diff_words(name, recorded[name], text, "clamped" if cut else "")
        lines = [_diff_line(found) for found in changes if found.get("note") != "policy_owned"]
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
        settings: dict[str, Any] = {"mode": "regenerate", **prompts, **values}
        seed = values.get("seed", source.seed)
        seed = -1 if seed == "random" else seed

        draft = HistoryVariationDraft.from_source(record, parent_artifact_id=f"sha256:{digest}")
        changed: dict[str, Any] = {"seed": seed}
        if "positive" in prompts:
            changed["positive_prompt"] = prompts["positive"]
        if "negative" in prompts:
            changed["negative_prompt"] = prompts["negative"]
        if "steps" in values:
            changed["steps"] = values["steps"]
        if "cfg" in values:
            changed["cfg_scale"] = values["cfg"]
        try:
            job = compile_history_variation(
                draft.with_edits(**changed), metadata=_recorded_as(settings, lines, batch)
            )
        except (ValueError, RuntimeError) as error:  # HistoryVariationRefused is a ValueError
            raise ActionRefused("recipe_not_variable") from error

        asked = (prompts.get("positive"), recorded["positive"])
        picture_loras.check(ACTION, SETTINGS_VERSION, [asked], (job,))

        def require_current() -> None:
            found, _why = self._source(context, path, digest)
            if found is None or found.snapshot != source.snapshot:
                raise ActionRefused("source_changed")

        if seed == -1:
            seed_line = "A new random seed."
        elif seed == source.seed:
            seed_line = f"The same seed ({seed}), so your changes are what differs."
        else:
            seed_line = f"Seed {seed}."
        nothing = (
            ("Nothing is changed: this would make the same picture again.",)
            if not lines and seed == source.seed
            else ()
        )
        return CompiledAction(
            (job,),
            (
                *nothing,
                "A new picture from this picture's recipe: same checkpoint and settings.",
                seed_line,
                f"Checkpoint {_model(job)}.",
                *((summary[:200],) if (summary := lock_summary(job.extra_metadata)) else ()),
                *(line[:200] for line in notes),
            ),
            tuple(shown_model_warnings(job)),
            (ACTION, "regenerate", record.job_id, source.snapshot, digest, _fingerprint(job)),
            reprocess=False,
            kind="followup",
            require_current=require_current,
            title="Regenerate with your prompt",
            changes=tuple(changes),
            settings=settings,
            settings_version=SETTINGS_VERSION,
            adjustable=_editor(
                form,
                "regenerate",
                recorded,
                negative_editable=editable,
                preview=prompts if edits is not None else None,
            ),
            resolved={
                key: {"value": value, "source": "recorded"} for key, value in current.items()
            },
            result={"notes": notes} if edits is not None else None,
        )

    # -- edit -----------------------------------------------------------------------------------------------------

    def _ideogram46_edit(
        self,
        context: ControlContext,
        path: Path,
        digest: str,
        words: Mapping[str, Any],
        requested: Mapping[str, Any],
        modes: tuple[str, ...],
    ) -> CompiledAction:
        """Review's Ideogram 4.6 edit; a picture it cannot take is refused in one plain sentence."""

        from src.image_backends.comfy_ideogram46_edit import (
            check_edit_instruction,
            freeze_edit_source,
        )
        from src.image_backends.comfy_ideogram46_profile import (
            IDEOGRAM46_EDIT_PROFILE,
            Ideogram46ProfileError,
        )
        from src.image_backends.model_policy_warnings import shown_model_warnings

        if requested:
            raise ActionRefused("setting_unknown")
        if words.get("negative"):
            raise ActionRefused("setting_invalid")
        empty = {"positive": "", "negative": ""}
        form = _editor(_descriptor_set(EDIT, modes=modes), EDIT, empty, negative_editable=False)
        raw = words.get("positive") or ""
        if not isinstance(raw, str):
            raise ActionRefused("setting_invalid")
        try:
            source = freeze_edit_source(IDEOGRAM46_EDIT_PROFILE, path)
            if not raw.strip():
                raise ActionRefused("prompt_required", settings=form)  # the editor starts from this
            instruction, cut = plain_words(raw, LIMITS["positive"])
            instruction = check_edit_instruction(IDEOGRAM46_EDIT_PROFILE, instruction)
        except Ideogram46ProfileError as error:
            why = setting_set(
                ACTION, [], version=SETTINGS_VERSION, action=ACTION, hint=str(error)[:200]
            )
            raise ActionRefused("setting_invalid", settings=why) from error
        change = {"key": "positive", "label": "Edit", "from": "", "to": _brief([instruction])}
        if cut:
            change["note"] = "clamped"
        settings = {"mode": EDIT, "positive": instruction}
        draft = context.host.compile_gateway_ideogram46_edit(
            path,
            digest,
            instruction=instruction,
            metadata=_recorded_as(settings, [_diff_line(change)]),
        )
        [job] = draft.records
        if job.positive_prompt != instruction:
            log.error("A phone picture edit did not reach the compiled job")
            raise ActionRefused("compile_failed")
        return CompiledAction(
            tuple(draft.records),
            (
                f"Ideogram 4.6 changes this exact picture ({source.width}x{source.height}) as you say.",
                "The original stays as it is; the result is a new image in Reprocess.",
                f"Checkpoint {_model(job)}.",
            ),
            tuple(shown_model_warnings(job)),
            (ACTION, EDIT, str(job.base_model or ""), digest, _fingerprint(job)),
            reprocess=True,
            kind="rework",
            require_current=draft.require_current,
            title="Edit with Ideogram 4.6",
            changes=(change,),
            settings=settings,
            settings_version=SETTINGS_VERSION,
            adjustable=form,
        )

    # -- rework ---------------------------------------------------------------------------------------------------

    def _rework(
        self,
        context: ControlContext,
        path: Path,
        digest: str,
        words: Mapping[str, Any],
        requested: Mapping[str, Any],
        modes: tuple[str, ...],
        why_not: str,
        edits: PromptEdits | None = None,
        batch: _Batch | None = None,
    ) -> CompiledAction:
        from src.image_backends.model_policy_warnings import shown_model_warnings

        host = context.host
        baseline = host.image_baseline(path)
        recorded = {
            "positive": str(baseline.get("prompt") or ""),
            "negative": str(baseline.get("negative_prompt") or ""),
        }
        plain = None
        notes: list[str] = []
        if (
            edits is not None
        ):  # PB-3b: whether the model takes a negative prompt is read from the plain compile
            plain = host.compile_gateway_img2img(path, digest)
            words, notes = edited_words(
                edits, recorded, not locked_settings(_REWORK, plain.records[0])
            )
        prompts: dict[str, str] = {}
        changes: list[dict[str, str]] = []
        for name in LIMITS:
            text, cut = _edit(name, words, recorded[name], exact=edits is not None)
            if text is None:
                continue
            prompts[name] = text
            changes += diff_words(name, recorded[name], text, "clamped" if cut else "")
        if not prompts.get("positive", recorded["positive"]).strip():
            raise ActionRefused("prompt_required")
        lines = [_diff_line(found) for found in changes]
        samplers: tuple[str, ...] = listed_samplers(host.gateway_samplers())
        if "sampler" in requested and not samplers:
            raise ActionRefused("app_busy")  # the backend's lists are not loaded yet

        if plain is None:
            plain = host.compile_gateway_img2img(path, digest)  # says what each setting is now
        [job] = plain.records
        before = effective_values(_REWORK, job)
        locked = locked_settings(_REWORK, job)
        negative_editable = not locked
        if (
            not negative_editable and "negative" in prompts
        ):  # Z-Image Turbo: not sent, so never claimed as a change
            del prompts["negative"]
            changes[:] = [found for found in changes if not found["key"].startswith("negative")]
            lines = [_diff_line(found) for found in changes]
        values, clamped = clean(_REWORK, requested, samplers=samplers)
        values.pop("prompt_extra", None)  # not offered here: the whole prompt is
        values = changed_values(values, clamped, before)
        values = {key: value for key, value in values.items() if key not in locked}
        numbers = change_entries(_REWORK, before, values, clamped)
        changes += numbers
        lines += [change_line(found) for found in numbers]
        settings: dict[str, Any] = {"mode": "rework", **prompts, **values}
        base = adjustment(_REWORK, values, ())
        adjust = ReworkAdjustment(
            base.overrides,
            "",
            _recorded_as(settings, lines, batch),
            base.denoise,
        )
        draft = host.compile_gateway_img2img(
            path,
            digest,
            prompt=prompts.get("positive"),
            negative=prompts.get("negative"),
            adjust=adjust,
            **({"batch": batch.review} if batch else {}),  # the N reworks are one Review batch
        )
        [job] = draft.records
        if (
            not applied(_REWORK, values, job)
            or ("positive" in prompts and job.positive_prompt != prompts["positive"])
            or ("negative" in prompts and job.negative_prompt != prompts["negative"])
        ):
            log.error("A phone prompt edit did not reach the compiled job")
            raise ActionRefused("compile_failed")
        asked = (prompts.get("positive"), recorded["positive"])
        picture_loras.check(ACTION, SETTINGS_VERSION, [asked], (job,))

        denoise = effective_values(_REWORK, job).get("denoise")
        at = f" at denoise {denoise:g}" if isinstance(denoise, int | float) else ""
        note = f"Regenerate is not possible for this picture: {why_not}" if why_not else ""
        try:
            resolved = resolved_values(
                _REWORK, job, recorded_values(_REWORK, host.gateway_recorded(path))
            )
        except Exception as error:  # noqa: BLE001 - extra information; the action does not need it
            log.debug("The picture's own settings could not be read (%s)", type(error).__name__)
            resolved = {}
        return CompiledAction(
            tuple(draft.records),
            (
                f"img2img of this exact picture with your prompt{at}, same checkpoint.",
                "The original stays as it is; the result is a new image in Reprocess.",
                f"Checkpoint {_model(job)}.",
                *((note[:200],) if note else ()),
                *(line[:200] for line in notes),
                *(line[:200] for line in rework_notice_lines(job.extra_metadata)),
            ),
            tuple(shown_model_warnings(job)),
            (ACTION, "rework", str(job.base_model or ""), digest, _fingerprint(job)),
            reprocess=True,
            kind="rework",
            require_current=draft.require_current,
            title="Rework with your prompt",
            changes=tuple(changes),
            settings=settings,
            settings_version=SETTINGS_VERSION,
            adjustable=_editor(
                _descriptor_set(
                    "rework", modes=modes, values=before, samplers=samplers, locked=locked
                ),
                "rework",
                recorded,
                negative_editable=negative_editable,
                note=note,
                preview=prompts if edits is not None else None,
            ),
            resolved=resolved,
            result={"notes": notes} if edits is not None else None,
        )


def _editor(
    form: dict[str, Any],
    mode: str,
    recorded: Mapping[str, str],
    *,
    negative_editable: bool = True,
    note: str = "",
    preview: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """``form`` with what the phone's editor starts from (see the module's description).

    ``preview`` (PB-3b): the prompts a batch edit makes of this picture's own, beside the recorded ``value``."""

    found = []
    for item in form["settings"]:
        key = item["key"]
        if key == "mode":
            item = {**item, "default": mode, **({"help": note[:200]} if note else {})}
        elif key in LIMITS:
            limit = LIMITS[key]
            shown = shown_words(recorded[key], limit + 1)
            item = {**item, "value": shown[:limit]}
            if len(shown) > limit:
                item["cut"] = True
            if key == "negative" and not negative_editable:
                item["editable"] = False
            if preview is not None:
                item["preview"] = shown_words(preview.get(key, recorded[key]), limit)
        found.append(item)
    return {**form, "settings": found}


def _model(record: NormalizedJobRecord) -> str:
    return PureWindowsPath(str(record.base_model or "")).name or "the recorded checkpoint"


def _fingerprint(record: NormalizedJobRecord) -> str:
    """The prompts a job would run with, without repeating them."""

    text = f"{record.positive_prompt}\x00{record.negative_prompt}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _Batch:
    """PB-3b: the phone batch a Tweak prompt belongs to: its id and how many pictures were selected."""

    id: str
    count: int

    @classmethod
    def of(cls, reference: tuple[str, int, int] | None) -> _Batch | None:
        return None if reference is None else cls(reference[0], reference[2])

    @property
    def review(self) -> tuple[str, int]:
        """What ``prepare_review_batch`` takes: the N reworks are one Review batch."""

        return self.id, self.count

    @property
    def name(self) -> str:
        return f"Tweaked prompts · {self.count} {'picture' if self.count == 1 else 'pictures'}"


def _recorded_as(
    settings: Mapping[str, Any], lines: list[str], batch: _Batch | None = None
) -> dict[str, Any]:
    """What the job records about this request, over what an earlier phone job left on its source.

    A batched Tweak prompt also records the group its picture arrives in (``phone_batch``; the words never go into the
    name)."""

    return {
        PHONE_SETTINGS_KEY: dict(settings),
        PHONE_SETTINGS_VERSION_KEY: SETTINGS_VERSION,
        PHONE_SETTINGS_CHANGES_KEY: list(lines),
        **({PHONE_BATCH_KEY: phone_batch_block(batch.id, batch.name)} if batch else {}),
    }


HANDLER = PromptEditHandler()

__all__ = [
    "ACTION",
    "HANDLER",
    "LIMITS",
    "SETTINGS_VERSION",
    "PromptEditHandler",
    "diff_words",
    "shown_words",
    "unchanged_words",
]
