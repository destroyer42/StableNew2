"""PHONE-PICTURE-TOOLS: the ``use_picture`` action, a new picture guided by one the owner chose on the phone.

``params.settings.tool`` says what is taken from the picture: its ``pose``, ``outlines`` (canny), ``depth`` or ``face``.
The PC makes the map (``ReferenceMapService``, the PC editor's own), compiles it as a ControlNet unit the way a batch
file's block is (``batch_inbox.image_edits``) and builds a plain txt2img job. A face needs no map: the picture is the
reference. A request without ``positive`` is answered ``prompt_required`` with the filled-in form and makes no map.

A map takes seconds, so it is made in one background slot and the request waits (``StillWorking``). It is kept by picture
digest and kind, because the confirm step compiles again. ``part`` (paint over a part and change it) needs no map and is
Review's masked edit instead: ``paint_part``. Design: ``docs/work_packages/PHONE-PICTURE-TOOLS_design.md``.
"""

from __future__ import annotations

import hashlib
import logging
from collections import OrderedDict
from collections.abc import Mapping
from operator import itemgetter
from pathlib import Path, PureWindowsPath
from typing import Any

from src.app.phone_control import paint_part, picture_loras, prompt_edit
from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.phone_control.prep_worker import PrepWorker
from src.app.phone_control.validate import SettingError, plain_words, validate_settings
from src.app.review_gateway_protocol import ActionInput
from src.conditioning.reference_map.contracts import MapRequest, PreparedMap, ReferenceMapError
from src.utils import review_gateway_flags as gateway_flags
from src.utils import shared_ranges as ranges
from src.utils.picker_order import in_picker_order

log = logging.getLogger(__name__)

ACTION = "use_picture"
FEATURE = gateway_flags.USE_PICTURE
SETTINGS_VERSION = 1
MAX_MODELS = 200
KEEP_MAPS = 8
FACE = "face"
#: Tool: its name, and the ControlNet modality of its unit.
TOOLS: Mapping[str, tuple[str, str]] = {
    "pose": ("Copy the pose", "openpose"),
    "outlines": ("Keep the outlines", "canny"),
    "depth": ("Keep the depth", "depth"),
    FACE: ("Same face", "identity"),
}
_LINES = {
    "pose": "A new picture with this picture's pose.",
    "outlines": "A new picture that keeps this picture's outlines.",
    "depth": "A new picture that keeps this picture's depth: what is near and what is far.",
    FACE: "A new picture with this picture's face.",
}
#: Used when the picture did not record its own for the chosen checkpoint.
START_VALUES: Mapping[str, Any] = {
    "steps": 28,
    "cfg_scale": 6.0,
    "sampler_name": "DPM++ 2M",
    "scheduler": "Karras",
}
_PIXELS = 1024 * 1024
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_WHY = {
    "no_people": "The PC found no person in this picture, so there is no pose to copy.",
    "depth_flat": "This picture has no depth the PC could read.",
    "depth_non_finite": "This picture has no depth the PC could read.",
    "provider_unavailable": "The PC does not have the files this needs. Prepare them in its ControlNet editor.",
    "timeout": "The PC took too long to read this picture. Try again.",
    "source_changed": "The picture changed on the PC.",
}


_refuse = paint_part.refuse


def _registry() -> Any:
    from src.assets import AssetRegistry

    return AssetRegistry()


def _map_service() -> Any:
    from src.conditioning.reference_map.service import ReferenceMapService

    return ReferenceMapService(_registry)


def unit_model(tool: str) -> str:
    """The installed ControlNet (or face) model ``tool`` uses, or ``""``: the first the PC editor finds a fit."""

    from src.conditioning import identity_unit
    from src.conditioning.openpose_catalog import controlnet_folder

    folder = controlnet_folder(_registry())
    if tool == FACE:
        usable = {c.key for c in identity_unit.face_model_choices(folder, None) if c.available}
        return identity_unit.DEFAULT_MODEL if identity_unit.DEFAULT_MODEL in usable else ""
    from src.assets.controlnet_structure import list_controlnet_models
    from src.gui_v2.controlnet_guidance import model_choices

    choices = model_choices(TOOLS[tool][1], list_controlnet_models(folder))
    return next((choice.name for choice in choices if choice.compatible), "")


def tool_problem(tool: str) -> str:
    """Why this PC cannot run ``tool`` now, or ``""``."""

    modality = TOOLS[tool][1]
    if not unit_model(tool):
        kind = "face model" if tool == FACE else f"{modality} ControlNet model for SDXL"
        return f"The PC has no {kind}."
    if tool != FACE and _map_service().availability(modality):
        return _WHY["provider_unavailable"]
    return ""


