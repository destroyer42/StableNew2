"""Which Forge modules an unqualified multi-component checkpoint runs with (MODEL-FIX, 2026-12-05).

N1 ("warn, don't block") lets a positively identified, unqualified checkpoint (FLUX.2 Klein 9B, a Z-Image derivative) run on
a Forge module selection the operator made. Two things made that fail in practice (the smoke run and the owner's own queue,
``You do not have Qwen3 state dict!``): nothing was selected, and the executor's "model switched without a VAE" reset
(``set_vae("Automatic")``) wrote an empty ``forge_additional_modules`` after every checkpoint switch, so even a selection the
operator made in Forge was cleared.

This module is the pure half of the repair. Given the readiness verdict the dispatch gate already computed (header evidence
for the checkpoint, Forge's module catalog and the current selection) it answers which complete module set to write
through the existing verified write, or ``None`` to leave Forge exactly as it is:

* the operator's selection stays when it already covers every dependency (it is passed on so the reset cannot clear it);
* nothing selected: every dependency needs exactly one structurally matching listed file (an encoder with the hidden size
  the header asks for, plain precision; a VAE with the latent channels it asks for). When several match, only a file
  StableNew already names for that requirement is preferred (the Z-Image, Klein and FLUX.1 profile pins, and the
  PR-IMG-MODELS-151 candidate); nothing is chosen by size, date or order in the listing.

It reads nothing and writes nothing. A structural match is not a load proof and does not qualify the model.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from src.assets.component_evidence import ROLE_TEXT_ENCODER, ROLE_VAE
from src.image_backends.model_readiness import (
    ModelReadiness,
    ReadinessStatus,
    normalize_module_name,
)

SOURCE_OPERATOR_SELECTION = "operator_selection"
SOURCE_STRUCTURAL_MATCH = "structural_match"

#: ``role -> required value -> module names (no extension), most preferred first``. Only used to break a tie between
#: files that already match the header's requirement. Every name is a file a StableNew profile pins for that requirement
#: (Z-Image: ``qwen3_4b_2964436`` + ``flux1AE_v10``; Klein 4B: ``qwen_3_4b`` + ``flux2-vae``) or the Klein 9B candidate of
#: PR-IMG-MODELS-151 (``qwen_3_8b``); the 16-channel and 32-channel VAEs are the FLUX.1 and FLUX.2 autoencoders.
PREFERRED_MODULES: Mapping[str, Mapping[int, tuple[str, ...]]] = {
    ROLE_TEXT_ENCODER: {
        2560: ("qwen3_4b_2964436", "qwen_3_4b"),
        4096: ("qwen_3_8b",),
    },
    ROLE_VAE: {
        16: ("flux1AE_v10",),
        32: ("flux2-vae",),
    },
}


@dataclass(frozen=True, slots=True)
class ModuleChoice:
    """The complete module set to select for one job, as Forge lists the names, and why."""

    modules: tuple[str, ...]
    source: str
    #: One short, path-free line per dependency (what was required and which file satisfied it).
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {"modules": list(self.modules), "source": self.source, "notes": list(self.notes)}


def _preferred(role: str, required: int | None, candidates: tuple[str, ...]) -> str | None:
    """The one candidate StableNew names for this requirement, or ``None`` when nothing is named (never a guess)."""

    if required is None:
        return None
    by_key = {normalize_module_name(name): name for name in candidates}
    for preferred in PREFERRED_MODULES.get(role, {}).get(required, ()):
        if normalize_module_name(preferred) in by_key:
            return by_key[normalize_module_name(preferred)]
    return None


def choose_modules(readiness: ModelReadiness) -> ModuleChoice | None:
    """The module set that lets an unqualified checkpoint load, or ``None`` to leave Forge's selection untouched."""

    if readiness.status is ReadinessStatus.SELECTED_UNQUALIFIED and readiness.selected_modules:
        return ModuleChoice(
            tuple(readiness.selected_modules),
            SOURCE_OPERATOR_SELECTION,
            ("the matching modules the operator selected in Forge are kept",),
        )
    if readiness.status is not ReadinessStatus.DEPENDENCIES_PRESENT_NOT_SELECTED:
        return None
    picked: list[str] = []
    notes: list[str] = []
    for dependency in readiness.dependencies:
        role = dependency.role.replace("_", " ")
        if len(dependency.selected) == 1:
            choice, how = dependency.selected[0], "selected in Forge"
        elif dependency.selected:
            return None  # two matching files already selected for one role: the operator's intent is unclear
        elif len(dependency.candidates) == 1:
            choice, how = dependency.candidates[0], "the only structural match"
        else:
            named = _preferred(dependency.role, dependency.required_value, dependency.candidates)
            if named is None:
                return None
            choice, how = named, "the file StableNew names for this requirement"
        picked.append(choice)
        notes.append(f"{role}: {normalize_module_name(choice)} ({how})")
    return ModuleChoice(tuple(picked), SOURCE_STRUCTURAL_MATCH, tuple(notes)) if picked else None


__all__ = [
    "ModuleChoice",
    "PREFERRED_MODULES",
    "SOURCE_OPERATOR_SELECTION",
    "SOURCE_STRUCTURAL_MATCH",
    "choose_modules",
]
