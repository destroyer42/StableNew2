"""LIMITS-VIDEO (2026-12-08): new workflow versions that only widen an envelope.

The owner's limits decision of 2026-12-07: a limit that came from a first test, not from the model, warns instead of
refusing.  Each revision here is a published version with the same graph, files, runtime and launch mode.  What changes:

* clip length (audit rows V1, V2 and V5): up to :data:`VIDEO_FRAME_GUARD` frames, with a warning above the longest
  length that has been run (``run_up_to`` in the frame count policy, read by ``workflow_frame_count``);
* clip length on the Animate-2 prompt workflow (V3): 121 frames, like the driven one, warning above 81;
* frame size on the two A14B ids that still had two sizes (V7): the full-picture family, warning for an unrun size.

VIDEO-LIMITS-WARN (2026-12-14, "video limits: yes warn") does the same for the limits four versions had carried or
inherited (:data:`WARN_REVISIONS`): the Fun Control 49-frame cap, the A14B 3-pass 121-frame cap, and the two sizes of
TI2V-5B, Animate-2 prompt, Fun Control and A14B 3-pass.

Published versions stay byte-identical, so a stored job is judged by its own version.
"""

from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any

from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_ASPECT_TARGETS,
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
#: The full-picture shapes on TI2V-5B's VAE grid: its latent node takes width and height in steps of 32.
_TI2V_5B_SHAPE_SIZES = (
    (480, 832),
    (512, 768),
    (544, 736),
    (640, 640),
    (736, 544),
    (768, 512),
    (832, 480),
)


@dataclass(frozen=True, slots=True)
class LimitRevision:
    workflow_id: str
    base_version: str
    version: str
    #: The longest clip anyone has run on this model and size class; longer ones warn and run.  None leaves the
    #: base version's length policy as it is.
    run_up_to: int | None
    #: None keeps the base version's wait.
    history_timeout_seconds: int | None
    advisory_above: int | None = None
    full_picture_sizes: bool = False
    maximum: int = VIDEO_FRAME_GUARD
    #: The sizes a version with two sizes now offers, chosen by the source's shape; the two warn about no other.
    warn_sizes: tuple[tuple[int, int], ...] = ()
    decision: str = "LIMITS-VIDEO, 2026-12-08"
    #: Idle seconds the owned ComfyUI stays up after a successful job (``keep_warm_between_jobs_seconds``); None
    #: leaves the base version's runtime policy as it is.
    keep_warm_seconds: int | None = None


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


# KEEPWARM-TI2V (owner request 2026-12-18; experiment E1 on 1.6.0, 3 pairs): with 120 s of idle grace the second
# back-to-back job took a median 76.6 s against 94.5 s (18.9 % faster, faster in 3 of 3 pairs, peak commit 70.6 %).
# Same mechanism as WAN_A14B_KEEP_WARM_SECONDS. The ComfyUI v0.48.2 copy of 1.6.0 and 1.8.0 inherit it.
TI2V_5B_KEEP_WARM_SECONDS = 120

