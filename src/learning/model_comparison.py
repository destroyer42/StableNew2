"""Learning's explicit target-envelope study: plan once, materialize frozen arms.

No family detector, prompt rules, runtime selection or durable store lives here.
Production compiler imports are deliberately deferred to the preview/run seams.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import uuid
from dataclasses import replace
from datetime import datetime
from typing import Any

CONTRACT = "learning_model_comparison/1"
STUDY_TYPE = "model_comparison"
COMPARISON_CLAIM = "target_envelope_preference"
RECORD_KIND = "learning_model_comparison_rating"
#: Additive discriminator (PR-IMG-MODELS-160). A study carrying ``global_positive`` was built with shared global-positive
#: parity and every arm must carry the matching block; a study without it keeps its original (pre-parity) meaning.
GLOBAL_POSITIVE_CONTRACT = "learning_model_comparison_global_positive/1"
GLOBAL_POSITIVE_NOT_REQUESTED = "not_requested"
GLOBAL_POSITIVE_EXECUTOR = "executor_applied"
GLOBAL_POSITIVE_COMPOSED = "compiler_composed"
GLOBAL_POSITIVE_MODES = (
    GLOBAL_POSITIVE_NOT_REQUESTED,
    GLOBAL_POSITIVE_EXECUTOR,
    GLOBAL_POSITIVE_COMPOSED,
)
_COMPOSED_OPERATION = "global_positive_composed"


def shared_global_positive(config: dict) -> dict:
    """The shared study's frozen global-positive request (text and enablement); nothing is applied here."""
    from src.pipeline.global_prompt_policy import frozen_global_positive_policy

    text, enabled = frozen_global_positive_policy(config)
    return {"contract": GLOBAL_POSITIVE_CONTRACT, "enabled": enabled, "text": text}


def _global_positive_requested(shared: dict) -> bool:
    return bool(shared["enabled"] and shared["text"])


def global_positive_ownership(shared: dict, config: dict) -> tuple[str, str]:
    """``(mode, text to offer the shared adapter)`` from one arm's already-compiled frozen executor policy.

    The decision is read from what the canonical model policy left in the arm: terms the executor will still apply stay
    executor-owned; otherwise an enabled request must be composed by the compiler exactly once. Nothing is tabulated by
    model family here.
    """
    from src.pipeline.global_prompt_policy import frozen_global_positive_policy

    terms, enabled = frozen_global_positive_policy(config)
    executor_terms = terms if enabled else ""
    if _global_positive_requested(shared):
        if executor_terms:
            if executor_terms != shared["text"]:
                raise ValueError("Candidate policy changed the shared global positive terms")
            return GLOBAL_POSITIVE_EXECUTOR, ""
        return GLOBAL_POSITIVE_COMPOSED, shared["text"]
    # Disabled/empty. A target whose executor cannot hold the stored terms records them as not applied (content-free).
    return GLOBAL_POSITIVE_NOT_REQUESTED, (shared["text"] if shared["text"] and not terms else "")


def executor_global_prompt_policy(config: dict) -> dict:
    """Evidence projection of the canonical frozen config, without applying terms."""
    from src.pipeline.global_prompt_policy import (
        GLOBAL_NEGATIVE_STAGE_FLAGS,
        GLOBAL_POSITIVE_STAGE_FLAG,
        has_frozen_global_prompt_policy,
    )

    if not has_frozen_global_prompt_policy(config):
        raise ValueError("Model Comparison requires a frozen executor global prompt policy")
    return {
        key: copy.deepcopy(config[key])
        for key in (
            "global_prompt_policy_source",
            "global_positive_prompt",
            "global_negative_prompt",
        )
    } | {
        "pipeline": {
            key: config["pipeline"][key]
            for key in (GLOBAL_POSITIVE_STAGE_FLAG, *GLOBAL_NEGATIVE_STAGE_FLAGS)
        }
    }


def digest(payload: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


def study_type(experiment: Any) -> str:
    """The preview is authoritative; old definitions default to controlled_variable."""
    raw = getattr(experiment, "execution_snapshot_json", "")
    source = json.loads(raw) if raw else getattr(experiment, "metadata", {})
    return str(source.get("study_type", "controlled_variable"))


def candidate_models(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple)):
        raise ValueError("Select at least two distinct Models to Compare")
    result: list[str] = []
    identities: set[str] = set()
    for value in values:
        if not isinstance(value, str) or not value.strip() or any(c in value for c in "\x00\r\n"):
            raise ValueError("Malformed model selection; choose an installed model")
        name = value.strip()
        identity = os.path.basename(name.replace("\\", "/")).casefold()
        if not identity or identity in {".", ".."}:
            raise ValueError("Malformed model selection; choose an installed model")
        if identity in identities:
            raise ValueError("Models to Compare must be distinct; remove duplicate selections")
        identities.add(identity)
        result.append(name)
    if len(result) < 2:
        raise ValueError("Select at least two distinct Models to Compare")
    return result


def _arm_failure(index: int, exc: Exception) -> str:
    """One whole-study refusal that names the arm; shared settings are never normalized to force qualification."""
    return (
        f"Model Comparison arm {index + 1} cannot execute the shared study: {exc}. "
        "No arm was queued; shared geometry, sample count, seed policy, stages and optional features are not "
        "changed for a candidate - adjust the shared settings or the candidate list and rebuild preview."
    )


