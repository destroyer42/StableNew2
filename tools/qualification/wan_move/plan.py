"""The MOVE-B run plan: the operator's pictures and paths turned into frozen clips, and each clip's graph.

Graphs are not written here: each one is the app's own catalog template rendered by ``WorkflowCompiler``, so the pilot sends
what the product would send. The plan records every picture's SHA-256, every paths document, the compiled tracks' and the
graph's digest; ``run`` recompiles and refuses when any of them no longer matches.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.video.movement_paths import MovementPathsError, compile_movement_paths
from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_catalog import build_builtin_workflow_specs
from src.video.workflow_catalog_wan_a14b import WAN_A14B_FULL_PICTURE_ID
from src.video.workflow_catalog_wan_move import WAN_MOVE_MODEL_FILES, build_wan_move_spec
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_contracts import WorkflowSpec
from src.video.workflow_source_preparation import (
    TransformedWorkflowSource,
    transform_declared_workflow_source,
)
from tools.qualification.bernini_trial.graphs import graph_digest
from tools.qualification.bernini_trial.plan import SourceRefused, file_sha256

PLAN_SCHEMA = "stablenew.wan-move-pilot-plan.v1"
ARM_GRID, ARM_SINGLE, ARM_A14B, ARM_STILL, ARM_REPEAT = (
    "grid",
    "single",
    "a14b",
    "strength0",
    "repeat",
)
FIT_ARM = "fit"
#: Pilot 2 only: the grid arm with one prompt for every picture that names no movement.
ARM_NEUTRAL = "grid-neutral"
#: The three arms Rob compares, in the order they run (so models are loaded once).
COMPARED_ARMS = (ARM_GRID, ARM_SINGLE, ARM_A14B)
PATH_IDS = ("drag", "part")  # one whole-subject drag, one part such as an arm
PICTURE_COUNT = 6
FULL_FRAMES, SHORT_FRAMES = 81, 17
DEFAULT_SEED = 1214
_ID = re.compile(r"[a-z0-9]{1,12}")

#: Proposed; Rob may change it (design section 6, MOVE-B).
ACCEPTANCE = {
    "status": "proposed",
    "no_gpu_fault": True,
    "peak_vram_below_mib": int(11.5 * 1024),
    "grid_follow_yes_at_least": 9,
    "grid_follow_of": 12,
    # "no more than slightly below A14B": yes = 1, partly = 0.5, summed over the 12 clips of each arm
    "looks_right_points_below_a14b_at_most": 1.0,
}


@dataclass(frozen=True)
class Clip:
    clip_id: str
    arm: str
    picture: str
    path: str
    frames: int
    seed: int
    strength: float
    fresh_process: bool = False


#: The A14B version both pilots ran with. Pinned (COMFY-0482-PICKER): the picker default moved to the 0.48.2 copy,
#: and a pilot's plan and digest must not follow it.
A14B_PILOT_VERSION = "1.2.0"


def a14b_spec() -> WorkflowSpec:
    """The A14B full-picture version the pilots ran with."""

    for spec in build_builtin_workflow_specs():
        if (
            spec.workflow_id == WAN_A14B_FULL_PICTURE_ID
            and spec.workflow_version == A14B_PILOT_VERSION
        ):
            return spec
    raise SourceRefused([f"{WAN_A14B_FULL_PICTURE_ID} {A14B_PILOT_VERSION} is not in the catalog"])


def spec_for(arm: str) -> WorkflowSpec:
    return a14b_spec() if arm == ARM_A14B else build_wan_move_spec()


def clip_list(picture_ids: Sequence[str], seed: int) -> list[Clip]:
    """Fit clips first, then each arm in turn, the strength-0 control beside the Wan-Move arms, the repeat last."""

    first = picture_ids[0]
    clips = [
        Clip(f"fit-{frames}", FIT_ARM, first, PATH_IDS[0], frames, seed + 1000 + frames, 1.0)
        for frames in (SHORT_FRAMES, FULL_FRAMES)
    ]
    pairs = [(picture, path) for picture in picture_ids for path in PATH_IDS]
    for arm in COMPARED_ARMS:
        if arm == ARM_A14B:
            clips.append(
                Clip("control-still", ARM_STILL, first, PATH_IDS[0], FULL_FRAMES, seed, 0.0)
            )
        clips += [
            Clip(f"{p}-{path}-{arm}", arm, p, path, FULL_FRAMES, seed + number, 1.0)
            for number, (p, path) in enumerate(pairs)
        ]
    # the same job as the first grid clip, in a new ComfyUI so nothing is answered from its cache
    clips.append(
        Clip("control-repeat", ARM_REPEAT, first, PATH_IDS[0], FULL_FRAMES, seed, 1.0, True)
    )
    return clips


def repeat_of(plan: Mapping[str, Any]) -> str:
    first = plan["pictures"][0]
    return f"{first['id']}-{first['paths'][0]['id']}-{ARM_GRID}"


def picture_of(plan: Mapping[str, Any], picture: str) -> Mapping[str, Any]:
    return next(entry for entry in plan["pictures"] if entry["id"] == picture)


def path_of(plan: Mapping[str, Any], clip: Clip) -> Mapping[str, Any]:
    return next(p for p in picture_of(plan, clip.picture)["paths"] if p["id"] == clip.path)


def prepared_name(entry: Mapping[str, Any]) -> str:
    return f"wan_move_{entry['id']}_{entry['sha256'][:8]}.png"


def prepare_picture(image: Path) -> TransformedWorkflowSource:
    """The Wan-Move catalog's cover crop, used for all arms so every arm starts from the same pixels."""

    policy = build_wan_move_spec().backend_defaults["source_preparation"]
    return transform_declared_workflow_source(source_path=image, policy=policy)


