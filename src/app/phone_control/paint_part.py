"""PHONE-PICTURE-TOOLS slice 2: the ``part`` tool of ``use_picture``: change what was painted over, keep the rest.

The phone sends what was painted as strokes (``params.drawing``). The PC draws the mask at the picture's own size and
compiles Review's masked edit (``prepare_mask_edit``), so the job is the one the PC's own mask editor makes. The
``paint_part`` section says whether this PC can: an older app sends none, and the phone then shows no such tool.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping
from operator import itemgetter
from pathlib import Path, PureWindowsPath
from typing import Any

from src.app.phone_control import picture_loras, prompt_edit
from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.plan import ActionRefused, CompiledAction, ControlContext, Section
from src.app.phone_control.validate import plain_words, validate_settings
from src.app.review_gateway_protocol import ActionInput
from src.app.site_media_files import SiteOutputError
from src.controller.masked_edit_service import MaskEditSettings
from src.utils import review_gateway_flags as gateway_flags
from src.utils import shared_ranges as ranges
from src.utils.picker_order import in_picker_order

log = logging.getLogger(__name__)

ACTION = "use_picture"
TOOL = "part"
FEATURE = gateway_flags.PAINT_PART
TITLE = "Change a part"
SETTINGS_VERSION = 1
#: The PC mask editor's own tick; left out of the values while it is off, so the job stays the one it always was.
KEEP = "keep_painted"
MAX_MODELS = 200
NO_MODEL = "The PC has no checkpoint that can change a part of a picture."


def refuse(detail: str, why: str) -> ActionRefused:
    words = " ".join(why.replace("/", " ").replace(chr(92), " ").split())
    return ActionRefused(detail, result={"why": words[:300]})


def can_paint(name: str) -> bool:
    """Whether checkpoint ``name`` takes a masked edit: the compiler's own verdict, asked early."""

    from src.image_backends.image_backend_types import normalize_image_backend_options
    from src.image_backends.masked_inpaint import require_mask_target
    from src.pipeline.image_engine_choice import followup_engine_id

    try:
        options = normalize_image_backend_options(None, model_name=name)
        engine = followup_engine_id(options, name, ("img2img",))
        require_mask_target(name, {"image": {"backend_id": engine}})
        return True
    except (OSError, ValueError, LookupError, RuntimeError) as error:
        log.debug("A checkpoint could not be judged (%s)", type(error).__name__)
        return False


def usable_models(host: Any) -> dict[str, str]:
    """``{choice id: checkpoint}`` for the PC's visible checkpoints that take a masked edit."""

    from src.app.review_gateway_actions import model_choice_id

    names = [name for name in host.gateway_models() if can_paint(name)]
    return {model_choice_id(name): name for name in names[:MAX_MODELS]}


def _label(name: str) -> str:
    return PureWindowsPath(name).name[:80]


def section(context: ControlContext) -> Section:
    models = usable_models(context.host)
    listed = in_picker_order(
        [{"id": key, "label": _label(name)} for key, name in models.items()],
        key=itemgetter("label"),
    )
    why = "" if models else NO_MODEL
    return Section(FEATURE, {"available": bool(models), "why": why, "models": listed})


def form(models: Mapping[str, str], checkpoint: str) -> dict[str, Any]:
    """What the phone's screen starts from: the PC mask editor's own numbers, and no words, as there."""

    usual = MaskEditSettings("")
    settings = [
        entry("tool", "Tool", "fixed", default=TOOL),
        entry("positive", "What should be there", "text", max_length=ranges.MAX_PROMPT),
        entry(
            "checkpoint",
            "Model",
            "choice",
            choices=in_picker_order(
                [choice_entry(key, _label(name)) for key, name in models.items()],
                key=itemgetter("label"),
            ),
            default=checkpoint,
        ),
        entry(
            "denoise",
            "Denoise",
            "number",
            minimum=0.05,
            maximum=ranges.MAX_EDIT_DENOISE,
            step=0.05,
            default=usual.denoise,
            help="Higher changes more of what was there.",
        ),
        entry(
            "mask_blur",
            "Soft edge",
            "integer",
            minimum=0,
            maximum=ranges.MAX_MASK_BLUR,
            step=1,
            default=usual.mask_blur,
            help="How far the change blends into the rest, in pixels.",
        ),
        entry(
            "padding",
            "Look around it",
            "integer",
            minimum=0,
            maximum=ranges.MAX_MASK_PADDING,
            step=8,
            default=usual.padding,
            help="How much around the painted part the PC takes into account, in pixels.",
        ),
        entry(
            KEEP,
            "Keep the painted part, change the rest",
            "toggle",
            default=False,
            help="On: what you painted stays and everything around it changes.",
        ),
    ]
    return setting_set(ACTION, settings, version=SETTINGS_VERSION, action=ACTION)