def candidate_ineligibility(policy: Any) -> str | None:
    """Why a canonical ``ModelPolicy`` cannot be a Model Comparison arm, or ``None`` when it can.

    The decision is read from the policy's own content (evidence tier, an explicit position on every optional feature,
    qualified stages); no family or file name is consulted here. A family with registry evidence but only the generic
    projection (``explicit_capabilities`` false) is not eligible until an owner-qualified policy exists for it.
    """
    from src.image_backends.model_policy import (
        EVIDENCE_PROFILE,
        EVIDENCE_REGISTRY,
        QUALIFIED_REGISTRY_POLICY_IDS,
        SDXL_RUN_EVIDENCE,
    )

    if not (
        (policy.evidence == EVIDENCE_PROFILE and policy.exact_identity_authority)
        or policy.evidence in SDXL_RUN_EVIDENCE
    ):
        return (
            "Model Comparison requires an exact qualified profile or a registry-evidenced model with an explicit "
            "capability policy; target evidence is unavailable or conflicting"
        )
    if not policy.explicit_capabilities or (
        policy.evidence == EVIDENCE_REGISTRY
        and policy.policy_id not in QUALIFIED_REGISTRY_POLICY_IDS
    ):
        return (
            f"family {policy.family} is not qualified for Model Comparison: it has registry evidence but no "
            "explicit executable capability policy yet"
        )
    if "txt2img" not in policy.stages:
        return "Candidate does not support txt2img Model Comparison"
    return None


def candidate_target(policy: Any, *, model: str, backend_id: str) -> Any:
    """The N1b verdict for one compared model (``SdxlTarget``); ``.require()`` raises for a real block.

    An eligible canonical policy (an exact qualified profile, registry SDXL) is returned unchanged. Otherwise the SDXL
    target rule decides: an unclassified model runs as SDXL with a warning, observed runs outrank the registry, and a
    model positively of another family stays refused with the existing reason.
    """
    from src.history.observed_execution import observed_runs_lookup
    from src.image_backends.sdxl_target import (
        OP_TXT2IMG,
        SdxlTarget,
        TargetStatus,
        assess_sdxl_target,
    )

    if candidate_ineligibility(policy) is None and (
        policy.profile_ref is not None or policy.evidence == "registry_evidence"
    ):
        target = assess_sdxl_target(
            policy, model=model, operation=OP_TXT2IMG, backend_id=backend_id,
            feature="Model Comparison", observed=observed_runs_lookup(),
        ) if policy.profile_ref is None else None  # fmt: skip
        return target or SdxlTarget(TargetStatus.REGISTRY, policy, OP_TXT2IMG, model)
    target = assess_sdxl_target(
        policy, model=model, operation=OP_TXT2IMG, backend_id=backend_id,
        feature="Model Comparison", observed=observed_runs_lookup(),
    )  # fmt: skip
    if target.allowed and candidate_ineligibility(target.policy) is None:
        return target
    reason = candidate_ineligibility(policy) or target.block
    return SdxlTarget(TargetStatus.BLOCKED, policy, OP_TXT2IMG, model, block=reason)


def candidate_target_check(policy: Any, baseline: Any = None) -> Any:
    """``study_eligibility``'s Model Comparison check of the baseline's model (raises for a real block)."""
    from src.learning.model_policy_service import selected_model
    from src.learning.sdxl_study_target import baseline_backend

    baseline = dict(baseline or {})
    return candidate_target(
        policy, model=selected_model(baseline, "txt2img"), backend_id=baseline_backend(baseline)
    ).require()


def arm_policy(policy: Any, model: str, backend: str, targets: list[Any]) -> Any:
    """The policy one arm runs with (N1b); appends its target so the snapshot can freeze its warnings."""
    target = candidate_target(policy, model=model, backend_id=backend)
    if not target.allowed:
        return policy  # ``prepare_arm_envelope`` refuses it with the arm's name
    targets.append(target)
    return target.policy


def _require_candidate(policy: Any) -> None:
    reason = candidate_ineligibility(policy)
    if reason is not None:
        raise ValueError(reason)


def require_envelope(policy: Any, config: dict, backend: str, geometry: dict) -> None:
    from src.image_backends.model_policy import Support

    if (policy.required_backend and backend != policy.required_backend) or (
        policy.allowed_backends and backend not in policy.allowed_backends
    ):
        raise ValueError(
            "Candidate requires a different configured image backend; select a compatible backend explicitly and rebuild preview"
        )
    allowed = policy.control("geometry", "txt2img").allowed
    size = (geometry["width"], geometry["height"])
    if allowed and size not in tuple(tuple(item) for item in allowed):
        choices = ", ".join(f"{w}x{h}" for w, h in allowed)
        raise ValueError(
            f"Shared geometry {size[0]}x{size[1]} is not qualified for this candidate; set shared geometry to {choices} and rebuild preview"
        )
    base = config.get("txt2img") or {}
    pipeline = config.get("pipeline") or {}
    for stage in ("img2img", "adetailer", "upscale"):
        if (
            pipeline.get(f"{stage}_enabled")
            or config.get(f"{stage}_enabled")
            or (config.get(stage) or {}).get("enabled")
        ):
            raise ValueError(
                "Model Comparison requires a txt2img-only stage chain; disable additional stages and rebuild preview"
            )
    requested = {
        "hires": bool(
            base.get("enable_hr")
            or config.get("enable_hr")
            or (config.get("hires_fix") or {}).get("enabled")
        ),
        "refiner": bool(
            base.get("refiner_enabled")
            or config.get("use_refiner")
            or (config.get("refiner") or {}).get("enabled")
        ),
        "controlnet": any(
            "controlnet" in str(key).lower()
            and (bool(value.get("enabled")) if isinstance(value, dict) else bool(value))
            for section in (config, base)
            for key, value in section.items()
        ),
    }
    for name, enabled in requested.items():
        if enabled and policy.feature(name, "txt2img").support is not Support.SUPPORTED:
            raise ValueError(
                f"Candidate cannot execute requested {name}; disable it explicitly and rebuild preview"
            )
    if policy.qualified and (
        (config.get("aesthetic") or {}).get("enabled")
        or str(base.get("hypernetwork") or "none").lower() not in {"", "none"}
    ):
        raise ValueError(
            "Candidate cannot execute requested non-prompt feature; disable it explicitly and rebuild preview"
        )


