"""Which model name to start from when an old job's or picture's settings are used again.

The "Automatic" engine choice runs some models on ComfyUI under another name and saves both: ``{"chosen", "runs"}``. The
name that was chosen is the one to use again, because Automatic then judges the changed job afresh and work on the picture
can go to Forge. A model picked by hand keeps the name it was picked under, and so does every record without the two names.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.utils.image_metadata import resolve_model_vae_fields

#: In a job: ``provenance.metadata[ENGINE_CHOICE_KEY]["model"]`` (``src/pipeline/image_engine_choice.py`` writes it).
ENGINE_CHOICE_KEY = "image_engine_choice"
#: In a picture's manifest and embedded stage manifest: the same two names.
MODEL_CHOICE_KEY = "model_choice"


def model_choice_of(job_metadata: Any) -> dict[str, str] | None:
    """The two names a job's provenance metadata saved, or ``None`` (no mapping, an older job, or unreadable)."""

    choice = job_metadata.get(ENGINE_CHOICE_KEY) if isinstance(job_metadata, Mapping) else None
    names = choice.get("model") if isinstance(choice, Mapping) else None
    return _names(names)


def _names(value: Any) -> dict[str, str] | None:
    if not isinstance(value, Mapping):
        return None
    chosen, runs = value.get("chosen"), value.get("runs")
    if not (isinstance(chosen, str) and chosen and isinstance(runs, str) and runs):
        return None
    return {"chosen": chosen, "runs": runs}


def reused_model(model: str, names: Mapping[str, str] | None) -> str:
    """``model``, or the name that was chosen when ``model`` is only what Automatic called it on ComfyUI."""

    return names["chosen"] if names is not None and model == names["runs"] else model


def reused_model_and_vae(payload: dict[str, Any] | None) -> tuple[str, str]:
    """``resolve_model_vae_fields`` of a picture's metadata, with the model to use again."""

    model, vae = resolve_model_vae_fields(payload)
    manifest = payload.get("stage_manifest") if isinstance(payload, dict) else None
    recorded = manifest.get(MODEL_CHOICE_KEY) if isinstance(manifest, Mapping) else None
    return reused_model(model, _names(recorded)), vae


__all__ = [
    "ENGINE_CHOICE_KEY",
    "MODEL_CHOICE_KEY",
    "model_choice_of",
    "reused_model",
    "reused_model_and_vae",
]
