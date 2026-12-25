"""N5: packs x models batch builder - plan, count, estimate and queue one named batch on the existing path.

One *cell* is one PromptPack compiled for one checkpoint. Every cell compiles through the same
``PromptPackNormalizedJobBuilder`` the Pipeline tab's Preview uses, from each pack's saved settings (the program's
defaults fill what a pack does not save, so the Pipeline tab's values reach a job only under "Override pack configs")
with the checkpoint, the model's saved recipe (``pack_model_batch_recipes``; owner decision 3, which the owner can turn
off per batch) and the batch's ADetailer and upscale choices applied. So the totals the summary shows are the records
Queue submits, not an estimate. Queue goes through ``PipelineController._submit_normalized_jobs`` (sorting by
the canonical checkpoint key, freezing N1 warnings) into ``JobService.submit_njrs``: there is no second queue.

Each queued NJR records its batch in ``provenance.metadata["batch"]`` (``BATCH_SCHEMA``). The stamp is added at Queue
time, so compiling a plan stays deterministic, and it is additive provenance like N1's accepted warnings, so the job's
plan is unchanged. ``batch_identity`` reads it back for the phone review gateway and Learning.

Planning reads pack files and compiles: run it off the Tk thread (``request_batch_plan``).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from src.controller.app_controller_services.pack_draft_service import (
    build_pack_config,
    build_pack_entries,
)
from src.controller.app_controller_services.pack_model_batch_recipes import (
    ModelRecipe,
    capture_recipe_context,
    known_family,
    model_facts,
    resolve_recipes,
    with_recipe,
)
from src.controller.app_controller_services.pack_model_batch_settings import (
    SOURCE_PACK,
    SOURCE_PIPELINE,
    SOURCE_RECIPE,
    ModelSettings,
    decide_settings,
    override_sentence,
    with_model_settings,
    with_pack_settings,
)
from src.controller.app_controller_services.pack_run_settings import pack_family_settings
from src.image_backends.model_policy_warnings import shown_model_warnings
from src.image_backends.seed_variation_settings import reset_seed_variation
from src.pipeline.batch_extras_fit import (
    EmbeddingFamilies,
    ExtrasFit,
    describe_left_out,
    needs_extras_fit,
)
from src.pipeline.execution_admission import require_execution_admission
from src.pipeline.job_facts import facts_of
from src.pipeline.policy_warnings import PolicyWarning, pending_warnings, with_provenance_metadata
from src.pipeline.recipe_extras import record_extras_lines
from src.pipeline.setting_sources import PACK_MODEL, RECIPE, TYPED, SourceTrail
from src.promptpacks.model_sections import merge_settings
from src.utils.checkpoint_identity import checkpoint_key

log = logging.getLogger(__name__)

BATCH_METADATA_KEY = "batch"
BATCH_SCHEMA = "stablenew.batch.v1"
#: Above this many images the summary adds a size line (warn, don't block: Queue stays enabled).
LARGE_BATCH_IMAGES = 500

#: Called with the entries, and with ``extras_fit`` when the batch holds a model outside the SDXL family.
CompileEntries = Callable[..., list[Any]]


@dataclass(frozen=True)
class BatchRequest:
    """What the owner picked: PromptPacks, checkpoints, a name and optional ADetailer/upscale choices."""

    name: str
    pack_ids: tuple[str, ...]
    models: tuple[str, ...]
    #: ``None`` keeps the Pipeline tab's current choice for that stage.
    adetailer: bool | None = None
    upscale: bool | None = None
    #: ``True``: an ordinary SDXL model with a saved recipe uses it (``pack_model_batch_settings``).
    use_recipes: bool = True
    #: ``True``: each model's saved recipe also adds its prompt text and LoRAs, whichever settings the model gets.
    use_recipe_extras: bool = True

    def problems(self) -> list[str]:
        problems: list[str] = []
        if not self.pack_ids:
            problems.append("Pick at least one PromptPack.")
        if not self.models:
            problems.append("Pick at least one model.")
        keys = [checkpoint_key(model) for model in self.models]
        if len(set(keys)) != len(keys):
            problems.append("The same model is picked twice.")
        return problems


@dataclass(frozen=True)
class BatchBase:
    """The Pipeline tab's working settings, captured on the GUI thread (as Add to Job captures them)."""

    draft_config: Any
    stage_flags: Mapping[str, bool]
    randomizer_metadata: Mapping[str, Any]
    #: ``pack_model_batch_recipes.RecipeContext`` (``None`` when saved recipes cannot be read).
    recipe_context: Any = None


