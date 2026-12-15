"""VIDEO-06A: experimental A14B versions for 161 and 241 frame clips, using core context windows.

Past 81 frames today's clips loop and drift.  These versions put ComfyUI's stock ``WanContextWindowsManual`` (comfy_extras
``nodes_context_windows.py``) on each expert, after ``ModelSamplingSD3``, with ``retain_first_frame`` on so the start
picture is in every window.  Nobody has published Wan 2.2 I2V results with it, so this is a test: NOT QUALIFIED, offline
tests only, per-job opt-in, and every earlier version stays byte-identical.

* 1.10.0: stock nodes only.  Frame count 161 or 241 (the policy's step is 80), window length and overlap as controls.
* 1.11.0: 1.10.0 plus StableNew's own ``StableNewRiflexPatch`` (VIDEO-04 owned-node path, written from the RIFLEx paper)
  on each expert's LoRA output.  Its ``riflex_k`` control is 0 (off) by default.  A separate version, so the stock
  version never needs the owned node installed.

The node floors ``context_length`` to a ``4n+1`` and divides both lengths by 4; the controls are in real frames.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import Any

from src.video import workflow_catalog_wan_a14b as a14b
from src.video.workflow_contracts import (
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    WorkflowDependencySpec,
    WorkflowInputBinding,
    WorkflowSpec,
)

WAN_A14B_LONG_VERSION = "1.10.0"
WAN_A14B_LONG_RIFLEX_VERSION = "1.11.0"
WAN_A14B_CONTEXT_NODE = "WanContextWindowsManual"
WAN_A14B_RIFLEX_NODE = "StableNewRiflexPatch"
WAN_A14B_RIFLEX_FILE = "stablenew_riflex_patch.py"
WAN_A14B_LONG_FRAME_COUNT_POLICY = {
    "default": 161,
    "minimum": 161,
    "maximum": 241,
    "step": 80,
    "offset": 1,
    "fps": 16,
}
# 5400 s: 241 frames in overlapping 81-frame windows runs the experts several times over; unmeasured.
WAN_A14B_LONG_HISTORY_TIMEOUT_SECONDS = 5400

# name: (label, default, minimum, maximum, step, help).  Whole numbers.  Length minus overlap stays at least 17 frames,
# so a window always advances.
_CONTROLS: dict[str, tuple[str, int, int, int, int, str]] = {
    "context_length": (
        "Window length (frames)",
        81,
        49,
        81,
        4,
        "Frames the model sees at once; use a 4n+1 length (49, 53 ... 81). 81 is what Wan 2.2 was trained on.",
    ),
    "context_overlap": (
        "Window overlap (frames)",
        24,
        8,
        32,
        4,
        "Frames shared by neighbouring windows. More overlap blends better and takes longer.",
    ),
}
_RIFLEX_CONTROL = (
    "RIFLEx frequency index (0 = off)",
    0,
    0,
    22,
    1,
    "Off at 0. Otherwise the 1-based temporal rotary frequency to lower (RIFLEx paper); not measured on Wan 2.2.",
)


def _template(*, riflex: bool) -> dict[str, Any]:
    graph = a14b._prompt_template()

    def windows(model_ref: list[Any]) -> dict[str, Any]:
        return {
            "class_type": WAN_A14B_CONTEXT_NODE,
            "inputs": {
                "model": model_ref,
                "context_length": "{{input.context_length}}",
                "context_overlap": "{{input.context_overlap}}",
                "context_schedule": "standard_uniform",
                "context_stride": 1,
                "closed_loop": False,
                "fuse_method": "pyramid",
                "freenoise": True,
                "retain_first_frame": True,
                "split_conds_to_windows": False,
            },
        }

    graph["19"] = windows(["5", 0])
    graph["20"] = windows(["6", 0])
    graph["13"]["inputs"]["model"] = ["19", 0]
    graph["14"]["inputs"]["model"] = ["20", 0]
    if riflex:
        for node_id, lora_id, target in (("21", "3", "5"), ("22", "4", "6")):
            graph[node_id] = {
                "class_type": WAN_A14B_RIFLEX_NODE,
                "inputs": {
                    "model": [lora_id, 0],
                    "k": "{{input.riflex_k}}",
                    "length": "{{input.frame_count}}",
                },
            }
            graph[target]["inputs"]["model"] = [node_id, 0]
    return graph


def _controls(riflex: bool) -> dict[str, tuple[str, int, int, int, int, str]]:
    return {**_CONTROLS, **({"riflex_k": _RIFLEX_CONTROL} if riflex else {})}


def _long_version(version: str, *, riflex: bool) -> WorkflowSpec:
    base = a14b.build_wan_a14b_spec()
    defaults = deepcopy(base.backend_defaults)
    defaults["make_video_default"] = False
    defaults["prompt_template"] = _template(riflex=riflex)
    defaults["frame_count_policy"] = dict(WAN_A14B_LONG_FRAME_COUNT_POLICY)
    defaults["history_timeout_seconds"] = WAN_A14B_LONG_HISTORY_TIMEOUT_SECONDS
    change = (
        "161 or 241 frame clips through stock WanContextWindowsManual windows (retain_first_frame on)"
        + (" and StableNewRiflexPatch (off unless riflex_k is above 0)" if riflex else "")
    )
    defaults["provenance"]["qualification"] = (
        f"NOT QUALIFIED: VIDEO-06A experimental version ({change}); offline tests only, no physical run"
    )
    defaults["operator_controls"] = [
        {
            "name": name,
            "kind": "number",
            "label": label,
            "default": default,
            "minimum": minimum,
            "maximum": maximum,
            "step": step,
            "integer": True,
            "help": help_text,
        }
        for name, (label, default, minimum, maximum, step, help_text) in _controls(riflex).items()
    ]
    fixed = defaults["operator_projection"]["fixed_settings"]
    fixed["context_windows"] = (
        "standard_uniform, pyramid fuse, freenoise on, retain_first_frame on (fixed)"
    )
    fixed["hardware"] = "NOT QUALIFIED; readiness floors are 1.0.0's (321F) and unmeasured here"
    bindings = (
        *base.input_bindings,
        *(
            WorkflowInputBinding(
                binding_name=name,
                source_field=f"stage_config.operator_controls.{name}",
                backend_key=name,
                description=control[5],
            )
            for name, control in _controls(riflex).items()
        ),
    )
    extra: list[WorkflowDependencySpec] = []
    if riflex:
        extra.append(
            WorkflowDependencySpec(
                dependency_id=f"owned_{WAN_A14B_RIFLEX_NODE.lower()}",
                dependency_kind="owned_node",
                locator=WAN_A14B_RIFLEX_NODE,
                version_hint=WAN_A14B_RIFLEX_FILE,
                description=f"StableNew's own node {WAN_A14B_RIFLEX_NODE} ({WAN_A14B_RIFLEX_FILE}, RIFLEx)",
            )
        )
    return replace(
        base,
        workflow_version=version,
        display_name="Wan2.2 I2V-A14B long clips 161/241 (Experimental"
        + (", RIFLEx)" if riflex else ")"),
        description=(
            f"Experimental version of the approved Wan2.2 I2V-A14B workflow: {change}. Whether it reduces "
            "looping and drift past 81 frames has not been measured; the run takes several times longer."
        ),
        input_bindings=bindings,
        dependency_specs=a14b._dependency_specs(
            a14b.WAN_A14B_MODEL_FILES,
            (*a14b.WAN_A14B_STOCK_NODES, WAN_A14B_CONTEXT_NODE),
            tuple(extra),
        ),
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{a14b.WAN_A14B_ID}@{version}",
        governance_notes=(
            f"EXPERIMENTAL, per-job opt-in only (VIDEO-06A): {change}. Same keep-warm grace, "
            "--disable-pinned-memory launch requirement, source preparation and readiness floors as the approved "
            "1.0.0; the floors are 1.0.0's, not measured here. NOT QUALIFIED: offline catalog and graph tests only, "
            "no physical run (VIDEO-06B). The approved 1.0.0 stays the version the picker offers and the default."
        ),
        backend_defaults=defaults,
    )


def build_wan_a14b_long_specs() -> tuple[WorkflowSpec, ...]:
    return (
        _long_version(WAN_A14B_LONG_VERSION, riflex=False),
        _long_version(WAN_A14B_LONG_RIFLEX_VERSION, riflex=True),
    )
