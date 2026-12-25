"""PACK-MODEL-FIRST PMF-1: what one pack says for one chosen model (design section 6).

One pure function: a pack's rows and a ``ModelPolicy`` in, a mark and what is left out out. It adds no rule of its own:
the refusals are ``assess_pack_readiness``'s, what is left out is ``adapt_prompt_for_target``'s, and a row's own words
for the family are PMF-3's ``apply_row_section``. The phone's pack list and the PC's pack list both read it, so they
cannot disagree. Nothing is written: no pack file, no cache, no scan.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from src.image_backends.frozen_negative import policy_at_saved_steps
from src.image_backends.model_policy import ModelPolicy
from src.pipeline.prompt_pack_parser import PackRow
from src.prompting.pack_target_readiness import SizeOffer, assess_pack_readiness
from src.prompting.prompt_adaptation import (
    EFFECT_DROPPED,
    OP_LORA_DROPPED_UNVERIFIED,
    OP_LORA_RETAINED_UNVERIFIED,
    OP_NEGATIVE_DROPPED,
    OP_WEIGHTED_FLATTENED,
    PromptAdaptationInput,
    adapt_prompt_for_target,
)
from src.prompting.prompt_compatibility import target_is_unverified
from src.promptpacks.model_sections import apply_row_section
from src.utils.picker_order import picker_key

#: The marks, in the order the lists sort them (design section 6). ``not_identified``: StableNew cannot identify the
#: checkpoint, so every pack is shown as it is and nothing is converted.
MARK_WRITTEN = "written_for_it"
MARK_CONVERTED = "converted"
MARK_NOT_CHECKED = "not_checked"
MARK_CANNOT_RUN = "cannot_run"
MARK_NOT_IDENTIFIED = "not_identified"
MARKS = (MARK_WRITTEN, MARK_CONVERTED, MARK_NOT_CHECKED, MARK_CANNOT_RUN, MARK_NOT_IDENTIFIED)
MARK_LABELS = {
    MARK_WRITTEN: "Written for it",
    MARK_CONVERTED: "Converted",
    MARK_NOT_CHECKED: "Not checked",
    MARK_CANNOT_RUN: "Cannot run",
    MARK_NOT_IDENTIFIED: "Not identified",
}
#: What a conversion may leave out, in the order it is said.
LEFT_OUT = ("negative", "loras", "embeddings", "weights")
_LEFT_OUT_WORDS = {
    "negative": ("negative prompt", "negative prompts"),
    "loras": ("LoRA", "LoRAs"),
    "embeddings": ("embedding", "embeddings"),
    "weights": ("word weights", "word weights"),
}
_UNVERIFIED_LORA = {OP_LORA_DROPPED_UNVERIFIED, OP_LORA_RETAINED_UNVERIFIED}


@dataclass(frozen=True, slots=True)
class PackFit:
    mark: str
    #: ``(what, count)`` in ``LEFT_OUT`` order: rows for ``negative`` and ``weights``, distinct names otherwise.
    left_out: tuple[tuple[str, int], ...] = ()
    #: Why it cannot run (the readiness refusals, as they are worded there).
    reasons: tuple[str, ...] = ()
    #: The pack's size and the nearest one the model makes, when the size is all that stops it. Offered, never applied.
    size_offer: SizeOffer | None = None

    @property
    def label(self) -> str:
        return MARK_LABELS[self.mark]

    def summary(self) -> str:
        """One line: "Converted. Left out: negative prompt, 2 LoRAs"."""

        if self.mark == MARK_CANNOT_RUN:
            return f"{self.label}: {self.reasons[0]}" if self.reasons else self.label
        if not self.left_out:
            return self.label
        return f"{self.label}. Left out: {left_out_text(self.left_out)}"

    def to_dict(self) -> dict[str, Any]:
        found: dict[str, Any] = {"mark": self.mark}
        if self.left_out:
            found["left_out"] = [{"what": what, "count": count} for what, count in self.left_out]
        if self.reasons:
            found["reasons"] = list(self.reasons)
        if self.size_offer:
            asked, use = self.size_offer
            found["size_offer"] = {"asked": list(asked), "use": list(use)}
        return found


def left_out_text(left_out: Sequence[tuple[str, int]]) -> str:
    parts = []
    for what, count in left_out:
        one, many = _LEFT_OUT_WORDS[what]
        if what in ("negative", "weights"):
            parts.append(one)
        else:
            parts.append(f"{count} {one if count == 1 else many}")
    return ", ".join(parts)


def _matrix(raw: Any) -> Any:
    """The stored Matrix as ``assess_pack_readiness`` reads it (``slots`` with ``name`` and ``values``)."""

    if not isinstance(raw, Mapping) or not raw.get("enabled", True):
        return None
    slots = [
        SimpleNamespace(name=str(slot.get("name") or ""), values=list(slot.get("values") or ()))
        for slot in raw.get("slots") or ()
        if isinstance(slot, Mapping)
    ]
    return SimpleNamespace(enabled=True, slots=slots)


def _slot(index: int, row: PackRow) -> SimpleNamespace:
    return SimpleNamespace(
        index=index,
        text=" ".join(part for part in (row.quality_line, row.subject_template) if part),
        negative=", ".join(row.negative_phrases),
        positive_embeddings=tuple(row.embeddings),
        negative_embeddings=tuple(row.negative_embeddings),
        loras=tuple(row.lora_tags),
        openpose=row.conditioning,
        controlnet_units=row.controlnet_units,
    )


def pack_model_fit(
    rows: Sequence[PackRow],
    policy: ModelPolicy,
    *,
    written_for: str = "",
    preset_data: Mapping[str, Any] | None = None,
    matrix: Any = None,
    model_name: str | None = None,
    backend_id: str | None = None,
    lora_resolver: Any = None,
    global_negative: str = "",
    default_negative: str = "",
) -> PackFit:
    """The mark and left-out list of one pack for one model. Pure; ``rows`` are never changed."""

    if target_is_unverified(policy) and not policy.qualified:
        return PackFit(MARK_NOT_IDENTIFIED)
    policy = policy_at_saved_steps(policy, preset_data)
    family = policy.family
    sectioned = False
    slots = []
    for index, row in enumerate(rows):
        own, used = apply_row_section(row, family)
        sectioned = sectioned or bool(used)
        slots.append(_slot(index, own))
    pack = SimpleNamespace(slots=slots, matrix=_matrix(matrix), preset_data=dict(preset_data or {}))
    readiness = assess_pack_readiness(
        pack,
        policy,
        model_name=model_name,
        backend_id=backend_id,
        dirty=False,
        lora_resolver=lora_resolver,
        global_negative=global_negative,
        default_negative=default_negative,
    )
    if readiness.refusals or not readiness.structure.valid:
        only_size = readiness.structure.valid and len(readiness.refusals) == 1
        return PackFit(
            MARK_CANNOT_RUN,
            reasons=(*readiness.structure.errors, *readiness.refusals),
            size_offer=readiness.size_offer if only_size else None,
        )
    negative_rows = weight_rows = 0
    loras: set[str] = set()
    embeddings: set[str] = set()
    unchecked = "lora_evidence_incomplete_kept_unchanged" in readiness.notes
    for slot in slots:
        if not (slot.text.strip() or slot.negative.strip()):
            continue
        plan = adapt_prompt_for_target(
            policy,
            PromptAdaptationInput(
                positive_text=slot.text,
                negative_text=slot.negative,
                positive_embeddings=slot.positive_embeddings,
                negative_embeddings=slot.negative_embeddings,
                loras=tuple((str(name), float(weight)) for name, weight in slot.loras),
            ),
            lora_resolver=lora_resolver,
        )
        codes = set(plan.codes())
        unchecked = unchecked or bool(codes & _UNVERIFIED_LORA)
        negative_rows += OP_NEGATIVE_DROPPED in codes
        weight_rows += OP_WEIGHTED_FLATTENED in codes
        if any(op.effect == EFFECT_DROPPED and op.scope == "lora" for op in plan.operations):
            kept = {name for name, _ in plan.loras}
            loras.update(str(name) for name, _ in slot.loras if str(name) not in kept)
        kept_embeddings = {
            name for name, _ in (*plan.positive_embeddings, *plan.negative_embeddings)
        }
        embeddings.update(
            str(name)
            for name, _ in (*slot.positive_embeddings, *slot.negative_embeddings)
            if str(name) not in kept_embeddings
        )
    counts = {
        "negative": negative_rows,
        "loras": len(loras),
        "embeddings": len(embeddings),
        "weights": weight_rows,
    }
    left_out = tuple((what, counts[what]) for what in LEFT_OUT if counts[what])
    if unchecked:
        mark = MARK_NOT_CHECKED
    elif sectioned or (written_for or "sdxl") == family:
        mark = MARK_WRITTEN
    else:
        mark = MARK_CONVERTED
    return PackFit(mark, left_out)


def sort_key(fit: PackFit, name: str) -> tuple[Any, ...]:
    """Packs sort by mark (design section 6), then by name."""

    return MARKS.index(fit.mark), picker_key(name)


__all__ = [
    "LEFT_OUT",
    "MARKS",
    "MARK_CANNOT_RUN",
    "MARK_CONVERTED",
    "MARK_LABELS",
    "MARK_NOT_CHECKED",
    "MARK_NOT_IDENTIFIED",
    "MARK_WRITTEN",
    "PackFit",
    "left_out_text",
    "pack_model_fit",
    "sort_key",
]
