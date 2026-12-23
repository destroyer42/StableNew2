"""The clips, prompts, seeds and model files of the camera-control screen, as plain frozen data.

Three arms: ``fun`` (Fun-Camera A14B with the core camera nodes), ``uni3c`` (plain A14B plus the core Uni3C patch, guided by
a render of the start picture) and ``words`` (plain A14B, the move written in the prompt: the control of CAM-343 and the
whole of CAMERA-WORDS-A14B).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.video.workflow_contracts import WorkflowSpec
from tools.qualification.bernini_trial.graphs import graph_digest
from tools.qualification.bernini_trial.plan import SourceRefused, file_sha256
from tools.qualification.wan_move.plan import a14b_spec, prepare_picture

ARM_FUN, ARM_UNI3C, ARM_WORDS = "fun", "uni3c", "words"
ARMS = (ARM_FUN, ARM_UNI3C, ARM_WORDS)
FRAMES, FPS = 81, 16

#: CAM-343's four moves, with the sentence the control arm writes and the text the sitting shows.
MOVES: dict[str, tuple[str, str]] = {
    "dolly_in": ("The camera moves slowly forward toward the person.", "the camera moves closer"),
    "dolly_out": ("The camera pulls slowly back away from the person.", "the camera moves away"),
    "truck_left": ("The camera slides sideways to the left.", "the camera slides to the left"),
    "truck_right": ("The camera slides sideways to the right.", "the camera slides to the right"),
}
#: Fun-Camera has no preset for these; Uni3C and words can ask for them.
EXTENDED: dict[str, str] = {
    "orbit_left": "the camera moves around the person",
    "low_angle": "the person seen from a low angle, the camera looking up",
    "new_place": "the person in a new place, a sunny beach",
}
WORDINGS: dict[str, tuple[str, str, str]] = {
    "low_angle": (
        "Seen from a low angle, the camera looking up at them.",
        "The camera sinks to knee height and tilts up toward the person.",
        "Low-angle shot, the camera near the floor pointing upward.",
    ),
    "orbit_left": (
        "The camera orbits slowly around them.",
        "The camera circles around the person, showing them from the side.",
        "Arc shot: the camera moves in a half circle around them while they stay still.",
    ),
    "new_place": (
        "They stand on a sunny beach with the sea behind them.",
        "The background changes to a sunny beach with the sea.",
        "The scene moves to a new place: a beach by the sea in bright sunlight.",
    ),
}
FUN_POSE = {
    "dolly_in": "Zoom In",
    "dolly_out": "Zoom Out",
    "truck_left": "Pan Left",
    "truck_right": "Pan Right",
}
SWEEP_MOVE, SWEEP_SPEEDS = "dolly_in", (0.5, 2.0)
#: The moves the Uni3C arm renders beyond CAM-343's four (on the first picture).
UNI3C_EXTRA = ("orbit_left", "low_angle")

DEFAULT_PROMPT = "The person stands still and breathes gently, blinking now and then, soft light."

#: The files the screen adds to the plain A14B recipe: name -> (model folder, bytes). Downloaded on 23 December 2026.
MODELS: dict[str, tuple[str, int]] = {
    "wan2.2_fun_camera_high_noise_14B_fp8_scaled.safetensors": ("diffusion_models", 15301408048),
    "wan2.2_fun_camera_low_noise_14B_fp8_scaled.safetensors": ("diffusion_models", 15301408048),
    "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors": ("loras", 1226977424),
    "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors": ("loras", 1226977424),
    "Wan21_Uni3C_controlnet_fp16.safetensors": ("model_patches", 1997314376),
}


@dataclass(frozen=True)
class Clip:
    clip_id: str
    arm: str
    picture: str
    move: str
    seed: int
    speed: float = 1.0
    wording: int = 0


def check_model_files(models_root: Path) -> list[str]:
    """One line for every pinned file that is missing or has another size; empty when all are right."""

    problems = []
    for name, (folder, size) in MODELS.items():
        path = models_root / folder / name
        if not path.is_file():
            problems.append(f"missing: {folder}/{name}")
        elif path.stat().st_size != size:
            problems.append(f"{folder}/{name} has {path.stat().st_size} bytes, not {size}")
    return problems


def read_inputs(path: Path) -> list[dict[str, Any]]:
    """The two pictures of ``pictures.json``: ``{"pictures": [{"id", "image", "prompt"?}, ...]}``."""

    data = json.loads(path.read_text(encoding="utf-8"))
    pictures = data.get("pictures") if isinstance(data, dict) else None
    if not isinstance(pictures, list) or len(pictures) != 2:
        raise SourceRefused(["the inputs file needs exactly two pictures"])
    found = []
    for number, entry in enumerate(pictures):
        ident = str(entry.get("id") or "")
        image = Path(str(entry.get("image") or ""))
        if not ident.isidentifier() or not image.is_file():
            raise SourceRefused([f"picture {number}: needs an identifier id and an existing image"])
        found.append(
            {"id": ident, "image": str(image), "prompt": entry.get("prompt") or DEFAULT_PROMPT}
        )
    if found[0]["id"] == found[1]["id"]:
        raise SourceRefused(["the two pictures need different ids"])
    return found


def clip_list(picture_ids: list[str], seed: int) -> list[Clip]:
    """The screen in running order: the arms take turns, and every arm of one picture and move shares a seed."""

    first = picture_ids[0]
    moves = list(MOVES)
    clips: list[Clip] = []
    for p, picture in enumerate(picture_ids):
        for m, move in enumerate(moves):
            shared = seed + 100 * p + m
            clips += [Clip(f"{arm}-{picture}-{move}", arm, picture, move, shared) for arm in ARMS]
    for speed in SWEEP_SPEEDS:
        clips.append(
            Clip(
                f"fun-{first}-{SWEEP_MOVE}-speed{str(speed).replace('.', '_')}",
                ARM_FUN,
                first,
                SWEEP_MOVE,
                seed + moves.index(SWEEP_MOVE),
                speed=speed,
            )
        )
    for e, move in enumerate(EXTENDED):
        shared = seed + 200 + e
        if move in UNI3C_EXTRA:
            clips.append(Clip(f"uni3c-{first}-{move}", ARM_UNI3C, first, move, shared))
        clips += [
            Clip(f"words-{first}-{move}-{n}", ARM_WORDS, first, move, shared, wording=n)
            for n in (1, 2, 3)
        ]
    return clips


def warmup_clip(picture_id: str, seed: int) -> Clip:
    """Run first and thrown away."""

    return Clip("warmup", ARM_WORDS, picture_id, SWEEP_MOVE, seed + 999)


def canaries(clips: list[Clip]) -> list[Clip]:
    """The first clip of each arm."""

    return [next(c for c in clips if c.arm == arm) for arm in ARMS]


def build_plan(pictures: list[dict[str, Any]], seed: int) -> dict[str, Any]:
    """The frozen plan: each picture pinned by hash and prepared size."""

    entries = []
    for entry in pictures:
        prepared = prepare_picture(Path(entry["image"]))
        size = prepared.geometry.prepared_dimensions
        entries.append(
            {
                **entry,
                "sha256": file_sha256(Path(entry["image"])),
                "size": [size["width"], size["height"]],
            }
        )
    spec: WorkflowSpec = a14b_spec()
    return {
        "title": "Camera control on Wan 2.2",
        "seed": seed,
        "pictures": entries,
        "frames": FRAMES,
        "plain_workflow": {"id": spec.workflow_id, "version": spec.workflow_version},
        "uni3c": {"strength": 1.0, "experts": ["high"]},
        "clips": [clip.__dict__ for clip in clip_list([e["id"] for e in entries], seed)],
        "run": {"clip_limit_minutes": 40},
    }


def clips_of(plan: Mapping[str, Any]) -> list[Clip]:
    return [Clip(**entry) for entry in plan["clips"]]


def plan_digest(plan: Mapping[str, Any]) -> str:
    return graph_digest(dict(plan))


def picture_of(plan: Mapping[str, Any], ident: str) -> Mapping[str, Any]:
    return next(entry for entry in plan["pictures"] if entry["id"] == ident)


def prompt_for(plan: Mapping[str, Any], clip: Clip) -> str:
    """The subject's prompt; only the ``words`` arm writes the camera into it."""

    base = str(picture_of(plan, clip.picture)["prompt"])
    if clip.arm != ARM_WORDS:
        return base
    sentence = WORDINGS[clip.move][clip.wording - 1] if clip.wording else MOVES[clip.move][0]
    return f"{base} {sentence}"


def prepared_name(entry: Mapping[str, Any]) -> str:
    return f"camera_{entry['id']}_{entry['sha256'][:8]}.png"


def guide_name(entry: Mapping[str, Any], move: str) -> str:
    return f"camera_{entry['id']}_{entry['sha256'][:8]}_{move}.mp4"
