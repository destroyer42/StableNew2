"""The three graphs of the screen: today's Continue, SVI 2.0 Pro's next piece, and a clip's latents to start it from."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_catalog import build_builtin_workflow_specs
from src.video.workflow_catalog_wan_a14b import WAN_A14B_FULL_PICTURE_ID
from src.video.workflow_catalog_wan_a14b_svi_pro import (
    WAN_A14B_SVI_PRO_GAIN_INPUT,
    WAN_A14B_SVI_PRO_PREV_INPUT,
    WAN_A14B_SVI_PRO_VERSION,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_contracts import WorkflowSpec

#: What the app's Continue runs today (CONT-6 ran 1.1.0; the merged experts and GPU text encoder came later).
TODAY_VERSION = "1.3.0"
SIZE = (480, 832)
FRAMES, FPS = 81, 16
VAE_NODE = "8"


def spec_of(version: str) -> WorkflowSpec:
    for spec in build_builtin_workflow_specs():
        if spec.workflow_version == version and spec.workflow_id == (
            WAN_A14B_FULL_PICTURE_ID if version == TODAY_VERSION else "wan22_i2v_a14b_4step_v1"
        ):
            return spec
    raise LookupError(f"no A14B workflow {version} in the catalogue")


def _compile(
    spec: WorkflowSpec, *, image: str, prompt: str, seed: int, controls: dict[str, Any], name: str
) -> dict[str, Any]:
    width, height = SIZE
    request = VideoExecutionRequest(
        backend_id=spec.backend_id,
        stage_name="video_workflow",
        stage_config={
            "seed": seed,
            "frame_count": FRAMES,
            "source_preparation": {"target_dimensions": {"width": width, "height": height}},
            "operator_controls": controls,
        },
        output_dir=Path("svi_gate2"),
        input_image_path=Path(image),
        prompt=prompt,
        negative_prompt=spec.backend_defaults["default_negative_prompt"],
        job_id=name,
        workflow_id=spec.workflow_id,
        workflow_version=spec.workflow_version,
        workflow_inputs={},
    )
    compiled = WorkflowCompiler().compile(spec, request).backend_payload["prompt"]
    return json.loads(json.dumps(compiled))


def today_graph(*, image: str, prompt: str, seed: int, name: str) -> dict[str, Any]:
    """Continue as the app does it: the hand-off frame is the start picture."""

    return _compile(
        spec_of(TODAY_VERSION), image=image, prompt=prompt, seed=seed, controls={}, name=name
    )


def svi_graph(*, anchor: str, previous: str, prompt: str, seed: int, name: str) -> dict[str, Any]:
    """SVI 2.0 Pro's next piece: the original picture plus the last latents of the piece before."""

    controls = {WAN_A14B_SVI_PRO_PREV_INPUT: previous, WAN_A14B_SVI_PRO_GAIN_INPUT: 1.0}
    return _compile(
        spec_of(WAN_A14B_SVI_PRO_VERSION),
        image=anchor,
        prompt=prompt,
        seed=seed,
        controls=controls,
        name=name,
    )


def latent_graph(*, video: str, name: str) -> dict[str, Any]:
    """An existing clip's latents, so SVI Pro can carry on from a clip it did not make."""

    vae = spec_of(TODAY_VERSION).backend_defaults["prompt_template"][VAE_NODE]
    return {
        "v": {"class_type": "LoadVideo", "inputs": {"file": video}},
        "f": {"class_type": "GetVideoComponents", "inputs": {"video": ["v", 0]}},
        "vae": {"class_type": vae["class_type"], "inputs": dict(vae["inputs"])},
        "e": {"class_type": "VAEEncode", "inputs": {"pixels": ["f", 0], "vae": ["vae", 0]}},
        "s": {
            "class_type": "SaveLatent",
            "inputs": {"samples": ["e", 0], "filename_prefix": f"stablenew/{name}"},
        },
    }
