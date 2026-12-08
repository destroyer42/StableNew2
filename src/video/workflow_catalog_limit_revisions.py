"""LIMITS-VIDEO (2026-12-08): new workflow versions that only widen an envelope.

The owner's limits decision of 2026-12-07: a limit that came from a first test, not from the model, warns instead of
refusing.  Each revision here is a published version with the same graph, files, runtime and launch mode.  What changes:

* clip length (audit rows V1, V2 and V5): up to :data:`VIDEO_FRAME_GUARD` frames, with a warning above the longest
  length that has been run (``run_up_to`` in the frame count policy, read by ``workflow_frame_count``);
* clip length on the Animate-2 prompt workflow (V3): 121 frames, like the driven one, warning above 81;
* frame size on the two A14B ids that still had two sizes (V7): the full-picture family, warning for an unrun size.

Published versions stay byte-identical, so a stored job is judged by its own version.
"""

from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass, replace

from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_CK_LAUNCH_ID,
    WAN_A14B_CK_LIMITS_VERSION,
    WAN_A14B_FLF_ID,
    WAN_A14B_FLF_LIMITS_VERSION,
    WAN_A14B_FULL_PICTURE_ID,
    WAN_A14B_FULL_PICTURE_LIMITS_VERSION,
    WAN_A14B_FULL_PICTURE_STANDARD_ID,
    WAN_A14B_ID,
    WAN_A14B_LIMITS_VERSION,
    WAN_A14B_STANDARD_LIMITS_VERSION,
    with_full_picture_sizes,
)
from src.video.workflow_contracts import WorkflowSpec

#: The longest clip a lifted workflow accepts (about 10 s at 24 fps, 15 s at 16 fps).  A guard against a mistyped
#: count, not a model limit; it fits both the 4n+1 (Wan) and 8n+1 (LTX-2.5) grids.
VIDEO_FRAME_GUARD = 241
#: The two sizes the published base and CK A14B workflows ran.
_A14B_FIRST_SIZES = ((480, 832), (832, 480))


@dataclass(frozen=True, slots=True)
class LimitRevision:
    workflow_id: str
    base_version: str
    version: str
    #: The longest clip anyone has run on this model and size class; longer ones warn and run.
    run_up_to: int
    history_timeout_seconds: int
    advisory_above: int | None = None
    full_picture_sizes: bool = False
    maximum: int = VIDEO_FRAME_GUARD


def _a14b(workflow_id: str, base: str, version: str, *, sizes: bool = False) -> LimitRevision:
    return LimitRevision(
        workflow_id,
        base,
        version,
        run_up_to=121,
        history_timeout_seconds=2400,
        full_picture_sizes=sizes,
    )


def _ltx(workflow_id: str, base: str, version: str) -> LimitRevision:
    return LimitRevision(workflow_id, base, version, run_up_to=121, history_timeout_seconds=3600)


LIMIT_REVISIONS: tuple[LimitRevision, ...] = (
    # TI2V-5B: 121 frames at 480x832 completed on 2026-12-08 (GPU-BATCH-1208); nothing over 81 has run at 720p.
    LimitRevision("wan22_ti2v_5b_i2v_v1", "1.3.0", "1.6.0", 121, 1800, advisory_above=81),
    LimitRevision("wan22_ti2v_5b_i2v_720p_v1", "1.0.0", "1.1.0", 81, 3600, advisory_above=81),
    # Animate-2 prompt: the driven workflow ran 121 frames; this graph has not run more than 81.
    LimitRevision(
        "wan_animate2_prompt_i2v_v1", "1.2.0", "1.3.0", 81, 1800, advisory_above=81, maximum=121
    ),
    _a14b(WAN_A14B_ID, "1.0.0", WAN_A14B_LIMITS_VERSION, sizes=True),
    _a14b(WAN_A14B_CK_LAUNCH_ID, "1.0.0", WAN_A14B_CK_LIMITS_VERSION, sizes=True),
    _a14b(WAN_A14B_FULL_PICTURE_ID, "1.1.0", WAN_A14B_FULL_PICTURE_LIMITS_VERSION),
    _a14b(WAN_A14B_FULL_PICTURE_STANDARD_ID, "1.0.0", WAN_A14B_STANDARD_LIMITS_VERSION),
    _a14b(WAN_A14B_FLF_ID, "1.1.0", WAN_A14B_FLF_LIMITS_VERSION),
    _a14b("wan22_i2v_a14b_svi", "1.3.0", "1.4.0"),
    _ltx("ltx25_distilled_i2v_v1", "1.1.0", "1.2.0"),
    _ltx("ltx25_distilled_i2v_audio_v1", "1.1.0", "1.2.0"),
    _ltx("ltx25_distilled_flf_v1", "1.0.0", "1.1.0"),
)


def build_limit_revision(base: WorkflowSpec, revision: LimitRevision) -> WorkflowSpec:
    defaults = deepcopy(base.backend_defaults)
    policy = defaults["frame_count_policy"]
    # Motion presets stop at the base version's longest: lifting the cap lets a person choose a longer clip, it does
    # not make a preset choose one.
    policy["preset_maximum"] = policy["maximum"]
    policy["maximum"] = revision.maximum
    policy["run_up_to"] = revision.run_up_to
    if revision.advisory_above is not None:
        policy["advisory_above"] = revision.advisory_above
    defaults["history_timeout_seconds"] = revision.history_timeout_seconds
    change = f"up to {revision.maximum} frames; longer than {revision.run_up_to} frames has not been run and warns"
    defaults["operator_projection"]["fixed_settings"]["length"] = change
    description = base.description
    if revision.full_picture_sizes:
        with_full_picture_sizes(
            defaults,
            run_sizes=_A14B_FIRST_SIZES,
            run_note="Run on this workflow so far: 480x832, 832x480; any other size warns and runs.",
        )
        description += " The size follows the start image's shape (seven sizes); a size not yet run here warns and runs."
        change += "; the seven full-picture sizes"
    return replace(
        base,
        workflow_version=revision.version,
        description=description,
        pinned_revision=f"catalog:{base.workflow_id}@{revision.version}",
        governance_notes=(
            f"{base.governance_notes} {revision.version} (LIMITS-VIDEO, 2026-12-08) is {revision.base_version} with "
            f"{change}. Graph, files and launch mode are unchanged; nothing new is rated."
        ),
        backend_defaults=defaults,
    )


def build_limit_revision_specs(specs: Iterable[WorkflowSpec]) -> tuple[WorkflowSpec, ...]:
    """The revisions of ``specs``, which must hold every base version."""

    published = {(spec.workflow_id, spec.workflow_version): spec for spec in specs}
    return tuple(
        build_limit_revision(published[(revision.workflow_id, revision.base_version)], revision)
        for revision in LIMIT_REVISIONS
    )


__all__ = [
    "LIMIT_REVISIONS",
    "VIDEO_FRAME_GUARD",
    "LimitRevision",
    "build_limit_revision",
    "build_limit_revision_specs",
]
