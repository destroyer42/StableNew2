"""Fix Strength coordination over the existing snapshot, Learning compiler and Experiment Library owners (ADS-2).

The same two entry points every controlled study provides (``build_plan``, ``build_variant``), built like
``prompt_slot``: Preview freezes the design, compiles every cell with ``ReprocessJobBuilder`` and checks the compiled
records, then publishes the plan; the later compile of a frozen draft re-checks its model policy, its checkpoint
identity, every source picture's bytes and the compiled-plan digest, so the jobs admitted are exactly the jobs
Preview showed. Nothing here submits a job: admission is ``QualificationBatchService.admit_entry``.
"""

from __future__ import annotations

import copy
import uuid
from dataclasses import replace
from typing import Any

from src.learning import baseline_authoring as authoring
from src.learning import fix_strength as study
from src.learning.experiment_execution import freeze_snapshot, thaw_snapshot
from src.learning.intelligence_contracts import digest
from src.learning.model_capabilities import compatible_context, policy_context
from src.learning.model_policy_service import resolve_policy, selected_model
from src.learning.ordinary_prompt_freeze import freeze_preview_global_policy
from src.learning.ordinary_snapshot import authored_fields, ordinary_snapshot
from src.learning.sdxl_study_target import (
    SNAPSHOT_WARNINGS_KEY,
    accept_frozen_warnings,
    warning_records,
)
from src.pipeline.njr_core_v26 import NormalizedJobRecord

STUDY_TYPE = study.STUDY_TYPE
_PLAN = "compiled_fix_strength_plan"
_PLAN_DIGEST = "compiled_fix_strength_plan_digest"


def _identity(snapshot: dict[str, Any], controller: Any, model: str, policy: Any) -> None:
    from src.generation_profiles.identity import ModelIdentityResolver

    snapshot["model_identity"] = (
        ModelIdentityResolver(policy_resolver=lambda _: policy).resolve(model).identity.to_dict()
    )


def build_plan(controller: Any, experiment: Any) -> None:
    from src.gui.learning_state import LearningVariant

    spec = (experiment.metadata or {}).get(STUDY_TYPE)
    if spec is None:
        raise ValueError("The experiment has no fix-strength design.")
    try:
        design = study.parse_design(spec)
    except study.FixStrengthRefused as exc:
        raise ValueError(str(exc)) from exc
    baseline = controller._authored_baseline(experiment)
    signature = authoring.signature(baseline, "txt2img")
    baseline = freeze_preview_global_policy(baseline)
    model = selected_model(baseline, "txt2img")
    policy = resolve_policy(model, controller, baseline)
    try:
        target = study.require_target(policy, baseline)
    except study.FixStrengthRefused as exc:
        raise ValueError(str(exc)) from exc
    policy = target.policy  # N1b: the SDXL policy carrying its evidence tier
    problems = authoring.baseline_problems(baseline, "txt2img")
    if problems:
        raise ValueError("The Learning baseline is incomplete: " + "; ".join(problems))
    baseline = authoring.finalize_for_stage(baseline, "txt2img")
    context = policy_context(policy, model, "txt2img")

    experiment.experiment_id = experiment.experiment_id or uuid.uuid4().hex
    try:
        block = study.freeze_study(design, baseline, experiment.experiment_id)
    except study.FixStrengthRefused as exc:
        raise ValueError(str(exc)) from exc
    values = [cell["label"] for cell in block["cells"]]
    # Prepare on copies; a failed Preview must never publish a partial plan into live Learning.
    prepared = replace(
        experiment,
        stage="adetailer",
        values=values,
        variable_under_test=design.varied,
        baseline_config=baseline,
        prompt_text="",
        images_per_value=1,
        metadata=copy.deepcopy(experiment.metadata),
    )
    first = block["cells"][0]
    seed_policy = {
        "policy": "frozen_per_source_seed",
        "requested_base_seed": first["seed"],
        "requested_sample_count": 1,
        "subseed_strength": 0.0,
        "requested_subseed": None,
    }
    snapshot = ordinary_snapshot(
        prepared,
        baseline=baseline,
        negative_prompt="",
        seed_policy=seed_policy,
        prompt_source={"prompt_source": STUDY_TYPE, "kind": "per_source"},
        model_context=context,
        authored=authored_fields(
            prepared,
            baseline,
            "txt2img",
            draft_signature=signature,
            variable="",
            variant_settings=[],
        ),
    )
    snapshot.update(study_type=STUDY_TYPE, stage_chain=["adetailer"], **{STUDY_TYPE: block})
    if target.warnings:  # N1b: Preview shows these; Queue records them as accepted
        snapshot[SNAPSHOT_WARNINGS_KEY] = warning_records([target])
    _identity(snapshot, controller, model, policy)
    prepared.execution_snapshot_json = freeze_snapshot(snapshot)
    variants = [
        LearningVariant(
            experiment_id=prepared.experiment_id,
            variant_id=f"{prepared.experiment_id}:{i}",
            param_value=value,
            status="pending",
            planned_images=1,
        )
        for i, value in enumerate(values)
    ]
    pairs = [
        (cell, study.materialize(controller, prepared, snapshot, variant))
        for cell, variant in zip(block["cells"], variants, strict=True)
    ]
    try:
        study.verify_cells(block, pairs)
    except study.FixStrengthRefused as exc:
        raise ValueError(str(exc)) from exc
    plan = study.compiled_plan(pairs)
    snapshot[_PLAN] = plan
    snapshot[_PLAN_DIGEST] = digest(plan)
    prepared.execution_snapshot_json = freeze_snapshot(snapshot)
    controller.learning_state.current_experiment = prepared
    controller.learning_state.plan = variants
    controller.load_existing_ratings()
    if controller._plan_table:
        controller._update_plan_table()
    controller._set_workflow_state("planned")
    controller._notify_resume_state_changed()


