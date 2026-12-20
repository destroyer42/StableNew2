"""VIDEO-01 part B: one experimental version per Wan, TI2V and Animate-2 workflow for ComfyUI v0.48.2.

Each new version is a copy of the version the picker offers today (the continuation workflow, never listed, copies
its non-cache 1.0.0), and VIDEO-01-HELPERS adds a copy of each of the two pose-cache versions (drive 1.5.0 and
continuation 1.1.0). Only version identity, qualification provenance and governance change, plus
``picker_default: false``, so it is never the picker's version on a v0.38.0 install. VIDEO-02 ran them: see
``COMFY_048_VALIDATED``. Nothing here reads a file at import.

``wan22_fun_control_5b_pose_i2v_v1`` is left out on purpose: it has one registered version, and a second one
would make ``WorkflowRegistry.get`` without a version raise instead of returning it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from typing import Final

from src.video.workflow_contracts import (
    WORKFLOW_GOVERNANCE_APPROVED,
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    WorkflowSpec,
)

COMFY_048_VERSION: Final = "0.48.2"
COMFY_048_REVISION: Final = "d17e3b67206f516a278a7b4b22bd312cdb0ec2ca"

#: (workflow id, version copied, new version)
COMFY_048_VERSIONS: Final = (
    ("wan22_ti2v_5b_i2v_v1", "1.6.0", "1.7.0"),
    ("wan22_ti2v_5b_i2v_720p_v1", "1.1.0", "1.2.0"),
    ("wan_animate2_prompt_i2v_v1", "1.3.0", "1.4.0"),
    ("wan_animate2_drive_i2v_v1", "1.4.0", "1.6.0"),
    ("wan_animate2_drive_continue_i2v_v1", "1.0.0", "1.2.0"),
    ("wan22_fun_control_5b_canny_i2v_v1", "1.1.0", "1.2.0"),
    ("wan22_i2v_a14b_4step_v1", "1.4.0", "1.5.0"),
    ("wan22_i2v_a14b_4step_ck_v1", "1.1.0", "1.2.0"),
    ("wan22_i2v_a14b_4step_full_picture_v1", "1.2.0", "1.3.0"),
    ("wan22_i2v_a14b_4step_full_picture_standard_v1", "1.1.0", "1.2.0"),
    ("wan22_i2v_a14b_flf_v1", "1.2.0", "1.3.0"),
    ("wan22_i2v_a14b_svi", "1.4.0", "1.5.0"),
    # VIDEO-01-HELPERS: the pose-cache versions of the v0.48.2 drive (1.6.0) and continuation (1.2.0).
    ("wan_animate2_drive_i2v_v1", "1.5.0", "1.7.0"),
    ("wan_animate2_drive_continue_i2v_v1", "1.1.0", "1.3.0"),
)


#: The copies that queued and completed on the owner's PC under this release (VIDEO-02, 2026-12-16), with what ran.
#: One run each unless stated; no output has been rated yet, so governance stays experimental and nothing is a default.
COMFY_048_VALIDATED: Final[Mapping[tuple[str, str], str]] = {
    ("wan22_ti2v_5b_i2v_v1", "1.7.0"): "121 frames",
    ("wan22_ti2v_5b_i2v_720p_v1", "1.2.0"): "49 frames",
    ("wan_animate2_prompt_i2v_v1", "1.4.0"): "41 frames",
    ("wan_animate2_drive_i2v_v1", "1.6.0"): "121 frames",
    ("wan_animate2_drive_i2v_v1", "1.7.0"): "41 frames",
    (
        "wan_animate2_drive_continue_i2v_v1",
        "1.2.0",
    ): "a second 81-frame segment, joined to 161 frames",
    (
        "wan_animate2_drive_continue_i2v_v1",
        "1.3.0",
    ): "a second 41-frame segment, joined to 81 frames",
    ("wan22_i2v_a14b_4step_v1", "1.5.0"): "49 frames",
    ("wan22_i2v_a14b_4step_ck_v1", "1.2.0"): "49 frames",
    ("wan22_i2v_a14b_4step_full_picture_v1", "1.3.0"): "81 frames, cold and warm",
    ("wan22_i2v_a14b_4step_full_picture_standard_v1", "1.2.0"): "49 frames",
    ("wan22_i2v_a14b_flf_v1", "1.3.0"): "49 frames",
    ("wan22_i2v_a14b_svi", "1.5.0"): "two 81-frame segments, joined to 161 frames",
}


#: COMFY-0482-APPROVE: validated copies whose base is experimental but whose clip the owner reviewed and passed
#: (2026-12-19: "these workflows all passed"). The TI2V 1.7.0 and A14B full-picture 1.3.0 copies are approved already
#: through their approved bases; the Animate drive 1.6.0 copy is approved here on its own.
COMFY_048_OWNER_APPROVED: Final = frozenset({("wan_animate2_drive_i2v_v1", "1.6.0")})


#: COMFY-0482-PICKER: the version the picker offers for each workflow with a run copy (see ``OWNER_PICKER_VERSIONS``).
COMFY_048_PICKER_VERSIONS: Final[Mapping[str, str]] = {
    "wan22_ti2v_5b_i2v_v1": "1.7.0",
    "wan22_ti2v_5b_i2v_720p_v1": "1.2.0",
    "wan_animate2_prompt_i2v_v1": "1.4.0",
    "wan_animate2_drive_i2v_v1": "1.6.0",
    "wan22_i2v_a14b_4step_v1": "1.5.0",
    "wan22_i2v_a14b_4step_ck_v1": "1.2.0",
    "wan22_i2v_a14b_4step_full_picture_v1": "1.3.0",
    "wan22_i2v_a14b_4step_full_picture_standard_v1": "1.2.0",
    "wan22_i2v_a14b_flf_v1": "1.3.0",
    "wan22_i2v_a14b_svi": "1.5.0",
}


def pairs_on_comfy_048(
    pairs: Mapping[tuple[str, str], tuple[str, str]],
) -> dict[tuple[str, str], tuple[str, str]]:
    """``pairs`` among base versions, restated between their v0.48.2 copies.

    A pair is restated only when both sides have a copy, so a v0.48.2 version never pairs with another runtime's."""

    copies = {(wid, base): (wid, version) for wid, base, version in COMFY_048_VERSIONS}
    return {
        copies[key]: copies[value]
        for key, value in pairs.items()
        if key in copies and value in copies
    }