@dataclass(frozen=True)
class PackSource:
    """One PromptPack's rows and saved settings, or why it could not be read."""

    pack_id: str
    pack: Any = None
    pack_config: Mapping[str, Any] | None = None
    rows: tuple[Mapping[str, str], ...] = ()
    problem: str = ""

    @property
    def pack_name(self) -> str:
        return str(getattr(self.pack, "name", "") or self.pack_id)


@dataclass(frozen=True)
class BatchCell:
    """One PromptPack compiled for one checkpoint: its records, or why it is not queued."""

    pack_id: str
    pack_name: str
    model: str
    records: tuple[Any, ...] = ()
    problem: str = ""
    #: Recipe settings the PromptPack's own saved settings replaced in this cell.
    #: What was decided for this cell's model.
    settings: ModelSettings | None = None
    #: The pack's ``model_settings`` for this model's family, when it has any (they were applied).
    pack_settings: Mapping[str, Any] | None = None
    #: Why Queue would refuse a compiled job, once per refused job. The cell's other jobs are still queued.
    refused: tuple[str, ...] = ()
    #: The pack's LoRAs and embeddings this model cannot use: ``(kind, name) -> reason``.
    left_out: Mapping[tuple[str, str], str] = field(default_factory=dict)

    @property
    def jobs(self) -> int:
        return len(self.records)

    @property
    def images(self) -> int:
        return sum(images_for(record) for record in self.records)


