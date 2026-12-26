"""VIDEO-03A: three experimental A14B image-to-video versions that may move more.

All three are per-job opt-in, stock ComfyUI nodes only, unmeasured (no GPU run), and leave every earlier
version of ``wan22_i2v_a14b_4step_v1`` as it was. Nothing here reads a file at import.

* 1.6.0: three ``KSamplerAdvanced`` passes with the 1.0.0 (1022) LoRAs: the high-noise expert without its
  LoRA at CFG > 1, then the high-noise expert with the LoRA at CFG 1, then the low-noise expert with the LoRA.
* 1.7.0: the 1.0.0 graph with only the LoRA files changed to the 260412 ones.
* 1.8.0: 1.6.0 with the 260412 LoRAs.
* 1.16.0 (WAN-THREE-PASS-CLEAN): 1.9.0 (1.8.0 with longer clips and more sizes) with an 18-step first pass.

1.5.0 is reserved for VIDEO-01 part B.

lightx2v publishes 260412 I2V only as full 720p experts, with no LoRA file, so the LoRAs are the rank-128
extraction in ``rzgar/Wan2.2_I2V_LightX2V_Slow-Mo_Fix`` (licence shown as Apache-2.0; SHA-256 from its
file listing).
"""

from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from dataclasses import replace
from typing import Any

from src.video import workflow_catalog_wan_a14b as a14b
from src.video.workflow_contracts import (
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    WorkflowInputBinding,
    WorkflowSpec,
)

WAN_A14B_THREE_PASS_VERSION = "1.6.0"
WAN_A14B_260412_VERSION = "1.7.0"
WAN_A14B_THREE_PASS_260412_VERSION = "1.8.0"
WAN_A14B_THREE_PASS_260412_LIMITS_VERSION = "1.9.0"
WAN_A14B_THREE_PASS_CLEAN_VERSION = "1.16.0"

# The first pass covers the same noise range in 6 steps of 18 as the other three-pass versions do in 2 of 6.
CLEAN_FIRST_PASS_STEPS = 18
CLEAN_FIRST_PASS_END = 6

# The ComfyUI these versions declare. Moving the runtime is these two lines plus re-pinning their digests.
WAN_A14B_MOTION_COMFYUI_VERSION = "0.38.0"
WAN_A14B_MOTION_COMFYUI_REVISION = "6b747c0428c343e1417219641db93a4fb7cb69ae"

WAN_A14B_260412_LORA_REPO = "rzgar/Wan2.2_I2V_LightX2V_Slow-Mo_Fix"
WAN_A14B_260412_LORA_REVISION = "9158a6afd84b90c0c01197ab242a4d93ae8862ff"
WAN_A14B_260412_LORA_FOLDER = "Wan_2_2_I2V_lightx2v_Distill_260412_rank_128_fp16"
# The loader takes the bare file name; the repository keeps the files under the folder above.
WAN_A14B_260412_HIGH_LORA = (
    "Wan_2_2_I2V_A14B_HIGH_lightx2v_4step_lora_260412_rank_128_fp16.safetensors"
)
WAN_A14B_260412_LOW_LORA = (
    "Wan_2_2_I2V_A14B_LOW_lightx2v_4step_lora_260412_rank_128_fp16.safetensors"
)
_260412_LORA_SHA256 = {
    "wan_a14b_high_noise_lora": (
        WAN_A14B_260412_HIGH_LORA,
        "5a2a353bc16a8fe02558ee8213ba50f8f800c2bae3d0f6ba0f00c59988397075",
    ),
    "wan_a14b_low_noise_lora": (
        WAN_A14B_260412_LOW_LORA,
        "ae83c2c0ae7eef3daaef446ff5ad2bd8e78f64576cc2577c577a7e749c5ce5ce",
    ),
}
_260412_MODEL_FILES = tuple(
    (
        row[0],
        _260412_LORA_SHA256[row[0]][0],
        row[2],
        _260412_LORA_SHA256[row[0]][1],
        WAN_A14B_260412_LORA_REPO,
        WAN_A14B_260412_LORA_REVISION,
    )
    if row[0] in _260412_LORA_SHA256
    else row
    for row in a14b.WAN_A14B_MODEL_FILES
)