def comfy_048_base(identity: tuple[object, object]) -> tuple[object, object]:
    """The workflow identity a v0.48.2 copy was made from, or the one given when it is not a copy."""

    return next(
        ((wid, base) for wid, base, version in COMFY_048_VERSIONS if (wid, version) == identity),
        identity,
    )


def _requalified(base: WorkflowSpec, version: str) -> WorkflowSpec:
    defaults = deepcopy(dict(base.backend_defaults))
    defaults["picker_default"] = False
    provenance = defaults["provenance"]
    provenance["qualification"] = (
        f"NOT QUALIFIED: VIDEO-01 version of {base.workflow_version} for ComfyUI {COMFY_048_VERSION}; "
        "offline tests only, no physical run (VIDEO-02)"
    )
    provenance["comfyui_version"] = COMFY_048_VERSION
    provenance["comfyui_revision"] = COMFY_048_REVISION
    return replace(
        base,
        workflow_version=version,
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{base.workflow_id}@{version}",
        governance_notes=(
            f"EXPERIMENTAL, per-job opt-in only (VIDEO-01): {base.workflow_version} declared for ComfyUI "
            f"{COMFY_048_VERSION}. NOT QUALIFIED: no physical run under that release."
        ),
        backend_defaults=defaults,
    )


def build_comfy_048_specs(published: Sequence[WorkflowSpec]) -> tuple[WorkflowSpec, ...]:
    by_key = {spec.registry_key: spec for spec in published}
    return tuple(
        _requalified(by_key[(workflow_id, base)], version)
        for workflow_id, base, version in COMFY_048_VERSIONS
    )


def mark_validated_on_comfy_048(specs: Sequence[WorkflowSpec]) -> tuple[WorkflowSpec, ...]:
    """``specs`` with the evidence recorded on exactly the versions that ran.

    Applied after every revision is built, so a later version made from one of these copies does not inherit it."""

    by_key = {spec.registry_key: spec for spec in specs}
    base_version = {(wid, version): base for wid, base, version in COMFY_048_VERSIONS}
    marked = []
    for spec in specs:
        ran = COMFY_048_VALIDATED.get(spec.registry_key)
        if ran is not None:
            defaults = deepcopy(dict(spec.backend_defaults))
            summary = (
                f"VALIDATED TO RUN on ComfyUI {COMFY_048_VERSION} (VIDEO-02, 2026-12-16): {ran}; "
                "completed on the owner's PC, output not yet rated"
            )
            defaults["provenance"]["qualification"] = summary
            base_key = (spec.workflow_id, base_version[spec.registry_key])
            base = by_key.get(base_key)
            base_approved = (
                base is not None and base.governance_state == WORKFLOW_GOVERNANCE_APPROVED
            )
            if spec.registry_key in COMFY_048_OWNER_APPROVED and not base_approved:
                spec = replace(
                    spec,
                    governance_state=WORKFLOW_GOVERNANCE_APPROVED,
                    governance_notes=(
                        f"APPROVED (owner, 2026-12-19: the ComfyUI {COMFY_048_VERSION} validation clip passed). "
                        f"{summary}."
                    ),
                    backend_defaults=defaults,
                )
            elif base is not None and base_approved:
                # COMFY-0482-PICKER: the copy of an approved version is the picker's version and keeps its governance,
                # so Make Video and the recommendation still find an approved workflow. A copy of an experimental
                # version stays experimental.
                spec = replace(
                    spec,
                    governance_state=WORKFLOW_GOVERNANCE_APPROVED,
                    governance_notes=f"APPROVED like {base.workflow_version} (owner, 2026-12-17: ComfyUI {COMFY_048_VERSION} is the default). {summary}.",
                    backend_defaults=defaults,
                )
            else:
                spec = replace(
                    spec,
                    governance_notes=f"EXPERIMENTAL, per-job opt-in only. {summary}.",
                    backend_defaults=defaults,
                )
        marked.append(spec)
    return tuple(marked)


__all__ = [
    "COMFY_048_OWNER_APPROVED",
    "COMFY_048_PICKER_VERSIONS",
    "COMFY_048_REVISION",
    "COMFY_048_VALIDATED",
    "COMFY_048_VERSION",
    "COMFY_048_VERSIONS",
    "build_comfy_048_specs",
    "comfy_048_base",
    "mark_validated_on_comfy_048",
    "pairs_on_comfy_048",
]