@dataclass(frozen=True)
class BatchPlan:
    """Everything the summary shows and Queue submits."""

    request: BatchRequest
    cells: tuple[BatchCell, ...]
    warnings: tuple[PolicyWarning, ...] = ()
    eta_seconds: float | None = None  # only what recent runs say; None when they say nothing
    eta_jobs_from_history: int = 0
    recipes: Mapping[str, ModelRecipe] = field(default_factory=dict)

    @property
    def records(self) -> list[Any]:
        return [record for cell in self.cells for record in cell.records]

    @property
    def jobs(self) -> int:
        return sum(cell.jobs for cell in self.cells)

    @property
    def images(self) -> int:
        return sum(cell.images for cell in self.cells)

    @property
    def queueable(self) -> bool:
        return self.jobs > 0

    def _time_words(self) -> str:
        return "unknown" if self.eta_seconds is None else format_duration(self.eta_seconds)

    def _settings_words(self, model: str) -> str:
        """Where the model's settings come from, and what its compiled jobs carry."""

        cells = [cell for cell in self.cells if cell.model == model]
        choice = next((cell.settings for cell in cells if cell.settings is not None), None)
        if choice is None:
            return "not decided"
        if choice.problem:
            return f"left out. {choice.problem}"
        if choice.source == SOURCE_PIPELINE:
            source = "Pipeline tab settings (override ticked)"
        elif choice.source == SOURCE_PACK:
            source = "each pack's saved settings, else the program's defaults"
        elif choice.source == SOURCE_RECIPE:
            source = f"recipe {choice.label}"
        else:
            source = choice.label
        note = getattr(self.recipes.get(model), "note", "")
        if note and note != "no saved recipe":
            source += f" ({note})"
        carried = dict.fromkeys(_record_words(record) for cell in cells for record in cell.records)
        return f"{source}: {'; '.join(carried)}" if carried else source

    def _left_out_lines(self) -> list[str]:
        """One line per model: the packs' LoRAs and embeddings its jobs do not carry."""

        lines: list[str] = []
        for model in self.request.models:
            found: dict[tuple[str, str], str] = {}
            for cell in self.cells:
                if cell.model == model and cell.records:
                    found = {**cell.left_out, **found}
            if found:
                lines.append(f"  {model}: {describe_left_out(found)}")
        return ["LoRAs and embeddings left out:", *lines] if lines else []

    def summary_lines(self) -> list[str]:
        request = self.request
        reach = override_sentence(cell.settings for cell in self.cells if cell.settings is not None)
        lines = [
            *([reach] if reach else []),
            f'Batch "{request.name}": {len(request.pack_ids)} pack(s) x {len(request.models)} model(s) = '
            f"{len(self.cells)} combination(s)",
            f"Jobs: {self.jobs}    Images: {self.images}    Estimated time: {self._time_words()}",
        ]
        if self.jobs:
            if self.eta_jobs_from_history == self.jobs:
                lines.append("Time estimate from similar recent runs.")
            elif self.eta_jobs_from_history:
                lines.append(
                    f"Time estimate covers {self.eta_jobs_from_history} of {self.jobs} job(s); the rest have no "
                    "similar recent run, so their time is not in it."
                )
            else:
                lines.append("No time estimate: no similar recent runs.")
        if self.images > LARGE_BATCH_IMAGES:
            lines.append(
                f"This is a large batch ({self.images} images). It still queues as one batch."
            )
        lines.append("")
        if not request.use_recipes:
            lines.append("Saved recipes are off for ordinary SDXL models.")
        lines.append("Settings per model:")
        lines.extend(f"  {model}: {self._settings_words(model)}" for model in request.models)
        if not request.use_recipe_extras:
            lines.append("Recipe text and LoRAs are off for this batch.")
        lines.extend(self._left_out_lines())
        lines.append("")
        for cell in self.cells:
            label = f"{cell.pack_name} / {cell.model}"
            if cell.records:
                lines.append(f"  {label}: {cell.jobs} job(s), {cell.images} image(s)")
                notes = dict.fromkeys(n for r in cell.records for n in record_extras_lines(r))
                lines.extend(f"    {note}" for note in notes)
        lines.extend(self._not_queued_lines())
        if self.warnings:
            lines.append("")
            lines.append("Warnings (queueing accepts them for every job in this batch):")
            lines.extend(f"  - {warning.text()}" for warning in self.warnings)
        return lines

    def _not_queued_lines(self) -> list[str]:
        """One line per model and reason, with how many jobs (or packs that compiled no job) it covers."""

        jobs: dict[tuple[str, str], int] = {}
        packs: dict[tuple[str, str], list[str]] = {}
        for cell in self.cells:
            for reason in cell.refused:
                key = (cell.model, reason)
                jobs[key] = jobs.get(key, 0) + 1
            if cell.problem:
                packs.setdefault((cell.model, cell.problem), []).append(cell.pack_name)
        if not jobs and not packs:
            return []
        lines = ["", "Not queued:"]
        lines.extend(f"  {model}: {count} job(s). {why}" for (model, why), count in jobs.items())
        lines.extend(
            f"  {model}: {len(names)} pack(s) ({', '.join(names)}). {why}"
            for (model, why), names in packs.items()
        )
        return lines


def images_for(record: Any) -> int:
    """Images one NJR generates: its per-request batch size (``loop_count`` is already one NJR per run)."""

    try:
        return max(1, int(getattr(record, "images_per_prompt", 1) or 1))
    except (TypeError, ValueError):
        return 1


def format_duration(seconds: float) -> str:
    minutes = max(0, int(round(float(seconds) / 60.0)))
    if minutes < 1:
        return "under a minute"
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"about {rest} min"
    return f"about {hours} h {rest} min" if rest else f"about {hours} h"


def default_batch_name(
    pack_names: Sequence[str], model_count: int, *, today: date | None = None
) -> str:
    day = (today or date.today()).isoformat()
    if not pack_names:
        return day
    extra = f" +{len(pack_names) - 1}" if len(pack_names) > 1 else ""
    return f"{day} {pack_names[0]}{extra} x {model_count} model(s)"