def can_guide(name: str, modality: str) -> bool:
    """Whether checkpoint ``name`` takes a ControlNet unit: the compiler's own verdict, asked early."""

    from src.app.batch_inbox.image_edits import backend_of
    from src.app.phone_control.pack_fit import _resolve
    from src.pipeline.openpose_compile import controlnet_sdxl_target

    try:
        found = controlnet_sdxl_target(_resolve(name), name, backend_of(name), (modality,))
        return bool(found.allowed)
    except (OSError, ValueError, LookupError, RuntimeError) as error:
        log.debug("A checkpoint could not be judged (%s)", type(error).__name__)
        return False


def usable_models(host: Any, modality: str = "openpose") -> dict[str, str]:
    """``{choice id: checkpoint}`` for the PC's visible checkpoints that take a unit."""

    from src.app.review_gateway_actions import model_choice_id

    names = [name for name in host.gateway_models() if can_guide(name, modality)]
    return {model_choice_id(name): name for name in names[:MAX_MODELS]}


def _label(name: str) -> str:
    return PureWindowsPath(name).name[:80]


def new_size(width: int, height: int) -> tuple[int, int]:
    """About one megapixel in the picture's own shape, in steps of 64, so a map is not stretched."""

    ratio = min(max(width / height, 0.5), 2.0)
    wide = round((_PIXELS * ratio) ** 0.5 / 64) * 64
    high = round((_PIXELS / ratio) ** 0.5 / 64) * 64
    return wide, high


