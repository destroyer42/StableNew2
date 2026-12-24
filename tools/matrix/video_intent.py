"""MATRIX-M4: an intent for every runnable video cell, built offline as the batch inbox would build it.

A cell is ``compiled`` (the job's settings and their digest), ``refusal`` (the builder's own words) or
``needs_intent`` (a plain reason why the matrix cannot say what to ask for yet).  Nothing is queued, run or downloaded.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from types import ModuleType
from typing import Any

from tools.matrix.canonical import sha256_of
from tools.matrix.probe import CellResult

VIDEO_KIND = "video"
VIDEO_PROMPT = (
    "a still life of three ripe pears on a wooden table, the camera slowly moves closer, "
    "soft window light"
)
#: The cell that continues a finished clip; the clip is named when the batch is written (``run --clip``).
CONTINUE = "continue"
#: Features with no intent yet, and why.
NO_INTENT = {
    "flf": "needs an end picture; the matrix makes one test picture only",
    "driver": "needs a driving video; the matrix has no test clip",
    "audio": "needs sound settings; the matrix has no audio intent yet",
}
#: Audio workflows that make the sound themselves from the request: nothing has to be asked for.
OWN_SOUND = ("ltx25_distilled_i2v_audio_v1",)
#: Job settings that name a place on this PC, so they stay out of the digest.
_HOST_KEYS = ("path", "dir", "executable", "root")


def video_fields(feature: str, seed: int, product: ModuleType) -> dict[str, Any]:
    fields: dict[str, Any] = {"prompt": VIDEO_PROMPT, "seed": seed}
    if feature == "lora":
        fields["loras"] = [{"helper": product.helper_lora_id()}]
    elif feature == "smooth":
        fields["smooth"] = True
    elif feature == "seedvr2":
        fields["seedvr2"] = {"enabled": True}
    elif feature == CONTINUE:
        fields["smooth"] = False  # on by default for a continuation; the cell tests Continue alone
    return fields


def _no_scratch(text: str, scratch: Path) -> str:
    for form in (str(scratch), PureWindowsPath(scratch).as_posix(), repr(str(scratch))[1:-1]):
        text = text.replace(form, "<scratch>")
    return text


def _portable(value: Any, scratch: Path) -> Any:
    if isinstance(value, Mapping):
        return {
            str(k): _portable(v, scratch)
            for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
            if not any(word in str(k) for word in _HOST_KEYS)
        }
    if isinstance(value, (list, tuple)):
        return [_portable(v, scratch) for v in value]
    if isinstance(value, str):
        return _no_scratch(value, scratch)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)


def compile_video_cell(
    cell: CellResult,
    seed: int,
    source_path: Path,
    source_sha: str,
    scratch: Path,
    product: ModuleType,
) -> dict[str, Any]:
    """``{"intent", "job" + "job_digest" | "refusal" | "needs_intent"}`` for one video cell."""

    intent: dict[str, Any] = {
        "cell": cell.cell,
        "kind": VIDEO_KIND,
        "workflow_id": cell.workflow_id,
    }
    if cell.feature in NO_INTENT and not (
        cell.feature == "audio" and cell.workflow_id in OWN_SOUND
    ):
        return {"intent": intent, "needs_intent": NO_INTENT[cell.feature]}
    try:
        (workflow,) = product.video_workflows([cell.workflow_id])
        if "pose_video" in workflow.tags:
            return {"intent": intent, "needs_intent": NO_INTENT["driver"]}
        intent.update(
            workflow_version=workflow.version,
            fields=video_fields(cell.feature, seed, product),
            source="test_pattern",
            source_sha256=source_sha,
        )
        record = product.build_video_job(
            workflow_id=workflow.workflow_id,
            version=workflow.version,
            fields=intent["fields"],
            source=str(source_path),
            output_dir=str(scratch),
        )
    except Exception as exc:  # the product's own refusal, quoted; never worked round
        return {"intent": intent, "refusal": _no_scratch(f"{type(exc).__name__}: {exc}", scratch)}
    job = _portable(record.config["video_workflow"], scratch)
    if cell.feature == CONTINUE:
        # The continuation itself is built by the app from the clip; this is the engine's own job under it.
        del intent["source"], intent["source_sha256"]
        intent["needs_clip"] = True
        job = {**job, "continue_from": "<finished clip>"}
    return {
        "intent": intent,
        "job": job,
        "job_digest": sha256_of(job),
        "warnings": product.job_warnings(record),
    }


def video_inbox_intent(
    compiled: Mapping[str, Any], source: Path, clip: Path | None = None
) -> dict[str, Any]:
    """The inbox's ``video_workflow`` intent: one source picture, or the finished clip to continue, is one job."""

    intent = compiled["intent"]
    out = {
        "kind": "video_workflow",
        "workflow": intent["workflow_id"],
        "version": intent["workflow_version"],
        "fields": dict(intent["fields"]),
    }
    if intent.get("needs_clip"):
        if clip is None:
            raise ValueError(f"no clip to continue for {intent['cell']}")
        out["fields"]["continue_from"] = str(clip)
    else:
        out["sources"] = [str(source)]
    return out


def video_check_intent(compiled: Mapping[str, Any]) -> dict[str, Any]:
    """What the M2 checks compare with the clip's own metadata."""

    return {"mode": VIDEO_KIND, "workflow_id": compiled["intent"]["workflow_id"]}