def with_model(config: Mapping[str, Any], model: str) -> dict[str, Any]:
    """``config`` with every checkpoint field set to ``model`` (the recipe is applied before, in ``with_recipe``)."""

    result = dict(config)
    txt2img = dict(result.get("txt2img") or {})
    txt2img["model"] = model
    if "model_name" in txt2img:
        txt2img["model_name"] = model
    result["txt2img"] = txt2img
    for key in ("model", "model_name"):
        if key in result:
            result[key] = model
    return result


def _record_words(record: Any) -> str:
    """The settings one compiled job carries, as Plan says them."""

    words = [
        f"sampler {record.sampler_name}",
        f"scheduler {record.scheduler}",
        f"{record.steps} steps",
        f"CFG {record.cfg_scale:g}",
        f"{record.width}x{record.height}",
    ]
    if record.vae:
        words.append(f"VAE {record.vae}")
    return ", ".join(words)


def admitted(records: Iterable[Any]) -> tuple[tuple[Any, ...], tuple[str, ...]]:
    """The records Queue would take, and the reason for each one it would refuse (Queue itself is all or none)."""

    kept: list[Any] = []
    refused: list[str] = []
    for record in records:
        try:
            require_execution_admission(record)
        except (
            ValueError,
            RuntimeError,
        ) as exc:  # every admission refusal; the other jobs still queue
            refused.append(str(exc).replace(" Nothing was queued.", "") or type(exc).__name__)
        else:
            kept.append(record)
    return tuple(kept), tuple(refused)


def cell_stage_flags(base: BatchBase, request: BatchRequest) -> dict[str, bool]:
    flags = {str(key): bool(value) for key, value in base.stage_flags.items()}
    if request.adetailer is not None:
        flags["adetailer"] = bool(request.adetailer)
    if request.upscale is not None:
        flags["upscale"] = bool(request.upscale)
    return flags


def compile_cells(
    request: BatchRequest,
    base: BatchBase,
    sources: Sequence[PackSource],
    compile_entries: CompileEntries,
    recipes: Mapping[str, ModelRecipe] | None = None,
) -> tuple[BatchCell, ...]:
    """Compile every pack x model cell; a cell that cannot compile is reported, never dropped silently."""

    recipes = recipes or {}
    flags = cell_stage_flags(base, request)
    randomizer = dict(base.randomizer_metadata)
    override = getattr(base.draft_config, "stage_overrides", None) is not None
    facts = {
        model: model_facts(base.recipe_context, model, recipes.get(model) or ModelRecipe(model))
        for model in request.models
    }
    families = {model: known_family(known, recipes.get(model)) for model, known in facts.items()}
    choices = {
        model: replace(
            decide_settings(known, use_recipes=request.use_recipes, override=override),
            family=families[model],
        )
        for model, known in facts.items()
    }
    embeddings = EmbeddingFamilies() if needs_extras_fit(families.values()) else None
    cells: list[BatchCell] = []
    for source in sources:
        for model in request.models:
            choice = choices[model]
            cell = BatchCell(source.pack_id, source.pack_name, model, settings=choice)
            if source.problem or choice.problem:
                cells.append(replace(cell, problem=source.problem or choice.problem))
                continue
            try:
                draft = base.draft_config
                if not choice.use_override:
                    draft = replace(draft, stage_overrides=None)
                if choice.source == SOURCE_PACK and request.use_recipes:
                    draft = with_recipe(draft, recipes.get(model))  # the SDXL family size
                # PMF-BATCH-SETTINGS: the pack's own settings for this family, over its basic ones and over what the
                # model would get without them; under the Pipeline settings when the owner ticked the override.
                own = (
                    pack_family_settings(source.pack.path, families[model])
                    if source.pack is not None
                    else None
                )
                pack_config = deepcopy(dict(source.pack_config or {}))
                if own:
                    pack_config = merge_settings(pack_config, own)
                    cell = replace(cell, pack_settings=own)
                trail = SourceTrail()
                config = build_pack_config(
                    deepcopy(draft), pack_config, flags, randomizer, trail=trail
                )
                config = with_model(config, model)
                trail.step(config, TYPED, stated={"txt2img": {"model": model}})
                config = with_model_settings(config, choice.values)
                if choice.drop_variation:
                    reset_seed_variation(config)
                trail.step(config, RECIPE, stated={"txt2img": choice.values})
                if own and choice.source != SOURCE_PIPELINE:
                    config = with_pack_settings(config, own)
                    trail.step(config, PACK_MODEL, stated=own)
                entries = build_pack_entries(
                    source.pack_id,
                    source.pack,
                    [dict(row) for row in source.rows],
                    config,
                    dict(flags),
                    dict(randomizer),
                    trail=trail,
                )
                if not entries:
                    cells.append(replace(cell, problem="The pack has no prompts."))
                    continue
                fit = None
                if embeddings is not None:
                    fit = ExtrasFit(families[model], facts[model].flux_variant, embeddings)
                compiled = tuple(
                    compile_entries(entries)
                    if fit is None
                    else compile_entries(entries, extras_fit=fit)
                )
                records, refused = admitted(compiled)
            except Exception as exc:  # noqa: BLE001 - one cell's refusal is shown and the rest still plan
                log.info("[batch] %s / %s did not compile: %s", source.pack_id, model, exc)
                cells.append(replace(cell, problem=str(exc) or type(exc).__name__))
                continue
            cells.append(
                replace(
                    cell,
                    records=records,
                    problem="" if compiled else "It compiled no jobs.",
                    refused=refused,
                    left_out=dict(fit.left_out) if fit is not None else {},
                )
            )
    return tuple(cells)


