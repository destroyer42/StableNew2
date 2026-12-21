"""VIDEO-LORA-LTX25 (owner, 2026-12-20, "Lora support yes"): new versions of the LTX-2.5 workflows with one LoRA slot.

Each version is a copy of the newest published one (silent 1.2.0, audio 1.2.0, start and end image 1.1.0) with the same
graph, files, launch mode and limits; it only declares the slot (``video_loras``).  A job without a LoRA compiles the
copied graph exactly; with one, ``src/video/ltx25_loras.py`` adds a stock ``LoraLoaderModelOnly`` after the transformer
loader.  The published versions stay byte-identical and cannot take a LoRA.  Nothing is rated: the GPU check of the
work package measures it, and the licence warning stays and covers clips made with a LoRA.
"""

from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from dataclasses import replace

from src.video.ltx25_loras import (
    LTX25_LORA_VERSIONS,
    LTX_LORA_LICENCE_NOTE,
    LTX_LORA_SPEC_KEY,
    LTX_LORA_STRENGTH_MAX,
    LTX_LORA_STRENGTH_MIN,
    MAX_LTX_LORA_SLOTS,
)
from src.video.workflow_contracts import WorkflowSpec


def build_ltx25_lora_specs(specs: Iterable[WorkflowSpec]) -> tuple[WorkflowSpec, ...]:
    """The LoRA versions of ``specs``, which must hold every version they copy."""

    published = {(spec.workflow_id, spec.workflow_version): spec for spec in specs}
    built: list[WorkflowSpec] = []
    for workflow_id, base_version, version in LTX25_LORA_VERSIONS:
        base = published[(workflow_id, base_version)]
        defaults = deepcopy(base.backend_defaults)
        defaults[LTX_LORA_SPEC_KEY] = {
            "slots": MAX_LTX_LORA_SLOTS,
            "strength_min": LTX_LORA_STRENGTH_MIN,
            "strength_max": LTX_LORA_STRENGTH_MAX,
            "family": "LTX-2 / LTX-2.5",
            "loader": "LoraLoaderModelOnly",
        }
        defaults["licence_warning"]["why"] += " That covers clips made with a LoRA too."
        defaults["operator_projection"]["fixed_settings"]["lora"] = (
            f"optional, one LoRA made for LTX-2 / LTX-2.5; {LTX_LORA_LICENCE_NOTE}"
        )
        built.append(
            replace(
                base,
                workflow_version=version,
                description=f"{base.description} Takes one optional LoRA made for LTX-2 / LTX-2.5.",
                pinned_revision=f"catalog:{workflow_id}@{version}",
                governance_notes=(
                    f"{base.governance_notes} {version} (VIDEO-LORA-LTX25, owner 2026-12-20) is {base_version} with "
                    "one optional LoRA slot: a LoraLoaderModelOnly after the transformer loader, only for a LoRA whose "
                    "own metadata says LTX-2 / LTX-2.5. Without a LoRA the graph is unchanged. The text encoder is not "
                    "patched. Nothing new is rated."
                ),
                backend_defaults=defaults,
            )
        )
    return tuple(built)


__all__ = ["build_ltx25_lora_specs"]