# name: (label, default, minimum, maximum, integer, help). The ranges cannot produce an empty pass.
_THREE_PASS_CONTROLS = {
    "first_pass_end": (
        "Steps without the speed LoRA",
        2,
        1,
        2,
        True,
        "The first pass: high-noise expert, no LoRA, CFG above 1.",
    ),
    "high_noise_end": (
        "Switch to low-noise at step",
        4,
        3,
        5,
        True,
        "The step where the low-noise expert takes over.",
    ),
    "total_steps": ("Total steps", 6, 6, 10, True, "More steps take longer."),
    "first_pass_cfg": (
        "First pass CFG",
        3.0,
        2.0,
        5.0,
        False,
        "Guidance for the pass without the LoRA; the later passes stay at CFG 1.",
    ),
}


def _three_pass_template() -> dict[str, Any]:
    """1.0.0's graph with a no-LoRA high-noise pass (node 17/18) ahead of the two LoRA passes."""

    graph = a14b._prompt_template()
    first = graph["13"]["inputs"]
    graph["17"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 5.0}}
    graph["18"] = deepcopy(graph["13"])
    graph["18"]["inputs"].update(
        model=["17", 0],
        steps="{{input.total_steps}}",
        cfg="{{input.first_pass_cfg}}",
        end_at_step="{{input.first_pass_end}}",
    )
    first.update(
        steps="{{input.total_steps}}",
        latent_image=["18", 0],
        add_noise="disable",
        start_at_step="{{input.first_pass_end}}",
        end_at_step="{{input.high_noise_end}}",
    )
    graph["14"]["inputs"].update(
        steps="{{input.total_steps}}",
        start_at_step="{{input.high_noise_end}}",
        end_at_step="{{input.total_steps}}",
    )
    return graph


def _two_pass_260412_template() -> dict[str, Any]:
    graph = a14b._prompt_template()
    graph["3"]["inputs"]["lora_name"] = WAN_A14B_260412_HIGH_LORA
    graph["4"]["inputs"]["lora_name"] = WAN_A14B_260412_LOW_LORA
    return graph