def collect_warnings(records: Iterable[Any]) -> tuple[PolicyWarning, ...]:
    """Every N1 warning the batch's jobs carry, once each (picker-shown model warnings and compile warnings)."""

    found: dict[tuple[str, str], PolicyWarning] = {}
    for record in records:
        for warning in (*shown_model_warnings(record), *pending_warnings(record)):
            found.setdefault(warning.key, warning)
    return tuple(found.values())


def estimate_seconds(records: Iterable[Any], stats: Any = None) -> tuple[float | None, int]:
    """Summed estimate of the jobs with similar recent runs, and how many those are. No history adds nothing.

    The queue chip's rule (``job_summary_contract.estimate_job``): never an invented number, ``None`` without any.
    """

    found = [
        seconds for record in records if (seconds := _history_seconds(record, stats)) is not None
    ]
    return (sum(found) if found else None), len(found)


def _history_seconds(record: Any, stats: Any) -> float | None:
    if stats is None:
        return None
    try:
        by_facts = getattr(stats, "estimate_for_facts", None)
        if callable(by_facts):
            match = by_facts(facts_of(record))  # QUEUE-JOB-DETAILS
            return None if match is None else float(match[0])
        chain = tuple(getattr(record, "stage_chain_labels", ()) or ("txt2img",))
        seconds = stats.get_estimate_for_chain(chain)
        return None if seconds is None else float(seconds)
    except Exception:  # noqa: BLE001 - an unreadable history gives no number
        return None


def build_plan(
    request: BatchRequest,
    cells: Sequence[BatchCell],
    stats: Any = None,
    recipes: Mapping[str, ModelRecipe] | None = None,
) -> BatchPlan:
    records = [record for cell in cells for record in cell.records]
    eta, from_history = estimate_seconds(records, stats)
    return BatchPlan(
        request=request,
        cells=tuple(cells),
        warnings=collect_warnings(records),
        eta_seconds=eta,
        eta_jobs_from_history=from_history,
        recipes=dict(recipes or {}),
    )


def _used_recipe(request: BatchRequest, cell: BatchCell) -> bool:
    source = cell.settings.source if cell.settings else ""
    return source == SOURCE_RECIPE or (source == SOURCE_PACK and request.use_recipes)


