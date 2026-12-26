"""Every top-level name a Video Workflow form may carry (VIDEO-SUBMIT-UNKNOWN).

``VideoWorkflowNjrBuilder`` reads the form by name, so a name it does not know used to be dropped without a word: the
job ran as if the setting had never been sent.  It is now refused by name and nothing is queued.

A caller that sends a new top-level name adds it here.  A name that stops being read but can still arrive from
something saved (a recipe, a storyboard, a replayed form) stays here, with a comment saying why.  Names inside
``operator_controls`` and the other blocks are checked by their own readers.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.video.workflow_controls import OPERATOR_CONTROLS_KEY, operator_controls

VIDEO_FORM_FIELDS = frozenset(
    {
        # the engine and the pictures
        "workflow_id",
        "workflow_version",
        "source_image_path",
        "end_anchor_path",
        "mid_anchor_paths",
        # what to make
        "prompt",
        "negative_prompt",
        "seed",
        "frame_count",
        "motion_profile",
        "output_route",
        OPERATOR_CONTROLS_KEY,
        # nested blocks, and the flat spellings the builder also reads in their place
        "camera_intent",
        "camera_preset",
        "camera_strength",
        "controlnet",
        "controlnet_model",
        "controlnet_weight",
        "controlnet_guidance_start",
        "controlnet_guidance_end",
        "depth_input",
        "depth_mode",
        "depth_path",
        # driving video
        "pose_video_path",
        "prepared_motion_source",
        "motion_source_preparation_blocked",
        "motion_alignment_outcome",
        "motion_library_asset",
        "driver_length_mode",
        "driver_lead_in_s",
        # finishing and LoRAs
        "interpolation",
        "cut_interpolation",  # a sequence smooths only its assembled cut
        "finishing",
        "helper_loras",
        "ltx_loras",
        # consent and provenance
        "experimental_opt_in",
        "warning_surface",
        "licence_attestation",
        "motion_intent",
        "rerun_lineage",
        "recipe",
        "continuity_link",
        "continuity_pack",
        "continuity_pack_id",
        "continuity_pack_name",
        "continuity_pack_summary",
        # carried by one surface on the form it hands over; the builder does not read them
        "source_lineage",  # Make Video's parent ids, taken off before the job is built
        "helper_rows",  # PC Try variants: which of its two rows each helper LoRA is in
        "motion_alignment",  # an eval suite arm's choice to apply its case's alignment
        "_preview_reference_path",  # PC Preview plan: the one picture the plan is for
        "_stable_new_submission_projection",  # what submit writes back onto the form
    }
)


def unknown_field_error(spec: Any, form_data: Mapping[str, Any]) -> str | None:
    """Why the form cannot be used because it names something no reader knows, or ``None``."""

    unknown = sorted(str(name) for name in form_data if name not in VIDEO_FORM_FIELDS)
    if not unknown:
        return None
    message = f"Unknown video setting(s): {', '.join(unknown)}. Nothing was queued."
    controls = {control["name"] for control in operator_controls(spec)}
    misplaced = [name for name in unknown if name in controls]
    if misplaced:
        engine = getattr(spec, "display_name", None) or getattr(spec, "workflow_id", "this engine")
        message += f" {', '.join(misplaced)}: a control of '{engine}', to be sent inside {OPERATOR_CONTROLS_KEY}."
    return message


__all__ = ["VIDEO_FORM_FIELDS", "unknown_field_error"]
