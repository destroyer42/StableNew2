"""PMF-2-Q4: the settings one pack run gets when a model is chosen for it (phone run sheet, PC Add to Job).

Weakest first: program defaults, the pack's ``preset_data``, then this layer, then what the owner set for the run. The
layer is the pack's ``model_settings`` for the model's family; without any, and when the pack was written for another
family, the model's recommended settings as ``decide_settings`` gives them to a Packs x Models batch. A run that keeps
the pack's own saved model chose none, so its settings stay. Nothing is written and no number is invented.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path, PureWindowsPath
from typing import Any

from src.controller.app_controller_services.gui_config_service import PackDraftConfig
from src.controller.app_controller_services.pack_model_batch_recipes import (
    OVERRIDE_FIELD,
    RecipeContext,
    capture_recipe_context,
    known_family,
    model_facts,
    resolve_recipes,
)
from src.controller.app_controller_services.pack_model_batch_settings import (
    decide_settings,
    with_model_settings,
)
from src.image_backends.model_policy import FAMILY_UNKNOWN
from src.image_backends.seed_variation_settings import reset_seed_variation
from src.pipeline.batch_extras_fit import ExtrasFit
from src.pipeline.lora_presence import MissingLoras, engine_refuses_missing
from src.promptpacks.model_sections import (
    SETTINGS_FIELD,
    merge_settings,
    model_settings_for,
    written_for,
)
from src.promptpacks.storage import load_prompt_pack_document

log = logging.getLogger(__name__)

RECOMMENDED_TEXT = "This model's recommended settings replace the pack's."
NONE_KNOWN_TEXT = (
    "No recommended settings are known for this model, so it keeps the pack's where it takes them."
)
#: Passes inside txt2img a pack may switch on; no recommended settings hold one.
_PACK_PASSES = ("enable_hr", "hires_enabled", "use_refiner", "refiner_enabled")


@dataclass(frozen=True)
class RunContext:
    """Captured on the GUI thread."""

    recipes: RecipeContext | None = None
    #: Base Generation's values just after its model was picked; ``None``: every value there counts as set by hand.
    values_at_choice: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class RunSettings:
    #: The pack's ``model_settings`` for the family (nested, as in the file).
    pack_values: Mapping[str, Any] = field(default_factory=dict)
    #: The model's recommended settings (profile setting name -> value).
    recommended: Mapping[str, Any] = field(default_factory=dict)
    drop_variation: bool = False
    note: str = ""
    #: Override fields of the stage cards that were not set for this run's model.
    not_set: tuple[str, ...] = ()
    #: The run asks for another model than the stage cards show: none of their txt2img values are for it.
    other_model: bool = False

    def over_pack(self, pack_config: Mapping[str, Any]) -> dict[str, Any]:
        if self.pack_values:
            return merge_settings(pack_config, self.pack_values)
        config = deepcopy(dict(pack_config))
        if not self.recommended:
            return config
        config = with_model_settings(config, self.recommended)
        for section in (config, config["txt2img"], config.get("hires_fix")):
            if isinstance(section, dict):
                section.update({key: False for key in _PACK_PASSES if key in section})
        if self.drop_variation:
            reset_seed_variation(config)
        return config

    def run_values(self, draft_config: PackDraftConfig) -> PackDraftConfig:
        """``draft_config`` whose stage-card overrides hold only what was set for this run's model."""

        stages = draft_config.stage_overrides
        card = stages.txt2img if stages is not None else None
        if not (self.pack_values or self.recommended) or stages is None or card is None:
            return draft_config
        cleared: dict[str, Any] = dict.fromkeys(self.not_set)
        if self.other_model:
            cleared = dict.fromkeys((*OVERRIDE_FIELD.values(), "subseed", "subseed_strength"))
            stages = replace(stages, refiner=None, hires=None)
        txt2img = replace(card, **cleared)
        return replace(draft_config, stage_overrides=replace(stages, txt2img=txt2img))


def capture_run_context(app: Any) -> RunContext:
    try:
        recipes = capture_recipe_context(app)
        values = getattr(app.generation_profiles, "values_at_choice", None)
    except (
        AttributeError,
        KeyError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ):  # built-in settings still apply
        log.info("Saved recipes are unavailable for this pack run", exc_info=True)
        return RunContext()
    return RunContext(recipes, dict(values) if isinstance(values, Mapping) else None)


def same_model(left: str, right: str) -> bool:
    def stem(name: str) -> str:
        name = PureWindowsPath(name.split(" [", 1)[0].strip()).name
        return re.sub(r"[.](safetensors|ckpt|sft|gguf|pt|pth)$", "", name, flags=re.I).lower()

    return stem(left) == stem(right)


