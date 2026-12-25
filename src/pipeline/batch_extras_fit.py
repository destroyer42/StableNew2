"""Which of a PromptPack prompt's LoRAs and embeddings one model of a Packs x Models batch can use (BATCH-EXTRAS-FIT).

The compiler calls this on the structured intent. No rule about a
model lives here: a model with its own LoRA policy is judged by ``assess_lora_selection``; any other known family by the
shared ``LoraFitRule`` over the registry's family evidence; an embedding by the shape in its own header.

* SDXL (Pony and Illustrious included): only what is known to belong to another family is left out.
* A family known not to be SDXL: only what is known to fit stays.
* A model of unknown family: nothing is left out for its family.
* A LoRA whose file is not on the PC is left out for any model, unless its engine refuses the job itself.

What is left out is collected in ``ExtrasFit.left_out`` for the plan and the batch's saved metadata.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from src.assets.adapter_evidence import classify_embedding
from src.assets.checkpoint_structure import read_tensor_table
from src.assets.compatibility import ModelFamily, embedded_metadata_evidence
from src.assets.flux_variant import VARIANT_FLUX2_KLEIN_9B
from src.assets.presence import prefer_present
from src.image_backends.forge_klein_lora import (
    FLUX1_RULE,
    ZIMAGE_TURBO_RULE,
    KleinLoraStatus,
    LoraFitRule,
    is_klein_4b_value,
)
from src.image_backends.model_policy import ModelPolicy
from src.image_backends.model_policy_lora import LoraEvidenceContext, assess_lora_selection
from src.image_backends.sdxl_lora_fit import SDXL_RULE
from src.pipeline.global_prompt_policy import frozen_global_positive_policy
from src.pipeline.lora_presence import NOT_ON_PC, left_out_reason
from src.pipeline.prompt_pack_parser import LORA_TAG_RE
from src.pipeline.resolution_layer import PackPromptIntent
from src.prompting.pack_lora_selection import applies as has_explicit_selection
from src.utils.embedding_prompt_utils import (
    EMBEDDING_PLAIN_RE,
    EMBEDDING_WEIGHTED_RE,
    extract_embedding_entries,
)

FAMILY_SDXL = ModelFamily.SDXL.value
#: Job metadata: the Preview line naming what "Add to Job" left out.
LEFT_OUT_NOTICE_KEY = "extras_left_out_notice"
_NOT_JUDGED = frozenset({"", "unknown"})

_ZIMAGE_LABEL = re.compile(r"^(?:[\w-]+/)?z[\W_]*image", re.IGNORECASE)

LORA = "LoRA"
EMBEDDING = "embedding"

OTHER_FAMILY = "made for another model family"
NOT_KNOWN = "not known to fit this model"
TAKES_NONE = "this model takes none"
OVER_LIMIT = "more than this model takes"
#: Embedding name -> the family its own header proves (``""``: nothing known).
EmbeddingFamily = Callable[[str], str]


class EmbeddingFamilies:
    """The family each installed embedding's header proves, read at most once per name (header only, no hashing)."""

    def __init__(self, registry: Any | None = None) -> None:
        self._registry = registry
        self._known: dict[str, str] = {}

    def __call__(self, name: str) -> str:
        key = name.strip().casefold()
        if key not in self._known:
            self._known[key] = self._read(name)
        return self._known[key]

    def _read(self, name: str) -> str:
        from src.assets import AssetKind, AssetRegistry

        try:
            if self._registry is None:
                self._registry = AssetRegistry()
            if self._registry.webui_root is None:
                return ""
            wanted = name.strip().casefold()
            snapshot = self._registry.cached_snapshot()
            named = [
                Path(location.path)
                for record in snapshot.records_for(AssetKind.EMBEDDING)
                for location in record.locations
                if str(location.display_name).strip().casefold() == wanted
            ]
            paths = set(prefer_present(named, lambda path: (path,)))
            if len(paths) != 1 or (path := paths.pop()).suffix.lower() != ".safetensors":
                return ""
            shapes, dtypes, _metadata = read_tensor_table(path)
        except (OSError, TypeError, ValueError):  # unreadable evidence is absent evidence
            return ""
        found = classify_embedding(shapes, dtypes).suitability
        return "" if found == "unknown" else found


def _named_family(raw: Any) -> str:
    """The registry's own reading of one base-model label."""

    evidence = embedded_metadata_evidence({"ss_base_model_version": str(raw)})
    return evidence[0].family.value if evidence else ""