def _motion_version(
    version: str, *, label: str, change: str, three_pass: bool, loras_260412: bool
) -> WorkflowSpec:
    base = a14b.build_wan_a14b_spec()
    defaults = deepcopy(base.backend_defaults)
    defaults["make_video_default"] = False
    template = _three_pass_template() if three_pass else _two_pass_260412_template()
    if three_pass and loras_260412:
        template["3"]["inputs"]["lora_name"] = WAN_A14B_260412_HIGH_LORA
        template["4"]["inputs"]["lora_name"] = WAN_A14B_260412_LOW_LORA
    defaults["prompt_template"] = template

    provenance = defaults["provenance"]
    provenance["qualification"] = (
        f"NOT QUALIFIED: VIDEO-03A experimental version ({change}); offline tests only, no physical run"
    )
    provenance["comfyui_version"] = WAN_A14B_MOTION_COMFYUI_VERSION
    provenance["comfyui_revision"] = WAN_A14B_MOTION_COMFYUI_REVISION

    model_files: tuple[tuple[str, str, str, str, str, str], ...] = a14b.WAN_A14B_MODEL_FILES
    fixed = defaults["operator_projection"]["fixed_settings"]
    if loras_260412:
        model_files = _260412_MODEL_FILES
        provenance["lora_repo"] = WAN_A14B_260412_LORA_REPO
        provenance["lora_revision"] = WAN_A14B_260412_LORA_REVISION
        provenance["files"] = {row[1]: row[3] for row in model_files}
        fixed["lora"] = "lightx2v 260412 rank-128 extraction, strength 1.0 on each expert (fixed)"
    fixed["hardware"] = "NOT QUALIFIED; readiness floors are 1.0.0's (321F) and unmeasured here"

    bindings = base.input_bindings
    if three_pass:
        fixed["steps"] = "set by the controls (default 2 without LoRA, 2 high-noise, 2 low-noise)"
        fixed["cfg"] = "first pass set by its control (default 3); LoRA passes 1"
        fixed["lora"] = fixed["lora"].replace(
            "on each expert", "on each expert after the first pass"
        )
        defaults["operator_controls"] = [
            {
                "name": name,
                "kind": "number",
                "label": control_label,
                "default": default,
                "minimum": minimum,
                "maximum": maximum,
                "step": 1 if integer else 0.1,
                "integer": integer,
                "help": help_text,
            }
            for name, (control_label, default, minimum, maximum, integer, help_text) in (
                _THREE_PASS_CONTROLS.items()
            )
        ]
        bindings = (
            *(
                replace(
                    binding,
                    description="Negative prompt (acts on the first pass, which runs at CFG above 1).",
                )
                if binding.binding_name == "negative_prompt"
                else binding
                for binding in bindings
            ),
            *(
                WorkflowInputBinding(
                    binding_name=name,
                    source_field=f"stage_config.operator_controls.{name}",
                    backend_key=name,
                    description=control[5],
                )
                for name, control in _THREE_PASS_CONTROLS.items()
            ),
        )

    estimate = "about 2x" if three_pass else "about the same"
    return replace(
        base,
        workflow_version=version,
        display_name=(
            f"Wan2.2 I2V-A14B {label} (Experimental), {estimate} the sampling time (estimate)"
        ),
        description=(
            f"Experimental version of the approved Wan2.2 I2V-A14B workflow: {change}. It may give more "
            "motion; that has not been measured. Sampling time is an estimate: "
            f"{estimate} that of 1.0.0."
        ),
        input_bindings=bindings,
        dependency_specs=a14b._dependency_specs(model_files, a14b.WAN_A14B_STOCK_NODES),
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{a14b.WAN_A14B_ID}@{version}",
        governance_notes=(
            f"EXPERIMENTAL, per-job opt-in only (VIDEO-03A): {change}. Same frame policy, keep-warm grace, "
            "--disable-pinned-memory launch requirement, source preparation, history timeout and readiness "
            "floors as the approved 1.0.0; the floors are 1.0.0's, not measured here. NOT QUALIFIED: offline "
            "catalog, graph and control tests only, no physical run. The approved 1.0.0 stays the version "
            "the picker offers and the Make Video default."
        ),
        backend_defaults=defaults,
    )


def build_wan_a14b_motion_specs() -> tuple[WorkflowSpec, ...]:
    return (
        _motion_version(
            WAN_A14B_THREE_PASS_VERSION,
            label="3-pass",
            change="a first high-noise pass without the speed LoRA at CFG above 1, before the two LoRA passes",
            three_pass=True,
            loras_260412=False,
        ),
        _motion_version(
            WAN_A14B_260412_VERSION,
            label="4-step 260412",
            change="the 1.0.0 graph with the lightx2v 260412 LoRAs",
            three_pass=False,
            loras_260412=True,
        ),
        _motion_version(
            WAN_A14B_THREE_PASS_260412_VERSION,
            label="3-pass 260412",
            change="the three-pass graph of 1.6.0 with the lightx2v 260412 LoRAs",
            three_pass=True,
            loras_260412=True,
        ),
    )