def build_variant(controller: Any, experiment: Any, variant: Any) -> NormalizedJobRecord:
    snapshot = thaw_snapshot(experiment.execution_snapshot_json)
    if snapshot.get("stage") != "adetailer" or snapshot.get("study_type") != STUDY_TYPE:
        raise ValueError("Frozen fix-strength stage identity is corrupt.")
    try:
        study.check_frozen(snapshot[STUDY_TYPE])
    except study.FixStrengthRefused as exc:
        raise ValueError(str(exc)) from exc
    if digest(snapshot[_PLAN]) != snapshot.get(_PLAN_DIGEST):
        raise ValueError("Frozen fix-strength executable plan is corrupt.")
    baseline = snapshot["baseline_config"]
    model = selected_model(baseline, "txt2img")
    policy = resolve_policy(model, controller, baseline)
    try:
        policy = study.require_target(policy, baseline).policy
    except study.FixStrengthRefused as exc:
        raise ValueError(str(exc)) from exc
    if not compatible_context(
        snapshot["model_policy_context"], policy_context(policy, model, "txt2img")
    ):
        raise ValueError("Frozen fix-strength model policy changed. Rebuild Preview.")
    values = snapshot["variant_values"]
    if variant.param_value not in values:
        raise ValueError("Variant is outside the frozen fix-strength study.")
    index = values.index(variant.param_value)
    if (
        variant.experiment_id != snapshot["experiment_id"]
        or variant.variant_id != f"{snapshot['experiment_id']}:{index}"
    ):
        raise ValueError("Fix-strength variant identity conflicts with the frozen experiment.")
    from src.generation_profiles.contract import ModelIdentity
    from src.generation_profiles.identity import ModelIdentityResolver

    saved = ModelIdentity.from_dict(snapshot["model_identity"])
    current = ModelIdentityResolver(policy_resolver=lambda _: policy).resolve(model).identity
    if saved.model_key != current.model_key or (saved.sha256 and saved.sha256 != current.sha256):
        raise ValueError("The frozen fix-strength checkpoint identity is no longer verified.")
    try:
        record: NormalizedJobRecord = study.materialize(controller, experiment, snapshot, variant)
    except study.FixStrengthRefused as exc:
        raise ValueError(str(exc)) from exc
    if digest(study.projection(record)) != snapshot[_PLAN][index]["input_digest"]:
        raise ValueError(
            "Fix-strength NJR differs from the frozen Preview. No variants were admitted."
        )
    return accept_frozen_warnings(record, snapshot)
