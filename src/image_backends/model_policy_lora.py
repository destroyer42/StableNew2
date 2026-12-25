"""One LoRA-selection assessment against a model policy (PR-IMG-130B; extracted from the PR-IMG-130A projection).

The Base Generation projection and the Prompt-tab compatibility analysis ask the same question of the same existing
admission path: which of these selected LoRAs does the model's policy admit? The decision itself is never made here. It
is ``evaluate_klein_loras`` (the PR-IMG-117 exact-evidence admission that the backend also runs), reached through the
policy's reference to that compatibility policy. Pure over an injected resolver; no scanning, hashing or network. A
selection is never removed or rewritten.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from src.image_backends.comfy_ideogram46_lora import IDEOGRAM46_RULE
from src.image_backends.comfy_qwen_image_lora import QWEN_IMAGE_20B_RULE, QWEN_IMAGE_21_RULE
from src.image_backends.comfy_zimage_profile import zimage_comfy_profile_for_reference
from src.image_backends.forge_klein_lora import (
    FLUX1_RULE,
    KLEIN_4B_RULE,
    ZIMAGE_TURBO_RULE,
    KleinLoraDecision,
    LoraFitRule,
    LoraResolver,
    LoraTag,
    evaluate_klein_loras,
    lora_fit_problems,
    resolver_for_rule,
    unavailable_decision,
)
from src.image_backends.forge_zimage_lora import (
    spell_zimage_lora_name,
    zimage_lora_decisions,
    zimage_lora_problems,
)
from src.image_backends.forge_zimage_profile import ZImageProfile, zimage_profile_for_reference
from src.image_backends.ideogram4_lora import IDEOGRAM4_RULE
from src.image_backends.model_policy import (
    LORA_POLICY_FLUX1_NAMED,
    LORA_POLICY_IDEOGRAM4_NAMED,
    LORA_POLICY_IDEOGRAM46_NAMED,
    LORA_POLICY_KLEIN_4B_EXPLICIT,
    LORA_POLICY_QWEN_20B_NAMED,
    LORA_POLICY_QWEN_21_NAMED,
    LORA_POLICY_ZIMAGE_NAMED,
    LORA_POLICY_ZIMAGE_PINNED,
    ModelPolicy,
)


@dataclass(frozen=True, slots=True)
class LoraAssessment:
    #: LoRAs counted against the policy (selected slot LoRAs plus an applied style LoRA, as the caller supplied them).
    count: int
    #: The policy's upper bound (``None`` when unbounded or unknown).
    limit: int | None
    #: ``True`` when the policy states LoRA support (a bounded or unbounded SUPPORTED feature).
    supported: bool
    #: ``True`` when an exact compatibility policy decided (annotations/problems are authoritative evidence).
    exact: bool
    over_limit: bool = False
    not_verified: int = 0
    #: Per selected LoRA name: the admission annotation shown next to it.
    annotations: dict[str, str] = field(default_factory=dict)
    #: The admission problems exactly as the backend would report them (may name assets; for the GUI helper only).
    problems: tuple[str, ...] = ()
    #: The operator-facing blocking sentence for the Base Generation helper ("" when the selection is runnable).
    blocking: str = ""
    #: Per selected LoRA name: the stable machine-readable PR-IMG-117 decision status ("compatible", "unverified",
    #: "incompatible", "conflicting"), straight from the existing evaluator. Only "incompatible" is a definitive
    #: negative; "unverified" (absent/stale/generic evidence) and "conflicting" are never a basis to delete a LoRA.
    statuses: dict[str, str] = field(default_factory=dict)
    #: Per selected LoRA name: the metadata field that admitted it ("" when a pin or nothing did).
    sources: dict[str, str] = field(default_factory=dict)
    #: LoRAs the registry could not tie to one file, so nothing was read about their model.
    not_located: frozenset[str] = frozenset()

    @property
    def blocked(self) -> bool:
        return bool(self.blocking)


#: The policies decided by a LoRA's own metadata, and the shared rule each one asks.
_METADATA_RULES = {
    LORA_POLICY_KLEIN_4B_EXPLICIT: KLEIN_4B_RULE,
    LORA_POLICY_FLUX1_NAMED: FLUX1_RULE,
    LORA_POLICY_QWEN_20B_NAMED: QWEN_IMAGE_20B_RULE,
    LORA_POLICY_QWEN_21_NAMED: QWEN_IMAGE_21_RULE,
    LORA_POLICY_IDEOGRAM4_NAMED: IDEOGRAM4_RULE,
    LORA_POLICY_IDEOGRAM46_NAMED: IDEOGRAM46_RULE,
}


#: Why a model that could take LoRAs in principle has them off in StableNew today, by the start of its profile id.
_OFF_REASONS = (
    (
        "ideogram_46_",
        "this older version of the Ideogram 4.6 profile has no step that loads a LoRA; a new job has one",
    ),
    (
        "ideogram4_",
        "this older version of the Ideogram 4 profile has no step that loads a LoRA; a new job has one",
    ),
    (
        "qwen_image_",
        "this older version of the workflow has no step that loads a LoRA; a new job has one",
    ),
)


def lora_off_sentence(policy: ModelPolicy) -> str:
    """One plain sentence: this model takes no LoRAs here, and why when the reason is known."""

    profile_id = str((policy.profile_ref or {}).get("id") or "")
    reason = next((text for prefix, text in _OFF_REASONS if profile_id.startswith(prefix)), "")
    return f"{policy.display_name} does not support LoRAs" + (f": {reason}." if reason else ".")


def _not_located(decisions: Sequence[KleinLoraDecision]) -> frozenset[str]:
    return frozenset(item.name for item in decisions if not item.runnable and not item.sha256)


def assess_lora_selection(
    policy: ModelPolicy, selected: Sequence[tuple[str, float]], resolver: LoraResolver | None
) -> LoraAssessment:
    lora = policy.feature("lora")
    count = len(selected)
    rule = _METADATA_RULES.get(lora.compatibility_policy or "")
    if rule is not None and lora.supported:
        limit = int(lora.limit or 0)
        if not selected:
            return LoraAssessment(0, limit, True, True)
        prompt = " ".join(f"<lora:{name}:{weight:g}>" for name, weight in selected)
        problems, decisions, tags = evaluate_klein_loras(
            max_loras=limit, prompt=prompt, resolver=resolver, rule=rule
        )
        by_name = {decision.name: decision for decision in decisions}
        annotations: dict[str, str] = {}
        statuses: dict[str, str] = {}
        for name, _weight in selected:
            decision = by_name.get(name)
            if decision is None:
                continue
            statuses[name] = decision.status.value
            annotations[name] = (
                f"verified for {rule.label}"
                if decision.runnable
                else f"not verified for {rule.label} ({decision.status.value}): {decision.reason}"
            )
        return LoraAssessment(
            count=count,
            limit=limit,
            supported=True,
            exact=True,
            over_limit=len(tags) > limit,
            not_verified=sum(1 for decision in decisions if not decision.runnable),
            annotations=annotations,
            statuses=statuses,
            sources={item.name: item.evidence_source for item in decisions},
            not_located=_not_located(decisions),
            problems=tuple(problems),
            blocking=(
                "This LoRA selection would be rejected before generation: " + "; ".join(problems)
                if problems
                else ""
            ),
        )
    if lora.compatibility_policy == LORA_POLICY_ZIMAGE_NAMED and lora.supported:
        return _assess_zimage_named(policy, selected, resolver)
    if lora.compatibility_policy == LORA_POLICY_ZIMAGE_PINNED and lora.supported:
        return _assess_zimage_pinned(policy, selected)
    if selected and not lora.supported and policy.qualified:
        return LoraAssessment(
            count=count,
            limit=0,
            supported=False,
            exact=True,
            over_limit=True,
            blocking=lora_off_sentence(policy),
        )
    return LoraAssessment(count, lora.limit, lora.supported, False)


def _spelled_tags(
    profile: ZImageProfile, selected: Sequence[tuple[str, float]]
) -> tuple[tuple[LoraTag, ...], dict[str, str]]:
    """The selection with the exact LoRA names the compiler writes, and each of those names as it was given."""

    tags = tuple(
        LoraTag(spell_zimage_lora_name(profile, str(name)), float(weight))
        for name, weight in selected
    )
    return tags, {tag.name: str(name) for tag, (name, _weight) in zip(tags, selected, strict=True)}


def _assess_zimage_pinned(
    policy: ModelPolicy, selected: Sequence[tuple[str, float]]
) -> LoraAssessment:
    """The profile's own pins decide by name; the served bytes are verified at dispatch. No registry evidence."""

    on_comfy = zimage_comfy_profile_for_reference(policy.profile_ref)
    profile = (
        on_comfy.forge if on_comfy is not None else zimage_profile_for_reference(policy.profile_ref)
    )
    assert (
        profile is not None
    )  # only a published Z-Image profile policy carries this compatibility policy
    pinned = {asset.logical_name for asset in profile.loras}
    tags, given = _spelled_tags(profile, selected)
    problems = zimage_lora_problems(profile, tags)
    unpinned = [tag.name for tag in tags if tag.name not in pinned]
    return LoraAssessment(
        count=len(tags),
        limit=profile.max_loras,
        supported=True,
        exact=True,
        over_limit=len(tags) > profile.max_loras,
        not_verified=len(unpinned),
        annotations={
            given[tag.name]: "not a pinned Z-Image LoRA"
            if tag.name in unpinned
            else "pinned for this Z-Image profile"
            for tag in tags
        },
        # A name outside the pins can never run on this profile: the same definitive negative as "incompatible".
        statuses={
            given[tag.name]: "incompatible" if tag.name in unpinned else "compatible"
            for tag in tags
        },
        problems=tuple(problems),
        blocking="This LoRA selection would be rejected before generation: " + "; ".join(problems)
        if problems
        else "",
    )


