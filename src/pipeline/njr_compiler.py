"""The single assembly boundary for ``NormalizedJobRecord`` (P4-2).

Source planners (CLI, PromptPack, reprocess, video, Learning, training, history) keep cardinality and source-specific
preparation and hand this module one envelope-shaped draft per record. ``compile_njr`` turns a draft into a record and
``derive_njr`` gives an existing record a new identity; outside the read path (``NormalizedJobRecord.from_dict``,
``migrate_legacy_njr``) nothing else constructs a record or assigns a new ``job_id`` once the P4-2 sequence is complete.

The core changes no behavior: a draft declares how far its values were prepared (``PolicyState``) and which
post-construction checks its route runs today (``CompileCheck``), so a route keeps its own policy order and refusal
timing. Only neutral seams are called here; model-family rules stay behind them. The core takes no service, registry
handle or configuration manager.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from enum import Enum
from operator import attrgetter
from typing import Any, cast
from uuid import uuid4

from src.image_backends.exact_model_profile import (
    comfy_twin_profile,
    model_profile_for_model,
    rename_model,
    validate_profile_njr,
)
from src.image_backends.image_backend_types import normalize_image_backend_options
from src.image_backends.model_policy import apply_model_compile_policy
from src.image_backends.model_policy_warnings import (
    ideogram4_automatic_caption_warning,
    untested_value_warnings,
)
from src.image_backends.operation_compatibility import require_njr_operation
from src.image_backends.prompt_steps import stamp_prompt_steps
from src.pipeline.adetailer_checkpoint import stamp_fresh_checkpoint_selection
from src.pipeline.adetailer_localized import (
    LOCALIZED_ONLY,
    execution_mode,
    stage_refusals,
    stamp_fresh_execution_mode,
)
from src.pipeline.adetailer_profiles import compile_adetailer
from src.pipeline.comfy_lora_negative import lora_and_negative_parts
from src.pipeline.config_contract_v26 import canonicalize_intent_config
from src.pipeline.exact_lora_names import exact_lora_name_parts
from src.pipeline.exact_profile_effective_config import prepare_effective_config
from src.pipeline.eye_repair import wants_eye_repair
from src.pipeline.few_step_face_pass import FOLLOW_METADATA_KEY, follow_few_step_base
from src.pipeline.image_engine_choice import (
    ENGINE_CHOICE_KEY,
    EngineChoice,
    ProvenFeature,
    choose_image_engine,
    eye_repair_engine,
    followup_engine,
    image_engine_is_automatic,
    names_image_engine,
    on_fixed_engine,
    recorded_engine_choice,
    refused_recorded_pass,
)
from src.pipeline.job_models_v2 import (
    CURRENT_NJR_SCHEMA_VERSION,
    ImageWorkloadSpec,
    NJRProvenance,
    NormalizedJobRecord,
    OutputPlan,
    SourceDescriptor,
    SourceKind,
    StageConfig,
    WorkloadKind,
)
from src.pipeline.njr_core_v26 import Workload, thaw_json
from src.pipeline.policy_warnings import with_pending_warnings
from src.pipeline.retired_execution import require_no_retired_execution
from src.pipeline.sampling_lock import LOCK_METADATA_KEY, apply_sampling_lock
from src.utils.app_version import app_version


class PolicyState(Enum):
    """How far a draft's values were prepared before assembly."""

    RAW = "raw"  # a merged image configuration; the core applies the fresh-work steps in its fixed order
    EFFECTIVE = (
        "effective"  # the planner already ran the shared steps it runs today, in its own order
    )
    FROZEN = "frozen"  # values come from a validated frozen snapshot; never transformed, equality is verified


class CompileCheck(Enum):
    """A post-construction check a route runs today; a draft lists exactly its route's checks."""

    PROFILE_NJR = "profile_njr"  # validate_profile_njr: the pure exact-profile NJR admission check
    OPERATION = "operation"  # require_njr_operation: operation compatibility of the exact profile
    RETIRED = "retired"  # require_no_retired_execution: any retired execution feature


_CHECKS: Mapping[CompileCheck, Callable[[NormalizedJobRecord], None]] = {
    CompileCheck.PROFILE_NJR: validate_profile_njr,
    CompileCheck.OPERATION: require_njr_operation,
    CompileCheck.RETIRED: require_no_retired_execution,
}