def prepare_arm_envelope(
    baseline: dict[str, Any],
    model: str,
    policy: Any,
    *,
    index: int,
    backend: str,
    geometry: dict[str, Any],
    options: dict[str, Any],
    shared_positive: dict[str, Any],
    arm_failure: Any = None,
) -> tuple[dict[str, Any], str, str]:
    """One model's shared-envelope config and who owns the shared global positive.

    The model's canonical policy qualifies it (``candidate_ineligibility``), its envelope accepts the shared
    backend/geometry/stages (``require_envelope``), and its own compile policy replaces carried-over values. Nothing
    shared is normalized to force qualification; a refusal names the arm.
    """
    from src.image_backends.model_policy import (
        apply_model_compile_policy,
        prepare_candidate_baseline,
    )

    failure = arm_failure or _arm_failure
    _require_candidate(policy)
    require_envelope(policy, baseline, backend, geometry)
    config = copy.deepcopy(baseline)
    for container in (config, config.setdefault("txt2img", {})):
        for key in ("model", "model_name", "sd_model_checkpoint", "base_model"):
            if key in container or key == "model":
                container[key] = model
    config["backend_options"] = copy.deepcopy(options)
    config["backend_options"]["image"].pop("model_profile", None)
    try:
        # Each arm is prepared independently from the shared baseline: the exact profile's own values replace
        # the baseline's carried-over sampling/prompt-channel values, then its unchanged compile policy runs.
        prepare_candidate_baseline(config)
        apply_model_compile_policy(config)
        # What the canonical policy left to the executor decides who owns the shared global positive.
        positive_mode, offered_positive = global_positive_ownership(shared_positive, config)
    except ValueError as exc:
        raise ValueError(failure(index, exc)) from exc
    return config, positive_mode, offered_positive


def build_arm(
    *,
    index: int,
    model: str,
    policy: Any,
    intent: Any,
    source_sha: str,
    config: dict[str, Any],
    positive_mode: str,
    offered_positive: str,
    shared_positive: dict[str, Any],
    evidence: Any,
    optimizer_enabled: bool,
    seed_policy: dict[str, Any],
    geometry: dict[str, Any],
    backend: str,
    contract: str = CONTRACT,
    study: str = STUDY_TYPE,
    claim: str = COMPARISON_CLAIM,
    extra: dict[str, Any] | None = None,
    arm_failure: Any = None,
) -> dict[str, Any]:
    """Adapt one source intent for one prepared model envelope and seal the resulting arm.

    ``extra`` keys (for example a matrix cell's identity) are part of the sealed content, so the arm digest covers them.
    """
    from src.learning.experiment_freeze import apply_frozen_seed_policy
    from src.learning.model_capabilities import policy_context
    from src.pipeline.resolution_layer import (
        adapt_pack_intent,
        compose_global_positive,
        pack_prompt_intent_to_dict,
        render_pack_intent,
    )

    failure = arm_failure or _arm_failure
    config = copy.deepcopy(config)
    adapted = adapt_pack_intent(
        intent,
        policy,
        lora_resolver=evidence.lora_evidence,
        optimizer_enabled=optimizer_enabled,
        global_positive=offered_positive,
        apply_global_positive=positive_mode == GLOBAL_POSITIVE_COMPOSED,
    )
    manifest = {"contract": "prompt_adaptation/1", **adapted.plan.to_diagnostics()}
    if manifest["complete"] is not True or manifest["adaptable"] is not True:
        raise ValueError(
            f"Model Comparison arm {index + 1}: prompt adaptation evidence is incomplete; verify target/LoRA compatibility and rebuild preview"
        )
    if positive_mode == GLOBAL_POSITIVE_COMPOSED and not adapted.global_positive:
        raise ValueError(
            failure(
                index,
                ValueError("the shared global positive terms cannot be expressed for this target"),
            )
        )
    adapted_rendered = render_pack_intent(adapted.intent)
    # Keep global participation in adaptation evidence, but leave application of an executor-owned global to the
    # executor. This projection uses the canonical intent renderer; it neither parses prompts nor changes the
    # frozen execution apply flags. A compiler-composed global positive is the one prefix the compiler adds, with
    # the executor's own merge rule, because that arm's executor flags are neutralized.
    rendered = render_pack_intent(replace(adapted.intent, apply_global_negative=False))
    executable_positive = compose_global_positive(rendered, adapted.global_positive).positive
    apply_frozen_seed_policy(config, seed_policy)
    config["pipeline"] = {
        **dict(config.get("pipeline") or {}),
        "txt2img_enabled": True,
        "img2img_enabled": False,
        "adetailer_enabled": False,
        "upscale_enabled": False,
    }
    for container in (config, config["txt2img"]):
        container["prompt"] = executable_positive
        container["negative_prompt"] = rendered.negative
    # Structured declarations describe execution, not the unadapted source row.
    config["txt2img"]["lora_strengths"] = [
        {"name": name, "weight": weight} for name, weight in rendered.lora_tags
    ]
    if (
        config["txt2img"].get("width") != geometry["width"]
        or config["txt2img"].get("height") != geometry["height"]
    ):
        raise ValueError(
            "Canonical policy changed shared geometry; Model Comparison cannot normalize geometry"
        )
    if config["backend_options"]["image"]["backend_id"] != backend:
        raise ValueError(
            "Canonical policy changed backend; Model Comparison cannot switch runtimes"
        )
    arm = {
        "contract": contract,
        "study_type": study,
        "candidate_index": index,
        "selected_model": policy_context(policy, model, "txt2img")["selected_model"],
        "source_intent_sha256": source_sha,
        "model_policy_context": policy_context(policy, model, "txt2img"),
        "checkpoint_evidence": copy.deepcopy(
            getattr(evidence, "model_identities", {}).get(model, {})
        ),
        "prompt_adaptation": manifest,
        "effective_intent": pack_prompt_intent_to_dict(adapted.intent),
        "adapted_positive_prompt": adapted_rendered.positive,
        "adapted_negative_prompt": adapted_rendered.negative,
        "executor_base_positive_prompt": executable_positive,
        "executor_base_negative_prompt": rendered.negative,
        "executor_global_prompt_policy": executor_global_prompt_policy(config),
        "global_positive": {
            "contract": GLOBAL_POSITIVE_CONTRACT,
            "mode": positive_mode,
            "requested": _global_positive_requested(shared_positive),
        },
        "effective_global_positive_prompt": adapted.global_positive,
        "prompt_semantics": "executor_base_before_globals_and_optimizer",
        "effective_positive_embeddings": list(rendered.positive_embeddings),
        "effective_negative_embeddings": list(rendered.negative_embeddings),
        "effective_lora_tags": list(rendered.lora_tags),
        "effective_config": config,
        "effective_backend_options": config["backend_options"],
        "shared_geometry": geometry,
        "comparison_claim": claim,
        "causal_one_variable": False,
        **(extra or {}),
    }
    # Freeze JSON lists consistently before checksumming (no mutable objects escape).
    sealed: dict[str, Any] = json.loads(json.dumps(arm, allow_nan=False))
    sealed["arm_sha256"] = digest(sealed)
    return sealed