class UsePictureHandler(ControlHandler):
    def __init__(self) -> None:
        self._worker = PrepWorker("PhonePictureMap")
        self._maps: OrderedDict[tuple[str, str], PreparedMap] = OrderedDict()

    # -- what the phone may offer ---------------------------------------------------------------------------------

    def section(self, context: ControlContext) -> Section:
        tools = []
        for tool in TOOLS:
            why = tool_problem(tool)
            tools.append({"id": tool, "available": not why, "why": why[:200]})
        models = usable_models(context.host)
        return Section(
            FEATURE,
            {
                "tools": tools,
                "models": in_picker_order(
                    [{"id": key, "label": _label(name)} for key, name in models.items()],
                    key=itemgetter("label"),
                ),
            },
        )

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        return (
            SectionSource(
                lambda: (self.section(context),) if context.host is not None else (),
                build_every=120.0,
                feature=FEATURE,
            ),
            SectionSource(
                lambda: (paint_part.section(context),) if context.host is not None else (),
                build_every=120.0,
                feature=paint_part.FEATURE,
            ),
        )

    # -- the request ----------------------------------------------------------------------------------------------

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
        asked = dict(options.settings)
        tool = asked.pop("tool", None)
        if tool == paint_part.TOOL:
            try:
                return paint_part.compile_part(context, path, digest, asked, options)
            except SettingError as error:
                raise ActionRefused(error.code) from error
        if tool not in TOOLS or options.drawing is not None:
            raise ActionRefused("setting_invalid")
        if problem := tool_problem(tool):
            raise _refuse("operation_unsupported", problem)
        models = usable_models(context.host, TOOLS[tool][1])
        if not models:
            raise _refuse("model_unavailable", "The PC has no checkpoint that can do this.")
        try:
            return self._compile(context, tool, path, digest, asked, options, models)
        except SettingError as error:
            raise ActionRefused(error.code) from error

    def _compile(
        self,
        context: ControlContext,
        tool: str,
        path: Path,
        digest: str,
        asked: dict[str, Any],
        options: ActionInput,
        models: Mapping[str, str],
    ) -> CompiledAction:
        from src.app.review_gateway_actions import _same_model

        baseline = context.host.image_baseline(path)
        recorded = str(baseline.get("prompt") or "")
        made_with = str(baseline.get("model") or "")
        own = next((key for key, name in models.items() if _same_model(name, made_with)), "")
        first = own or next(iter(models))
        chosen = asked.get("checkpoint", first)
        base = _base_settings(baseline if own and chosen == own else {})
        form = _form(tool, models, first, base, recorded)
        raw = asked.pop("positive", None)
        if raw is None:
            raise ActionRefused("prompt_required", settings=form)  # the phone's form starts here
        if not isinstance(raw, str):
            raise ActionRefused("setting_invalid")
        checks = [item for item in form["settings"] if item["key"] not in ("tool", "positive")]
        outcome = validate_settings({**form, "settings": checks}, asked, options.settings_version)
        values = {**{item["key"]: item["default"] for item in checks}, **outcome.values}
        if values["start"] >= values["end"]:
            raise _refuse("setting_invalid", "Guiding must end after it starts.")
        if recorded.strip() and prompt_edit.unchanged_words(raw, recorded, ranges.MAX_PROMPT):
            words = recorded
        else:
            words, _cut = plain_words(raw, ranges.MAX_PROMPT)
        if not words.strip():
            raise ActionRefused("prompt_required", settings=form)
        job, facts = self._job(
            tool, path, digest, values, words, models[values["checkpoint"]], base
        )
        picture_loras.check(ACTION, SETTINGS_VERSION, [(words, recorded)], (job,))
        return _answer(tool, path, digest, values, words, job, facts, form)

    def _job(
        self,
        tool: str,
        path: Path,
        digest: str,
        values: Mapping[str, Any],
        words: str,
        model: str,
        base: Mapping[str, Any],
    ) -> tuple[Any, dict[str, Any]]:
        """The compiled txt2img job with its unit, and what the summary says about it."""

        from src.app.batch_inbox.image_edits import freeze_declared, with_conditioning
        from src.conditioning.controlnet import SLOT_FIELD
        from src.pipeline.cli_njr_builder import build_cli_njr
        from src.pipeline.image_edit_inputs import read_source
        from src.pipeline.policy_warnings import with_provenance_metadata

        source = read_source(path)
        if source.sha256 != digest:
            raise ActionRefused("source_changed")
        asset, picture, method = self._guide(tool, path, digest, source)
        unit = _unit(tool, asset, values)
        width, height = new_size(picture.width, picture.height)
        try:
            slot, evidence = freeze_declared([unit], {asset: picture}, model, label=ACTION)
            stage = {
                **base,
                "steps": values["steps"],
                "cfg_scale": values["cfg"],
                "width": width,
                "height": height,
                "model": model,
                "seed": -1 if values["seed"] == "random" else values["seed"],
                SLOT_FIELD: slot,
            }
            off = dict.fromkeys(("img2img_enabled", "adetailer_enabled", "upscale_enabled"), False)
            config: dict[str, object] = {"txt2img": stage, "pipeline": off}
            job = with_conditioning(
                build_cli_njr(prompt=words, config=config, batch_size=1), evidence
            )
        except (ValueError, RuntimeError) as error:
            log.info("A phone picture tool did not compile (%s)", type(error).__name__)
            why = prompt_edit.shown_words(str(error), 300)
            raise _refuse("compile_failed", why) from error
        settings = {"tool": tool, "positive": words, **values}
        lines = [f"{TOOLS[tool][0]} · strength {values['strength']:g}"]
        block = {"tool": tool, "source_sha256": digest, "unit_model": unit["model"], **method}
        metadata = {
            **dict(job.provenance.metadata or {}),
            **prompt_edit._recorded_as(settings, lines),
            ACTION: block,
        }
        facts = {
            "size": f"{width} × {height}",
            "model": _label(model),
            "unit": _label(unit["model"]),
            "map": picture.sha256,
        }
        return with_provenance_metadata(job, metadata), facts

    def _guide(
        self, tool: str, path: Path, digest: str, source: Any
    ) -> tuple[str, Any, dict[str, Any]]:
        """``(asset name, picture, how it was made)``: the map, or the picture itself for a face."""

        if tool == FACE:
            return f"phone/{digest[:16]}.{source.image_format.lower()}", source, {}
        made = self._map(path, digest, TOOLS[tool][1])
        picture = type(source)(
            data=made.png,
            sha256=made.sha256,
            size=len(made.png),
            width=made.width,
            height=made.height,
            image_format="PNG",
        )
        method = {"method": made.method.method_id, "method_version": made.method.version}
        return f"phone/{made.sha256[:16]}.png", picture, method

    def _map(self, path: Path, digest: str, modality: str) -> PreparedMap:
        key = (digest, modality)
        found = self._maps.get(key)
        if found is not None:
            return found

        def work(cancel: Any) -> PreparedMap:
            made: PreparedMap = _map_service().prepare(MapRequest(path, modality), cancel.is_set)
            return made

        try:
            made: PreparedMap = self._worker.run(":".join(key), work)
        except ReferenceMapError as error:
            why = _WHY.get(error.code, "The PC could not read this picture for that.")
            raise _refuse("operation_unsupported", why) from error
        self._maps[key] = made
        while len(self._maps) > KEEP_MAPS:
            self._maps.popitem(last=False)
        return made


