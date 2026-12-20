"""Closed codes a receipt may carry as its ``detail`` (split from ``review_gateway_protocol``; names unchanged)."""

from __future__ import annotations

#: BUG-CONTINUE-CLIP: why a video has no job to continue from. A gateway without the ``clip_refusals`` feature refuses
#: an acknowledgement that names one, so it is sent ``provenance_unverified`` instead.
CLIP_REFUSALS = frozenset({"clip_job_unfinished", "clip_job_unknown", "clip_not_generated"})
#: Why an action could not be prepared or admitted (``receipt.detail``): closed codes, never compiler text.
DETAILS = (
    CLIP_REFUSALS
    | frozenset(
        {
            "not_an_image",
            "source_changed",
            "provenance_unverified",
            "recipe_not_variable",
            "model_unavailable",
            "not_registered",  # PHONE-RERUN: the recorded model or workflow version is no longer registered
            "model_family_refused",
            "adetailer_unavailable",
            "detector_unavailable",
            "operation_unsupported",
            "not_a_take",
            "choice_unavailable",
            "no_change",
            "prompt_required",
            "setting_unknown",
            "setting_invalid",
            "attest_required",
            "settings_stale",
            "control_unavailable",
            "assist_unavailable",
            "size_unsupported",
            "video_unavailable",
            "app_busy",
            "app_shutting_down",
            "compile_failed",
        }
    )
)