def build_comparison_snapshot(
    experiment: Any, baseline: dict, *, evidence=None, policy_resolver=None
) -> dict:
    """Build all semantic blueprints using one bounded canonical evidence context."""
    from src.image_backends.image_backend_types import normalize_image_backend_options
    from src.learning.experiment_freeze import freeze_prompt_pack_source, freeze_seed_policy
    from src.pipeline.compile_evidence import CompileEvidence
    from src.pipeline.global_prompt_policy import apply_global_prompt_policy
    from src.pipeline.resolution_layer import pack_prompt_intent_from_dict

    metadata = dict(experiment.metadata or {})
    if experiment.stage != "txt2img" or experiment.input_image_path:
        raise ValueError("Model Comparison supports image txt2img only")
    if metadata.get("prompt_source") != "pack" or not metadata.get("selected_prompt_pack_path"):
        raise ValueError(
            "Model Comparison requires one PromptPack row; Custom/Current sources are not supported"
        )
    models = candidate_models(metadata.get("selected_models", metadata.get("selected_items", [])))
    baseline = copy.deepcopy(baseline)
    pipeline = baseline.get("pipeline") or {}
    baseline = apply_global_prompt_policy(
        baseline,
        positive_enabled=bool(pipeline.get("apply_global_positive_txt2img")),
        positive_text=str(baseline.get("global_positive_prompt") or ""),
        negative_enabled=bool(pipeline.get("apply_global_negative_txt2img")),
        negative_text=str(baseline.get("global_negative_prompt") or ""),
    )
    section = baseline.get("txt2img") or {}
    try:
        geometry = {name: int(section[name]) for name in ("width", "height")}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Set a valid shared width and height before Build Preview") from exc
    if any(value <= 0 for value in geometry.values()):
        raise ValueError("Set a valid shared width and height before Build Preview")
    options = normalize_image_backend_options(baseline.get("backend_options"))
    backend = options["image"]["backend_id"]
    global_negative = str(baseline.get("global_negative_prompt") or "")
    source = freeze_prompt_pack_source(
        metadata,
        global_negative=global_negative,
        structured=True,
        apply_global_negative=bool(
            (baseline.get("pipeline") or {}).get("apply_global_negative_txt2img")
        ),
    )
    intent = pack_prompt_intent_from_dict(source["source_intent"])
    source_sha = digest(source["source_intent"])
    seed_policy = freeze_seed_policy(
        baseline, experiment.images_per_value, preserved_policy=metadata.get("frozen_seed_policy")
    )
    evidence = evidence or CompileEvidence()
    optimizer_enabled = bool(
        (baseline.get("prompt_optimizer") or {}).get("enabled")
        or (section.get("prompt_optimizer") or {}).get("enabled")
    )
    shared_positive = shared_global_positive(baseline)
    arms = []
    targets: list[Any] = []
    for index, model in enumerate(models):
        policy = policy_resolver(model) if policy_resolver else evidence.policy_for(model)
        policy = arm_policy(policy, model, backend, targets)
        config, positive_mode, offered_positive = prepare_arm_envelope(
            baseline,
            model,
            policy,
            index=index,
            backend=backend,
            geometry=geometry,
            options=options,
            shared_positive=shared_positive,
        )
        arms.append(
            build_arm(
                index=index,
                model=model,
                policy=policy,
                intent=intent,
                source_sha=source_sha,
                config=config,
                positive_mode=positive_mode,
                offered_positive=offered_positive,
                shared_positive=shared_positive,
                evidence=evidence,
                optimizer_enabled=optimizer_enabled,
                seed_policy=seed_policy,
                geometry=geometry,
                backend=backend,
            )
        )
    study = {
        "contract": CONTRACT,
        "source_intent": source["source_intent"],
        "source_intent_sha256": source_sha,
        "source_intent_contract": source["source_intent"]["contract"],
        "shared_geometry": geometry,
        "global_positive": shared_positive,
        "arms": arms,
        "comparison_claim": COMPARISON_CLAIM,
        "causal_one_variable": False,
        "seed_interpretation": "requested seed held constant; latent/noise semantics may differ",
    }
    snapshot = {
        "schema_version": 2,
        "study_type": STUDY_TYPE,
        "model_comparison": study,
        "experiment_id": experiment.experiment_id,
        "display_name": experiment.name,
        "baseline_config": baseline,
        "prompt_text": source["rendered_positive_prompt"],
        "negative_prompt_text": source["rendered_negative_prompt"],
        "stage": "txt2img",
        "variable_under_test": "Model Comparison",
        "variant_values": models,
        "images_per_value": max(1, int(experiment.images_per_value or 1)),
        "seed_policy": seed_policy,
        "experiment_timestamp": datetime.utcnow().strftime("%Y%m%d-%H%M%S"),
        "prompt_source": source,
        "input_image_path": "",
    }
    from src.learning.sdxl_study_target import SNAPSHOT_WARNINGS_KEY, warning_records

    if warning_records(targets):  # N1b: Preview shows these; Queue records them as accepted
        snapshot[SNAPSHOT_WARNINGS_KEY] = warning_records(targets)
    frozen_arm(snapshot, models[0])
    verify_arms_admissible(snapshot)
    return snapshot


