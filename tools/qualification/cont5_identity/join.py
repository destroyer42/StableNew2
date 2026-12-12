"""The join check of the hold arm, and the frame reading it needs (CPU only; ffmpeg).

The measure and its limits are the plan's ``join_check``: mean absolute pixel differences on 0 to 255. ``hold`` compares the
clip's last held frame with the hand-off; ``step`` is the largest of the first few steps after the last held frame, against
the normal step between consecutive new frames of the same clip (the first new latent frame covers 4 pictures, so a jump can
be smeared over them). The numbers never decide alone that setting A is kept: a person looks at the stills as well.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

KEEP = "keep"
SWITCH = "switch"
LOOK = "look"


def ffmpeg_exe() -> str:
    from src.pipeline.video import resolve_ffmpeg_executable

    found = resolve_ffmpeg_executable()
    if found is None:
        raise RuntimeError("ffmpeg was not found")
    return str(found)


def read_frames(path: Path, size: Sequence[int]) -> np.ndarray:
    """Every frame of a clip as ``(frames, height, width, 3)`` 8-bit RGB."""

    width, height = int(size[0]), int(size[1])
    raw = subprocess.check_output(
        [ffmpeg_exe(), "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        timeout=600,
    )
    frame = width * height * 3
    if not raw or len(raw) % frame:
        raise ValueError(f"{path} is not a {width}x{height} clip")
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, height, width, 3)


def difference(one: np.ndarray, other: np.ndarray) -> float:
    return float(np.abs(one.astype(np.int16) - other.astype(np.int16)).mean())


def measure(
    handoff: np.ndarray, frames: np.ndarray, drop_first: int, limits: Mapping[str, Any]
) -> dict[str, Any]:
    """The two numbers of one clip. ``drop_first`` is the number of held frames at its start."""

    first_new = int(drop_first)
    hold = difference(frames[first_new - 1], handoff)
    early = [
        difference(frames[i], frames[i - 1])
        for i in range(first_new, first_new + int(limits["step_frames"]))
    ]
    step = max(early)
    normal = [difference(frames[i + 1], frames[i]) for i in range(first_new, len(frames) - 1)]
    median = float(np.median(normal))
    limit = max(float(limits["step_floor"]), float(limits["step_ratio_max"]) * median)
    return {
        "hold": round(hold, 2),
        "step": round(step, 2),
        "step_at": early.index(step) + 1,
        "median_step": round(median, 2),
        "step_limit": round(limit, 2),
        "hold_ok": hold <= float(limits["hold_max"]),
        "step_ok": step <= limit,
    }


def suggest(measures: Sequence[Mapping[str, Any]], needed: int) -> str:
    """The plan's rule: switch to setting B on any failed hold or on every step failing; otherwise keep, or look when
    one step fails.
    """

    if len(measures) < needed:
        return LOOK
    if any(not m["hold_ok"] for m in measures) or all(not m["step_ok"] for m in measures):
        return SWITCH
    if any(not m["step_ok"] for m in measures):
        return LOOK
    return KEEP


def strip(
    parent: np.ndarray, index: int, frames: np.ndarray, drop_first: int, target: Path
) -> Path:
    """Stills for the look: the parent's last three frames up to the hand-off, a red bar, then the clip's last held
    frame and its first four new ones.
    """

    before = [parent[i] for i in range(index - 2, index + 1)]
    after = [frames[i] for i in range(drop_first - 1, drop_first + 4)]
    height, width = frames.shape[1:3]
    gap = 12
    sheet = Image.new("RGB", (width * 8 + gap, height), (255, 0, 0))
    for position, picture in enumerate([*before, *after]):
        left = position * width + (gap if position >= 3 else 0)
        sheet.paste(Image.fromarray(np.asarray(picture)), (left, 0))
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, format="PNG")
    return target
