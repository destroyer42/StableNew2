"""Pure browser projection; registry evidence and ModelPolicy remain authoritative."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, EvidenceConfidence
from src.assets.registry import AssetKind, AssetRegistrySnapshot
from src.controller.content_visibility_resolver import ContentVisibilityResolver
from src.image_backends.comfy_qwen_image_lora import is_step_lora
from src.image_backends.forge_klein_lora import (
    KLEIN_4B_RULE,
    KleinLoraDecision,
    LoraFitRule,
    classify_lora_fit,
    unavailable_decision,
)
from src.image_backends.lora_labels import FROM_FILE, label_for_another, label_of
from src.image_backends.model_policy import EVIDENCE_REGISTRY, ModelPolicy
from src.image_backends.model_policy_lora import assess_lora_selection, lora_off_sentence
from src.utils.lora_scanner import LoRAResource
from src.utils.picker_order import in_picker_order

PAGE_SIZE = 4
_KNOWN_FAMILIES = frozenset({"sd1", "sd2", "sdxl", "sd3", "flux", "qwen_image", "z_image"})


def target_profile(snapshot: AssetRegistrySnapshot, model_name: str) -> CompatibilityProfile | None:
    """Read only the worker-returned snapshot; ambiguous target aliases stay unknown."""
    key = model_name.replace("\\", "/").rsplit("/", 1)[-1].split(" [", 1)[0].casefold()
    matches = [
        record
        for record in snapshot.records_for(AssetKind.CHECKPOINT)
        if any(
            key in {location.display_name.casefold(), location.path.name.casefold()}
            for location in record.locations
            if location.kind is AssetKind.CHECKPOINT
        )
    ]
    return matches[0].compatibility if len(matches) == 1 else None


def visible_resource(resource: LoRAResource, mode: str) -> bool:
    if is_step_lora(resource.name):
        return False  # StableNew adds it by itself with the 8-step choice; it is never the owner's to pick
    subject = dict(resource.visibility)
    subject.update(name=resource.name, keywords=resource.keywords, description=resource.description)
    # Failed metadata reads cannot establish a safe projection of the remaining strings or preview.
    return not (mode == "sfw" and resource.errors) and ContentVisibilityResolver(mode).is_visible(
        subject
    )


def browser_page(
    resources: dict[str, LoRAResource], mode: str, query: str, page: int
) -> tuple[list[LoRAResource], int, int]:
    matches = [
        value
        for name, value in in_picker_order(resources.items(), key=lambda item: item[0])
        if visible_resource(value, mode) and query.casefold() in name.casefold()
    ]
    pages = max(1, (len(matches) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(page, 0), pages - 1)
    return matches[page * PAGE_SIZE : (page + 1) * PAGE_SIZE], page, pages


@dataclass(frozen=True)
class ResourceLoraResolver:
    """The scanned files as a LoRA resolver that answers each model's own question (``for_rule``)."""

    resources: Mapping[str, LoRAResource]
    rule: LoraFitRule = KLEIN_4B_RULE

    def for_rule(self, rule: LoraFitRule) -> ResourceLoraResolver:
        return ResourceLoraResolver(self.resources, rule)

    def __call__(self, name: str) -> KleinLoraDecision:
        resource = self.resources.get(name)
        if resource is None or resource.record is None:
            return unavailable_decision(name, "its local metadata could not be read")
        return classify_lora_fit(self.rule, name, resource.record)


#: Why a menu leaves a LoRA out: it names another model, it does not clearly say, or the model takes none.
UNFIT_OTHER_MODEL = "other_model"
UNFIT_UNKNOWN = "unknown"
UNFIT_LORAS_OFF = "loras_off"


@dataclass(frozen=True)
class AdapterProjection:
    family: str = "Unknown / unverified family"
    compatibility: str = "Unknown / unverified compatibility"
    source: str = "No model-family evidence"
    #: Why the model's LoRA menu leaves this file out (an ``UNFIT_*`` value), or "" when it is listed.
    unfit: str = ""
    #: The sentence a refusal would use, for a file an exact model does not take.
    reason: str = ""