def verify_arms_admissible(snapshot: dict) -> None:
    """Materialize every arm through the exact Run boundary so one incompatible candidate fails the whole study.

    This builds the same immutable records Run will admit (no queue, backend, registry or filesystem access) and applies
    the exact profile's NJR validation, so a refusal surfaces at Preview and never partway through admission.
    """
    from types import SimpleNamespace

    for index, model in enumerate(snapshot["variant_values"]):
        try:
            materialize_njr(
                snapshot,
                SimpleNamespace(param_value=model, executed_config=None),
                metadata_factory=lambda config: {},
                output_dir="output",
                filename_template="{seed}",
            )
        except ValueError as exc:
            raise ValueError(_arm_failure(index, exc)) from exc


def _verify_global_positive(study: dict, arm: dict, config: dict, rendered: Any) -> str:
    """Validate one arm's frozen global-positive representation; return the executable positive it implies.

    Pure over frozen records: no adaptation is re-run and no mutable source is read. A study without the shared
    ``global_positive`` record is a pre-parity study and keeps its original meaning (the executor base is the rendered
    structured positive and no composition representation may exist). A study that carries it requires the matching
    block on every arm, so a missing field can never bypass a check.
    """
    from src.pipeline.global_prompt_policy import frozen_global_positive_policy
    from src.pipeline.resolution_layer import compose_global_positive

    shared = study.get("global_positive")
    block = arm.get("global_positive")
    contribution = arm.get("effective_global_positive_prompt")
    operations = (arm.get("prompt_adaptation") or {}).get("operations")
    composed_operations = sum(
        1
        for operation in (operations if isinstance(operations, list) else ())
        if isinstance(operation, dict) and operation.get("code") == _COMPOSED_OPERATION
    )
    mismatch = ValueError("Frozen global positive prompt ownership mismatch; rebuild preview")
    if shared is None:
        if block is not None or contribution is not None or composed_operations:
            raise mismatch
        return rendered.positive
    if (
        not isinstance(shared, dict)
        or set(shared) != {"contract", "enabled", "text"}
        or shared["contract"] != GLOBAL_POSITIVE_CONTRACT
        or not isinstance(shared["enabled"], bool)
        or not isinstance(shared["text"], str)
        or shared["text"] != shared["text"].strip()
    ):
        raise ValueError("Frozen global positive prompt contract is malformed; rebuild preview")
    if (
        not isinstance(block, dict)
        or set(block) != {"contract", "mode", "requested"}
        or block["contract"] != GLOBAL_POSITIVE_CONTRACT
        or block["mode"] not in GLOBAL_POSITIVE_MODES
        or not isinstance(block["requested"], bool)
        or not isinstance(contribution, str)
    ):
        raise ValueError("Frozen arm lacks global positive prompt evidence; rebuild preview")
    requested = _global_positive_requested(shared)
    terms, enabled = frozen_global_positive_policy(config)
    executor_terms = terms if enabled else ""
    mode = block["mode"]
    if block["requested"] is not requested:
        raise mismatch
    if mode == GLOBAL_POSITIVE_COMPOSED:
        manifest = arm.get("prompt_adaptation") or {}
        if (
            not requested
            or terms
            or enabled
            or not contribution
            or contribution != contribution.strip()
            or composed_operations != 1
            or manifest.get("changed") is not True
        ):
            raise mismatch
        return compose_global_positive(rendered, contribution).positive
    if mode == GLOBAL_POSITIVE_EXECUTOR:
        if not requested or executor_terms != shared["text"] or contribution or composed_operations:
            raise mismatch
    elif (
        requested
        or executor_terms
        or terms not in ("", shared["text"])
        or contribution
        or composed_operations
    ):
        raise mismatch
    return rendered.positive