LIMIT_REVISIONS: tuple[LimitRevision, ...] = (
    # TI2V-5B: 121 frames at 480x832 completed on 2026-12-08 (GPU-BATCH-1208); nothing over 81 has run at 720p.
    LimitRevision(
        "wan22_ti2v_5b_i2v_v1",
        "1.3.0",
        "1.6.0",
        121,
        1800,
        advisory_above=81,
        keep_warm_seconds=TI2V_5B_KEEP_WARM_SECONDS,
    ),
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


def _warn_revision(
    workflow_id: str,
    base: str,
    version: str,
    *,
    sizes: tuple[tuple[int, int], ...],
    run_up_to: int | None = None,
    timeout: int | None = None,
) -> LimitRevision:
    return LimitRevision(
        workflow_id,
        base,
        version,
        run_up_to=run_up_to,
        history_timeout_seconds=timeout,
        warn_sizes=sizes,
        decision="VIDEO-LIMITS-WARN, 2026-12-14",
    )


#: Bases include the ComfyUI v0.48.2 copies, so these are built after them.
WARN_REVISIONS: tuple[LimitRevision, ...] = (
    _warn_revision("wan22_ti2v_5b_i2v_v1", "1.7.0", "1.8.0", sizes=_TI2V_5B_SHAPE_SIZES),
    _warn_revision("wan_animate2_prompt_i2v_v1", "1.4.0", "1.5.0", sizes=WAN_A14B_ASPECT_TARGETS),
    _warn_revision(
        "wan22_fun_control_5b_canny_i2v_v1",
        "1.2.0",
        "1.3.0",
        sizes=_TI2V_5B_SHAPE_SIZES,
        run_up_to=49,
        timeout=1800,
    ),
    _warn_revision(
        WAN_A14B_ID,
        "1.8.0",
        "1.9.0",
        sizes=WAN_A14B_ASPECT_TARGETS,
        run_up_to=121,
        timeout=2400,
    ),  # VIDEO-LIMITS-A14B-OLD: the same for the other two motion versions that still refused past 121 frames.
    # 1.6.0 is 1.8.0's three-pass graph and 1.7.0 is 1.4.0's graph (1.0.0 with the 260412 LoRAs), and both of those
    # take the seven sizes, so the sizes apply here too.
    _warn_revision(
        WAN_A14B_ID,
        "1.6.0",
        "1.13.0",
        sizes=WAN_A14B_ASPECT_TARGETS,
        run_up_to=121,
        timeout=2400,
    ),
    _warn_revision(
        WAN_A14B_ID,
        "1.7.0",
        "1.14.0",
        sizes=WAN_A14B_ASPECT_TARGETS,
        run_up_to=121,
        timeout=2400,
    ),
)


def _with_warn_sizes(defaults: dict[str, Any], sizes: tuple[tuple[int, int], ...]) -> str:
    preparation = defaults["source_preparation"]
    preparation["aspect_targets"] = [{"width": width, "height": height} for width, height in sizes]
    preparation["run_sizes"] = [
        {"width": width, "height": height} for width, height in _A14B_FIRST_SIZES
    ]
    # ``workflow_warnings`` words the warning without claiming that these two were physically run.
    preparation["run_sizes_were_the_limit"] = True
    listed = ", ".join(f"{width}x{height}" for width, height in sizes)
    defaults["operator_projection"]["fixed_settings"]["geometry"] = (
        f"from the source's shape: {listed}. Any size other than 480x832 and 832x480 warns and runs."
    )
    return "seven sizes by the start image's shape; other than 480x832 and 832x480 warns"


def build_limit_revision(base: WorkflowSpec, revision: LimitRevision) -> WorkflowSpec:
    defaults = deepcopy(base.backend_defaults)
    changes: list[str] = []
    description = base.description
    if revision.run_up_to is not None:
        policy = defaults["frame_count_policy"]
        # Motion presets stop at the base version's longest: lifting the cap lets a person choose a longer clip, it
        # does not make a preset choose one.
        policy["preset_maximum"] = policy["maximum"]
        policy["maximum"] = revision.maximum
        policy["run_up_to"] = revision.run_up_to
        if revision.advisory_above is not None:
            policy["advisory_above"] = revision.advisory_above
        length = f"up to {revision.maximum} frames; longer than {revision.run_up_to} frames has not been run and warns"
        defaults["operator_projection"]["fixed_settings"]["length"] = length
        changes.append(length)
    if revision.history_timeout_seconds is not None:
        defaults["history_timeout_seconds"] = revision.history_timeout_seconds
    if revision.keep_warm_seconds is not None:
        defaults["runtime_policy"]["keep_warm_between_jobs_seconds"] = revision.keep_warm_seconds
        changes.append(f"the owned runtime kept warm {revision.keep_warm_seconds} s between jobs")
    if revision.full_picture_sizes:
        with_full_picture_sizes(
            defaults,
            run_sizes=_A14B_FIRST_SIZES,
            run_note="Run on this workflow so far: 480x832, 832x480; any other size warns and runs.",
        )
        description += " The size follows the start image's shape (seven sizes); a size not yet run here warns and runs."
        changes.append("the seven full-picture sizes")
    if revision.warn_sizes:
        changes.append(_with_warn_sizes(defaults, revision.warn_sizes))
        description += (
            " The size follows the start image's shape (seven sizes); a new size warns and runs."
        )
    change = "; ".join(changes)
    return replace(
        base,
        workflow_version=revision.version,
        description=description,
        pinned_revision=f"catalog:{base.workflow_id}@{revision.version}",
        governance_notes=(
            f"{base.governance_notes} {revision.version} ({revision.decision}) is {revision.base_version} with "
            f"{change}. Graph, files and launch mode are unchanged; nothing new is rated."
        ),
        backend_defaults=defaults,
    )


def build_limit_revision_specs(
    specs: Iterable[WorkflowSpec], revisions: tuple[LimitRevision, ...] = LIMIT_REVISIONS
) -> tuple[WorkflowSpec, ...]:
    """The revisions of ``specs``, which must hold every base version."""

    published = {(spec.workflow_id, spec.workflow_version): spec for spec in specs}
    return tuple(
        build_limit_revision(published[(revision.workflow_id, revision.base_version)], revision)
        for revision in revisions
    )


__all__ = [
    "LIMIT_REVISIONS",
    "TI2V_5B_KEEP_WARM_SECONDS",
    "VIDEO_FRAME_GUARD",
    "WARN_REVISIONS",
    "LimitRevision",
    "build_limit_revision",
    "build_limit_revision_specs",
]