def project_adapter(
    resource: LoRAResource,
    policy: ModelPolicy | None,
    target: CompatibilityProfile | None = None,
) -> AdapterProjection:
    record = resource.record
    profile = record.compatibility if record is not None else None
    evidence = (
        tuple(
            item
            for item in profile.evidence
            if item.confidence is not EvidenceConfidence.FILENAME_HINT
        )
        if profile
        else ()
    )
    family = (
        profile.family.value
        if profile and profile.family and evidence
        else "Unknown / unverified family"
    )
    sources = ", ".join(sorted({item.source for item in evidence})) or "No model-family evidence"
    status = "Unknown / unverified compatibility"
    unfit = reason = ""
    other = None
    if policy is not None:
        assessment = assess_lora_selection(
            policy, [(resource.name, 0.8)], ResourceLoraResolver({resource.name: resource})
        )
        if assessment.exact:
            exact_status = assessment.statuses.get(resource.name)
            if not assessment.supported:
                unfit, reason = UNFIT_LORAS_OFF, assessment.blocking
            elif exact_status != "compatible":
                unfit = UNFIT_OTHER_MODEL if exact_status == "incompatible" else UNFIT_UNKNOWN
                reason = assessment.annotations.get(resource.name, "")
            if exact_status == "compatible":
                status = (
                    "Possibly compatible — explicit profile metadata; pair not physically qualified"
                )
                sources = assessment.sources.get(resource.name) or "Pinned for this model"
            elif exact_status == "incompatible" or (not assessment.supported):
                status = "Incompatible with target policy"
            elif exact_status == "conflicting":
                status = "Unknown / conflicting metadata"
        elif (
            profile
            and profile.status is CompatibilityStatus.RESOLVED
            and evidence
            and policy.evidence == EVIDENCE_REGISTRY
            and target is not None
            and target.status is CompatibilityStatus.RESOLVED
            and any(
                item.confidence is not EvidenceConfidence.FILENAME_HINT for item in target.evidence
            )
        ):
            if family == policy.family:
                status = "Possibly compatible — family evidence only; pair not physically qualified"
            elif family in _KNOWN_FAMILIES and policy.family in _KNOWN_FAMILIES:
                status, unfit = "Incompatible family evidence", UNFIT_OTHER_MODEL
        elif policy.family in _KNOWN_FAMILIES:
            # Labels the registry has no family for: a Klein or Wan LoRA is not an SDXL one.
            other = label_for_another(record, policy.family)
            if other is not None and other.family is not None:
                status, unfit = "Incompatible family evidence", UNFIT_OTHER_MODEL
                family = other.family.name
                sources = "embedded_metadata" if other.source == FROM_FILE else "sidecar_metadata"
    if profile and profile.status is CompatibilityStatus.CONFLICTING:
        family, status = "Conflicting model-family evidence", "Unknown / conflicting metadata"
    if resource.errors:
        status = "Unknown / unavailable metadata"
    elif other is None and not evidence and profile and profile.evidence:
        # Filename hints remain observable in the registry; they cannot decide a pairing here.
        status = "Unknown / unverified compatibility (filename hint only)"
    return AdapterProjection(family, status, sources, unfit, reason)


def unlabelled_loras(resources: Iterable[LoRAResource]) -> list[str]:
    """The names a menu lists under "No label yet": readable files that name no model."""

    return [
        item.name
        for item in resources
        if item.record is not None and label_of(item.record, item.path).missing
    ]


def menu_loras(
    resources: Iterable[LoRAResource],
    policy: ModelPolicy | None,
    target: CompatibilityProfile | None = None,
) -> tuple[list[str], str]:
    """The names a model's LoRA menu lists, and one line on what it leaves out and why ("" when nothing is)."""

    names: list[str] = []
    counts = {UNFIT_OTHER_MODEL: 0, UNFIT_UNKNOWN: 0, UNFIT_LORAS_OFF: 0}
    for resource in resources:
        unfit = project_adapter(resource, policy, target).unfit
        if unfit:
            counts[unfit] += 1
        else:
            names.append(resource.name)
    total = sum(counts.values())
    if policy is None or not total:
        return names, ""
    if counts[UNFIT_LORAS_OFF]:
        return names, f"{total} hidden. {lora_off_sentence(policy)}"
    parts = []
    if counts[UNFIT_OTHER_MODEL]:
        parts.append(f"{counts[UNFIT_OTHER_MODEL]} made for another model")
    if counts[UNFIT_UNKNOWN]:
        parts.append(f"{counts[UNFIT_UNKNOWN]} not clearly labelled for this one")
    return names, (
        f"{total} hidden because they are not known to fit {policy.display_name}: "
        + ", ".join(parts)
        + ". Browse shows each one and why."
    )