def _family_rule(family: str, flux_variant: str) -> LoraFitRule | None:
    """The fit question for a model without a LoRA policy of its own; ``None`` when nothing can prove a fit."""

    if family == FAMILY_SDXL:
        return SDXL_RULE
    if family == ModelFamily.FLUX.value:
        # The registry's one FLUX family covers models that share no LoRA, so its name alone proves nothing.
        if flux_variant.startswith("flux1"):
            return FLUX1_RULE
        if flux_variant != VARIANT_FLUX2_KLEIN_9B:
            return None
        return LoraFitRule(
            label="FLUX.2 Klein 9B",
            values=frozenset({"9b"}),
            normalize=lambda raw: "9b" if re.search(r"klein[\W_]*9b", str(raw), re.I) else "",
            names_other=lambda raw: is_klein_4b_value(raw) or FLUX1_RULE.establishes(raw),
            registry_family=ModelFamily.FLUX,
        )
    if family == ModelFamily.Z_IMAGE.value:
        # Only the family is known, not whether the file is a base or a Turbo model; both have the same layers.
        return replace(
            ZIMAGE_TURBO_RULE,
            label="Z-Image",
            values=frozenset({family}),
            normalize=lambda raw: family if _ZIMAGE_LABEL.match(str(raw)) else "",
        )
    try:
        registry_family = ModelFamily(family)
    except ValueError:
        return None
    return LoraFitRule(
        label=f"the {family} family",
        values=frozenset({family}),
        normalize=_named_family,
        names_other=lambda raw: _named_family(raw) not in ("", family),
        registry_family=registry_family,
    )


@dataclass
class ExtrasFit:
    """One batch cell's filter, and what it left out."""

    family: str
    flux_variant: str = ""
    embedding_family: EmbeddingFamily = field(default_factory=EmbeddingFamilies)
    #: Whether a LoRA's file is known not to be on the PC (``lora_presence.MissingLoras``).
    missing: Callable[[str], bool] = lambda _name: False
    #: The job's engine refuses a missing LoRA by name, so one that would fit the model stays in the job.
    engine_refuses_missing: bool = False
    #: ``(kind, name) -> reason``, in the order first met.
    left_out: dict[tuple[str, str], str] = field(default_factory=dict)

    def for_model(self, model: str | None) -> ExtrasFit:
        """This filter: a pack run or a batch cell compiles one model."""

        return self

    def apply(
        self, intent: PackPromptIntent, policy: ModelPolicy, evidence: LoraEvidenceContext
    ) -> PackPromptIntent:
        """``intent`` without what the model cannot use (the same object when everything stays)."""

        lora_stays, embedding_stays = self._checks(policy, evidence)

        def prose(text: str) -> str:
            return _without_tags(text, lora_stays, embedding_stays)

        loras = intent.loras
        # Klein's explicit selection reads fresh evidence and keeps only a proven LoRA; ``note_adapted`` reports it.
        if not has_explicit_selection(policy):
            loras = tuple(lora for lora in loras if lora_stays(lora.name, lora.weight))
        kept = {lora.name.lower() for lora in loras}
        changed = replace(
            intent,
            quality=prose(intent.quality),
            subject=prose(intent.subject),
            positive_embeddings=tuple(
                e for e in intent.positive_embeddings if embedding_stays(e[0])
            ),
            negative_embeddings=tuple(
                e for e in intent.negative_embeddings if embedding_stays(e[0])
            ),
            loras=loras,
            triggers=tuple(
                trigger
                for trigger in intent.triggers
                if not trigger.owners or any(owner.lower() in kept for owner in trigger.owners)
            ),
            pack_negative=prose(intent.pack_negative),
            negative_phrases=tuple(
                text for phrase in intent.negative_phrases if (text := prose(phrase)) or not phrase
            ),
        )
        return intent if changed == intent else changed

    def filter_text(self, text: str, policy: ModelPolicy, evidence: LoraEvidenceContext) -> str:
        """``apply`` for one finished prompt: a re-work has recorded words, not a PromptPack intent."""

        return _without_tags(text, *self._checks(policy, evidence))

    def _checks(
        self, policy: ModelPolicy, evidence: LoraEvidenceContext
    ) -> tuple[Callable[..., bool], Callable[[str], bool]]:
        judged = self.family not in _NOT_JUDGED

        def lora_stays(name: str, weight: float = 1.0) -> bool:
            reason = self._lora_reason(name, weight, policy, evidence) if judged else ""
            if reason or not self.engine_refuses_missing:
                reason = self._gone(name) or reason
            return self._stays(LORA, name, reason)

        def embedding_stays(name: str) -> bool:
            return self._stays(EMBEDDING, name, self._embedding_reason(name) if judged else "")

        return lora_stays, embedding_stays

    def note_adapted(
        self, before: PackPromptIntent, after: PackPromptIntent, operations: Iterable[Any]
    ) -> None:
        """Record what the model's own compile rules left out after ``apply`` (never what a recipe added)."""

        codes = {
            op.details["index"]: op.code
            for op in operations
            if "index" in op.details and "lora" in op.code and "trigger" not in op.code
        }
        kept = {lora.name for lora in after.loras}
        for index, lora in enumerate(before.loras):
            if lora.name in kept or lora.kind == "recipe":
                continue
            code = codes.get(index, "")
            reason = self._gone(lora.name) or (
                TAKES_NONE
                if "unsupported" in code
                else OVER_LIMIT
                if "over_limit" in code
                else OTHER_FAMILY
                if "incompatible" in code
                else NOT_KNOWN
            )
            self._stays(LORA, lora.name, reason)
        remaining = {name for name, _ in (*after.positive_embeddings, *after.negative_embeddings)}
        for name, _weight in (*before.positive_embeddings, *before.negative_embeddings):
            if name not in remaining:
                self._stays(EMBEDDING, name, TAKES_NONE)

    def _gone(self, name: str) -> str:
        # Z-Image's names are written the file's own way later (``exact_lora_names``).
        exact = not self.engine_refuses_missing and self.family != ModelFamily.Z_IMAGE.value
        return left_out_reason(self.missing, name, exact=exact)

    def fit_outside_intent(
        self,
        global_positive: str,
        configs: Sequence[dict[str, Any]],
        *,
        positive_on: bool,
        face_pass: bool,
        policy: ModelPolicy,
        evidence: LoraEvidenceContext,
    ) -> str:
        """The words a pack run adds beside the PromptPack intent: the app-wide positive text (returned) and, for a
        run with a face pass, its own prompt. ``configs`` are changed in place; the last is the one the job runs with, and
        its own switch counts where the engine joins the app-wide text itself (SDXL)."""

        def fitted(text: str) -> str:
            return self.filter_text(text, policy, evidence) if text else text

        words_on = positive_on or frozen_global_positive_policy(configs[-1])[1]
        for config in configs:
            face = config.get("adetailer")
            sections = [(config, "global_positive_prompt")] if words_on else []
            if face_pass:
                sections.append((config, "adetailer_prompt"))
                if isinstance(face, dict):
                    sections.append((face, "adetailer_prompt"))
            for section, key in sections:
                if isinstance(section.get(key), str):
                    section[key] = fitted(section[key])
        return fitted(global_positive) if positive_on else global_positive

    def _stays(self, kind: str, name: str, reason: str) -> bool:
        if reason:
            self.left_out.setdefault((kind, name), reason)
        return not reason

    def _lora_reason(
        self, name: str, weight: float, policy: ModelPolicy, evidence: LoraEvidenceContext
    ) -> str:
        lora = policy.feature("lora")
        if policy.qualified and not lora.supported:
            return TAKES_NONE
        if policy.qualified and lora.compatibility_policy:
            status = assess_lora_selection(policy, [(name, weight)], evidence).statuses.get(name)
        else:
            rule = _family_rule(self.family, self.flux_variant)
            status = evidence.for_rule(rule)(name).status.value if rule is not None else None
        if status == KleinLoraStatus.INCOMPATIBLE.value:
            return OTHER_FAMILY
        if status == KleinLoraStatus.COMPATIBLE.value or self.family == FAMILY_SDXL:
            return ""
        return NOT_KNOWN

    def _embedding_reason(self, name: str) -> str:
        if self.family not in ("sd1", "sd2", FAMILY_SDXL):
            return (
                TAKES_NONE  # no other family has the CLIP encoders a textual inversion is made for
            )
        found = self.embedding_family(name)
        if found and found != self.family:
            return OTHER_FAMILY
        return "" if found or self.family == FAMILY_SDXL else NOT_KNOWN


