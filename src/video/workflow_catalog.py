"""Assemble the versioned Comfy catalog with governance, dependencies, and runtime policies."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import Any

from src.video.workflow_catalog_animate2_frames import build_animate2_frames_specs
from src.video.workflow_catalog_comfy_048 import build_comfy_048_specs, mark_validated_on_comfy_048
from src.video.workflow_catalog_fun_control import (
    build_fun_control_spec,
    build_fun_control_trial_spec,
)
from src.video.workflow_catalog_fun_control_pose import build_fun_control_pose_spec
from src.video.workflow_catalog_hunyuan15 import build_hunyuan15_specs
from src.video.workflow_catalog_limit_revisions import (
    WARN_REVISIONS,
    build_limit_revision_specs,
)
from src.video.workflow_catalog_ltx25 import build_ltx25_specs
from src.video.workflow_catalog_ltx25_flf import build_ltx25_flf_specs
from src.video.workflow_catalog_ltx25_lora import build_ltx25_lora_specs
from src.video.workflow_catalog_wan_a14b import build_wan_a14b_specs
from src.video.workflow_catalog_wan_a14b_camera import build_wan_a14b_camera_specs
from src.video.workflow_catalog_wan_a14b_long import build_wan_a14b_long_specs
from src.video.workflow_catalog_wan_a14b_motion import (
    build_wan_a14b_motion_specs,
    build_wan_a14b_three_pass_clean_spec,
)
from src.video.workflow_catalog_wan_a14b_svi import build_wan_a14b_svi_specs
from src.video.workflow_catalog_wan_a14b_svi_pro import build_wan_a14b_svi_pro_specs
from src.video.workflow_catalog_wan_a14b_ttm import build_wan_a14b_ttm_specs
from src.video.workflow_catalog_wan_animate2 import build_wan_animate2_specs
from src.video.workflow_catalog_wan_magref import build_wan_magref_spec
from src.video.workflow_catalog_wan_move import build_wan_move_spec
from src.video.workflow_contracts import (
    WORKFLOW_CAP_LOCAL_PROCESS_REQUIRED,
    WORKFLOW_GOVERNANCE_APPROVED,
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    WorkflowDependencySpec,
    WorkflowInputBinding,
    WorkflowOutputBinding,
    WorkflowSpec,
)
from src.video.workflow_graph_experiments import build_graph_experiment_specs


def build_builtin_workflow_specs() -> tuple[WorkflowSpec, ...]:
    fun_control_published = build_fun_control_spec(_build_wan22_ti2v_5b_i2v_v1_3())
    fun_control_trial = build_fun_control_trial_spec(fun_control_published)
    published = (
        _build_wan22_ti2v_5b_i2v_v1(),
        _build_wan22_ti2v_5b_i2v_v1_1(),
        _build_wan22_ti2v_5b_i2v_v1_2(),
        _build_wan22_ti2v_5b_i2v_v1_3(),
        _build_wan22_ti2v_5b_i2v_v1_4(),
        _build_wan22_ti2v_5b_i2v_v1_5(),
        _build_wan22_ti2v_5b_i2v_720p_v1(),
        *build_wan_animate2_specs(),
        fun_control_published,
        fun_control_trial,
        build_fun_control_pose_spec(fun_control_trial),
        *build_wan_a14b_specs(),
        *build_wan_a14b_motion_specs(),
        *build_wan_a14b_long_specs(),
        *build_wan_a14b_svi_specs(),
        *build_wan_a14b_ttm_specs(),  # VIDEO-10A: experimental Time-to-Move
        *build_wan_a14b_camera_specs(),  # UNI3C-MORE-MOVES: experimental camera moves
        *build_wan_a14b_svi_pro_specs(),  # VIDEO-05A: experimental SVI 2.0 Pro
        *build_hunyuan15_specs(),
        *build_ltx25_specs(),
        *build_ltx25_flf_specs(),
        build_wan_magref_spec(),  # VIDEO-07A: experimental reference canvas
        build_wan_move_spec(),  # MOVE-A: hidden; needs drawn paths
    )
    revised = (*published, *build_limit_revision_specs(published))
    copied = (*revised, *build_comfy_048_specs(revised))
    copied = (*copied, *build_animate2_frames_specs(copied))
    warned = (*copied, *build_limit_revision_specs(copied, WARN_REVISIONS))
    # WAN-THREE-PASS-CLEAN: copies the three-pass version that has the longer clips and the seven sizes.
    warned = (*warned, build_wan_a14b_three_pass_clean_spec(warned))
    # VIDEO-LORA-LTX25: the LoRA versions copy the newest LTX-2.5 versions, so they come last.
    marked = mark_validated_on_comfy_048((*warned, *build_ltx25_lora_specs(warned)))
    # VIDEO-ADAPT-130: reviewed graphs beside their approved baseline, so they follow its approval.
    return (*marked, *build_graph_experiment_specs(marked))


__all__ = [
    "WAN22_720P_VERSION",
    "WAN22_720P_WORKFLOW_ID",
    "WAN22_720P_WORKFLOW_VERSION",
    "WAN22_LONG_FRAME_COUNT_POLICY",
    "WAN22_LONG_HISTORY_TIMEOUT_SECONDS",
    "WAN22_LONG_VERSION",
    "WAN22_WORKFLOW_ID",
    "WAN22_FRAMES_VERSION",
    "WAN22_RUNTIME_PROVENANCE",
    "WAN22_RUNTIME_VERSION",
    "build_builtin_workflow_specs",
]


# --- Wan2.2 TI2V-5B prompt-directed image-to-video (PR-VID-130; 1.2.0 APPROVED, PR-VID-GOV-316) --
# Promoted unchanged from the graph qualified in PR-VID-110 (tools/qualification/vid110/
# workflows.py::build_lane_a, operator-media geometry).  Stock ComfyUI 0.3.65 nodes only; the
# three model files are pinned by name, upstream revision and sha256.  Prompt-directed I2V only:
# no end/mid anchors, no control or pose video, and no identity-preservation claim.
#
# Governance (owner decision D1, 2026-10-20): only the newest version, WAN22_RUNTIME_VERSION, is
# ``approved``.  A published version's spec is pinned byte for byte, governance included
# (tests/video/test_pr_comfy_runtime_100_workflow_versions.py), so 1.0.0 and 1.1.0 stay
# ``experimental``; a stored job that names them replays under the opt-in it recorded.
WAN22_UPSTREAM_REPO = "Comfy-Org/Wan_2.2_ComfyUI_Repackaged"
WAN22_UPSTREAM_REVISION = "c4f60d30c55a624e35427060fdd217579a6c1d77"
WAN22_MODEL_FILES = (
    (
        "wan22_unet",
        "wan2.2_ti2v_5B_fp16.safetensors",
        "UNETLoader.unet_name",
        "456f901338bd9eadbded3828b819109a9b68e8a525ca5cf8d0049a69fcfeca1e",
    ),
    (
        "wan22_text_encoder",
        "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
        "CLIPLoader.clip_name",
        "c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68",
    ),
    (
        "wan22_vae",
        "wan2.2_vae.safetensors",
        "VAELoader.vae_name",
        "e40321bd36b9709991dae2530eb4ac303dd168276980d3e9bc4b6e2b75fed156",
    ),
)
WAN22_STOCK_NODES = (
    "UNETLoader",
    "CLIPLoader",
    "VAELoader",
    "ModelSamplingSD3",
    "CLIPTextEncode",
    "LoadImage",
    "Wan22ImageToVideoLatent",
    "KSampler",
    "VAEDecode",
    "CreateVideo",
    "SaveVideo",
)
# The frames-out revision ends in SaveImage: Comfy writes lossless PNG frames and StableNew encodes
# them (PR-VID-WAN-324), so CreateVideo and SaveVideo are not part of its dependency set.
WAN22_FRAMES_STOCK_NODES = (
    *(node for node in WAN22_STOCK_NODES if node not in ("CreateVideo", "SaveVideo")),
    "SaveImage",
)
WAN22_DEFAULT_NEGATIVE = (
    "static, still image, blurry, low quality, worst quality, extra limbs, extra fingers, "
    "deformed hands, distorted body, cropped, watermark, subtitles"
)


# Frame-length envelope for the variable-length TI2V-5B revision.  Wan's VAE compresses time by
# 4, so a legal length is 4n+1.  49 is the PR-VID-110 qualified length; the maximum is the
# longest length accepted on the target workstation in PR-VID-190 real acceptance.  FPS stays
# fixed at the qualified 24 and is not an operator knob.
WAN22_FRAME_COUNT_POLICY = {
    "default": 49,
    "minimum": 17,
    "maximum": 81,
    "step": 4,
    "offset": 1,
    "fps": 24,
}
# LIM-LONG (LIMITS-AUDIT V2): 1.5.0 is the 1.3.0 frames-out graph with the maximum raised to 121 frames (5.0 s at 24 fps,
# the length the model card's own examples use).  17..81 stays the envelope of every earlier version, so a stored job
# replays on the length it froze.  Lengths above 81 show the long-clip advisory (``advisory_above``, read by
# src/video/workflow_frame_count.py): legal and selectable, but a longer run, more memory, and drift in identity,
# colour and motion at the end of the clip are unmeasured here.  Default stays 49.
WAN22_LONG_VERSION = "1.5.0"
WAN22_LONG_FRAME_COUNT_POLICY = {
    **WAN22_FRAME_COUNT_POLICY,
    "maximum": 121,
    "advisory_above": 81,
}
# The 480p versions wait 600 s for an 81-frame clip (slowest seen 132 s, PR-VID-190).  The wait scales with the clip, so
# 121 frames gets 600 * 121 / 81 = 896 s, rounded up to 900 s.  Generation cost grows faster than linearly with length
# (attention), so this is a floor that the GPU plan (docs/work_packages/LIM-LONG_121_frame_clips.md) re-checks.
WAN22_LONG_HISTORY_TIMEOUT_SECONDS = 900
# Release the StableNew-owned Comfy after every job so the next queued job starts from a fresh
# runtime instead of failing resource readiness against a resident one (PR-VID-190).  Only a
# process StableNew launched and still owns is ever stopped, through ComfyProcessManager.stop().
WAN22_RUNTIME_POLICY = {"release_owned_runtime_after_job": True}
# PR-COMFY-RUNTIME-100: the identical 1.1.0 graph, files and policies, requalified on the repo-owned
# managed ComfyUI v0.38.0 runtime (Python 3.13, Torch 2.14.0+cu130).  Only provenance differs;
# config/managed_comfy_runtime.json owns the runtime identity.
WAN22_RUNTIME_VERSION = "1.2.0"
WAN22_RUNTIME_PROVENANCE = {
    "qualification": (
        "PR-VID-110 graph; PR-VID-190 frame-count and runtime policy; PR-COMFY-RUNTIME-100 managed "
        "ComfyUI v0.38.0 runtime (Python 3.13, Torch 2.14.0+cu130)"
    ),
    "comfyui_version": "0.38.0",
    "comfyui_revision": "6b747c0428c343e1417219641db93a4fb7cb69ae",
}


# PR-VID-WAN-324: the 1.2.0 graph with the output end replaced.  Comfy saves the decoded frames as
# PNG (``SaveImage``) and StableNew encodes them with its one encoder, so every clip gets the CRF,
# colour tags, cancellation and optional RIFE smoothing, and the last frame exists exactly.
WAN22_FRAMES_VERSION = "1.3.0"
WAN22_WORKFLOW_ID = "wan22_ti2v_5b_i2v_v1"
# The approved 720p alternate is its own workflow id (VID-CLIP-372), so the picker lists both resolutions.
WAN22_720P_WORKFLOW_ID = "wan22_ti2v_5b_i2v_720p_v1"
WAN22_720P_WORKFLOW_VERSION = "1.0.0"
# VID-CLIP-370: the 1.3.0 frames-out graph at the model's 720p design point (1280x704, both sides
# multiples of 32), an EXPERIMENTAL eval candidate beside the approved 1.3.0.
WAN22_720P_VERSION = "1.4.0"
WAN22_720P_HISTORY_TIMEOUT_SECONDS = 1200
WAN22_720P_TARGETS = {
    "portrait_target": {"width": 704, "height": 1280},
    "landscape_target": {"width": 1280, "height": 704},
}


def _build_wan22_ti2v_5b_i2v_v1() -> WorkflowSpec:
    """The PR-VID-110 qualified revision, unchanged: fixed 49 frames, runtime left resident.
    Kept registered so existing jobs replay against their exact pinned graph."""

    return _build_wan22_ti2v_5b_i2v(workflow_version="1.0.0")


def _build_wan22_ti2v_5b_i2v_v1_1() -> WorkflowSpec:
    """Same qualified graph and files; the latent length is the operator's frozen frame count
    and the owned runtime is released after each job (PR-VID-190)."""

    return _build_wan22_ti2v_5b_i2v(
        workflow_version="1.1.0",
        frame_count_policy=WAN22_FRAME_COUNT_POLICY,
        runtime_policy=WAN22_RUNTIME_POLICY,
    )


def _build_wan22_ti2v_5b_i2v_v1_2() -> WorkflowSpec:
    """The 1.1.0 graph, files, frame-count and runtime policy, requalified on the managed
    ComfyUI v0.38.0 runtime (PR-COMFY-RUNTIME-100) and approved for production
    (PR-VID-GOV-316); only qualification provenance and governance differ."""

    return _build_wan22_ti2v_5b_i2v(
        workflow_version=WAN22_RUNTIME_VERSION,
        frame_count_policy=WAN22_FRAME_COUNT_POLICY,
        runtime_policy=WAN22_RUNTIME_POLICY,
        provenance_overrides=WAN22_RUNTIME_PROVENANCE,
        governance_state=WORKFLOW_GOVERNANCE_APPROVED,
    )


def _build_wan22_ti2v_5b_i2v_v1_3() -> WorkflowSpec:
    """The 1.2.0 graph, files and policies, but frames out: Comfy saves PNG frames and StableNew
    encodes the clip (PR-VID-WAN-324).  APPROVED by the owner on 2026-10-21 after real acceptance
    runs; it is the version the Video Workflow picker offers, and 1.2.0 stays approved for replay."""

    return _build_wan22_ti2v_5b_i2v(
        workflow_version=WAN22_FRAMES_VERSION,
        frame_count_policy=WAN22_FRAME_COUNT_POLICY,
        runtime_policy=WAN22_RUNTIME_POLICY,
        provenance_overrides=WAN22_RUNTIME_PROVENANCE,
        governance_state=WORKFLOW_GOVERNANCE_APPROVED,
        frames_out=True,
    )


def _build_wan22_ti2v_5b_i2v_v1_4() -> WorkflowSpec:
    """The 1.3.0 frames-out graph, files, frame-count and runtime policy with 704x1280 / 1280x704
    targets (VID-CLIP-370).  EXPERIMENTAL: it needs the job's own opt-in, is never recommended or
    preselected (the picker keeps offering the approved 1.3.0) and has no physical evidence at this
    geometry; the readiness floors are 1.3.0's, not measured at 720p."""

    base = _build_wan22_ti2v_5b_i2v(
        workflow_version=WAN22_720P_VERSION,
        frame_count_policy=WAN22_FRAME_COUNT_POLICY,
        runtime_policy=WAN22_RUNTIME_POLICY,
        provenance_overrides=WAN22_RUNTIME_PROVENANCE,
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        frames_out=True,
    )
    defaults = deepcopy(base.backend_defaults)
    defaults["source_preparation"].update(deepcopy(WAN22_720P_TARGETS))
    # VID-CLIP-371 measured 47-622 s per 720p clip (means 399 s and 314 s) on the 12 GB / 32 GB host, and
    # two clips were abandoned at the 600 s the 480p versions use.  1200 s is about twice the slowest
    # clip seen; 480p (32-132 s) keeps 600.
    defaults["history_timeout_seconds"] = WAN22_720P_HISTORY_TIMEOUT_SECONDS
    defaults["provenance"]["qualification"] = (
        "1.3.0 graph and files at 704x1280 / 1280x704; NOT QUALIFIED at this geometry "
        "(VID-CLIP-370 eval candidate)"
    )
    fixed = defaults["operator_projection"]["fixed_settings"]
    fixed["geometry"] = "source-aware: portrait 704x1280; landscape 1280x704; square uses portrait"
    fixed["hardware"] = "NOT QUALIFIED at this geometry; GPU memory at 720p is unmeasured"
    return replace(
        base,
        display_name="Wan2.2 TI2V-5B Prompt-Directed I2V 720p (Experimental)",
        description=(
            "Experimental prompt-directed image-to-video with the same stock ComfyUI nodes and "
            "Wan2.2 TI2V-5B files as the approved 1.3.0, at the model's 720p design point "
            "(704x1280 portrait, 1280x704 landscape). One source image and a prompt; no anchors, "
            "control video or pose video. Offered for side-by-side evaluation against 1.3.0."
        ),
        governance_notes=(
            "EXPERIMENTAL, per-job opt-in only. The 1.3.0 frames-out graph, files, frame-count "
            "envelope and runtime policy with 704x1280 / 1280x704 targets. Not qualified at this "
            "geometry: GPU memory and visual quality at 720p are unmeasured, and the readiness "
            "floors are 1.3.0's. The approved 1.3.0 stays the version the picker offers. The "
            "StableNew-owned ComfyUI is released after every job (PR-VID-190)."
        ),
        backend_defaults=defaults,
    )


