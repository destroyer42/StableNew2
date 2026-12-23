"""The rules, written before any result (section 9 of the design), and the script that picks the 24 pictures.

The plan holds picture paths and prompts, so it lives in a folder outside the repository.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

FORGE, COMFY = "forge_webui", "comfyui"
GROUPS = ("large_face", "small_face", "several_faces", "hands")
PER_GROUP = 6
MIN_LORA = 6
WHOLE_JOBS = 4
#: The order of the blocks: engine and which half of the 24 pictures.
BLOCKS = ((FORGE, 0), (COMFY, 0), (COMFY, 1), (FORGE, 1))

#: One face of at least this share of the picture is "large", a smaller one "small".
LARGE_FACE_SHARE = 0.05
#: Hands "in clear view": one hand at least this sure and this large, with fewer than two faces.
HAND_SCORE, HAND_SHARE = 0.5, 0.01
DETECT_CONFIDENCE = 0.3

#: Section 9, not to be changed after the first picture is made.
RULES = {
    "masks_same_count_of_24": 23,
    "mask_overlap": 0.95,
    "forge_points_at_most": 14,
    "extra_broken_at_most": 1,
    "text": (
        "All 48 passes and 4 whole jobs complete and ComfyUI starts once per whole job. Both engines keep the same "
        "number of masks on at least 23 of 24 pictures, and each pair of masks there overlaps at least 0.95. No pixel "
        "outside the authorized region changes. ComfyUI's start step, redraw size and LoRA list are what the settings "
        "ask for. Then, in the blind sitting, a 'same' is half a point for each: ComfyUI passes if Forge has at most "
        "14 of 24 points and ComfyUI has at most one more broken picture than Forge."
    ),
}
#: Settings that must be written out, so what was asked for can be read back.
REQUIRED_SETTINGS = (
    "adetailer_steps",
    "adetailer_denoise",
    "adetailer_hands_steps",
    "adetailer_hands_denoise",
)
SAMPLING_KEYS = ("sampler_name", "scheduler", "steps", "cfg_scale", "width", "height")
_LORA = re.compile(r"<lora:([^:>]+)(?::([^:>]+))?[^>]*>", re.IGNORECASE)

#: ``path -> (faces, hands, (width, height))``; a face or hand is ``(box, score)``.
Detect = Callable[[Path], tuple[Sequence[Any], Sequence[Any], tuple[int, int]]]


class PlanRefused(Exception):
    """The inputs do not allow a plan or a run; nothing was started."""


def plan_digest(plan: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode("utf-8")).hexdigest()


def lora_tags(prompt: str) -> list[tuple[str, float]]:
    return [(m.group(1).strip(), float(m.group(2) or 1.0)) for m in _LORA.finditer(prompt or "")]


def _share(box: Sequence[float], size: tuple[int, int]) -> float:
    return (box[2] - box[0]) * (box[3] - box[1]) / (size[0] * size[1])


def group_of(faces: Sequence[Any], hands: Sequence[Any], size: tuple[int, int]) -> str | None:
    if len(faces) >= 2:
        return "several_faces"
    if any(score >= HAND_SCORE and _share(box, size) >= HAND_SHARE for box, score in hands):
        return "hands"
    if not faces:
        return None
    return "large_face" if _share(faces[0][0], size) >= LARGE_FACE_SHARE else "small_face"


def read_picture(path: Path) -> dict[str, Any] | None:
    """What a stored picture records, or ``None`` when it was not made by txt2img alone (a pass would show)."""

    from src.utils.image_metadata import (
        ImageMetadataContractV26,
        extract_embedded_metadata,
        read_image_metadata,
        resolve_model_vae_fields,
        resolve_rework_baseline,
    )

    if read_image_metadata(path).get(ImageMetadataContractV26.KEY_STAGE) != "txt2img":
        return None
    payload = extract_embedded_metadata(path).payload
    if not payload:
        return None
    baseline = resolve_rework_baseline(payload)
    model, vae = resolve_model_vae_fields(payload)
    stage = payload.get("stage_manifest") or {}
    config = stage.get("config") or {}
    # A whole job makes the picture again, so it needs the settings that made it.
    sampling = {key: config[key] for key in SAMPLING_KEYS if config.get(key) not in (None, "")}
    if not {"sampler_name", "steps", "width", "height"} <= sampling.keys():
        return None
    return {
        "sampling": sampling,
        "prompt": baseline.prompt,
        "negative_prompt": baseline.negative_prompt,
        "model": model,
        "vae": vae,
        "clip_skip": config.get("clip_skip"),
    }


def is_sdxl(model: str) -> bool:
    from src.image_backends.comfy_sdxl_profile import SdxlComfyError, require_sdxl_checkpoint

    try:
        require_sdxl_checkpoint(model)
    except SdxlComfyError:
        return False
    return True


def app_detector() -> Detect:
    """The app's own face and hand detectors, on the CPU."""

    import numpy as np
    from PIL import Image

    from src.pipeline.face_pass_detector import load_detector

    face, hand = load_detector("face_yolov8n.pt"), load_detector("hand_yolov8n.pt")

    def detect(path: Path) -> tuple[Any, Any, tuple[int, int]]:
        with Image.open(path) as image:
            pixels, size = np.asarray(image.convert("RGB")), image.size
        found = [
            [(tuple(d.box), float(d.score)) for d in model.detect(pixels, DETECT_CONFIDENCE)]
            for model in (face, hand)
        ]
        return found[0], found[1], size

    return detect


