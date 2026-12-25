"""Project guided Review eligibility through the existing model and operation contracts."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from src.image_backends.backend_capabilities import capabilities_for
from src.image_backends.image_backend_types import (
    COMFY_IMAGE_BACKEND_ID,
    FORGE_IMAGE_BACKEND_ID,
    normalize_image_backend_options,
)
from src.image_backends.model_policy import (
    FamilyLookup,
    ModelPolicy,
    RegistryFamilyLookup,
    policy_for_model_profile_reference,
    resolve_model_policy,
)
from src.image_backends.operation_compatibility import OperationRequest, assess_operation
from src.image_backends.sdxl_target import (
    OP_ADETAILER,
    OP_IMG2IMG,
    OP_MASKED_INPAINT,
    SdxlTarget,
    assess_sdxl_target,
)
from src.pipeline.adetailer_contract import split_detectors
from src.pipeline.face_pass_detector import installed_detectors
from src.pipeline.image_edit_inputs import KEY as FROZEN_EDIT_KEY
from src.pipeline.image_engine_choice import (
    is_sdxl_comfy_pass,
    names_image_engine,
    picture_work_engine,
)
from src.pipeline.reprocess_builder import ReprocessJobBuilder
from src.review.findings import (
    Action,
    Advisory,
    Category,
    Confirmation,
    Finding,
    FindingSource,
    Region,
)


@dataclass(frozen=True, slots=True)
class CorrectionTarget:
    model: str
    backend: str
    policy: ModelPolicy
    stages: tuple[str, ...]
    width: int | None
    height: int | None
    inherited_mask: bool
    #: Why no engine can run this stage on an existing picture of this model ("" when one can).
    engine_refusal: str = ""
    #: The SDXL face and hand pass that stays on ComfyUI because the picture was made there, whatever Settings say.
    own_engine_pass: bool = False


@dataclass(frozen=True, slots=True)
class ReviewResources:
    models: frozenset[str]
    detectors: tuple[str, ...]
    backend: str
    adetailer_available: bool = False


@dataclass(frozen=True, slots=True)
class GuidedReprocess:
    """Operator-authored stage and target for one existing Review batch Preview."""

    source: FindingSource
    action: Action
    category: Category
    region: Region | None
    model: str
    backend: str
    detector: str = ""
    resources: ReviewResources | None = None

    @property
    def stage(self) -> str:
        return "adetailer" if self.action in (Action.FACE, Action.HANDS) else "img2img"


def resolve_target(
    baseline: Mapping[str, Any],
    fallback: dict[str, Any],
    stage: str,
    *,
    family_lookup: FamilyLookup | None = None,
) -> CorrectionTarget:
    config = ReprocessJobBuilder._merge_nested_dicts(fallback, dict(baseline.get("config") or {}))
    stage_config = config.get(stage) or {}
    model = str(
        baseline.get("model")
        or config.get("model")
        or (stage_config.get("model") if stage == "img2img" else "")
        or config.get("txt2img", {}).get("model")
        or ""
    )
    options = normalize_image_backend_options(config.get("backend_options"), model_name=model)
    # where the compile will send it, or why it will refuse
    own = names_image_engine((baseline.get("config") or {}).get("backend_options"))
    backend, refusal = picture_work_engine(model, (stage,), options, recorded=own)
    own_pass = (
        backend == COMFY_IMAGE_BACKEND_ID and own and is_sdxl_comfy_pass(options, model, (stage,))
    )
    try:
        stages = capabilities_for(backend).stage_types
    except KeyError:
        stages = ()
    if own_pass:
        stages = (*stages, stage)
    lookup = family_lookup if family_lookup is not None else RegistryFamilyLookup()
    policy = policy_for_model_profile_reference(options) or resolve_model_policy(
        model, family_lookup=lookup
    )
    width, height = stage_config.get("width"), stage_config.get("height")
    inherited_mask = stage == "img2img" and any(
        settings.get(key)
        for settings in (config, stage_config, stage_config.get("extra") or {})
        if isinstance(settings, Mapping)
        for key in ("mask_image_path", "mask_path", FROZEN_EDIT_KEY)
    )
    return CorrectionTarget(
        model,
        backend,
        policy,
        stages,
        width if type(width) is int else None,
        height if type(height) is int else None,
        inherited_mask,
        refusal.explain() if refusal is not None else "",
        own_pass,
    )


def adetailer_available(catalog: Mapping[str, Any]) -> bool:
    """The existing scripts endpoint can list names or structured script rows."""

    scripts = catalog.get("img2img")
    if not isinstance(scripts, list):
        return False
    return any(
        isinstance(name, str)
        and name.strip().casefold() in {"adetailer", "adetailer neo", "adetailer-neo"}
        for item in scripts
        for name in (item.get("name") if isinstance(item, Mapping) else item,)
    )


def resources_for(target: CorrectionTarget, resources: ReviewResources) -> ReviewResources:
    """``resources`` as this target sees them: a pass on the picture's own engine is judged on that engine."""

    return replace(resources, backend=target.backend) if target.own_engine_pass else resources


