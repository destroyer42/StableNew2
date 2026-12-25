"""Operator-facing reason a non-empty queue is not dispatching.

A GPU device-loss quarantine, a WebUI outage hold and a runtime admission hold all leave jobs QUEUED and unchanged, so pausing, toggling
auto-run and Send Job appear to do nothing. This turns the queue's own ``dispatch_summary()`` projection into one
sentence for the queue panel. It reads only; it never releases or changes a hold.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from src.queue.serial_attempt_runtime import MAC_JOB_WAY_OUT, mac_age_words, mac_picture_words

logger = logging.getLogger(__name__)

GPU_HINT = "open Readiness and use 'Confirm GPU recovered...'"
WEBUI_HINT = "waiting for the WebUI to prove ready again"
FORGE_WAIT_HINT = "with autostart on, it starts by itself when their turn comes"
COMFY_HINT = "press Try again in the Queue panel, or close and reopen StableNew"
GPU_PROBE_HINT = "checked again every half minute; they go on by themselves once the card answers"
MAC_WAIT_HINT = "nothing was sent and they never run on this PC; StableNew asks again by itself, at most 10 minutes later"
MAC_AWAY_WORDS = "waiting because the Mac cannot be reached"
ROUTE_OFF_WORDS = "waiting for the Mac: its route is off, or its approval changed"
WORKER_HINT = (
    "they never run on this PC. In Engine Settings, open Mac pilot and press Save to start the Mac route "
    "with the same approval, or cancel them"
)
ADMISSION_HINT = (
    "released once a fresh check passes: by itself with auto-run on, otherwise on Send Job"
)


def format_dispatch_hold(summary: Mapping[str, Any] | None) -> str:
    """Return the hold sentence for a ``JobQueue.dispatch_summary()`` mapping, or ``""`` when nothing is held."""

    if not summary:
        return ""
    held_gpu = int(summary.get("held_gpu_loss") or 0)
    held_webui = int(summary.get("held_webui") or 0)
    held_admission = int(summary.get("held_admission") or 0)
    held_serial = int(summary.get("held_serial") or 0)
    held_worker = int(summary.get("held_worker") or 0)
    if max(held_gpu, held_webui, held_admission, held_serial, held_worker) <= 0:
        return ""
    eligible = int(summary.get("eligible") or 0)
    parts: list[str] = []
    if held_serial > 0:
        parts.append(
            f"{held_serial} waiting for the job on the Mac to end - if it does not end by itself, "
            f"{MAC_JOB_WAY_OUT}"
        )
        if summary.get("serial_age"):
            parts.append(str(summary["serial_age"]))
        if summary.get("serial_hold"):
            parts.append(str(summary["serial_hold"]).rstrip("."))
    held_mac_wait = min(int(summary.get("held_mac_wait") or 0), held_worker)
    if held_mac_wait > 0:
        parts.append(f"{held_mac_wait} {MAC_AWAY_WORDS} ({MAC_WAIT_HINT})")
        held_worker -= held_mac_wait
    if held_worker > 0:
        parts.append(f"{held_worker} {ROUTE_OFF_WORDS} ({WORKER_HINT})")
    if held_gpu > 0:
        parts.append(f"{held_gpu} held by the GPU device-loss quarantine of this PC - {GPU_HINT}")
    held_probe = int(summary.get("held_gpu_probe") or 0)
    if held_probe > 0:
        reason = (summary.get("gpu_probe_hold") or {}).get("reason") or "no reason given"
        parts.append(f"{held_probe} held because {reason} (on this PC; {GPU_PROBE_HINT})")
        held_admission = (
            0  # it covers every GPU job; a hold underneath shows once the card has answered
        )
    held_comfy = int(summary.get("held_comfy") or 0) if held_admission > 0 else 0
    if held_comfy > 0:
        reason = (summary.get("comfy_hold") or {}).get("reason") or "no reason given"
        parts.append(f"{held_comfy} held because ComfyUI is failing - {reason} ({COMFY_HINT})")
    held_model = int(summary.get("held_model") or 0) if held_admission > 0 else 0
    if held_model > 0:
        reasons = "; ".join(str(hold.get("reason")) for hold in summary.get("model_holds") or ())
        parts.append(
            f"{held_model} held because one model keeps failing - {reasons} ({COMFY_HINT})"
        )
    if held_admission > held_comfy + held_model:
        hold = summary.get("admission_hold") or {}
        hold = {} if hold.get("model") else hold  # told above; it does not hold these jobs
        reason = hold.get("reason") or "no reason given"
        cause, hint = "the image runtime refused new work", ADMISSION_HINT
        if hold.get("until_restart") and hold.get("webui_only"):
            cause, hint = "Forge keeps failing", COMFY_HINT
        parts.append(
            f"{held_admission - held_comfy - held_model} held because {cause} - {reason} ({hint})"
        )
    if held_webui > 0 and (summary.get("hold") or {}).get("reason") == "startup_unverified":
        parts.append(f"{held_webui} waiting for Forge - {FORGE_WAIT_HINT}")
    elif held_webui > 0:
        parts.append(f"{held_webui} held by a WebUI outage - {WEBUI_HINT}")
    if (
        int(summary.get("eligible_mac") or 0) > 0
        and max(held_gpu, held_probe, held_admission, held_webui) > 0
    ):
        parts.append("this problem is on this PC only, so jobs for the Mac go on")
    lead = "Dispatch is held" if eligible <= 0 else f"{eligible} can still run; some jobs are held"
    return f"{lead}: " + "; ".join(parts)


def describe_dispatch_hold(queue: Any) -> str:
    """Read the queue's dispatch summary and format it; any failure yields ``""`` (this is display only)."""

    summary_of = getattr(queue, "dispatch_summary", None)
    if not callable(summary_of):
        return ""
    try:
        return format_dispatch_hold(
            {
                **summary_of(),
                "serial_hold": mac_picture_words(queue),
                "serial_age": mac_age_words(queue),
            }
        )
    except Exception:
        logger.exception("Dispatch hold summary unavailable")
        return ""


__all__ = ["describe_dispatch_hold", "format_dispatch_hold"]