def _always(_config: Mapping[str, Any]) -> bool:
    return True


@dataclass(frozen=True, slots=True)
class RawImagePlan:
    """Planner rules a ``RAW`` image draft needs while and after the shared steps run on its configuration.

    ``bind`` fills the parts the planner derives from the effective configuration (prompt text and its provenance)
    before the stage-conditional step; ``adetailer_applies`` decides whether that step runs; ``stages_for`` receives the
    final configuration and the ADetailer decision (empty when none). ``mint_job_id``, when given, mints the identity
    after the stage-conditional step, so a draft refused by an earlier step consumes none.
    """

    stages_for: Callable[[Mapping[str, Any], Mapping[str, Any]], tuple[StageConfig, ...]]
    model_name_for: Callable[[Mapping[str, Any]], str | None]
    bind: Callable[[NjrDraft, Mapping[str, Any]], NjrDraft] | None = None
    adetailer_applies: Callable[[Mapping[str, Any]], bool] = _always
    mint_job_id: Callable[[], str] | None = None


@dataclass(frozen=True, slots=True)
class FrozenExpectation:
    """The frozen values a ``FROZEN`` draft must reproduce, keyed by record attribute path (``workload.config``)."""

    values: Mapping[str, Any]
    message: str


@dataclass(frozen=True, slots=True)
class NjrDraft:
    """Envelope-shaped: the parts of one NJR before validation. Not a configuration IR.

    ``checks`` run in the declared order after construction, so a route's refusal order is unchanged. A ``RAW`` draft
    needs an image workload and ``raw_plan``; a ``FROZEN`` draft needs ``frozen``. ``requested_config`` is the
    configuration as the operator's settings stated it, when the planner normalized it: a sampling lock reports its
    overrides against it. ``engine_unnamed`` says nobody named a picture engine for this job, so the "Automatic"
    setting may pick it (a ``RAW`` draft works this out itself); a planner that leaves it ``False`` never gets a pick.
    ``engine_inherited`` says the engine was copied from the source picture's own settings, so nobody chose it for this job.
    """

    job_id: str
    workload_kind: WorkloadKind
    source: SourceDescriptor
    workload: Workload
    stages: tuple[StageConfig, ...]
    output_plan: OutputPlan
    provenance: NJRProvenance
    policy_state: PolicyState
    checks: tuple[CompileCheck, ...] = ()
    raw_plan: RawImagePlan | None = None
    frozen: FrozenExpectation | None = None
    requested_config: Mapping[str, Any] | None = None
    engine_unnamed: bool = False
    engine_inherited: bool = False


@dataclass(frozen=True, slots=True)
class NjrDerivation:
    """A new identity for an existing record: what changes; every omitted part is carried over unchanged.

    ``source=None`` keeps the parent's source (a re-identification); a history derivation passes ``history_lineage``.
    ``fresh=True`` marks a derivation with changed settings (a new compile): the sampling lock applies. A replay, resume
    or re-identification leaves it ``False``, so stored work runs exactly as recorded.
    """

    job_id: str
    source: SourceDescriptor | None = None
    workload: Workload | None = None
    stages: tuple[StageConfig, ...] | None = None
    provenance: NJRProvenance | None = None
    checks: tuple[CompileCheck, ...] = ()
    fresh: bool = False


def mint_job_id(id_fn: Callable[[], Any] | None = None) -> str:
    """The new job identity: ``id_fn()`` when injected, otherwise a random hex id."""

    return str((id_fn or (lambda: uuid4().hex))())


_INHERIT: Any = object()


def history_lineage(
    parent: NormalizedJobRecord,
    *,
    parent_artifact_id: str | None = None,
    metadata: Mapping[str, Any] | None = None,
    display_name: str | None = _INHERIT,
) -> SourceDescriptor:
    """The ``HISTORY_REPLAY`` source of a record derived from ``parent``.

    ``original_source_kind`` comes first; ``metadata`` is merged after it, so a value the caller passes for the same key
    wins. The display name is the parent's unless one is given (``None`` clears it).
    """

    return SourceDescriptor(
        kind=SourceKind.HISTORY_REPLAY,
        parent_job_id=parent.job_id,
        parent_artifact_id=parent_artifact_id,
        display_name=parent.source.display_name if display_name is _INHERIT else display_name,
        metadata={"original_source_kind": parent.source.kind.value, **(metadata or {})},
    )