def detectors_for(action: Action, resources: ReviewResources) -> tuple[str, ...]:
    """The usable face or hand detectors: ComfyUI's own files for a pass there, else the connected WebUI's list.

    When ComfyUI has none for this pass, the compile sends the pass to Forge, so Forge's list is the one that counts.
    """

    if own := _comfy_detectors(action, resources.backend):
        return own
    usable = [
        name
        for name in resources.detectors
        if resources.backend not in {FORGE_IMAGE_BACKEND_ID, COMFY_IMAGE_BACKEND_ID}
        or not name.casefold().startswith("mediapipe")
    ]
    return _of_kind(action, usable)


def _of_kind(action: Action, names: Iterable[str]) -> tuple[str, ...]:
    faces, hands = split_detectors(names)
    return tuple(faces if action is Action.FACE else hands if action is Action.HANDS else ())


def _comfy_detectors(action: Action, backend: str) -> tuple[str, ...]:
    """The detectors ComfyUI itself has for this pass, read from disk; none for a pass on another engine."""

    return _of_kind(action, installed_detectors()) if backend == COMFY_IMAGE_BACKEND_ID else ()


def _pass_refusal(action: Action, resources: ReviewResources) -> str:
    """Why no detector can serve this face or hand pass now ("" when one can); it names the engine that is missing."""

    if _comfy_detectors(action, resources.backend):
        return ""
    if resources.backend == COMFY_IMAGE_BACKEND_ID:
        where = "ComfyUI has no detector file for this pass, so it needs Forge."
    elif resources.backend == FORGE_IMAGE_BACKEND_ID:
        where = "This pass runs on Forge."
    else:
        where = "This pass runs on the connected backend."
    if not resources.adetailer_available:
        return f"{where} Check ADetailer availability with it connected before choosing a pass."
    if not detectors_for(action, resources):
        return f"{where} Its list contains no detector for this pass."
    return ""


_VERDICT_OPERATIONS = {
    Action.MASK: (OP_MASKED_INPAINT, "masked Review edits"),
    Action.FACE: (OP_ADETAILER, "guided ADetailer"),
    Action.HANDS: (OP_ADETAILER, "guided ADetailer"),
    Action.REPROCESS: (OP_IMG2IMG, "guided img2img"),
}


def target_verdict(action: Action, target: CorrectionTarget) -> SdxlTarget:
    """The N1b SDXL verdict for one guided action's recorded target (warnings travel with the Preview)."""
    from src.history.observed_execution import observed_runs_lookup

    operation, feature = _VERDICT_OPERATIONS.get(action, (OP_IMG2IMG, "guided img2img"))
    return assess_sdxl_target(
        target.policy, model=target.model, operation=operation, backend_id=target.backend,
        feature=feature, observed=observed_runs_lookup(),
    )  # fmt: skip


#: Phone Rework actions that run an ADetailer pass, or img2img, on the existing picture.
_ADETAILER_ACTIONS = ("fix_face", "fix_hands", "fix_both")
_PLAIN_IMG2IMG_ACTION = "prompt_tweak"
_MASKED_IMG2IMG_ACTION = "aspect_ratio"  # outpainting: the canvas extension is a masked img2img