def verify_arm(
    arm: dict[str, Any],
    *,
    index: int,
    model: str,
    study: dict[str, Any],
    seeds: dict[str, Any],
    source_sha: str,
    contract: str = CONTRACT,
    study_type_name: str = STUDY_TYPE,
    claim: str = COMPARISON_CLAIM,
) -> None:
    """Validate one sealed arm against its frozen policy, envelope, prompt and global-positive evidence.

    Pure over frozen records; no adaptation is re-run and no live asset or rule is read. ``source_sha`` is the digest
    of the source intent this particular arm must carry.
    """
    from src.image_backends.model_policy import (
        SDXL_RUN_EVIDENCE,
        ControlMode,
        Support,
        policy_for_model_profile_reference,
    )
    from src.learning.model_capabilities import policy_context
    from src.learning.model_policy_service import policy_from_context
    from src.pipeline.resolution_layer import pack_prompt_intent_from_dict, render_pack_intent

    sealed = {key: item for key, item in arm.items() if key != "arm_sha256"}
    if digest(sealed) != arm.get("arm_sha256"):
        raise ValueError("Frozen comparison arm integrity mismatch")
    if (
        arm.get("contract") != contract
        or arm.get("study_type") != study_type_name
        or arm.get("candidate_index") != index
        or arm.get("source_intent_sha256") != source_sha
        or arm.get("shared_geometry") != study.get("shared_geometry")
    ):
        raise ValueError("Frozen comparison source/geometry/identity mismatch")
    if arm.get("comparison_claim") != claim or arm.get("causal_one_variable") is not False:
        raise ValueError("Model Comparison must retain target-envelope interpretation")
    context = arm["model_policy_context"]
    checkpoint = arm.get("checkpoint_evidence") or {}
    if checkpoint:
        authority = checkpoint.get("authority")
        if authority == "exact_profile":
            if checkpoint.get("profile_ref") != context.get("profile_ref"):
                raise ValueError("Frozen checkpoint profile evidence mismatch; rebuild preview")
        elif authority == "asset_registry":
            sha = checkpoint.get("sha256", "")
            if (
                context.get("evidence") not in SDXL_RUN_EVIDENCE
                or not isinstance(sha, str)
                or len(sha) != 64
                or any(c not in "0123456789abcdef" for c in sha)
            ):
                raise ValueError("Frozen checkpoint identity evidence is invalid; rebuild preview")
        else:
            raise ValueError("Frozen checkpoint identity authority is unknown; rebuild preview")
    policy = policy_from_context(context)
    _require_candidate(policy)
    config = arm["effective_config"]
    section = config["txt2img"]
    options = arm["effective_backend_options"]
    if config.get("backend_options") != options:
        raise ValueError("Frozen backend options mismatch")
    if context.get("profile_ref"):
        canonical = policy_for_model_profile_reference(options)
        if canonical is None or policy_context(canonical, model, "txt2img") != context:
            raise ValueError("Frozen exact profile is unknown or incompatible; rebuild preview")
    elif options["image"].get("model_profile") is not None:
        raise ValueError("Unexpected frozen model profile")
    require_envelope(policy, config, options["image"]["backend_id"], study["shared_geometry"])
    for container in (config, section):
        if container.get("model") != model:
            raise ValueError("Frozen model identity mismatch")
    if arm["selected_model"] != context["selected_model"] or context[
        "selected_model"
    ] != os.path.basename(model.replace("\\", "/")):
        raise ValueError("Frozen candidate identity mismatch")
    if {key: section[key] for key in ("width", "height")} != study["shared_geometry"]:
        raise ValueError("Frozen shared geometry mismatch")
    if (
        section.get("seed") != seeds.get("requested_base_seed")
        or (float(section.get("subseed_strength", 0.0) or 0.0) != seeds.get("subseed_strength"))
        or (
            float(seeds.get("subseed_strength", 0.0) or 0.0) > 0
            and section.get("subseed") != seeds.get("requested_subseed")
        )
    ):
        raise ValueError("Frozen arm differs from shared seed request")
    for name, key in (
        ("sampler", "sampler_name"),
        ("scheduler", "scheduler"),
        ("steps", "steps"),
        ("cfg_scale", "cfg_scale"),
        ("vae", "vae"),
    ):
        control = policy.control(name, "txt2img")
        if control.mode is ControlMode.FIXED and section.get(key) != control.value:
            raise ValueError("Frozen effective settings differ from canonical fixed policy")
    effective_intent = pack_prompt_intent_from_dict(arm["effective_intent"])
    adapted_rendered = render_pack_intent(effective_intent)
    rendered = render_pack_intent(replace(effective_intent, apply_global_negative=False))
    if (
        arm.get("executor_global_prompt_policy") != executor_global_prompt_policy(config)
        or arm.get("prompt_semantics") != "executor_base_before_globals_and_optimizer"
        or arm.get("adapted_positive_prompt") != adapted_rendered.positive
        or arm.get("adapted_negative_prompt") != adapted_rendered.negative
    ):
        raise ValueError("Frozen adapted/base/global prompt evidence mismatch")
    if policy.feature("negative_prompt").support is Support.UNSUPPORTED and (
        config["pipeline"]["apply_global_negative_txt2img"]
        or config["pipeline"]["apply_global_positive_txt2img"]
    ):
        raise ValueError("Frozen target cannot execute standard global prompt semantics")
    if policy.feature("negative_prompt").support is Support.UNSUPPORTED and rendered.negative:
        raise ValueError("Frozen target cannot execute a negative channel")
    if policy.feature("embeddings").support is Support.UNSUPPORTED and (
        rendered.positive_embeddings or rendered.negative_embeddings
    ):
        raise ValueError("Frozen target cannot execute embeddings")
    declarations = [{"name": name, "weight": weight} for name, weight in rendered.lora_tags]
    if section.get("lora_strengths") != declarations:
        raise ValueError("Frozen LoRA declarations differ from execution")
    executable_positive = _verify_global_positive(study, arm, config, rendered)
    for key, actual in (
        ("executor_base_positive_prompt", executable_positive),
        ("executor_base_negative_prompt", rendered.negative),
        (
            "effective_positive_embeddings",
            [list(item) for item in rendered.positive_embeddings],
        ),
        (
            "effective_negative_embeddings",
            [list(item) for item in rendered.negative_embeddings],
        ),
        ("effective_lora_tags", [list(item) for item in rendered.lora_tags]),
    ):
        if arm.get(key) != actual:
            raise ValueError("Frozen prompt/provenance mismatch")
    for container in (config, section):
        if (
            container.get("prompt") != executable_positive
            or container.get("negative_prompt") != rendered.negative
        ):
            raise ValueError("Frozen executable prompt mismatch")
    manifest = arm.get("prompt_adaptation") or {}
    if (
        manifest.get("contract") != "prompt_adaptation/1"
        or manifest.get("complete") is not True
        or manifest.get("adaptable") is not True
        or manifest.get("mode") != "compile"
    ):
        raise ValueError("Frozen prompt-adaptation manifest is missing or incomplete")
    if any(
        manifest.get(key) != context.get(key)
        for key in ("policy_id", "family", "evidence", "profile_ref")
    ):
        raise ValueError("Frozen adaptation target mismatch")
    expected_counts = {
        "positive_embeddings": len(rendered.positive_embeddings),
        "negative_embeddings": len(rendered.negative_embeddings),
        "loras": sum(lora.kind != "style" for lora in effective_intent.loras),
        "style_lora": sum(lora.kind == "style" for lora in effective_intent.loras),
        "negative_present": bool(
            adapted_rendered.negative.strip()
            and (
                effective_intent.pack_negative
                or effective_intent.global_negative_applied
                or effective_intent.negative_phrases
                or effective_intent.safety_negative
            )
        ),
    }
    if manifest.get("counts") != expected_counts:
        raise ValueError("Frozen adaptation counts differ from effective intent")