def _choose(pools: Mapping[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Six per group, taking LoRA pictures first until six across the groups have one."""

    have = {g: [c for c in pools[g] if c["lora_rule"]] for g in GROUPS}
    take = {g: min(2, len(have[g])) for g in GROUPS}
    for group in GROUPS:
        short = MIN_LORA - sum(take.values())
        if short > 0:
            take[group] += min(short, min(PER_GROUP, len(have[group])) - take[group])
    chosen = []
    for group in GROUPS:
        first = have[group][: take[group]]
        rest = sorted((c for c in pools[group] if c not in first), key=lambda c: c["lora_rule"])
        chosen += (first + rest)[:PER_GROUP]
    return chosen


def build_plan(
    folders: Iterable[Path],
    settings: Mapping[str, Any],
    character_loras: Sequence[str],
    *,
    detect: Detect,
    read: Callable[[Path], dict[str, Any] | None] = read_picture,
    sdxl: Callable[[str], bool] = is_sdxl,
) -> dict[str, Any]:
    missing = [key for key in REQUIRED_SETTINGS if key not in settings]
    if missing:
        raise PlanRefused("the settings file does not name " + ", ".join(missing))
    wanted = {name.casefold() for name in character_loras}
    paths = [p for folder in folders for p in Path(folder).rglob("*.png")]
    # A fixed shuffle by name, so the pick does not depend on the order or the age of the files.
    paths.sort(key=lambda p: hashlib.sha256(p.name.encode("utf-8")).hexdigest())
    pools: dict[str, list[dict[str, Any]]] = {group: [] for group in GROUPS}
    seen: set[str] = set()
    not_sdxl = 0
    for path in paths:
        if (
            all(len(pool) >= PER_GROUP for pool in pools.values())
            and sum(min(PER_GROUP, sum(c["lora_rule"] for c in pool)) for pool in pools.values())
            >= MIN_LORA
        ):
            break
        recorded = read(path)
        if recorded is None or not recorded["prompt"]:
            continue
        if not sdxl(recorded["model"]):
            not_sdxl += 1
            continue
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if sha in seen:
            continue
        seen.add(sha)
        group = group_of(*detect(path))
        if group is None:
            continue
        pools[group].append(
            {
                **recorded,
                "group": group,
                "path": str(path.resolve()),
                "sha256": sha,
                "seed": int(sha[:8], 16),
                "lora_rule": any(n.casefold() in wanted for n, _ in lora_tags(recorded["prompt"])),
            }
        )
    cases = _choose(pools)
    for number, case in enumerate(cases, start=1):
        case["id"] = f"p{number:02d}"
    # Both halves get pictures of every group.
    cases = cases[0::2] + cases[1::2]
    lora = sum(c["lora_rule"] for c in cases)
    return {
        "rules": RULES,
        "settings": dict(settings),
        "cases": cases,
        "unfilled": {
            **{g: PER_GROUP - sum(c["group"] == g for c in cases) for g in GROUPS},
            "character_lora": max(0, MIN_LORA - lora),
        },
        "skipped_not_sdxl": not_sdxl,
    }


def whole_job_cases(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One picture's recipe per group for the whole jobs (picture plus pass)."""

    first = {}
    for case in sorted(plan["cases"], key=lambda c: c["id"]):
        first.setdefault(case["group"], case)
    return list(first.values())[:WHOLE_JOBS]


def require_full(plan: Mapping[str, Any]) -> None:
    short = {key: n for key, n in plan["unfilled"].items() if n}
    if short:
        raise PlanRefused(f"the plan could not be filled, so it cannot be run: {short}")


__all__ = [
    "BLOCKS",
    "COMFY",
    "FORGE",
    "GROUPS",
    "PlanRefused",
    "RULES",
    "app_detector",
    "build_plan",
    "group_of",
    "lora_tags",
    "plan_digest",
    "read_picture",
    "require_full",
    "whole_job_cases",
]