def _build_wan22_ti2v_5b_i2v_v1_5() -> WorkflowSpec:
    """The 1.3.0 frames-out graph, files and runtime policy with the length envelope raised to 121 frames and the
    long-clip advisory above 81 (LIM-LONG).  EXPERIMENTAL: needs the job's own opt-in, is never recommended or
    preselected (the picker keeps offering the approved 1.3.0) and has no physical evidence above 81 frames until the
    LIM-LONG run; the readiness floors are 1.3.0's.  The graph, files and prompt template equal 1.3.0's, so only the
    length envelope, the history timeout and the provenance text differ, and 1.3.0 keeps its 81-frame cap for replay."""

    base = _build_wan22_ti2v_5b_i2v(
        workflow_version=WAN22_LONG_VERSION,
        frame_count_policy=WAN22_LONG_FRAME_COUNT_POLICY,
        runtime_policy=WAN22_RUNTIME_POLICY,
        provenance_overrides=WAN22_RUNTIME_PROVENANCE,
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        frames_out=True,
    )
    defaults = deepcopy(base.backend_defaults)
    defaults["history_timeout_seconds"] = WAN22_LONG_HISTORY_TIMEOUT_SECONDS
    defaults["picker_default"] = (
        False  # opt-in: never the picker's version (latest_spec_per_workflow)
    )
    defaults["provenance"]["qualification"] = (
        "1.3.0 graph and files, 17..121 frames; NOT QUALIFIED above 81 frames (LIM-LONG, LIMITS-AUDIT V2)"
    )
    fixed = defaults["operator_projection"]["fixed_settings"]
    fixed["length"] = (
        "17 to 121 frames (4n+1) at 24 fps; lengths above 81 show a long-clip advisory"
    )
    fixed["hardware"] = (
        "NOT QUALIFIED above 81 frames; GPU memory and host RAM at 121 frames are unmeasured here"
    )
    return replace(
        base,
        display_name="Wan2.2 TI2V-5B Prompt-Directed I2V, Long Clips (Experimental)",
        description=(
            "Experimental prompt-directed image-to-video with the same stock ComfyUI nodes and Wan2.2 TI2V-5B "
            "files as the approved 1.3.0, taking up to 121 frames (5 s at 24 fps). One source image and a prompt; "
            "no anchors, control video or pose video. Above 81 frames the form warns that the run is longer and "
            "that identity, colour and motion may drift toward the end."
        ),
        governance_notes=(
            "EXPERIMENTAL, per-job opt-in only. The 1.3.0 frames-out graph, files and runtime policy with the length "
            "maximum raised from 81 to 121 frames (LIM-LONG). Not qualified above 81 frames: memory, time and drift at "
            "121 frames are unmeasured until the owner-authorized run and rating sitting, and the readiness floors are "
            "1.3.0's. The approved 1.3.0 stays the version the picker offers and keeps its 81-frame cap. The "
            "StableNew-owned ComfyUI is released after every job (PR-VID-190). The history timeout is 900 s "
            "(600 s for 81 frames, scaled to 121)."
        ),
        backend_defaults=defaults,
    )