def frozen_arm(snapshot: dict, value: Any) -> dict:
    """Validate every frozen arm before returning one; never look up live assets/rules."""
    from src.pipeline.resolution_layer import pack_prompt_intent_from_dict

    study = snapshot.get("model_comparison") or {}
    if (
        snapshot.get("study_type") != STUDY_TYPE
        or snapshot.get("stage") != "txt2img"
        or study.get("contract") != CONTRACT
    ):
        raise ValueError("Invalid frozen Model Comparison contract; rebuild preview")
    if (
        study.get("comparison_claim") != COMPARISON_CLAIM
        or study.get("causal_one_variable") is not False
    ):
        raise ValueError("Model Comparison must retain target-envelope interpretation")
    models = candidate_models(snapshot.get("variant_values"))
    if value not in models or len(study.get("arms", [])) != len(models):
        raise ValueError("Variant is outside the frozen Model Comparison arms")
    source_sha = digest(study.get("source_intent"))
    if source_sha != study.get("source_intent_sha256"):
        raise ValueError("Frozen source-intent digest mismatch")
    pack_prompt_intent_from_dict(study["source_intent"])
    seeds = snapshot.get("seed_policy") or {}
    if seeds.get("requested_sample_count") != snapshot.get("images_per_value"):
        raise ValueError("Frozen sample count differs from seed request")
    for index, arm in enumerate(study["arms"]):
        verify_arm(
            arm, index=index, model=models[index], study=study, seeds=seeds, source_sha=source_sha
        )
    return copy.deepcopy(study["arms"][models.index(value)])


