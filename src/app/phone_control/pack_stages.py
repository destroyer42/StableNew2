"""PHONE-PACK-STAGES: every stage a pack run's jobs will run, in words, from the jobs as compiled.

The compile reads the PC's settings when the run is asked for and again when it is queued, so a stage or a hires fix or
refiner switched on at the PC is named here even though the phone never set it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from src.pipeline.job_models_v2 import NormalizedJobRecord

_NAMES = {
    "txt2img": "Picture",
    "img2img": "Rework",
    "adetailer": "ADetailer",
    "upscale": "Upscale",
}


def _job_stages(record: NormalizedJobRecord) -> list[str]:
    config = dict(record.config or {})
    nested = config.get("txt2img")
    txt2img = {**config, **(nested if isinstance(nested, Mapping) else {})}
    refiner = str(txt2img.get("refiner_checkpoint") or "").strip()
    found: list[str] = []
    for stage in record.stage_chain_labels:
        found.append(_NAMES.get(stage, stage.replace("_", " ")))
        if stage != "txt2img":
            continue
        # Both are passes inside txt2img, not stages of their own.
        if txt2img.get("use_refiner") and refiner not in ("", "None"):
            found.append("Refiner")
        if txt2img.get("enable_hr") or txt2img.get("hires_enabled"):
            found.append("Hires fix")
    return found


def stages_line(records: Sequence[NormalizedJobRecord]) -> str:
    """ "Stages: Picture → Hires fix → Upscale." Rows that differ are each listed once."""

    chains = dict.fromkeys(" → ".join(_job_stages(record)) for record in records)
    return f"Stages: {' / '.join(chains)}."


__all__ = ["stages_line"]