def _build_wan22_ti2v_5b_i2v_720p_v1() -> WorkflowSpec:
    """Its own workflow id for the 720p engine (VID-CLIP-372).  The graph, files, frame-count and runtime
    policy are the approved 1.3.0 frames-out ones with 704x1280 / 1280x704 targets, exactly as the
    experimental 1.4.0 of the 480p id.  APPROVED by the owner's 2026-11-18 decision after the
    VID-CLIP-371 eval, as an alternate: the Make Video default stays A14B and the 480p id keeps its own
    picker entry, so a newer version of one id never hides the other resolution.  Not ledger-qualified."""

    base = _build_wan22_ti2v_5b_i2v(
        workflow_version=WAN22_720P_WORKFLOW_VERSION,
        workflow_id=WAN22_720P_WORKFLOW_ID,
        frame_count_policy=WAN22_FRAME_COUNT_POLICY,
        runtime_policy=WAN22_RUNTIME_POLICY,
        provenance_overrides=WAN22_RUNTIME_PROVENANCE,
        governance_state=WORKFLOW_GOVERNANCE_APPROVED,
        frames_out=True,
    )
    defaults = deepcopy(base.backend_defaults)
    defaults["source_preparation"].update(deepcopy(WAN22_720P_TARGETS))
    defaults["history_timeout_seconds"] = WAN22_720P_HISTORY_TIMEOUT_SECONDS
    defaults["provenance"]["qualification"] = (
        "1.3.0 graph and files at 704x1280 / 1280x704; approved by owner decision 2026-11-18 "
        "(VID-CLIP-371 eval), NOT QUALIFIED by the qualification ledger"
    )
    fixed = defaults["operator_projection"]["fixed_settings"]
    fixed["geometry"] = "source-aware: portrait 704x1280; landscape 1280x704; square uses portrait"
    fixed["hardware"] = "NOT QUALIFIED at this geometry; GPU memory at 720p is unmeasured"
    return replace(
        base,
        display_name="Wan2.2 TI2V-5B Prompt-Directed I2V 720p",
        description=(
            "Prompt-directed image-to-video with the same stock ComfyUI nodes and Wan2.2 TI2V-5B "
            "files as the 480p workflow, at the model's 720p design point (704x1280 portrait, "
            "1280x704 landscape). One source image and a prompt; no anchors, control video or pose "
            "video. An alternate to the 480p workflow, slower per clip."
        ),
        governance_notes=(
            "APPROVED by the owner's 2026-11-18 decision after the VID-CLIP-371 eval, as an alternate "
            "to the 480p workflow; not QUALIFIED by the qualification ledger. The 1.3.0 frames-out "
            "graph, files, frame-count envelope and runtime policy with 704x1280 / 1280x704 targets. "
            "Not qualified at this geometry: GPU memory at 720p is unmeasured and the readiness "
            "floors are the 480p ones. The eval saw 47-622 s per clip, so the history timeout is "
            "1200 s. The StableNew-owned ComfyUI is released after every job (PR-VID-190)."
        ),
        backend_defaults=defaults,
    )


