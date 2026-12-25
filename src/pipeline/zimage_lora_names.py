"""Write a fresh Z-Image job's LoRA names the way Forge finds them, as the SDXL match already allows.

``<LoRA: my_file :0.8>`` used to refuse the job: Forge takes a LoRA only by its exact file name in a plain tag and leaves
any other spelling out of the picture without a word. Work being compiled gets the exact name in its prompt and in its
LoRA list, so Preview, the job and the request all say the same. A frozen job never comes through here.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from src.image_backends.exact_model_profile import zimage_lora_profile
from src.image_backends.forge_zimage_lora import spell_zimage_lora_name, spell_zimage_loras
from src.pipeline.njr_core_v26 import NormalizedJobRecord, WorkloadKind


def zimage_lora_name_parts(record: NormalizedJobRecord) -> dict[str, Any]:
    """The parts of ``record`` that change when its LoRA names are written exactly; empty for any other job.

    The compiler puts them into the record: it alone assembles one.
    """

    if record.workload_kind is not WorkloadKind.IMAGE:
        return {}
    prompt = record.positive_prompt or ""
    if "<" not in prompt:
        return {}
    profile = zimage_lora_profile(record.backend_options)
    if profile is None or not profile.max_loras:
        return {}
    written = spell_zimage_loras(profile, prompt)
    if written == prompt:
        return {}
    provenance = record.provenance
    info = provenance.txt2img_prompt_info
    if info is not None and info.final_prompt == prompt:
        info = replace(info, final_prompt=written)
    return {
        "workload": replace(record.workload, positive_prompt=written),
        "provenance": replace(
            provenance,
            lora_tags=tuple(
                replace(tag, name=spell_zimage_lora_name(profile, tag.name))
                for tag in provenance.lora_tags
            ),
            txt2img_prompt_info=info,
        ),
    }


__all__ = ["zimage_lora_name_parts"]
