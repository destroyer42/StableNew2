"""What the Model Evidence Catalog says about one checkpoint: pure functions, no Tk (see the window)."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.generation_profiles.evidence_catalog import EvidenceCatalog
from src.image_backends.image_backend_types import normalize_image_backend_options
from src.learning.evidence_autopilot import (
    FIXED_LORA_BLOCK_REASON,
    LORA_BLOCK_REASON,
    SUBSEED_BLOCK_REASON,
    EvidenceProposalPlanner,
    ProposalPlanningContext,
)
from src.learning.evidence_proposals import ADAPTER_BLOCK_REASON, evidence_gaps
from src.learning.model_facts import SCOPE_FILE, ModelRecord
from src.learning.model_run_history import ModelRunSummary
from src.learning.probe_verdict import ProbeVerdict

CHECKPOINT_ROOT_LABEL = "models/Stable-diffusion"


#: Fields compared between catalog claims and what past runs actually used.
_COMPARED_FIELDS = (
    ("steps", "steps"),
    ("cfg_scale", "cfg_scale"),
    ("sampler_name", "sampler_name"),
)


WAITS_FOR_SHARED_BLOCK = "Waits only for the setting named above the table."

_SHARED_REASONS = frozenset(
    (SUBSEED_BLOCK_REASON, FIXED_LORA_BLOCK_REASON, LORA_BLOCK_REASON, ADAPTER_BLOCK_REASON)
)
#: Recipes the operator saved; a built-in research profile is not their evidence.
_SAVED_RECIPES = ("saved recipe, custom:", "saved recipe, learning:")


#: A saved verdict's lineage as the family name the header uses.
_LINEAGE_FAMILY = {
    "sd15": "sd1",
    "sd2": "sd2",
    "sdxl": "sdxl",
    "pony": "sdxl",
    "illustrious": "sdxl",
    "sdxl_turbo": "sdxl",
    "sdxl_lightning": "sdxl",
    "flux": "flux",
}


@dataclass(frozen=True)
class RowAssessment:
    """Display-only summary of one checkpoint. Actions always replan from fresh inputs."""

    identity: str
    family: str
    ready: int | None
    next_step: str
    lines: tuple[str, ...] = ()
    catalog_claims: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: "What you can test on this model" (LEARN-NAV-871): the study eligibility projection, as plain lines.
    can_test: tuple[str, ...] = ()
    #: The file's bytes are hashed and its name stands for that one file.
    hashed: bool = False
    #: The next step is only "probe it to find settings", which recorded evidence may already answer.
    probe_advice: bool = False


def shared_block(planning: tuple[Mapping[str, Any], Any] | None) -> tuple[str, bool]:
    """The Learning settings that block every experiment, in one text, and whether the button clears them."""
    txt2img = (planning[0].get("txt2img") or {}) if planning else {}
    seed = bool(txt2img.get("subseed_strength", 0))
    said = []
    if seed:
        said.append("the variation seed strength is not 0, so the seed cohort is not fixed")
    if txt2img.get("loras") or txt2img.get("lora_strengths"):
        said.append("a LoRA is switched on; switch it off to plan a setting test")
    if not said:
        return "", False
    return (
        f"Every experiment is blocked by the Learning baseline: {'; and '.join(said)}. "
        "The rows below show only their own reasons.",
        seed,
    )


def recorded_evidence(record: ModelRecord | None) -> str:
    """What the operator already saved or rated for this very file, in words ("" when nothing)."""
    if record is None:
        return ""
    said = []
    if any(
        f.scope == SCOPE_FILE and f.source.startswith(_SAVED_RECIPES)
        for f in record.best_settings.facts
    ):
        said.append("a saved recipe")
    ratings = sum(f.scope == SCOPE_FILE for f in record.ratings.facts)
    if ratings:
        said.append(f"{ratings} rating{'s' if ratings != 1 else ''}")
    decided = sum(f.value.decisions for f in record.keep_rate.facts if f.scope == SCOPE_FILE)
    if decided:
        said.append(f"{decided} keep or delete decision{'s' if decided != 1 else ''}")
    return ", ".join(said)


def display_name(row: Mapping[str, Any]) -> str:
    relative = str(row.get("relative", ""))
    prefix = CHECKPOINT_ROOT_LABEL + "/"
    return relative[len(prefix) :] if relative.startswith(prefix) else relative


def disagreeing_families(
    header_family: str, verdict: ProbeVerdict | None
) -> tuple[str, str] | None:
    """``(header, verdict)`` when the file header and the operator's saved verdict name different families."""
    header = header_family.split(" ", 1)[0]
    said = _LINEAGE_FAMILY.get(verdict.lineage if verdict else "")
    if not said or header in ("", "unknown"):
        return None
    # "flux1" and "flux2_klein" are both what the verdict calls Flux.
    same = header.startswith("flux") if said == "flux" else header == said
    return None if same else (header, said)