def _frame_of(prepared: TransformedWorkflowSource) -> dict[str, Any]:
    geometry = prepared.geometry
    left, top, right, bottom = geometry.crop_box
    width, height = geometry.source_dimensions["width"], geometry.source_dimensions["height"]
    return {
        "width": geometry.prepared_dimensions["width"],
        "height": geometry.prepared_dimensions["height"],
        "crop": {
            "x": left / width,
            "y": top / height,
            "width": min(1.0, (right - left) / width),
            "height": min(1.0, (bottom - top) / height),
        },
    }


def _document(raw: Any, frame: Mapping[str, Any], where: str) -> dict[str, Any]:
    """The operator's document with the frame filled in, or refused when it was drawn on a different frame."""

    if not isinstance(raw, Mapping):
        raise SourceRefused([f"{where}: document must be an object"])
    document = dict(raw)
    given = document.get("frame")
    if given is None:
        document["frame"] = dict(frame)
        return document
    try:
        same = (given["width"], given["height"]) == (frame["width"], frame["height"]) and all(
            abs(given["crop"][key] - frame["crop"][key]) < 1e-3 for key in frame["crop"]
        )
    except (KeyError, TypeError):
        same = False
    if not same:
        raise SourceRefused(
            [
                f"{where}: its frame is not this picture's; leave frame out or use {json.dumps(frame)}"
            ]
        )
    return document


def build_graph(plan: Mapping[str, Any], clip: Clip) -> tuple[dict[str, Any], str | None]:
    """``(graph, track_coords)`` of one clip; the tracks are ``None`` for the A14B arm."""

    entry, path = picture_of(plan, clip.picture), path_of(plan, clip)
    size = entry["size"]
    spec = spec_for(clip.arm)
    tracks = None
    if clip.arm != ARM_A14B:
        tracks = compile_movement_paths(
            path["document"],
            width=size[0],
            height=size[1],
            length=clip.frames,
            single_point=clip.arm == ARM_SINGLE,
        ).track_coords
    request = VideoExecutionRequest(
        backend_id=spec.backend_id,
        stage_name="video_workflow",
        stage_config={
            "seed": clip.seed,
            "frame_count": clip.frames,
            "source_preparation": {"target_dimensions": {"width": size[0], "height": size[1]}},
        },
        output_dir=Path("wan_move"),
        input_image_path=Path(prepared_name(entry)),
        prompt=plan["neutral_prompt"] if clip.arm == ARM_NEUTRAL else path["prompt"],
        negative_prompt=spec.backend_defaults["default_negative_prompt"],
        # the repeat is the same job as the clip it repeats, file name prefix included
        job_id=repeat_of(plan) if clip.arm == ARM_REPEAT else clip.clip_id,
        workflow_id=spec.workflow_id,
        workflow_version=spec.workflow_version,
        workflow_inputs={"track_coords": tracks} if tracks else {},
    )
    graph = json.loads(
        json.dumps(WorkflowCompiler().compile(spec, request).backend_payload["prompt"])
    )
    if tracks is not None and clip.strength != 1.0:
        for node in graph.values():
            if node["class_type"] == "WanMoveTrackToVideo":
                node["inputs"]["strength"] = clip.strength
    return graph, tracks


def _text_digest(text: str | None) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest() if text else ""


