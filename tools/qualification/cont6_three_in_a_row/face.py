"""Where the head is in a hand-off frame: the cached face detector, and the plan's rule for the ellipse (CPU only).

The detector runs in the image web UI's own Python, which has ``ultralytics``; that install is only read (``-B`` writes no
byte code, and the detector's settings go to a folder of the run's).
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).with_name("face_box.py")
MODEL = Path(
    "D:/StableNew-Assets/huggingface/hub/models--Bingsu--adetailer/snapshots/"
    "53cc19de382014514d9d4038601d261a7faa9b7b/face_yolov8n.pt"
)
PYTHON = Path.home() / "stable-diffusion-webui" / "venv" / "Scripts" / "python.exe"


def detect(
    pictures: Sequence[Path], *, work: Path, model: Path = MODEL, python: Path = PYTHON
) -> list[list[list[float]]]:
    """The face boxes of each picture; raises ``RuntimeError`` when the detector could not run."""

    work.mkdir(parents=True, exist_ok=True)
    out = work / "boxes.json"
    out.unlink(missing_ok=True)
    done = subprocess.run(
        [
            str(python),
            "-I",
            "-B",
            str(SCRIPT),
            str(model),
            str(work),
            str(out),
            *[str(p) for p in pictures],
        ],
        capture_output=True,
        text=True,
        timeout=600,
        env={**os.environ, "CUDA_VISIBLE_DEVICES": "", "YOLO_CONFIG_DIR": str(work)},
    )
    if done.returncode != 0 or not out.is_file():
        raise RuntimeError(f"the face detector failed: {done.stderr.strip()[-600:]}")
    return json.loads(out.read_text(encoding="utf-8"))


def head_of(boxes: Sequence[Sequence[float]], rule: Mapping[str, Any]) -> list[int] | None:
    """``[cx, cy, rx, ry]`` of the largest face at or above the plan's confidence, or ``None``."""

    sure = [box for box in boxes if box[4] >= float(rule["confidence"])]
    if not sure:
        return None
    x0, y0, x1, y1, _confidence = max(sure, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    scale = float(rule["head_scale"])
    return [
        round((x0 + x1) / 2),
        round((y0 + y1) / 2),
        round(scale * (x1 - x0) / 2),
        round(scale * (y1 - y0) / 2),
    ]