def _identity_label(row: Mapping[str, Any], sha256: str | None, policy: Any) -> str:
    if not sha256 and row.get("identity_status") == "verified" and row.get("sha256"):
        # This file is hashed, but its name is shared with a different file, so the name is not one identity.
        return "Ambiguous name"
    if getattr(policy, "profile_ref", None) is not None:
        return "Known model"  # a built-in exact profile says what it is
    return "Verified" if sha256 else "Not verified"


def _short(text: str, limit: int = 90) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _own_reasons(document: Mapping[str, Any]) -> list[str]:
    return [r for r in document.get("blocked_reasons", []) if r not in _SHARED_REASONS]


def clash_for(
    row: Mapping[str, Any], assessment: RowAssessment | None, verdict: ProbeVerdict | None
) -> tuple[str, str] | None:
    header = str(row.get("family") or "unknown")
    if header == "unknown" and assessment is not None:
        header = assessment.family
    return disagreeing_families(header, verdict)


def assess_row(
    row: Mapping[str, Any],
    *,
    resolver: Any,
    catalog: EvidenceCatalog,
    planning: tuple[Mapping[str, Any], Mapping[str, Any]] | None,
) -> RowAssessment:
    """Identity, family, catalog claims and the planner's verdict for one checkpoint (pure; no I/O beyond the resolver)."""
    name = Path(str(row.get("relative", ""))).name
    target = resolver.resolve(name)
    # An exact-profile identity carries no bytes of its own, so ask what the name stands for on disk.
    sha256 = target.identity.sha256
    if not sha256:
        lookup = getattr(resolver, "file_sha256", None)
        sha256 = lookup(name) if lookup else None
    identity = _identity_label(row, sha256, target.policy)
    hashed = bool(sha256)
    # An exact profile is its own identity: it is planned and advised without the file's bytes.
    identified = hashed or (
        identity != "Ambiguous name"
        and bool(getattr(target.policy, "exact_identity_authority", False))
    )
    # The policy names the family of a structurally matched file whose identity is still "unknown".
    family = target.identity.family
    if family == "unknown":
        family = getattr(target.policy, "family", None) or "unknown"
    shown_family = family
    header_family = str(row.get("family") or "unknown")
    header_only = family == "unknown" and header_family != "unknown"
    if header_only:
        shown_family = header_family
        family = f"{header_family} (file header)"
    elif not target.policy.qualified and family not in ("unknown", "sdxl"):
        family = f"{family} (not qualified)"
    variant = str((row.get("header") or {}).get("checkpoint_variant") or "")
    claims: dict[str, list[str]] = {}
    # The header names the subtype ("turbo"); the catalog keys its publisher recipe by lineage ("sdxl_turbo").
    claim_variant = (
        "sdxl_turbo" if variant == "turbo" and target.identity.family == "sdxl" else variant
    )
    for coverage in catalog.coverage(target.identity, variant=claim_variant):
        for claim in coverage.claims:
            claims.setdefault(coverage.field, []).append(
                f"{claim.value} ({claim.classification}, {claim.confidence})"
            )
    lines = [
        f"Identity: {identity}" + (f" — SHA-256 {sha256[:12]}…" if sha256 else ""),
        f"Family: {shown_family}; policy {target.policy.policy_id}"
        + (" (qualified)" if target.policy.qualified else ""),
    ]
    if target.unverified_reason:
        lines.append(f"  {target.unverified_reason}")
    if variant:
        lines.append(f"Variant from file header: {variant}")
    ready: int | None = None
    probe_advice = False
    if identity == "Ambiguous name":
        next_step = (
            "Two different files share this name; rename one so its identity is unambiguous."
        )
    elif not identified:
        next_step = "Verify Selected (or Scan & Verify Library) to identify this file."
    else:
        next_step = ""
    if planning is not None and identified:
        baseline, resources = planning
        safe = copy.deepcopy(dict(baseline))
        safe["backend_options"] = normalize_image_backend_options(
            safe.get("backend_options"), model_name=target.identity.display_name
        )
        try:
            plan = EvidenceProposalPlanner().plan(
                ProposalPlanningContext(target, catalog, safe, resources, variant=variant)
            )
        except (ValueError, KeyError, TypeError) as exc:
            next_step = f"Cannot plan with the current Learning baseline: {_short(str(exc))}"
        else:
            proposals = plan.proposals
            ready = sum(p.runnable for p in proposals)
            lines.append("Catalog-derived experiments:")
            for proposal in proposals:
                document = proposal.document
                state = "READY" if proposal.runnable else str(document["status"]).upper()
                lines.append(
                    f"  [{state}] {document['variable']}: {_short(document['objective'], 120)}"
                )
                if not proposal.runnable:
                    lines.extend(
                        f"      why not: {_short(reason, 140)}"
                        for reason in _own_reasons(document)[:2]
                    )
            if ready:
                next_step = (
                    f"{ready} experiment{'s' if ready != 1 else ''} ready: Proposed Experiments."
                )
            else:
                metadata = [p for p in proposals if p.document["status"] == "metadata_only"]
                blocked = [p for p in proposals if p.document["status"] == "blocked"]
                waiting = [p for p in blocked if not _own_reasons(p.document)]
                if shown_family == "unknown":
                    next_step = (
                        "Family unknown: run a Compatibility Probe to see what kind of model it is and "
                        "whether it works here."
                    )
                elif metadata and not blocked and not target.policy.qualified:
                    probe_advice = True
                    next_step = (
                        f"{shown_family} is not qualified in StableNew: run a Compatibility Probe "
                        "to check it works and which settings suit it."
                    )
                elif metadata and not blocked:
                    next_step = _short(
                        "Nothing to vary yet: " + metadata[0].document["blocked_reasons"][0], 110
                    )
                elif waiting:
                    next_step = WAITS_FOR_SHARED_BLOCK
                elif blocked:
                    next_step = _short("Blocked: " + _own_reasons(blocked[0].document)[-1], 110)
                else:
                    next_step = "No experiment derived for this checkpoint."
    elif planning is None and identified:
        gaps = evidence_gaps(catalog, target, variant=variant)
        next_step = _short(gaps[0].reason, 110) if gaps else "Open Proposed Experiments."
    if header_only and hashed and not ready and identity != "Ambiguous name":
        next_step = (
            f"The file header says {header_family}, but StableNew could not confirm it: "
            "run a Compatibility Probe."
        )
    return RowAssessment(
        identity,
        family,
        ready,
        next_step,
        tuple(lines),
        {key: tuple(value) for key, value in claims.items()},
        _can_test_lines(target, planning),
        hashed,
        probe_advice,
    )


def _can_test_lines(
    target: Any, planning: tuple[Mapping[str, Any], Mapping[str, Any]] | None
) -> tuple[str, ...]:
    """The same projection the Design step's objective chooser shows, for this checkpoint's own policy."""
    from src.learning.study_eligibility import describe, eligible_studies

    baseline, resources = planning if planning is not None else ({}, {})
    try:
        return describe(
            eligible_studies(target.policy, baseline, resources, model=target.identity.display_name)
        )
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        return (f"Not available yet ({type(exc).__name__}).",)


def compare_with_history(
    claims: Mapping[str, tuple[str, ...]], history: ModelRunSummary | None
) -> list[str]:
    """Side-by-side note of catalog claims and the values past runs used; descriptive only."""
    if history is None or not history.completed:
        return []
    used = dict(history.settings)
    lines = []
    for field_name, label in _COMPARED_FIELDS:
        values = used.get(field_name) or ()
        source = claims.get(label) or ()
        if values and source:
            lines.append(
                f"  {label}: catalog says {', '.join(source[:2])}; your completed runs mostly used {values[0][0]}"
            )
    if lines:
        lines.insert(
            0, "Catalog vs. your runs (a mismatch can explain artifacts; not a recommendation):"
        )
    return lines