def _document(path: Path) -> Mapping[str, Any]:
    if path.suffix.lower() != ".json":
        return {}
    try:
        return load_prompt_pack_document(path)
    except (OSError, ValueError) as error:  # an unreadable pack is refused where its rows are read
        log.debug("No model settings read from %s (%s)", path.name, type(error).__name__)
        return {}


def pack_family_settings(pack_path: Path, family: str) -> dict[str, Any] | None:
    """The pack file's ``model_settings`` for ``family``, or ``None`` (also for a pack that is not JSON)."""

    return model_settings_for(_document(Path(pack_path)), family)


def run_extras_fit(context: RunContext, model: str) -> ExtrasFit | None:
    """A pack run's LoRA and embedding filter: the one a Packs x Models batch of only ``model`` compiles with."""

    if not model:
        return None
    family, flux_variant = _fit_family(context, model)
    return ExtrasFit(
        family,
        flux_variant,
        missing=MissingLoras(),
        engine_refuses_missing=engine_refuses_missing(model),
    )


def rework_extras_fit(
    context: RunContext, recorded: str, model: str, stages: Collection[str]
) -> ExtrasFit | None:
    """``stages`` on a picture made with ``recorded``, now with ``model``. The same checkpoint already took what the
    picture recorded, so only a LoRA whose file has gone since is left out."""

    if not model:
        return None
    family, flux_variant = ("", "") if same_model(recorded, model) else _fit_family(context, model)
    return ExtrasFit(
        family,
        flux_variant,
        missing=MissingLoras(),
        engine_refuses_missing=engine_refuses_missing(model, stages),
    )


def _fit_family(context: RunContext, model: str) -> tuple[str, str]:
    recipe = resolve_recipes(context.recipes, [model])[model]
    facts = model_facts(context.recipes, model, recipe)
    return known_family(facts, recipe), facts.flux_variant


def _policy_family(model: str) -> str:
    from src.pipeline.compile_evidence import CompileEvidence

    return str(CompileEvidence().policy_for(model).family or "")


def _untouched(cards: Any, values: Mapping[str, Any] | None) -> tuple[str, ...]:
    if cards is None or values is None:
        return ()
    return tuple(
        name
        for key, name in OVERRIDE_FIELD.items()
        if key in values and (getattr(cards, name) or "") == (values[key] or "")
    )


def decide_run_settings(
    context: RunContext,
    pack_path: Path,
    pack_config: Mapping[str, Any],
    draft_config: PackDraftConfig,
    overrides: Sequence[tuple[str, Any]] = (),
) -> RunSettings:
    """The layer for one pack: ``overrides`` (the phone's) may choose the model, else the stage cards when they do."""

    cards = getattr(draft_config.stage_overrides, "txt2img", None)
    on_cards = str(getattr(cards, "model", None) or "")
    chosen = str(dict(overrides).get("model") or on_cards)
    saved = str((pack_config.get("txt2img") or {}).get("model") or "")
    document = _document(Path(pack_path))
    other = bool(on_cards) and not same_model(chosen, on_cards)
    not_set = () if other else _untouched(cards, context.values_at_choice)

    if document.get(SETTINGS_FIELD) and (model := chosen or saved):
        if own := model_settings_for(document, _policy_family(model)):
            return RunSettings(pack_values=own, not_set=not_set, other_model=other)
    if not chosen or same_model(chosen, saved):
        return RunSettings()
    recipe = resolve_recipes(context.recipes, [chosen])[chosen]
    facts = model_facts(context.recipes, chosen, recipe)
    family = known_family(facts, recipe)
    if family in (FAMILY_UNKNOWN, written_for(document)):
        return RunSettings()
    choice = decide_settings(facts, use_recipes=True, override=False)
    if choice.problem or not choice.values:
        return RunSettings(note=NONE_KNOWN_TEXT)
    return RunSettings(
        recommended=choice.values,
        drop_variation=choice.drop_variation,
        note=RECOMMENDED_TEXT,
        not_set=not_set,
        other_model=other,
    )


def with_values(note: str, records: Sequence[Any]) -> str:
    """``note`` and the values the compiled jobs run with (the note alone before there are any)."""

    if not records:
        return note
    job = records[0]
    names = " / ".join(str(name) for name in (job.sampler_name, job.scheduler) if name)
    parts = [names, f"{job.steps} steps", f"CFG {job.cfg_scale:g}", f"{job.width}×{job.height}"]
    return f"{note} This run: {', '.join(part for part in parts if part)}."


__all__ = [
    "NONE_KNOWN_TEXT",
    "RECOMMENDED_TEXT",
    "RunContext",
    "RunSettings",
    "capture_run_context",
    "decide_run_settings",
    "pack_family_settings",
    "rework_extras_fit",
    "run_extras_fit",
    "same_model",
    "with_values",
]
