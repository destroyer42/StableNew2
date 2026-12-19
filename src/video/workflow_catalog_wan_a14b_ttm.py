"""VIDEO-10A: experimental A14B version 1.12.0 with StableNew's own Time-to-Move node (directed motion).

A rough drag video (a cut-out moved along a path, made by ``src/video/drag_video_maker.py``) and its mask steer the
clip: ``StableNewTimeToMove`` (written from the Time-to-Move paper, arXiv 2511.08633) holds the reference latent
on each expert's sampler hook, the whole frame while sigma is above the weak clock and then only the masked region
until the strong clock.  Everything else is the approved 1.0.0 graph: the same experts, the 4-step distills, the start
image's I2V conditioning and the same sampler.

NOT QUALIFIED: offline tests only; it is untested with 4-step distills.  Per-job opt-in, no default changes, every
earlier version stays byte-identical.  The drag video and the mask arrive as ``stage_config.operator_controls.ttm_video`` and
``.ttm_mask`` (videos with the clip's frame count): two required file controls on the form, each hashed (SHA-256) at
admission and verified again at upload (VIDEO-10A-FORMS).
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

WAN_A14B_TTM_VERSION = "1.12.0"
WAN_A14B_TTM_NODE = "StableNewTimeToMove"
WAN_A14B_TTM_FILE = "stablenew_time_to_move.py"
WAN_A14B_TTM_STOCK_NODES = (
    "LoadVideo",
    "GetVideoComponents",
    "ResizeImageMaskNode",
    "VAEEncode",
    "ImageToMask",
)

# name: (label, default, minimum, maximum, step, help).  Thousandths of sigma; the clocks are sigmas so both experts
# read the same values.  The 4-step schedule at shift 5 is sigma 1.0, 0.9375, 0.833, 0.625: the defaults put the
# whole frame on the reference at step 1 and the masked region on it through step 2.  Unmeasured.
_CONTROLS: dict[str, tuple[str, int, int, int, int, str]] = {
    "ttm_weak_milli": (
        "Background clock (sigma x 1000)",
        990,
        500,
        1000,
        10,
        "While sigma is above this the whole frame follows the drag video; below it the background is free. "
        "Lower = the background keeps the drag video's look longer.",
    ),
    "ttm_strong_milli": (
        "Subject clock (sigma x 1000)",
        900,
        0,
        1000,
        10,
        "While sigma is above this the masked region follows the drag video. Never above the background clock. "
        "Lower = the subject follows the drag more closely.",
    ),
}
_VIDEO_BINDINGS = {
    "ttm_video": (
        "stage_config.operator_controls.ttm_video",
        "Drag video (required): the start picture with the cut-out moved along a path, one frame per clip frame.",
    ),
    "ttm_mask": (
        "stage_config.operator_controls.ttm_mask",
        "Drag mask video (required): white where the moved region is in each frame, one frame per clip frame.",
    ),
}


def _template() -> dict[str, Any]:
    graph = a14b._prompt_template()

    def clip_frames(video_binding: str, ids: tuple[str, str, str], method: str) -> None:
        load, parts, size = ids
        graph[load] = {
            "class_type": "LoadVideo",
            "inputs": {"file": f"{{{{input.{video_binding}}}}}"},
        }
        graph[parts] = {"class_type": "GetVideoComponents", "inputs": {"video": [load, 0]}}
        graph[size] = {
            "class_type": "ResizeImageMaskNode",
            "inputs": {
                "input": [parts, 0],
                "resize_type": "scale dimensions",
                "resize_type.width": "{{input.target_width}}",
                "resize_type.height": "{{input.target_height}}",
                "resize_type.crop": "center",
                "scale_method": method,
            },
        }

    clip_frames("ttm_video", ("30", "31", "32"), "area")
    graph["33"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["32", 0], "vae": ["8", 0]}}
    clip_frames("ttm_mask", ("34", "35", "36"), "nearest-exact")
    graph["37"] = {"class_type": "ImageToMask", "inputs": {"image": ["36", 0], "channel": "red"}}
    for node_id, sampling, target in (("38", "5", "13"), ("39", "6", "14")):
        graph[node_id] = {
            "class_type": WAN_A14B_TTM_NODE,
            "inputs": {
                "model": [sampling, 0],
                "reference": ["33", 0],
                "mask": ["37", 0],
                "weak_sigma_milli": "{{input.ttm_weak_milli}}",
                "strong_sigma_milli": "{{input.ttm_strong_milli}}",
            },
        }
        graph[target]["inputs"]["model"] = [node_id, 0]
    graph["16"]["inputs"]["filename_prefix"] = "stablenew/wan_a14b_ttm_{{request.job_id}}"
    return graph


def build_wan_a14b_ttm_spec() -> WorkflowSpec:
    base = a14b.build_wan_a14b_spec()
    defaults = deepcopy(base.backend_defaults)
    defaults["make_video_default"] = False
    defaults["prompt_template"] = _template()
    change = (
        "StableNewTimeToMove (dual-clock hold of a drag video and mask) on each expert's sampler"
    )
    defaults["provenance"]["qualification"] = (
        f"NOT QUALIFIED: VIDEO-10A experimental version ({change}); offline tests only, no physical run"
    )
    defaults["operator_controls"] = [
        {
            "name": name,
            "kind": "text",
            "file": "video",
            "required": True,
            "label": label,
            "help": text,
        }
        for name, label, text in (
            ("ttm_video", "Drag video (path)", _VIDEO_BINDINGS["ttm_video"][1]),
            ("ttm_mask", "Drag mask video (path)", _VIDEO_BINDINGS["ttm_mask"][1]),
        )
    ] + [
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
        for name, (label, default, minimum, maximum, step, help_text) in _CONTROLS.items()
    ]
    fixed = defaults["operator_projection"]["fixed_settings"]
    fixed["time_to_move"] = (
        "drag video and mask held by sigma clocks on both experts (Time-to-Move, arXiv 2511.08633); "
        "the 4-step distills are untested with it"
    )
    fixed["hardware"] = "NOT QUALIFIED; readiness floors are 1.0.0's (321F) and unmeasured here"
    bindings = (
        *base.input_bindings,
        *(
            WorkflowInputBinding(
                binding_name=name, source_field=source, backend_key=name, description=text
            )
            for name, (source, text) in _VIDEO_BINDINGS.items()
        ),
        *(
            WorkflowInputBinding(
                binding_name=name,
                source_field=f"stage_config.operator_controls.{name}",
                backend_key=name,
                description=control[5],
            )
            for name, control in _CONTROLS.items()
        ),
    )
    owned = WorkflowDependencySpec(
        dependency_id=f"owned_{WAN_A14B_TTM_NODE.lower()}",
        dependency_kind="owned_node",
        locator=WAN_A14B_TTM_NODE,
        version_hint=WAN_A14B_TTM_FILE,
        description=f"StableNew's own node {WAN_A14B_TTM_NODE} ({WAN_A14B_TTM_FILE}, Time-to-Move)",
    )
    return replace(
        base,
        workflow_version=WAN_A14B_TTM_VERSION,
        display_name="Wan2.2 I2V-A14B directed motion (Experimental, Time-to-Move)",
        description=(
            f"Experimental version of the approved Wan2.2 I2V-A14B workflow: {change}. A rough drag video and its mask "
            "(made by src/video/drag_video_maker.py) steer the motion; how well the 4-step distills follow them has "
            "not been measured."
        ),
        input_bindings=bindings,
        dependency_specs=a14b._dependency_specs(
            a14b.WAN_A14B_MODEL_FILES,
            (*a14b.WAN_A14B_STOCK_NODES, *WAN_A14B_TTM_STOCK_NODES),
            (owned,),
        ),
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{a14b.WAN_A14B_ID}@{WAN_A14B_TTM_VERSION}",
        governance_notes=(
            f"EXPERIMENTAL, per-job opt-in only (VIDEO-10A): {change}. Same keep-warm grace, --disable-pinned-memory "
            "launch requirement, source preparation and readiness floors as the approved 1.0.0; the floors are 1.0.0's, "
            "not measured here. NOT QUALIFIED: offline catalog and graph tests only, no physical run. The approved "
            "1.0.0 stays the version the picker offers and the default."
        ),
        backend_defaults=defaults,
    )


def build_wan_a14b_ttm_specs() -> tuple[WorkflowSpec, ...]:
    return (build_wan_a14b_ttm_spec(),)