def _build_wan22_ti2v_5b_i2v(
    *,
    workflow_version: str,
    workflow_id: str = WAN22_WORKFLOW_ID,
    frame_count_policy: dict[str, int] | None = None,
    runtime_policy: dict[str, Any] | None = None,
    provenance_overrides: dict[str, str] | None = None,
    governance_state: str = WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    frames_out: bool = False,
) -> WorkflowSpec:
    approved = governance_state == WORKFLOW_GOVERNANCE_APPROVED
    variable_length = frame_count_policy is not None
    frame_count_bindings = (
        (
            WorkflowInputBinding(
                binding_name="frame_count",
                source_field="stage_config.frame_count",
                backend_key="frame_count",
                description="Generated frame count, frozen at admission (a legal 4n+1 length).",
            ),
        )
        if variable_length
        else ()
    )
    fixed_settings: dict[str, Any] = {
        "frames": 49,
        "fps": 24,
        "steps": 20,
        "cfg": 5,
        "sampler": "uni_pc",
        "scheduler": "simple",
        "geometry": "source-aware: portrait 480x832; landscape 832x480; square uses portrait",
        "workflow_identity": "stock ComfyUI Wan2.2 TI2V-5B, catalog-pinned",
    }
    extra_defaults: dict[str, Any] = {}
    if approved:
        governance_notes = (
            "APPROVED for production by owner decision D1 (2026-10-20); versions 1.0.0 and 1.1.0 "
            "stay experimental. Qualified in PR-VID-110 (CONDITIONAL); qualification-derived "
            "resource readiness applies before dispatch."
        )
    else:
        governance_notes = (
            "EXPERIMENTAL: runs only with an explicit per-job opt-in. Qualified in PR-VID-110 "
            "(CONDITIONAL); qualification-derived resource readiness applies before dispatch."
        )
    if frames_out and approved:
        governance_notes = (
            "APPROVED for production by owner decision (2026-10-21) after real acceptance runs of the "
            "frames-out output (PR-VID-WAN-324); 1.2.0 stays approved so stored jobs replay on their "
            "exact graph, and 1.0.0 and 1.1.0 stay experimental. Qualification-derived resource "
            "readiness applies before dispatch."
        )
    if frames_out:
        fixed_settings["output"] = (
            "lossless PNG frames from Comfy; StableNew encodes the clip (CRF 16, BT.709) and can smooth it"
        )
        governance_notes += (
            " Frames out (PR-VID-WAN-324): Comfy saves PNG frames and StableNew encodes the clip."
        )
        extra_defaults["output_policy"] = {
            "mode": "frames",
            "fps": int((frame_count_policy or WAN22_FRAME_COUNT_POLICY)["fps"]),
        }
    if frame_count_policy is not None:
        fixed_settings.pop("frames")
        extra_defaults["frame_count_policy"] = dict(frame_count_policy)
    if runtime_policy is not None:
        extra_defaults["runtime_policy"] = dict(runtime_policy)
        # Longer frame counts take longer than the backend's default generation wait
        # (81 frames used ~100 s of the 120 s default on the original runtime).
        extra_defaults["history_timeout_seconds"] = 600
        governance_notes += " The StableNew-owned ComfyUI is released after every job (PR-VID-190)."
    return WorkflowSpec(
        workflow_id=workflow_id,
        workflow_version=workflow_version,
        backend_id="comfy",
        display_name=(
            "Wan2.2 TI2V-5B Prompt-Directed I2V"
            if approved
            else "Wan2.2 TI2V-5B Prompt-Directed I2V (Experimental)"
        ),
        description=(
            ("Prompt-directed" if approved else "Experimental prompt-directed")
            + " image-to-video with stock ComfyUI nodes and the "
            "PR-VID-110 qualified Wan2.2 TI2V-5B files. One source image and a prompt; no "
            "anchors, control video or pose video. Near the 12 GB VRAM ceiling; identity "
            "preservation is observed, not guaranteed."
        ),
        capability_tags=(WORKFLOW_CAP_LOCAL_PROCESS_REQUIRED,),
        input_bindings=(
            WorkflowInputBinding(
                binding_name="source_image",
                source_field="input_image_path",
                backend_key="source_image",
                description="Source image the motion is generated from (required).",
            ),
            WorkflowInputBinding(
                binding_name="prompt",
                source_field="prompt",
                backend_key="prompt",
                description="Prompt describing the motion (required).",
            ),
            WorkflowInputBinding(
                binding_name="negative_prompt",
                source_field="negative_prompt",
                backend_key="negative_prompt",
                required=False,
                description="Negative prompt (the qualified default is applied when empty).",
            ),
            WorkflowInputBinding(
                binding_name="seed",
                source_field="stage_config.seed",
                backend_key="seed",
                description="Sampler seed recorded in the immutable job for exact replay.",
            ),
            WorkflowInputBinding(
                binding_name="target_width",
                source_field="stage_config.source_preparation.target_dimensions.width",
                backend_key="target_width",
                description="Frozen source-aware target width selected before queue admission.",
            ),
            WorkflowInputBinding(
                binding_name="target_height",
                source_field="stage_config.source_preparation.target_dimensions.height",
                backend_key="target_height",
                description="Frozen source-aware target height selected before queue admission.",
            ),
            *frame_count_bindings,
        ),
        output_bindings=(
            WorkflowOutputBinding(
                binding_name="output_dir",
                source_field="output_dir",
                backend_key="output_dir",
                required=True,
                artifact_type="directory",
                description="Run directory owned by StableNew; Comfy output is fetched into it.",
            ),
        ),
        dependency_specs=(
            *(
                WorkflowDependencySpec(
                    dependency_id=dependency_id,
                    dependency_kind="model_file",
                    locator=filename,
                    version_hint=loader_input,
                    description=(
                        f"{filename} (sha256 {digest[:16]}..., {WAN22_UPSTREAM_REPO}"
                        f"@{WAN22_UPSTREAM_REVISION[:12]})"
                    ),
                )
                for dependency_id, filename, loader_input, digest in WAN22_MODEL_FILES
            ),
            *(
                WorkflowDependencySpec(
                    dependency_id=f"node_{node.lower()}",
                    dependency_kind="stock_node",
                    locator=node,
                    description=f"Stock ComfyUI node {node}",
                )
                for node in (WAN22_FRAMES_STOCK_NODES if frames_out else WAN22_STOCK_NODES)
            ),
        ),
        governance_state=governance_state,
        pinned_revision=f"catalog:{workflow_id}@{workflow_version}",
        governance_notes=governance_notes,
        backend_defaults={
            **extra_defaults,
            "workflow_family": "wan22",
            "transport": "local_comfy",
            "output_transport": "comfy_view",
            "default_negative_prompt": WAN22_DEFAULT_NEGATIVE,
            "provenance": {
                "qualification": "PR-VID-110",
                "comfyui_version": "0.3.65",
                "upstream_repo": WAN22_UPSTREAM_REPO,
                "upstream_revision": WAN22_UPSTREAM_REVISION,
                "license": "Apache-2.0",
                "files": {name: digest for _id, name, _hint, digest in WAN22_MODEL_FILES},
                **(provenance_overrides or {}),
            },
            "resource_readiness": {
                "policy": "wan22_ti2v_5b",
                "min_available_to_comfy_vram_mib": 10000,
                "min_available_ram_gb": 16.0,
            },
            "source_preparation": {
                "resize_policy": "cover_resize_center_crop",
                "portrait_target": {"width": 480, "height": 832},
                "landscape_target": {"width": 832, "height": 480},
                "square_orientation": "portrait",
            },
            "operator_projection": {"fixed_settings": fixed_settings},
            "prompt_template": {
                "1": {
                    "class_type": "UNETLoader",
                    "inputs": {
                        "unet_name": "wan2.2_ti2v_5B_fp16.safetensors",
                        "weight_dtype": "default",
                    },
                },
                "2": {
                    "class_type": "CLIPLoader",
                    "inputs": {
                        "clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                        "type": "wan",
                    },
                },
                "3": {
                    "class_type": "VAELoader",
                    "inputs": {"vae_name": "wan2.2_vae.safetensors"},
                },
                "4": {
                    "class_type": "ModelSamplingSD3",
                    "inputs": {"model": ["1", 0], "shift": 8.0},
                },
                "5": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {"text": "{{input.prompt}}", "clip": ["2", 0]},
                },
                "6": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {"text": "{{input.negative_prompt}}", "clip": ["2", 0]},
                },
                "7": {"class_type": "LoadImage", "inputs": {"image": "{{input.source_image}}"}},
                "8": {
                    "class_type": "Wan22ImageToVideoLatent",
                    "inputs": {
                        "vae": ["3", 0],
                        "width": "{{input.target_width}}",
                        "height": "{{input.target_height}}",
                        "length": "{{input.frame_count}}" if variable_length else 49,
                        "batch_size": 1,
                        "start_image": ["7", 0],
                    },
                },
                "9": {
                    "class_type": "KSampler",
                    "inputs": {
                        "model": ["4", 0],
                        "seed": "{{input.seed}}",
                        "steps": 20,
                        "cfg": 5.0,
                        "sampler_name": "uni_pc",
                        "scheduler": "simple",
                        "positive": ["5", 0],
                        "negative": ["6", 0],
                        "latent_image": ["8", 0],
                        "denoise": 1.0,
                    },
                },
                "10": {
                    "class_type": "VAEDecode",
                    "inputs": {"samples": ["9", 0], "vae": ["3", 0]},
                },
                **(
                    {
                        "11": {
                            "class_type": "SaveImage",
                            "inputs": {
                                "images": ["10", 0],
                                "filename_prefix": "stablenew/wan22_{{request.job_id}}",
                            },
                        },
                    }
                    if frames_out
                    else {
                        "11": {
                            "class_type": "CreateVideo",
                            "inputs": {"images": ["10", 0], "fps": 24.0},
                        },
                        "12": {
                            "class_type": "SaveVideo",
                            "inputs": {
                                "video": ["11", 0],
                                "filename_prefix": "stablenew/wan22_{{request.job_id}}",
                                "format": "auto",
                                "codec": "auto",
                            },
                        },
                    }
                ),
            },
        },
    )