def build_wan_a14b_three_pass_clean_spec(specs: Iterable[WorkflowSpec]) -> WorkflowSpec:
    """1.9.0 (taken from ``specs``) with a finer first pass, which removes the see-through second figure.

    Measured 2026-12-26 on 1.8.0's graph, same picture, words and seed in each of 4 pairs: the fault showed in
    4 of 4 clips as published and in 0 of 4 with this first pass, at about 1.8 times the time.
    """

    wanted = (a14b.WAN_A14B_ID, WAN_A14B_THREE_PASS_260412_LIMITS_VERSION)
    base = next(spec for spec in specs if (spec.workflow_id, spec.workflow_version) == wanted)
    version = WAN_A14B_THREE_PASS_CLEAN_VERSION
    defaults = deepcopy(base.backend_defaults)
    total, first_end = (_THREE_PASS_CONTROLS[name][1] for name in ("total_steps", "first_pass_end"))
    graph = defaults["prompt_template"]
    graph["18"]["inputs"].update(steps=CLEAN_FIRST_PASS_STEPS, end_at_step=CLEAN_FIRST_PASS_END)
    graph["13"]["inputs"].update(steps=total, start_at_step=first_end)
    graph["14"]["inputs"].update(steps=total, end_at_step=total)

    # The two step counts have to stay in proportion to the first pass, so they are fixed here.
    fixed_controls = {"first_pass_end", "total_steps"}
    defaults["operator_controls"] = [
        control
        for control in defaults["operator_controls"]
        if control["name"] not in fixed_controls
    ]
    defaults["operator_projection"]["fixed_settings"]["steps"] = (
        f"{CLEAN_FIRST_PASS_END} without LoRA (of an {CLEAN_FIRST_PASS_STEPS}-step schedule), then "
        f"{total - first_end} with it, split where the switch control says"
    )
    defaults["provenance"]["qualification"] = (
        "EXPERIMENTAL: 4 clips at 81 frames on ComfyUI 0.48.2 (2026-12-26), no see-through figure in any; "
        "not rated by the owner, other lengths and sizes not run"
    )
    change = f"{WAN_A14B_THREE_PASS_260412_LIMITS_VERSION} with an {CLEAN_FIRST_PASS_STEPS}-step first pass"
    return replace(
        base,
        workflow_version=version,
        display_name=(
            "Wan2.2 I2V-A14B 3-pass 260412, clean (Experimental), about 1.8x the time of the other 3-pass"
        ),
        description=(
            "Experimental three-pass Wan2.2 I2V-A14B with a finer first pass. The other three-pass versions "
            "showed a see-through second figure in 4 of 4 test clips, this one in 0 of 4. It takes about "
            "1.8 times as long as they do (about 5 minutes for 81 frames on a 12 GB card)."
        ),
        input_bindings=tuple(
            binding for binding in base.input_bindings if binding.binding_name not in fixed_controls
        ),
        pinned_revision=f"catalog:{a14b.WAN_A14B_ID}@{version}",
        governance_notes=(
            f"EXPERIMENTAL, per-job opt-in only (WAN-THREE-PASS-CLEAN): {change}. Everything else is "
            f"{WAN_A14B_THREE_PASS_260412_LIMITS_VERSION}'s. No default or picker choice changes."
        ),
        backend_defaults=defaults,
    )


__all__ = [
    "WAN_A14B_260412_HIGH_LORA",
    "WAN_A14B_260412_LORA_REPO",
    "WAN_A14B_260412_LORA_REVISION",
    "WAN_A14B_260412_LOW_LORA",
    "WAN_A14B_260412_VERSION",
    "WAN_A14B_MOTION_COMFYUI_REVISION",
    "WAN_A14B_MOTION_COMFYUI_VERSION",
    "WAN_A14B_THREE_PASS_260412_LIMITS_VERSION",
    "WAN_A14B_THREE_PASS_260412_VERSION",
    "WAN_A14B_THREE_PASS_CLEAN_VERSION",
    "WAN_A14B_THREE_PASS_VERSION",
    "build_wan_a14b_motion_specs",
    "build_wan_a14b_three_pass_clean_spec",
]