def stamp_batch(plan: BatchPlan, batch_id: str | None = None) -> list[Any]:
    """Every queueable record with its batch identity in provenance (re-frozen; plan and job id unchanged)."""

    identity = batch_id or str(uuid.uuid4())
    queueable = [cell for cell in plan.cells if cell.records]
    stamped: list[Any] = []
    for cell in queueable:
        recipe = plan.recipes.get(cell.model)
        left_out = [
            {"kind": kind, "name": name, "reason": reason}
            for (kind, name), reason in cell.left_out.items()
        ]
        for record in cell.records:
            metadata = dict(record.extra_metadata or {})
            metadata[BATCH_METADATA_KEY] = {
                "schema": BATCH_SCHEMA,
                "batch_id": identity,
                "name": plan.request.name,
                "cell": {
                    "pack_id": cell.pack_id,
                    "pack_name": cell.pack_name,
                    "model": cell.model,
                    "model_key": checkpoint_key(cell.model),
                    "recipe": recipe.provenance()
                    if recipe is not None
                    and recipe.applies
                    and _used_recipe(plan.request, cell)
                    and not _pack_replaced(cell)
                    else None,
                    "settings_source": cell.settings.source if cell.settings else "",
                    "model_settings": _cell_values(cell),
                    **({"pack_settings": True} if cell.pack_settings else {}),
                    **({"extras_left_out": left_out} if left_out else {}),
                },
                "settings": "model_recipes" if plan.request.use_recipes else "pipeline_tab",
                "cells": len(queueable),
                "jobs": plan.jobs,
            }
            stamped.append(with_provenance_metadata(record, metadata))
    return stamped


def _pack_replaced(cell: BatchCell) -> dict[str, Any]:
    """The model's decided values that the pack's own settings replaced (none under the Pipeline override)."""

    values = dict(cell.settings.values) if cell.settings else {}
    own = dict((cell.pack_settings or {}).get("txt2img") or {})
    return {key: own[key] for key, value in values.items() if key in own and own[key] != value}


def _cell_values(cell: BatchCell) -> dict[str, Any]:
    values = dict(cell.settings.values) if cell.settings else {}
    return {**values, **_pack_replaced(cell)}


def batch_identity(source: Any) -> dict[str, Any] | None:
    """The batch an NJR (or a stored NJR snapshot) was queued in, or ``None``."""

    if isinstance(source, Mapping):
        job = (
            source.get("normalized_job")
            if isinstance(source.get("normalized_job"), Mapping)
            else source
        )
        metadata = (
            (job.get("provenance") or {}).get("metadata") if isinstance(job, Mapping) else None
        )
    else:
        metadata = getattr(source, "extra_metadata", None)
    batch = (metadata or {}).get(BATCH_METADATA_KEY) if isinstance(metadata, Mapping) else None
    if isinstance(batch, Mapping) and batch.get("schema") == BATCH_SCHEMA and batch.get("batch_id"):
        return dict(batch)
    return None


# -- the application seam (AppController); controllers stay at their ratcheted size -----------------------------


def capture_batch_base(app: Any) -> BatchBase:
    """GUI thread: the working settings Add to Job would use."""

    try:
        recipe_context = capture_recipe_context(app)
    except Exception:  # noqa: BLE001 - without the profile service every model uses the Pipeline settings
        log.info("[batch] saved recipes are unavailable", exc_info=True)
        recipe_context = None
    return BatchBase(
        draft_config=app._capture_pack_draft_config(),
        stage_flags=dict(app._build_stage_flags()),
        randomizer_metadata=dict(app._build_randomizer_metadata()),
        recipe_context=recipe_context,
    )