def _assess_zimage_named(
    policy: ModelPolicy, selected: Sequence[tuple[str, float]], resolver: LoraResolver | None
) -> LoraAssessment:
    """The two pinned files by name; any other LoRA by what its own metadata says (the rule every model shares)."""

    profile = zimage_profile_for_reference(policy.profile_ref)
    assert (
        profile is not None
    )  # only a published Z-Image profile policy carries this compatibility policy
    tags, given = _spelled_tags(profile, selected)
    decisions = zimage_lora_decisions(profile, tags, resolver)
    problems = zimage_lora_problems(profile, tags) + lora_fit_problems(decisions, ZIMAGE_TURBO_RULE)
    label = ZIMAGE_TURBO_RULE.label
    return LoraAssessment(
        count=len(tags),
        limit=profile.max_loras,
        supported=True,
        exact=True,
        over_limit=len(tags) > profile.max_loras,
        not_verified=sum(1 for decision in decisions if not decision.runnable),
        annotations={
            given[decision.name]: f"verified for {label}"
            if decision.runnable
            else f"not verified for {label} ({decision.status.value}): {decision.reason}"
            for decision in decisions
        },
        statuses={given[decision.name]: decision.status.value for decision in decisions},
        sources={given[item.name]: item.evidence_source for item in decisions},
        not_located=_not_located(decisions),
        problems=tuple(problems),
        blocking="This LoRA selection would be rejected before generation: " + "; ".join(problems)
        if problems
        else "",
    )