def unavailable_rework(
    baseline: Mapping[str, Any], *, family_lookup: FamilyLookup | None = None
) -> tuple[str, tuple[str, ...]]:
    """The model family and the phone Rework actions the compile would refuse for this picture's own model.

    ``("", ())`` when the picture records no model. "Another model" is judged by the checkpoint chosen, not here.
    """

    if not str(baseline.get("model") or "").strip():
        return "", ()
    target = resolve_target(baseline, {}, "adetailer", family_lookup=family_lookup)
    refused: tuple[str, ...] = ()
    if target.engine_refusal or not target_verdict(Action.FACE, target).allowed:
        refused += _ADETAILER_ACTIONS
    target = resolve_target(baseline, {}, "img2img", family_lookup=family_lookup)
    for masked, action in ((True, _MASKED_IMG2IMG_ACTION), (False, _PLAIN_IMG2IMG_ACTION)):
        request = OperationRequest(("img2img",), target.backend, input_image_count=1, masked=masked)
        if target.engine_refusal or not assess_operation(target.policy, request).ready:
            refused += (action,)
    return str(target.policy.family or "other"), refused


def target_refusal(
    action: Action,
    target: CorrectionTarget,
    resources: ReviewResources,
    *,
    source_size: tuple[int, int] | None = None,
) -> str:
    """Use supplied resource and registry evidence without probing or changing a backend."""

    if target.engine_refusal:
        return target.engine_refusal
    resources = resources_for(target, resources)
    stage = "adetailer" if action in (Action.FACE, Action.HANDS) else "img2img"
    size = (source_size or (None, None)) if action is Action.MASK else (target.width, target.height)
    assessment = assess_operation(
        target.policy,
        OperationRequest(
            (stage,), target.backend, *size, input_image_count=1, masked=action is Action.MASK
        ),
    )
    if not assessment.ready:
        return assessment.explain()
    if target.backend != resources.backend or stage not in target.stages:
        return "The recorded target backend is unavailable for this stage."
    if not target.model or target.model not in resources.models:
        return "The target checkpoint is unavailable in the current model inventory."
    if action is Action.MASK and target.backend != FORGE_IMAGE_BACKEND_ID:
        return "Masked Review edits require Forge; select the Forge backend."
    verdict = target_verdict(action, target)
    if (
        not verdict.allowed
    ):  # N1b: only a positively identified other family refuses; unclassified warns
        return verdict.block
    if action in (Action.FACE, Action.HANDS):
        if problem := _pass_refusal(action, resources):
            return problem
    if action is Action.REPROCESS and target.inherited_mask:
        return "The source settings include a mask. Use Edit Mask to approve a new mask."
    return ""


def recommend(
    finding: Finding,
    targets: Mapping[str, CorrectionTarget],
    resources: ReviewResources,
) -> tuple[Advisory, ...]:
    if finding.confirmation is not Confirmation.CONFIRMED:
        return (
            Advisory(
                Action.INSPECT, False, "Confirm a visible issue before opening a correction draft."
            ),
        )
    actions: list[Action] = [Action.MASK] if finding.region is not None else []
    if finding.category is Category.FACE:
        actions.append(Action.FACE)
    elif finding.category is Category.HANDS:
        actions.append(Action.HANDS)
    else:
        actions.append(Action.REPROCESS)
    result = []
    for action in actions:
        stage = "adetailer" if action in (Action.FACE, Action.HANDS) else "img2img"
        reason = target_refusal(
            action, targets[stage], resources, source_size=finding.source.identity.size
        )
        if not reason:
            reason = {
                Action.MASK: "Paint or refine the approved mask in Edit Mask.",
                Action.FACE: "The detector may affect any face. Use a mask for one region.",
                Action.HANDS: "The detector may affect any hand. Use a mask for one region.",
                Action.REPROCESS: "Img2img reprocesses the whole image.",
            }[action]
            warning = target_verdict(action, targets[stage]).warning
            if (
                warning is not None
            ):  # N1b: available, with the warning Preview shows and Queue records
                reason = f"Warning: {warning.title} {reason}"
            result.append(Advisory(action, True, reason))
        else:
            result.append(Advisory(action, False, reason))
    if not any(option.eligible for option in result):
        result.append(Advisory(Action.INSPECT, False, "Manual inspection remains available."))
    return tuple(result)
