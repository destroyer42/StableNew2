"""VIDEO-05A: experimental A14B version 1.15.0 with StableNew's own SVI 2.0 Pro conditioning node.

For long clips made piece by piece.  ``StableNewSVIProConditioning`` conditions a segment on the original picture (the
anchor) plus the last latents of the segment before, never on its decoded last frame (Stable Video Infinity 2.0 Pro).
To continue a clip, start the next one from the same original picture and give it the latent file the one before wrote;
every run writes its own with ``TrimVideoLatent`` and ``SaveLatent``.  The first frames of a continuation repeat the
overlap (upstream drops 5) and are the joiner's to drop.

The recipe is the one the SVI 2.0 versions of ``wan22_i2v_a14b_svi`` run (lightx2v 0.5 high / 1.0 low, SVI LoRA 1.0 on
each expert, CFG 1.5), with the SVI 2.0 Pro LoRAs.  NOT QUALIFIED: offline tests only.  Per-job opt-in, no default
changes, every earlier version stays byte-identical.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import Any

from src.video import workflow_catalog_wan_a14b as a14b
from src.video import workflow_catalog_wan_a14b_svi as svi
from src.video.workflow_contracts import (
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    WorkflowDependencySpec,
    WorkflowInputBinding,
    WorkflowSpec,
)

WAN_A14B_SVI_PRO_VERSION = "1.15.0"
WAN_A14B_SVI_PRO_NODE = "StableNewSVIProConditioning"
WAN_A14B_SVI_PRO_FILE = "stablenew_svi_pro.py"
WAN_A14B_SVI_PRO_PREV_INPUT = "svi_prev_latents"
WAN_A14B_SVI_PRO_GAIN_INPUT = "svi_motion_gain"
WAN_A14B_SVI_PRO_STOCK_NODES = (
    "ImageScale",
    "VAEEncode",
    "LoadLatent",
    "TrimVideoLatent",
    "SaveLatent",
)
#: Upstream's default: one latent frame (four picture frames) carries the motion.
WAN_A14B_SVI_PRO_MOTION_LATENT_FRAMES = 1

# (dependency id, file name, loader input, sha256, upstream repo, revision); high-noise first.  Kijai's repacks, which
# stock ComfyUI loads as they are.  SHA-256 and sizes are the ones Hugging Face lists; nothing was downloaded here.
WAN_A14B_SVI_PRO_LORA_FILES = (
    (
        "wan_a14b_svi_pro_high_noise_lora_kijai",
        "SVI_v2_PRO_Wan2.2-I2V-A14B_HIGH_lora_rank_128_fp16.safetensors",
        "LoraLoaderModelOnly.lora_name",
        "6ddfead305cb315612bfe47291aada7431ca6bba688e88df3b2b43788ee11679",
        svi.WAN_A14B_SVI_KIJAI_REPO,
        svi.WAN_A14B_SVI_KIJAI_REVISION,
    ),
    (
        "wan_a14b_svi_pro_low_noise_lora_kijai",
        "SVI_v2_PRO_Wan2.2-I2V-A14B_LOW_lora_rank_128_fp16.safetensors",
        "LoraLoaderModelOnly.lora_name",
        "eae247da55aab0ee67f8ad99fa46aac09b69156e2ae7080b4737d611780aa7af",
        svi.WAN_A14B_SVI_KIJAI_REPO,
        svi.WAN_A14B_SVI_KIJAI_REVISION,
    ),
)
WAN_A14B_SVI_PRO_LORA_BYTES = {entry[1]: 1226934120 for entry in WAN_A14B_SVI_PRO_LORA_FILES}
# The official epfl-vita/svi-model files under version-2.0/ (provenance only: they never load here).
WAN_A14B_SVI_PRO_OFFICIAL_ORIGINALS = {
    "SVI_Wan2.2-I2V-A14B_high_noise_lora_v2.0_pro.safetensors": (
        "299b33006863194d077a43bc0abf16fc52963457657d867763f2b61fd6a9bd52"
    ),
    "SVI_Wan2.2-I2V-A14B_low_noise_lora_v2.0_pro.safetensors": (
        "e8fcce153df0f5a2b49a17c2f82bd795002f0e3b35f25d6922da9cfe072b9c0b"
    ),
}

_PREV_HELP = (
    "Optional: the .latent file the clip before this one wrote (in its run folder). Empty for the first clip. Start "
    "from the same original picture as the first clip."
)
_GAIN_HELP = (
    "1.0 does nothing. Above 1.0 the carried motion counts for more, below for less. StableNew's own addition, not "
    "part of SVI; unmeasured."
)


def _template() -> dict[str, Any]:
    def node(kind: str, **inputs: Any) -> dict[str, Any]:
        return {"class_type": kind, "inputs": inputs}

    graph = a14b._prompt_template()
    (_hid, high_svi, *_h), (_lid, low_svi, *_l) = WAN_A14B_SVI_PRO_LORA_FILES
    graph["3"]["inputs"]["strength_model"] = svi.WAN_A14B_SVI_LIGHTX2V_HIGH_STRENGTH
    graph["4"]["inputs"]["strength_model"] = svi.WAN_A14B_SVI_LIGHTX2V_LOW_STRENGTH
    for node_id, source, sampling, lora in (
        ("20", "3", "5", high_svi),
        ("21", "4", "6", low_svi),
    ):
        graph[node_id] = node(
            "LoraLoaderModelOnly",
            model=[source, 0],
            lora_name=lora,
            strength_model=svi.WAN_A14B_SVI_STRENGTH,
        )
        graph[sampling]["inputs"]["model"] = [node_id, 0]
    graph["22"] = node(
        "ImageScale",
        image=["9", 0],
        upscale_method="bilinear",
        width="{{input.target_width}}",
        height="{{input.target_height}}",
        crop="center",
    )
    graph["23"] = node("VAEEncode", pixels=["22", 0], vae=["8", 0])
    graph["24"] = node("LoadLatent", latent=f"{{{{input.{WAN_A14B_SVI_PRO_PREV_INPUT}}}}}")
    # Same output order as WanImageToVideo (positive, negative, latent), so the samplers' links stand.
    graph["10"] = node(
        WAN_A14B_SVI_PRO_NODE,
        positive=["11", 0],
        negative=["12", 0],
        anchor_latent=["23", 0],
        length="{{input.frame_count}}",
        motion_latent_frames=WAN_A14B_SVI_PRO_MOTION_LATENT_FRAMES,
        prev_samples=["24", 0],
        motion_gain=f"{{{{input.{WAN_A14B_SVI_PRO_GAIN_INPUT}}}}}",
    )
    for sampler_id in ("13", "14"):
        graph[sampler_id]["inputs"]["cfg"] = svi.WAN_A14B_SVI_DEFAULT_CFG
    graph["16"]["inputs"]["filename_prefix"] = "stablenew/wan_a14b_svi_pro_{{request.job_id}}"
    graph["25"] = node("TrimVideoLatent", samples=["14", 0], trim_amount=["10", 3])
    graph["26"] = node(
        "SaveLatent",
        samples=["25", 0],
        filename_prefix="stablenew/wan_a14b_svi_pro_{{request.job_id}}",
    )
    return graph


def build_wan_a14b_svi_pro_spec() -> WorkflowSpec:
    base = a14b.build_wan_a14b_spec()
    defaults = deepcopy(base.backend_defaults)
    defaults["make_video_default"] = False
    defaults["prompt_template"] = _template()
    # Without a previous latent file the loader node and its link leave the graph.
    defaults["optional_prompt_nodes"] = {WAN_A14B_SVI_PRO_PREV_INPUT: "24"}
    change = "SVI 2.0 Pro conditioning (the original picture plus the previous clip's last latents) and LoRAs"
    provenance = defaults["provenance"]
    provenance["qualification"] = (
        f"NOT QUALIFIED: VIDEO-05A experimental version ({change}); offline tests only, no physical run"
    )
    provenance.update(
        svi_repo=svi.WAN_A14B_SVI_KIJAI_REPO,
        svi_revision=svi.WAN_A14B_SVI_KIJAI_REVISION,
        svi_license="MIT upstream; the repack's repository states none",
        svi_adapter_bytes=dict(WAN_A14B_SVI_PRO_LORA_BYTES),
        svi_official_originals=dict(WAN_A14B_SVI_PRO_OFFICIAL_ORIGINALS),
        files={
            name: digest
            for _i, name, _h, digest, _r, _v in (
                *a14b.WAN_A14B_MODEL_FILES,
                *WAN_A14B_SVI_PRO_LORA_FILES,
            )
        },
    )
    defaults["operator_controls"] = [
        {
            "name": WAN_A14B_SVI_PRO_PREV_INPUT,
            "kind": "text",
            "latent_file": True,
            "required": False,
            "label": "Previous clip's last latents",
            "help": _PREV_HELP,
        },
        {
            "name": WAN_A14B_SVI_PRO_GAIN_INPUT,
            "kind": "number",
            "label": "Motion gain",
            "default": 1.0,
            "minimum": 0.5,
            "maximum": 2.0,
            "step": 0.05,
            "help": _GAIN_HELP,
        },
    ]
    defaults["operator_projection"]["fixed_settings"].update(
        cfg=svi.WAN_A14B_SVI_DEFAULT_CFG,
        lora=(
            f"lightx2v 4-step at {svi.WAN_A14B_SVI_LIGHTX2V_HIGH_STRENGTH} (high) / "
            f"{svi.WAN_A14B_SVI_LIGHTX2V_LOW_STRENGTH} (low), then SVI 2.0 Pro at {svi.WAN_A14B_SVI_STRENGTH} "
            "on each expert"
        ),
        conditioning="the job's source picture as anchor, then the previous clip's last latent frame, then empty",
        hardware="NOT QUALIFIED; readiness floors are 1.0.0's (321F) and unmeasured here",
    )
    bindings = (
        *base.input_bindings,
        WorkflowInputBinding(
            binding_name=WAN_A14B_SVI_PRO_PREV_INPUT,
            source_field=f"stage_config.operator_controls.{WAN_A14B_SVI_PRO_PREV_INPUT}",
            backend_key=WAN_A14B_SVI_PRO_PREV_INPUT,
            required=False,
            description=_PREV_HELP,
        ),
        WorkflowInputBinding(
            binding_name=WAN_A14B_SVI_PRO_GAIN_INPUT,
            source_field=f"stage_config.operator_controls.{WAN_A14B_SVI_PRO_GAIN_INPUT}",
            backend_key=WAN_A14B_SVI_PRO_GAIN_INPUT,
            description=_GAIN_HELP,
        ),
    )
    owned = WorkflowDependencySpec(
        dependency_id=f"owned_{WAN_A14B_SVI_PRO_NODE.lower()}",
        dependency_kind="owned_node",
        locator=WAN_A14B_SVI_PRO_NODE,
        version_hint=WAN_A14B_SVI_PRO_FILE,
        description=f"StableNew's own node {WAN_A14B_SVI_PRO_NODE} ({WAN_A14B_SVI_PRO_FILE}, SVI 2.0 Pro)",
    )
    stock = (
        *(node for node in a14b.WAN_A14B_STOCK_NODES if node != "WanImageToVideo"),
        *WAN_A14B_SVI_PRO_STOCK_NODES,
    )
    return replace(
        base,
        workflow_version=WAN_A14B_SVI_PRO_VERSION,
        display_name="Wan2.2 I2V-A14B long clips (Experimental, SVI 2.0 Pro)",
        description=(
            f"Experimental version of the approved Wan2.2 I2V-A14B workflow: {change}. To continue a clip, start "
            "from the same original picture and give the previous clip's latent file; the first 5 frames of a "
            "continuation repeat the clip before. How well it holds a face has not been measured."
        ),
        input_bindings=bindings,
        dependency_specs=a14b._dependency_specs(
            (*a14b.WAN_A14B_MODEL_FILES, *WAN_A14B_SVI_PRO_LORA_FILES), stock, (owned,)
        ),
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{a14b.WAN_A14B_ID}@{WAN_A14B_SVI_PRO_VERSION}",
        governance_notes=(
            f"EXPERIMENTAL, per-job opt-in only (VIDEO-05A): {change}. lightx2v "
            f"{svi.WAN_A14B_SVI_LIGHTX2V_HIGH_STRENGTH}/{svi.WAN_A14B_SVI_LIGHTX2V_LOW_STRENGTH}, SVI 2.0 Pro LoRA "
            f"{svi.WAN_A14B_SVI_STRENGTH} per expert, CFG {svi.WAN_A14B_SVI_DEFAULT_CFG:g}. Same keep-warm grace, "
            "--disable-pinned-memory launch requirement, source preparation and readiness floors as the approved "
            "1.0.0; the floors are 1.0.0's, not measured here. NOT QUALIFIED: offline catalog and graph tests only, "
            "no physical run. The approved 1.0.0 stays the version the picker offers and the default."
        ),
        backend_defaults=defaults,
    )


def build_wan_a14b_svi_pro_specs() -> tuple[WorkflowSpec, ...]:
    return (build_wan_a14b_svi_pro_spec(),)