def arm_njr(
    snapshot: dict[str, Any],
    arm: dict[str, Any],
    variant: Any,
    *,
    metadata_factory: Any,
    output_dir: str,
    filename_template: str,
    variable: str,
    study: str,
    claim: str,
    metadata_extra: dict[str, Any] | None = None,
    arm_key: str = "model_comparison",
    job_id: str | None = None,
    variant_index: int | None = None,
    variant_total: int | None = None,
    mismatch_message: str = "Model Comparison NJR does not match frozen execution",
) -> Any:
    """One immutable Learning NJR from an already-verified frozen arm, with no adaptation."""
    from src.learning.experiment_freeze import apply_frozen_seed_policy
    from src.learning.learning_njr import assemble_txt2img_njr
    from src.pipeline.job_models_v2 import LearningJobContext

    config = copy.deepcopy(arm["effective_config"])
    apply_frozen_seed_policy(config, snapshot["seed_policy"])
    config.update(
        learning_experiment_id=snapshot["experiment_id"],
        learning_variant_value=variant.param_value,
        learning_variable=variable,
    )
    section = config["txt2img"]
    metadata = metadata_factory(config)
    metadata.update(
        study_type=study,
        comparison_claim=claim,
        causal_one_variable=False,
        prompt_adaptation=arm["prompt_adaptation"],
        source_intent_sha256=arm["source_intent_sha256"],
        shared_geometry=arm["shared_geometry"],
        **{arm_key: arm},
        **(metadata_extra or {}),
    )
    for key in (
        "subseed",
        "subseed_strength",
        "seed_resize_from_h",
        "seed_resize_from_w",
        "clip_skip",
    ):
        metadata[key] = section.get(key, 0)
    variant.executed_config = copy.deepcopy(config)
    index = arm["candidate_index"] if variant_index is None else variant_index
    context = LearningJobContext(
        experiment_id=snapshot["experiment_id"],
        experiment_name=snapshot["display_name"],
        variant_index=index,
        variable_under_test=variable,
        variant_value=variant.param_value,
    )
    record = assemble_txt2img_njr(
        job_id=job_id or f"learning_{snapshot['experiment_id']}_{uuid.uuid4().hex}",
        display_name=snapshot["display_name"],
        positive=arm["executor_base_positive_prompt"],
        negative=arm["executor_base_negative_prompt"],
        config=config,
        metadata=metadata,
        backend_options=arm["effective_backend_options"],
        images_per_prompt=snapshot["images_per_value"],
        output_dir=output_dir,
        filename_template=filename_template,
        variant_index=index,
        variant_total=len(snapshot["variant_values"]) if variant_total is None else variant_total,
        context=context,
        positive_embeddings=arm["effective_positive_embeddings"],
        negative_embeddings=arm["effective_negative_embeddings"],
        lora_tags=arm["effective_lora_tags"],
        mismatch_message=mismatch_message,
    )
    from src.learning.sdxl_study_target import accept_frozen_warnings

    return accept_frozen_warnings(record, snapshot)  # N1b: Queue on the Preview accepted them


def materialize_njr(
    snapshot: dict, variant: Any, *, metadata_factory, output_dir: str, filename_template: str
):
    """Materialize one Learning NJR from its preview blueprint, with no adaptation."""
    arm = frozen_arm(snapshot, variant.param_value)
    return arm_njr(
        snapshot,
        arm,
        variant,
        metadata_factory=metadata_factory,
        output_dir=output_dir,
        filename_template=filename_template,
        variable="Model Comparison",
        study=STUDY_TYPE,
        claim=COMPARISON_CLAIM,
    )


def rating_classification(
    snapshot: dict, value: Any, execution_metadata: dict | None = None
) -> dict:
    if snapshot.get("study_type") != STUDY_TYPE:
        return {"record_kind": "learning_experiment_rating"}
    arm = frozen_arm(snapshot, value)
    return {
        "record_kind": RECORD_KIND,
        "study_type": STUDY_TYPE,
        "comparison_claim": COMPARISON_CLAIM,
        "causal_one_variable": False,
        "model_comparison": arm,
        "prompt_adaptation": arm["prompt_adaptation"],
        "prompt_semantics": arm["prompt_semantics"],
        "runtime_prompt_readback": dict(
            (execution_metadata or {}).get("runtime_prompt_readback") or {}
        ),
    }


def runtime_prompt_readback(variant_payload: dict, metadata: dict) -> dict:
    """Retain executor truth only when supplied, including an empty negative channel."""
    readback = {}
    for key in ("final_prompt", "final_negative_prompt"):
        for source in (variant_payload, metadata):
            if key in source and isinstance(source[key], str):
                readback[key] = source[key]
                break
    return readback


def preview_summary(snapshot: dict, *, show_names: bool = False) -> str:
    """Readiness without prompts/local paths; asset names are explicitly opt-in."""
    study = snapshot["model_comparison"]
    size = study["shared_geometry"]
    rows = [
        "Target-envelope comparison: model-specific validated settings and prompt adaptation; requested seed held constant."
    ]
    shared = study.get("global_positive") or {}
    stored = bool(shared.get("text"))
    notices = {
        GLOBAL_POSITIVE_COMPOSED: "composed into the prompt",
        GLOBAL_POSITIVE_EXECUTOR: "applied at execution",
        GLOBAL_POSITIVE_NOT_REQUESTED: "disabled (not applied)",
    }
    for arm in study["arms"]:
        context = arm["model_policy_context"]
        profile = context.get("profile_ref")
        target = f"{profile['id']} v{profile['version']}" if profile else context["family"]
        name = arm["selected_model"].replace("\\", "/").rsplit("/", 1)[-1]
        label = (
            f"Arm {arm['candidate_index'] + 1}: {name}"
            if show_names
            else f"Arm {arm['candidate_index'] + 1}"
        )
        identity = arm.get("checkpoint_evidence", {})
        sources = list(
            dict.fromkeys(item["source"] for item in identity.get("family_evidence", []))
        )
        provenance = ", ".join(sources) or identity.get("authority", "frozen policy")
        # Pre-parity studies carry no global-positive record and keep their original summary; a study with no stored
        # terms has nothing to report.
        mode = (arm.get("global_positive") or {}).get("mode")
        notice = f" Global positive: {notices[mode]}." if stored and mode in notices else ""
        rows.append(
            f"{label}: {target}; ready ({provenance}); adaptation {'changes' if arm['prompt_adaptation']['changed'] else 'preserves'} source projection; shared {size['width']}x{size['height']} valid.{notice}"
        )
    return "\n".join(rows)