def load_pack_sources(
    app: Any, pack_ids: Sequence[str], read_rows: Callable[[Any], list[dict[str, str]]]
) -> list[PackSource]:
    sources: list[PackSource] = []
    for pack_id in pack_ids:
        pack = app._find_pack_by_id(pack_id)
        if pack is None:
            sources.append(PackSource(pack_id, problem="The PromptPack was not found."))
            continue
        try:
            pack_config = app._config_manager.load_pack_config(pack_id) or {}
            rows = tuple(read_rows(pack.path))
        except Exception as exc:  # noqa: BLE001 - an unreadable pack is one reported cell row
            sources.append(
                PackSource(pack_id, pack, problem=f"The PromptPack could not be read: {exc}")
            )
            continue
        sources.append(PackSource(pack_id, pack, pack_config, rows))
    return sources


def batch_compiler(app: Any, use_recipe_extras: bool = True) -> CompileEntries:
    """A batch-owned PromptPack compiler: the Preview compiler, without the Pipeline draft's selection review."""

    from src.controller.global_prompt_policy_service import overlay_current_policy
    from src.controller.recipe_extras_service import recipe_compile_options
    from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder

    pipeline = app.pipeline_controller
    builder = PromptPackNormalizedJobBuilder(
        config_manager=pipeline._config_manager,
        job_builder=pipeline._job_builder,
        packs_dir=pipeline._config_manager.packs_dir,
        lora_selection_policy=True,
    )
    extras = recipe_compile_options(pipeline, use_recipe_extras)
    return lambda entries, **options: builder.build_jobs(
        overlay_current_policy(pipeline, entries), **extras, **options
    )


def plan_batch(app: Any, request: BatchRequest, base: BatchBase) -> BatchPlan:
    """Worker thread: read the packs, compile every cell, count, estimate and collect warnings."""

    from src.utils.file_io import read_prompt_pack

    sources = load_pack_sources(app, request.pack_ids, read_prompt_pack)
    recipes = resolve_recipes(base.recipe_context, request.models)
    cells = compile_cells(
        request, base, sources, batch_compiler(app, request.use_recipe_extras), recipes
    )
    return build_plan(request, cells, getattr(app, "duration_stats_service", None), recipes)


def request_batch_plan(
    app: Any,
    request: BatchRequest,
    *,
    on_result: Callable[[BatchPlan], None],
    on_error: Callable[[Exception], None],
) -> None:
    """GUI thread: capture the working settings now, then plan on a background task (results on the GUI thread)."""

    problems = request.problems()
    if problems:
        on_error(ValueError(" ".join(problems)))
        return
    try:
        base = capture_batch_base(app)
    except Exception as exc:  # noqa: BLE001 - the Pipeline settings could not be captured; nothing is planned
        on_error(exc)
        return
    app._background_tasks.submit(
        "batch:plan",
        lambda: plan_batch(app, request, base),
        on_result=on_result,
        on_error=on_error,
        name="PackModelBatchPlan",
        purpose="Compile every PromptPack x model cell of a batch before Queue",
    )


def submit_batch(app: Any, plan: BatchPlan, batch_id: str | None = None) -> int:
    """Queue the planned records as one batch through the existing submission path (all or none)."""

    if not plan.queueable:
        return 0
    records = stamp_batch(plan, batch_id)
    return int(
        app.pipeline_controller._submit_normalized_jobs(records, source="gui", prompt_source="pack")
    )


def submit_batch_async(
    app: Any,
    plan: BatchPlan,
    *,
    on_result: Callable[[int], None],
    on_error: Callable[[Exception], None],
) -> None:
    app._background_tasks.submit(
        "batch:queue",
        lambda: submit_batch(app, plan),
        on_result=on_result,
        on_error=on_error,
        name="PackModelBatchQueue",
        purpose="Admit a planned PromptPack x model batch through JobService.submit_njrs",
    )


__all__ = [
    "BATCH_METADATA_KEY",
    "BATCH_SCHEMA",
    "BatchBase",
    "BatchCell",
    "BatchPlan",
    "BatchRequest",
    "PackSource",
    "batch_identity",
    "build_plan",
    "compile_cells",
    "default_batch_name",
    "plan_batch",
    "request_batch_plan",
    "stamp_batch",
    "submit_batch",
    "submit_batch_async",
]