class LoraEvidenceContext:
    """One bounded, read-only LoRA evidence context (PR-PROMPT-140): each name is resolved at most once.

    Wraps the existing resolver (the cache-only ``RegistryLoraResolver`` in production) so a build with many Matrix
    variants and LoRAs consults the persisted registry snapshot once per distinct name and never refreshes, scans or
    hashes. ``lookups`` counts underlying resolver calls (an observable bound for tests and diagnostics).
    """

    def __init__(self, resolver: LoraResolver | None) -> None:
        self._resolver = resolver
        self._decisions: dict[str, KleinLoraDecision] = {}
        self._by_rule: dict[str, LoraEvidenceContext] = {}
        self.lookups = 0

    def for_rule(self, rule: LoraFitRule) -> LoraEvidenceContext:
        """The context that answers for another model, kept so each name is still resolved once per model."""

        context = self._by_rule.get(rule.label)
        if context is None:
            context = self._by_rule[rule.label] = LoraEvidenceContext(
                resolver_for_rule(self._resolver, rule)
            )
        return context

    def __call__(self, name: str) -> KleinLoraDecision:
        key = str(name)
        cached = self._decisions.get(key)
        if cached is None:
            self.lookups += 1
            cached = (
                self._resolver(key)
                if self._resolver is not None
                else unavailable_decision(key, "no LoRA compatibility resolver is available")
            )
            self._decisions[key] = cached
        return cached


__all__ = ["LoraAssessment", "LoraEvidenceContext", "assess_lora_selection", "lora_off_sentence"]