def _answer(
    tool: str,
    path: Path,
    digest: str,
    values: Mapping[str, Any],
    words: str,
    job: Any,
    facts: Mapping[str, str],
    form: Mapping[str, Any],
) -> CompiledAction:
    from src.image_backends.model_policy_warnings import shown_model_warnings

    def require_current() -> None:
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ActionRefused("source_changed")

    return CompiledAction(
        (job,),
        (
            _LINES[tool],
            f"{facts['size']}, {job.steps} steps, CFG {job.cfg_scale:g}.",
            f"Checkpoint {facts['model']}. Guided by {facts['unit']}.",
            "This picture stays as it is.",
        ),
        tuple(shown_model_warnings(job)),
        (
            ACTION,
            tool,
            digest,
            facts["map"],
            prompt_edit._fingerprint(job),
            *(f"{key}={values[key]}" for key in sorted(values)),
        ),
        reprocess=False,
        kind="followup",
        require_current=require_current,
        title=TOOLS[tool][0],
        settings={"tool": tool, "positive": words, **values},
        settings_version=SETTINGS_VERSION,
        adjustable=dict(form),
    )


def _unit(tool: str, asset: str, values: Mapping[str, Any]) -> dict[str, Any]:
    from src.conditioning import identity_unit
    from src.gui_v2.controlnet_guidance import new_unit

    numbers = {
        "weight": values["strength"],
        "guidance_start": values["start"],
        "guidance_end": values["end"],
    }
    if tool == FACE:
        return identity_unit.new_identity_unit(asset, **numbers)
    return {**new_unit(TOOLS[tool][1], asset=asset, model=unit_model(tool)), **numbers}


def _default_strength(tool: str) -> float:
    from src.conditioning import identity_unit
    from src.gui_v2.controlnet_guidance import default_weight

    return float(identity_unit.DEFAULT_WEIGHT if tool == FACE else default_weight(TOOLS[tool][1]))


def _base_settings(baseline: Mapping[str, Any]) -> dict[str, Any]:
    """The txt2img settings to start from: the picture's own where it recorded them, else ``START_VALUES``."""

    config = baseline.get("generation") or baseline.get("config")
    config = config if isinstance(config, Mapping) else {}
    base: dict[str, Any] = dict(START_VALUES)
    for key, usual in START_VALUES.items():
        value = config.get(key)
        kinds: tuple[type, ...] = (str,) if isinstance(usual, str) else (int, float)
        if value and type(value) in kinds:
            base[key] = value
    base["steps"] = int(min(max(base["steps"], ranges.MIN_STEPS), ranges.MAX_STEPS))
    base["negative_prompt"] = str(baseline.get("negative_prompt") or "")
    return base


def _form(
    tool: str,
    models: Mapping[str, str],
    checkpoint: str,
    base: Mapping[str, Any],
    recorded: str,
) -> dict[str, Any]:
    """What the phone's screen starts from, every number filled in; ``positive`` carries the picture's own words."""

    def number(key: str, label: str, high: float, value: float, about: str) -> dict[str, Any]:
        return entry(
            key, label, "number", minimum=0.0, maximum=high, step=0.05, default=value, help=about
        )

    limit = ranges.MAX_PROMPT
    positive = entry("positive", "What the new picture shows", "text", max_length=limit)
    choices = in_picker_order(
        [choice_entry(key, _label(name)) for key, name in models.items()], key=itemgetter("label")
    )
    settings = [
        entry("tool", "Tool", "fixed", default=tool),
        {**positive, "value": prompt_edit.shown_words(recorded, limit)},
        entry("checkpoint", "Model", "choice", choices=choices, default=checkpoint),
        number("strength", "Strength", 2.0, _default_strength(tool), "Higher keeps more of it."),
        number("start", "Guide from", 1.0, 0.0, "0 is the first step."),
        number("end", "Guide to", 1.0, 1.0, "Lower leaves the last steps free."),
        entry(
            "steps",
            "Steps",
            "integer",
            minimum=ranges.MIN_STEPS,
            maximum=ranges.MAX_STEPS,
            step=1,
            default=base["steps"],
        ),
        entry(
            "cfg",
            "CFG",
            "number",
            minimum=ranges.MIN_CFG,
            maximum=ranges.MAX_CFG,
            step=0.5,
            default=float(base["cfg_scale"]),
        ),
        entry("seed", "Seed", "seed", default="random"),
    ]
    return setting_set(ACTION, settings, version=SETTINGS_VERSION, action=ACTION)


HANDLER = UsePictureHandler()

__all__ = ["ACTION", "FEATURE", "HANDLER", "TOOLS", "UsePictureHandler", "new_size"]
