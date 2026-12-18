"""Frozen six-picture, one-seed comparison: today's 81, then 161/241 off and on.

Inputs: {"seed": 1217, "riflex_k": <owner's integer 1..22>, "pictures":
[{"id": "p1", "image": "p1.png", "prompt": "the subject walks"}, ...]}.
No placeholder pictures or inferred RIFLEx index: all six files must be readable.
Graphs come from the existing catalog/compiler; nothing edits workflow versions.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from src.video.owned_comfy_nodes import load_owned_nodes
from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_catalog_wan_a14b import WAN_A14B_FULL_PICTURE_ID, WAN_A14B_ID
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_registry import build_default_workflow_registry
from src.video.workflow_source_preparation import transform_declared_workflow_source
from tools.qualification.bernini_trial.graphs import graph_digest
from tools.qualification.bernini_trial.plan import SourceRefused, file_sha256
from tools.qualification.wan_move.plan import plan_digest as plan_digest

SCHEMA = "stablenew.long-clip-plan.v1"
# COMFY-0482-PICKER: today's full-picture baseline, frozen rather than following defaults.
BASELINE = (WAN_A14B_FULL_PICTURE_ID, "1.3.0")
ARMS = ((81, "today"), (161, "off"), (161, "on"), (241, "off"), (241, "on"))


def model_pins() -> list[dict[str, Any]]:
    pins = {}
    for arm in ("today", "off", "on"):
        spec = spec_for(arm)
        hashes = spec.backend_defaults["provenance"]["files"]
        for dependency in spec.dependency_specs:
            if dependency.dependency_kind == "model_file":
                pins[dependency.locator] = {
                    "id": dependency.dependency_id,
                    "filename": dependency.locator,
                    "loader": dependency.version_hint,
                    "sha256": hashes[dependency.locator],
                }
    return sorted(pins.values(), key=lambda p: p["filename"])


@lru_cache(maxsize=3)
def spec_for(arm: str):
    identity = BASELINE if arm == "today" else (WAN_A14B_ID, "1.11.0" if arm == "on" else "1.10.0")
    return build_default_workflow_registry().get(*identity, allow_experimental=True)


def prepared_name(picture: Mapping[str, Any]) -> str:
    return f"long_clip_{picture['id']}_{picture['sha256'][:12]}.png"


def picture_of(plan: Mapping[str, Any], clip: Mapping[str, Any]) -> Mapping[str, Any]:
    return next(p for p in plan["pictures"] if p["id"] == clip["picture"])


def prepare_picture(path: Path):
    return transform_declared_workflow_source(
        source_path=path, policy=spec_for("today").backend_defaults["source_preparation"]
    )


def clip_list(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "clip_id": f"{p['id']}-{frames}-{arm}",
            "picture": p["id"],
            "frames": frames,
            "arm": arm,
            "seed": plan["seed"],
            "riflex_k": plan["riflex_k"] if arm == "on" else 0,
            "workflow_id": spec_for(arm).workflow_id,
            "workflow_version": spec_for(arm).workflow_version,
        }
        for frames, arm in ARMS
        for p in plan["pictures"]
    ]


def build_graph(plan: Mapping[str, Any], clip: Mapping[str, Any]) -> dict[str, Any]:
    entry, spec = picture_of(plan, clip), spec_for(clip["arm"])
    controls = {} if clip["arm"] == "today" else {"context_length": 81, "context_overlap": 24}
    if clip["arm"] == "on":
        controls["riflex_k"] = clip["riflex_k"]
    request = VideoExecutionRequest(
        backend_id=spec.backend_id,
        stage_name="video_workflow",
        stage_config={
            "seed": clip["seed"],
            "frame_count": clip["frames"],
            "operator_controls": controls,
            "source_preparation": {
                "target_dimensions": dict(zip(("width", "height"), entry["size"], strict=True))
            },
        },
        output_dir=Path("long_clip"),
        input_image_path=Path(prepared_name(entry)),
        prompt=entry["prompt"],
        negative_prompt=spec.backend_defaults["default_negative_prompt"],
        job_id=clip["clip_id"],
        workflow_id=spec.workflow_id,
        workflow_version=spec.workflow_version,
    )
    return WorkflowCompiler().compile(spec, request).backend_payload["prompt"]


def make_plan(inputs: Path) -> dict[str, Any]:
    try:
        raw = json.loads(inputs.read_text(encoding="utf-8"))
        seed, k = raw["seed"], raw["riflex_k"]
        if type(seed) is not int or not 0 <= seed < 2**63:
            raise ValueError("seed must be an explicit nonnegative integer below 2**63")
        if type(k) is not int or not 1 <= k <= 22:
            raise ValueError("riflex_k must be the owner's explicit integer 1..22 for on trials")
        if not isinstance(raw["pictures"], list) or len(raw["pictures"]) != 6:
            raise ValueError("exactly six real start pictures with prompts are required")
        pictures = []
        for p in raw["pictures"]:
            if not isinstance(p["id"], str) or not re.fullmatch(r"[a-z0-9]{1,12}", p["id"]):
                raise ValueError("picture ids must be 1..12 lowercase letters/digits")
            if p["id"] in {e["id"] for e in pictures}:
                raise ValueError("picture ids must be unique")
            if not isinstance(p["prompt"], str) or not p["prompt"].strip():
                raise ValueError("every picture needs a real prompt")
            image = (inputs.parent / p["image"]).resolve()
            prepared = prepare_picture(image)
            pictures.append(
                {
                    "id": p["id"],
                    "image": str(image),
                    "sha256": file_sha256(image),
                    "prepared_sha256": hashlib.sha256(prepared.to_png_bytes()).hexdigest(),
                    "size": [prepared.geometry.prepared_dimensions[d] for d in ("width", "height")],
                    "prompt": p["prompt"].strip(),
                }
            )
        if len({p["sha256"] for p in pictures}) != 6:
            raise ValueError("six different pictures are required")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SourceRefused([f"{inputs}: {exc}"]) from exc
    plan = {
        "schema": SCHEMA,
        "seed": seed,
        "riflex_k": k,
        "pictures": pictures,
        "models": model_pins(),
        "owned_node_sha256": load_owned_nodes()["stablenew_riflex_patch.py"],
    }
    plan["clips"] = [
        {**c, "graph_sha256": graph_digest(build_graph(plan, c))} for c in clip_list(plan)
    ]
    return plan


def check_inputs(plan: Mapping[str, Any]) -> None:
    """Reject incomplete/tampered matrices, changed pictures, preprocessing or graphs."""
    try:
        if plan["schema"] != SCHEMA:
            raise ValueError("unknown plan schema")
        if (
            plan["models"] != model_pins()
            or plan["owned_node_sha256"] != load_owned_nodes()["stablenew_riflex_patch.py"]
        ):
            raise ValueError("model or owned node pins changed")
        if type(plan["seed"]) is not int or not 0 <= plan["seed"] < 2**63:
            raise ValueError("explicit integer seed required")
        if type(plan["riflex_k"]) is not int or not 1 <= plan["riflex_k"] <= 22:
            raise ValueError("explicit riflex_k 1..22 required")
        pictures = plan["pictures"]
        if len(pictures) != 6 or len({p["id"] for p in pictures}) != 6:
            raise ValueError("six unique picture ids required")
        if len({p["sha256"] for p in pictures}) != 6:
            raise ValueError("six different pictures required")
        for p in pictures:
            if not isinstance(p["id"], str) or not re.fullmatch(r"[a-z0-9]{1,12}", p["id"]):
                raise ValueError("invalid picture id")
            if not isinstance(p["prompt"], str) or not p["prompt"].strip():
                raise ValueError("missing picture prompt")
            prepared = prepare_picture(Path(p["image"]))
            if [prepared.geometry.prepared_dimensions[d] for d in ("width", "height")] != p["size"]:
                raise ValueError("prepared dimensions changed")
            if (
                file_sha256(Path(p["image"])) != p["sha256"]
                or hashlib.sha256(prepared.to_png_bytes()).hexdigest() != p["prepared_sha256"]
            ):
                raise ValueError(f"{p['id']}: picture or prepared pixels changed")
        expected = [
            {**c, "graph_sha256": graph_digest(build_graph(plan, c))} for c in clip_list(plan)
        ]
        if expected != plan["clips"]:
            raise ValueError("clip coverage, identity or graph changed; create a new plan")
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
        raise SourceRefused([str(exc)]) from exc


def load_plan(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
