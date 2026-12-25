"""KLEIN-FACE-PASS: a pack run's own switch for the face pass of FLUX.2 Klein on ComfyUI (not yet proven).

It is a run setting that also switches the face pass stage, for that one run: the PC's setting and the pack stay as they are.
"""

from __future__ import annotations

from collections.abc import Container, Mapping
from typing import Any

from src.app.phone_control.descriptors import entry
from src.image_backends.comfy_klein_profile import KleinComfyProfileError, runs_klein_face_pass
from src.pipeline import klein_face_pass
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.njr_core_v26 import thaw_json
from src.prompting.pack_model_settings import KLEIN_FACE_PASS

KEY = KLEIN_FACE_PASS
LABEL = klein_face_pass.SWITCH_LABEL


def form_entry() -> dict[str, Any]:
    return entry(
        KEY,
        LABEL,
        "toggle",
        help="Klein redraws faces and hands itself, on ComfyUI only. Not yet compared. Off: as before.",
    )


def ran(record: NormalizedJobRecord) -> bool:
    """Whether a compiled job runs it."""

    return runs_klein_face_pass(
        thaw_json(record.workload.backend_options), record.stage_chain_labels
    )


def plain_stages(asked: Container[str]) -> tuple[tuple[str, bool], ...]:
    """Klein refuses a pack's face pass without this setting, so "before" is the run without the stage."""

    return (("adetailer", False),) if KEY in asked else ()


def own_stage(values: Mapping[str, Any]) -> dict[str, bool]:
    """The switch is the whole answer for the face pass stage, whatever the stage's own switch says."""

    return {"adetailer": bool(values[KEY])} if KEY in values else {}


__all__ = [
    "KEY",
    "LABEL",
    "KleinComfyProfileError",
    "form_entry",
    "own_stage",
    "plain_stages",
    "ran",
]