_REPROCESS_SOURCE_ALIASES: Mapping[str, SourceKind] = {
    "image_edit": SourceKind.IMAGE_EDIT,
    "learning": SourceKind.LEARNING,
    "history": SourceKind.HISTORY_REPLAY,
    "history_replay": SourceKind.HISTORY_REPLAY,
    "video": SourceKind.VIDEO_WORKFLOW,
    "video_workflow": SourceKind.VIDEO_WORKFLOW,
}


def reprocess_source_kind(source: object, *, is_video: bool) -> SourceKind:
    """The ``SourceKind`` of a reprocess-shaped record: any video stage wins, then the submission-source alias.

    An unknown submission source is a plain ``REPROCESS`` record.
    """

    if is_video:
        return SourceKind.VIDEO_WORKFLOW
    return _REPROCESS_SOURCE_ALIASES.get(str(source).lower(), SourceKind.REPROCESS)


def prepare_image_config(config: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Steps 1-2 on one merged image configuration (in place on the mapping it is given): the exact profile's
    effective-configuration preparation, then the model compile policy. Returns the configuration and its content-free
    ``effective_configuration`` evidence (``None`` when nothing was adapted).

    A ``RAW`` draft runs it inside ``compile_njr``; a planner that prepares its own values (PromptPack) calls it for
    the configuration its ``EFFECTIVE`` draft will carry.
    """

    effective = prepare_effective_config(config)
    return apply_model_compile_policy(effective.config), effective.evidence()


def _prepare_raw(draft: NjrDraft) -> NjrDraft:
    """Steps 1-5 for a ``RAW`` image draft: effective config, model policy, ADetailer, backend options, intent.

    The workload's ``config`` is the merged configuration; backend options come from its ``backend_options`` block.
    """

    workload = draft.workload
    if not isinstance(workload, ImageWorkloadSpec) or draft.workload_kind is not WorkloadKind.IMAGE:
        raise ValueError("a RAW draft must carry an image workload")
    plan = draft.raw_plan
    if plan is None:
        raise ValueError("a RAW draft needs a raw_plan")
    if draft.requested_config is None:
        draft = replace(draft, requested_config=deepcopy(thaw_json(workload.config)))
    # Read before the shared steps: they may freeze a profile's own engine into the configuration.
    engine_unnamed = not names_image_engine(workload.config.get("backend_options"))
    config, evidence = prepare_image_config(deepcopy(thaw_json(workload.config)))
    if plan.bind is not None:
        draft = plan.bind(draft, config)
        workload = cast(ImageWorkloadSpec, draft.workload)
    adetailer_mode: Mapping[str, Any] = {}
    if plan.adetailer_applies(config):
        config, adetailer_mode = compile_adetailer(config, workload.positive_prompt)
    metadata = dict(thaw_json(draft.provenance.metadata))
    if evidence:
        metadata["effective_configuration"] = evidence
    if adetailer_mode:
        metadata["adetailer_mode"] = adetailer_mode
    job_id = plan.mint_job_id() if plan.mint_job_id is not None else draft.job_id
    backend_options = normalize_image_backend_options(
        config.get("backend_options"), model_name=plan.model_name_for(config)
    )
    return replace(
        draft,
        job_id=job_id,
        workload=replace(
            workload,
            config=config,
            backend_options=backend_options,
            intent_config=canonicalize_intent_config(thaw_json(workload.intent_config)),
        ),
        stages=plan.stages_for(config, adetailer_mode),
        engine_unnamed=engine_unnamed,
        provenance=replace(draft.provenance, metadata=metadata),
    )


def _verify_frozen(record: NormalizedJobRecord, expectation: FrozenExpectation | None) -> None:
    if expectation is None:
        raise ValueError("a FROZEN draft needs its frozen expectation")
    for path, expected in expectation.values.items():
        if attrgetter(path)(record) != expected:
            raise ValueError(expectation.message)


def _run_checks(record: NormalizedJobRecord, checks: tuple[CompileCheck, ...]) -> None:
    for check in checks:
        _CHECKS[check](record)


def _with_fresh_adetailer_mode(stages: tuple[StageConfig, ...]) -> tuple[StageConfig, ...]:
    """Newly compiled work states its ADetailer execution mode (``localized_only`` unless the stage already names one).

    A ``FROZEN`` draft and ``derive_njr`` never pass through here, so a stored record keeps the mode it was recorded
    with; a record without the key is one compiled before the mode existed and runs as ``legacy_whole_image``.
    """

    stamped: list[StageConfig] = []
    for stage in stages:
        if stage.stage_type == "adetailer" and stage.enabled:
            extra = stamp_fresh_execution_mode(thaw_json(stage.extra))
            stamp_fresh_checkpoint_selection(extra)
            if execution_mode(extra) == LOCALIZED_ONLY and (refusals := stage_refusals(extra)):
                raise ValueError("ADetailer stage refused: " + "; ".join(refusals))
            stage = replace(stage, extra=extra)
        stamped.append(stage)
    return tuple(stamped)


def _with_sampling_lock(
    record: NormalizedJobRecord, requested: Mapping[str, Any] | None
) -> NormalizedJobRecord:
    """A new image record with its family's sampling lock applied and recorded (a no-op for every other model).

    The one place the lock reaches a record (owner rule, 2026-11-29): every planner and every fresh derivation passes
    through here, so no pipeline, pack, recipe or phone setting can override it.
    """

    workload = record.workload
    if record.workload_kind is not WorkloadKind.IMAGE or not isinstance(
        workload, ImageWorkloadSpec
    ):
        return record
    locked = apply_sampling_lock(
        record.config,
        [stage.to_dict() for stage in record.stages],
        workload.negative_prompt,
        requested=requested,
    )
    if locked is None:
        return record
    stages = tuple(
        replace(
            stage,
            steps=values["steps"],
            cfg_scale=values["cfg_scale"],
            sampler_name=values["sampler_name"],
            scheduler=values["scheduler"],
            extra=values["extra"],
        )
        for stage, values in zip(record.stages, locked.stages, strict=True)
    )
    provenance = record.provenance
    changes: dict[str, Any] = {
        "metadata": {**thaw_json(provenance.metadata), LOCK_METADATA_KEY: locked.evidence}
    }
    if locked.negative_prompt != workload.negative_prompt:
        changes["negative_embeddings"] = ()
    info = provenance.txt2img_prompt_info
    if info is not None and not locked.negative_prompt and info.final_negative_prompt:
        changes["txt2img_prompt_info"] = replace(
            info, final_negative_prompt="", global_negative_applied=False, global_negative_terms=""
        )
    return replace(
        record,
        workload=replace(workload, config=locked.config, negative_prompt=locked.negative_prompt),
        stages=stages,
        provenance=replace(provenance, **changes),
    )


def _with_few_step_face_pass(record: NormalizedJobRecord) -> NormalizedJobRecord:
    """A new image record whose ADetailer pass follows a few-step base picture (``few_step_face_pass``).

    Runs after the sampling lock and only when no lock was recorded: a locked family is already handled there.
    """

    workload = record.workload
    if record.workload_kind is not WorkloadKind.IMAGE or not isinstance(
        workload, ImageWorkloadSpec
    ):
        return record
    metadata = thaw_json(record.provenance.metadata)
    if metadata.get(LOCK_METADATA_KEY):
        return record
    followed = follow_few_step_base(record.config, [stage.to_dict() for stage in record.stages])
    if followed is None:
        return record
    stages = tuple(
        replace(
            stage,
            steps=values["steps"],
            cfg_scale=values["cfg_scale"],
            sampler_name=values["sampler_name"],
            extra=values["extra"],
        )
        for stage, values in zip(record.stages, followed.stages, strict=True)
    )
    return replace(
        record,
        workload=replace(workload, config=followed.config),
        stages=stages,
        provenance=replace(
            record.provenance, metadata={**metadata, FOLLOW_METADATA_KEY: followed.evidence}
        ),
    )


def _with_engine(record: NormalizedJobRecord, choice: EngineChoice) -> NormalizedJobRecord:
    """``record`` stamped with its real picture engine and the saved reason."""

    options = thaw_json(record.workload.backend_options)
    options["image"] = {**(options.get("image") or {}), "backend_id": choice.engine}
    metadata = thaw_json(record.provenance.metadata)
    metadata[ENGINE_CHOICE_KEY] = {"mode": "automatic", **choice._asdict()}
    return replace(
        record,
        workload=replace(record.workload, backend_options=options),
        provenance=replace(record.provenance, metadata=metadata),
    )


def _with_prompt_steps(record: NormalizedJobRecord) -> NormalizedJobRecord:
    """New work states the prompt steps its engine runs; an older job, without them, replays with its prompt as written."""

    if record.workload_kind is not WorkloadKind.IMAGE:
        return record
    old = thaw_json(record.provenance.metadata)
    metadata = stamp_prompt_steps(
        old,
        thaw_json(record.workload.backend_options),
        record.base_model,
        [stage.stage_type for stage in record.stages if stage.enabled],
    )
    if metadata == old:
        return record
    return replace(record, provenance=replace(record.provenance, metadata=metadata))


def _with_model(
    record: NormalizedJobRecord, name: str, reference: Mapping[str, Any]
) -> NormalizedJobRecord:
    """``record`` with its model renamed wherever a stage or setting names it, and that model's frozen profile."""

    old, workload = record.base_model, record.workload
    options = thaw_json(workload.backend_options)
    options["image"] = {**(options.get("image") or {}), "model_profile": dict(reference)}
    return replace(
        record,
        workload=replace(
            workload,
            config=rename_model(thaw_json(workload.config), old, name),
            backend_options=options,
        ),
        stages=tuple(
            replace(
                stage,
                model=rename_model({"model": stage.model}, old, name)["model"],
                extra=rename_model(thaw_json(stage.extra), old, name),
            )
            for stage in record.stages
        ),
    )


def _with_automatic_choice(
    record: NormalizedJobRecord, choice: EngineChoice
) -> NormalizedJobRecord:
    """The record on the engine "Automatic" picked. A model with a ComfyUI twin runs there under that name."""

    twin = comfy_twin_profile(record.base_model, thaw_json(record.workload.backend_options))
    record_on_engine = _with_engine(record, choice)
    if twin is None or choice.engine != twin.backend_id:
        return record_on_engine
    mapped = _with_model(record_on_engine, twin.model_name, twin.reference())
    metadata = thaw_json(mapped.provenance.metadata)
    metadata[ENGINE_CHOICE_KEY]["model"] = {"chosen": record.base_model, "runs": twin.model_name}
    return replace(mapped, provenance=replace(mapped.provenance, metadata=metadata))


def _with_chosen_model(record: NormalizedJobRecord) -> NormalizedJobRecord:
    """Undo an earlier automatic model mapping, so changed settings are judged for the model that was chosen."""

    names = (recorded_engine_choice(record) or {}).get("model")
    if not isinstance(names, Mapping) or record.base_model != names.get("runs"):
        return record
    chosen = str(names["chosen"])
    return _with_model(record, chosen, model_profile_for_model(chosen) or {})


def _with_checked_engine(record: NormalizedJobRecord, choice: EngineChoice) -> NormalizedJobRecord:
    """The record as it would run on the chosen engine, for that engine's own admission check."""

    return _with_prompt_steps(_with_automatic_choice(record, choice))


def with_automatic_engine(
    record: NormalizedJobRecord, *, proven: Collection[ProvenFeature] | None = None
) -> NormalizedJobRecord:
    """The record stamped with the engine "Automatic" picks for it. Not a picture job: unchanged."""

    record = _with_chosen_model(record)
    choice = choose_image_engine(record, stamp=_with_checked_engine, proven=proven)
    return record if choice is None else _with_automatic_choice(record, choice)


def _with_followup_engine(
    record: NormalizedJobRecord, *, named: bool, recorded: bool = False
) -> NormalizedJobRecord:
    """New work on an existing picture goes to an engine that can run its stages, or is refused in plain words.

    The one place this is decided. A replay, retry, resume or re-identification never passes here. ``recorded`` says
    the engine is the picture's own: a pass kept there for that reason goes to Forge when that engine would refuse it.
    """

    stages = [stage.stage_type for stage in record.stages if stage.enabled]
    workload = record.workload
    if (
        record.workload_kind is not WorkloadKind.IMAGE
        or not workload.input_image_paths
        or not stages
        or stages[0] == "txt2img"
    ):
        return record
    if wants_eye_repair(record):  # never Forge: the job's admission says what ComfyUI cannot do
        eyes = eye_repair_engine(record, named=named)
        return record if eyes is None else _with_engine(record, eyes)
    choice = followup_engine(
        thaw_json(workload.backend_options),
        record.base_model,
        stages,
        named=named,
        recorded=recorded,
    )
    if choice is None and recorded and not named:
        choice = refused_recorded_pass(_with_prompt_steps(record), stages)
    return record if choice is None else _with_engine(record, choice)


def _with_prompt_warnings(record: NormalizedJobRecord) -> NormalizedJobRecord:
    """Attach the Preview warnings the record's own model, prompt and values call for (never a block).

    A pending ``PolicyWarning``, so every Queue surface (desktop, batch builder, phone) shows and records it.
    """

    if record.workload_kind is not WorkloadKind.IMAGE:
        return record
    caption = ideogram4_automatic_caption_warning(record.base_model, record.positive_prompt)
    warnings = [*([caption] if caption else []), *untested_value_warnings(record)]
    return with_pending_warnings(record, warnings) if warnings else record


def compile_njr(draft: NjrDraft) -> NormalizedJobRecord:
    """Assemble exactly one record from ``draft``, then run its declared checks."""

    if draft.policy_state is PolicyState.RAW:
        draft = _prepare_raw(draft)
    if draft.policy_state is not PolicyState.FROZEN:
        draft = replace(draft, stages=_with_fresh_adetailer_mode(tuple(draft.stages)))
    record = NormalizedJobRecord(
        schema_version=CURRENT_NJR_SCHEMA_VERSION,
        job_id=draft.job_id,
        workload_kind=draft.workload_kind,
        source=draft.source,
        workload=draft.workload,
        stages=tuple(draft.stages),
        output_plan=draft.output_plan,
        provenance=replace(draft.provenance, app_version=app_version()),
    )
    if draft.policy_state is PolicyState.FROZEN:
        # Verifies the planner changed nothing; the sampling lock below is the core's own step.
        _verify_frozen(record, draft.frozen)
    else:
        record = replace(record, **exact_lora_name_parts(record))
        record = replace(record, **lora_and_negative_parts(record))
    record = _with_sampling_lock(record, draft.requested_config)
    record = _with_few_step_face_pass(record)
    if draft.engine_unnamed:
        if image_engine_is_automatic():
            record = with_automatic_engine(record)
        else:
            record = on_fixed_engine(record, rename=_with_model, stamp=_with_prompt_steps)
    record = _with_followup_engine(
        record,
        named=not (draft.engine_unnamed or draft.engine_inherited),
        recorded=draft.engine_inherited,
    )
    record = _with_prompt_steps(record)
    record = _with_prompt_warnings(record)
    _run_checks(record, draft.checks)
    return record


def derive_njr(parent: NormalizedJobRecord, change: NjrDerivation) -> NormalizedJobRecord:
    """A new record with a new identity from ``parent``, then the derivation's declared checks."""

    parts: dict[str, Any] = {
        name: value
        for name, value in (
            ("source", change.source),
            ("workload", change.workload),
            ("stages", change.stages),
            ("provenance", change.provenance),
        )
        if value is not None
    }
    record = replace(parent, job_id=change.job_id, **parts)
    record = replace(record, provenance=replace(record.provenance, app_version=app_version()))
    if change.fresh:
        record = replace(record, **lora_and_negative_parts(record))
        record = _with_sampling_lock(record, None)
        record = _with_few_step_face_pass(record)
        if (recorded_engine_choice(record) or {}).get("mode") == "automatic":
            # Changed settings may need the other engine; a job whose engine was named by hand has no recorded choice.
            record = with_automatic_engine(record)
        record = _with_followup_engine(record, named=False, recorded=True)
        record = _with_prompt_steps(record)
    _run_checks(record, change.checks)
    return record


__all__ = [
    "CompileCheck",
    "FrozenExpectation",
    "NjrDerivation",
    "NjrDraft",
    "PolicyState",
    "RawImagePlan",
    "compile_njr",
    "derive_njr",
    "history_lineage",
    "mint_job_id",
    "prepare_image_config",
    "reprocess_source_kind",
    "with_automatic_engine",
]