def make_plan(inputs_file: Path) -> dict[str, Any]:
    """Read the operator's pictures-and-paths file; raises ``SourceRefused`` with every problem found."""

    try:
        raw = json.loads(inputs_file.read_text(encoding="utf-8"))
        pictures = raw["pictures"]
        seed = int(raw.get("seed", DEFAULT_SEED))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SourceRefused([f"{inputs_file}: not a pictures file ({exc})"]) from exc
    if not isinstance(pictures, list) or len(pictures) != PICTURE_COUNT:
        raise SourceRefused([f"{inputs_file}: exactly {PICTURE_COUNT} pictures are needed"])

    problems: list[str] = []
    entries: list[dict[str, Any]] = []
    for number, picture in enumerate(pictures):
        where = f"pictures[{number}]"
        try:
            picture_id = str(picture["id"])
            if not _ID.fullmatch(picture_id) or any(e["id"] == picture_id for e in entries):
                raise SourceRefused([f"{where}: id must be unique, 1-12 of a-z and 0-9"])
            image = (inputs_file.parent / picture["image"]).resolve()
            prepared = prepare_picture(image)
            frame = _frame_of(prepared)
            by_id = {str(p["id"]): p for p in picture["paths"]}
            if set(by_id) != set(PATH_IDS) or len(picture["paths"]) != len(PATH_IDS):
                raise SourceRefused([f"{where}: paths must be exactly {', '.join(PATH_IDS)}"])
            paths = []
            for path_id in PATH_IDS:
                label = f"{where}.{path_id}"
                prompt = str(by_id[path_id]["prompt"]).strip()
                if not prompt:
                    raise SourceRefused([f"{label}: the prompt must describe the movement"])
                document = _document(by_id[path_id]["document"], frame, label)
                for length in (SHORT_FRAMES, FULL_FRAMES):
                    compile_movement_paths(
                        document, width=frame["width"], height=frame["height"], length=length
                    )
                paths.append({"id": path_id, "prompt": prompt, "document": document})
            entries.append(
                {
                    "id": picture_id,
                    "image": str(image),
                    "sha256": file_sha256(image),
                    "size": [frame["width"], frame["height"]],
                    "paths": paths,
                }
            )
        except SourceRefused as exc:
            problems += exc.problems
        except (MovementPathsError, ValueError, KeyError, TypeError) as exc:
            problems.append(f"{where}: {type(exc).__name__}: {exc}")
    if problems:
        raise SourceRefused(problems)

    a14b = a14b_spec()
    plan: dict[str, Any] = {
        "schema": PLAN_SCHEMA,
        "seed": seed,
        "acceptance": dict(ACCEPTANCE),
        "workflows": {
            spec.workflow_id: spec.workflow_version for spec in (build_wan_move_spec(), a14b)
        },
        "models": [
            {"id": dependency, "filename": filename, "loader": loader, "sha256": digest}
            for dependency, filename, loader, digest in WAN_MOVE_MODEL_FILES
        ],
        "run": {"clip_limit_minutes": 30},
        "pictures": entries,
    }
    clips = []
    for clip in clip_list([e["id"] for e in entries], seed):
        graph, tracks = build_graph(plan, clip)
        clips.append(
            {
                **clip.__dict__,
                "tracks_sha256": _text_digest(tracks),
                "graph_sha256": graph_digest(graph),
            }
        )
    plan["clips"] = clips
    return plan


def clips_of(plan: Mapping[str, Any]) -> list[Clip]:
    return [Clip(**{k: row[k] for k in Clip.__dataclass_fields__}) for row in plan["clips"]]


def plan_digest(plan: Mapping[str, Any]) -> str:
    text = json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_plan(path: Path) -> dict[str, Any]:
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SourceRefused([f"no readable plan at {path} (run `plan` first): {exc}"]) from exc
    if plan.get("schema") != PLAN_SCHEMA:
        raise SourceRefused([f"{path} is not a {PLAN_SCHEMA} plan"])
    return plan


def check_inputs(plan: Mapping[str, Any]) -> None:
    """Every picture and every compiled graph still matches the plan; raises ``SourceRefused``."""

    problems = []
    for entry in plan["pictures"]:
        image = Path(entry["image"])
        if not image.is_file() or file_sha256(image) != entry["sha256"]:
            problems.append(f"{entry['id']}: {image} is missing or has changed")
    for row, clip in zip(plan["clips"], clips_of(plan), strict=True):
        graph, tracks = build_graph(plan, clip)
        if (graph_digest(graph), _text_digest(tracks)) != (
            row["graph_sha256"],
            row["tracks_sha256"],
        ):
            problems.append(f"{clip.clip_id}: the graph or tracks differ from the plan; plan again")
    if problems:
        raise SourceRefused(problems)