def _without_tags(
    text: str, lora_stays: Callable[[str], bool], embedding_stays: Callable[[str], bool]
) -> str:
    """``text`` without the tags that do not stay, and without the commas they leave; else exactly as written."""

    def lora(match: re.Match[str]) -> str:
        return match.group(0) if lora_stays(match.group(1)) else ""

    def embedding(match: re.Match[str]) -> str:
        entries = extract_embedding_entries(match.group(0))
        return match.group(0) if all(embedding_stays(name) for name, _ in entries) else ""

    result = LORA_TAG_RE.sub(lora, text)
    result = EMBEDDING_WEIGHTED_RE.sub(embedding, result)
    result = EMBEDDING_PLAIN_RE.sub(embedding, result)
    if result == text:
        return text
    result = re.sub(r"\s*,(?:\s*,)+", ",", re.sub(r"[ \t]{2,}", " ", result))
    return re.sub(r"\s+,", ",", result).strip(" ,")


def describe_left_out(left_out: Mapping[tuple[str, str], str]) -> str:
    """One short line, grouped by reason: ``LoRAs a, b (made for another model family); embedding c (...)``."""

    groups: dict[tuple[str, str], list[str]] = {}
    for (kind, name), reason in left_out.items():
        groups.setdefault((kind, reason), []).append(name)
    return "; ".join(
        f"{kind}{'s' if len(names) > 1 else ''} {', '.join(names)} ({reason})"
        for (kind, reason), names in groups.items()
    )


__all__ = [
    "EmbeddingFamilies",
    "ExtrasFit",
    "NOT_ON_PC",
    "describe_left_out",
]