def compile_part(
    context: ControlContext,
    path: Path,
    digest: str,
    asked: dict[str, Any],
    options: ActionInput,
) -> CompiledAction:
    """``asked`` are the settings without ``tool``. Without words the answer is the filled-in form."""

    from src.app.review_gateway_actions import _same_model

    models = usable_models(context.host)
    if not models:
        raise refuse("model_unavailable", NO_MODEL)
    baseline = context.host.image_baseline(path)
    recorded = str(baseline.get("prompt") or "")
    made_with = str(baseline.get("model") or "")
    own = next((key for key, name in models.items() if _same_model(name, made_with)), "")
    shown = form(models, own or next(iter(models)))
    raw = asked.pop("positive", None)
    if raw is None:
        raise ActionRefused("prompt_required", settings=shown)
    if not isinstance(raw, str):
        raise ActionRefused("setting_invalid")
    checks = [item for item in shown["settings"] if item["key"] not in ("tool", "positive")]
    outcome = validate_settings({**shown, "settings": checks}, asked, options.settings_version)
    values = {**{item["key"]: item["default"] for item in checks}, **outcome.values}
    keep = bool(values.pop(KEEP, False))
    if keep:
        values[KEEP] = True
    words, _cut = plain_words(raw, ranges.MAX_PROMPT)
    if not words.strip():
        raise ActionRefused("prompt_required", settings=shown)
    if options.drawing is None:
        raise refuse(
            "setting_invalid", f"Paint over the part to {'keep' if keep else 'change'} first."
        )
    edit = MaskEditSettings(
        words, float(values["denoise"]), int(values["mask_blur"]), int(values["padding"])
    )
    try:
        draft = context.host.compile_gateway_masked_edit(
            path,
            digest,
            drawing=options.drawing,
            settings=edit,
            model=None if values["checkpoint"] == own else models[values["checkpoint"]],
            **({KEEP: True} if keep else {}),
        )
    except SiteOutputError as error:
        if error.__cause__ is None:
            raise
        why = prompt_edit.shown_words(str(error.__cause__), 300)
        raise refuse("operation_unsupported", why) from error
    return _answer(draft, digest, values, words, recorded, shown)


def _answer(
    draft: Any,
    digest: str,
    values: Mapping[str, Any],
    words: str,
    recorded: str,
    shown: Mapping[str, Any],
) -> CompiledAction:
    from src.image_backends.model_policy_warnings import shown_model_warnings
    from src.pipeline.image_edit_inputs import KEY
    from src.pipeline.policy_warnings import with_provenance_metadata

    (job,) = draft.records
    picture_loras.check(ACTION, SETTINGS_VERSION, [(words, recorded)], (job,))
    settings = {"tool": TOOL, "positive": words, **values}
    line = f"{TITLE} · denoise {values['denoise']:g}"
    mask = job.config["img2img"][KEY]["mask"]
    metadata = {
        **dict(job.provenance.metadata or {}),
        **prompt_edit._recorded_as(settings, [line]),
        ACTION: {"tool": TOOL, "source_sha256": digest, "mask_sha256": mask["sha256"]},
    }
    job = with_provenance_metadata(job, metadata)
    return CompiledAction(
        (job,),
        (
            "Keeps the painted part as it is and changes the rest of the picture."
            if values.get(KEEP)
            else "Changes only the painted part; the rest of the picture stays as it is.",
            f"{mask['width']} × {mask['height']}, denoise {values['denoise']:g}.",
            f"Checkpoint {_label(str(job.base_model or ''))}.",
            "The original stays too: the result is a new picture.",
        ),
        tuple(shown_model_warnings(job)),
        (
            ACTION,
            TOOL,
            digest,
            mask["sha256"],
            prompt_edit._fingerprint(job),
            hashlib.sha256(str(job.base_model or "").encode("utf-8")).hexdigest(),
            *(f"{key}={values[key]}" for key in sorted(values)),
        ),
        reprocess=True,
        kind="rework",
        require_current=draft.require_current,
        pairs_original=True,
        title=TITLE,
        settings=settings,
        settings_version=SETTINGS_VERSION,
        adjustable=dict(shown),
    )


__all__ = ["FEATURE", "TITLE", "TOOL", "can_paint", "compile_part", "section", "usable_models"]
