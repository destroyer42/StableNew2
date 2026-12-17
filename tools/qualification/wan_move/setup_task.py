"""MOVE-B2: the "Movement setup" task, where Rob picks pictures and draws what should move.

The pool is the newest stills in the Output folder, copied under ``<root>/setup``. Work folders, sequence frames,
eval output and the archive are left out, and so is a picture that looks the same as a newer one: a job's earlier
stages would otherwise take most of the pool. Video frame dumps (``*_seg00_*`` pictures under a ``Reprocess``
folder) are left out, and at most ``MAX_PER_FOLDER`` pictures come from one run folder, so no run can fill the pool.
``--from`` limits the pool to one subfolder of the Output folder. Nothing in the Output folder is changed.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from src.app.review_gateway_sources import SourceFilter
from src.state.output_routing import ARCHIVE_DIR_NAME
from src.utils.atomic_io import atomic_write_json
from src.video import movement_setup
from src.video.video_eval_rating_task import SCHEMA, validate_spec
from tools.qualification.wan_move import sitting as sitting_mod

DEFAULT_POOL = 40
MAX_POOL = 60
#: Pictures one run folder (the picture's parent folder) may put in the pool.
MAX_PER_FOLDER = 3
#: A segment frame of a video, as a reprocess run dumps them.
_SEGMENT_FRAME = re.compile(r"_seg\d+_", re.IGNORECASE)
_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
_SHORTEST_SIDE = 384
#: Bits of the 64-bit difference hash two pictures may differ in and still count as the same picture.
_SAME_PICTURE = 6
INSTRUCTIONS = (
    f"Pick {movement_setup.MIN_SETUPS} to {movement_setup.MAX_SETUPS} setups in all. For each picture you use, write "
    "the motion, place the circle on what should move and draw the way it should go."
)


def _newest_stills(output_root: Path, start: Path | None = None) -> Iterator[Path]:
    sources = SourceFilter(output_root)
    found = []
    for path in (start or output_root).rglob("*"):
        if path.suffix.lower() not in _SUFFIXES or not path.is_file():
            continue
        relative = path.relative_to(output_root)
        folders = [part.casefold() for part in relative.parts[:-1]]
        if ARCHIVE_DIR_NAME in folders or any(part.startswith(".") for part in folders):
            continue
        if "reprocess" in folders and _SEGMENT_FRAME.search(path.name):
            continue
        found.append((path.stat().st_mtime_ns, relative.as_posix(), path))
    for _time, relative, path in sorted(found, reverse=True):
        if not sources.exclusion_of(relative, "image") and not sources.is_temporary(relative):
            yield path


def _difference_hash(image: Image.Image) -> int:
    pixels = list(image.convert("L").resize((9, 8), Image.Resampling.LANCZOS).tobytes())
    bits = 0
    for row in range(8):
        for column in range(8):
            bits = bits << 1 | (pixels[row * 9 + column] > pixels[row * 9 + column + 1])
    return bits


def _pool(output_root: Path, size: int, start: Path | None = None) -> list[Path]:
    chosen: list[Path] = []
    seen: list[int] = []
    per_folder: dict[Path, int] = {}
    for path in _newest_stills(output_root, start):
        if per_folder.get(path.parent, 0) >= MAX_PER_FOLDER:
            continue
        try:
            with Image.open(path) as handle:
                image = ImageOps.exif_transpose(handle)
                if min(image.size) < _SHORTEST_SIDE:
                    continue
                shape = _difference_hash(image)
        except (OSError, UnidentifiedImageError):
            continue
        if any((shape ^ other).bit_count() <= _SAME_PICTURE for other in seen):
            continue
        chosen.append(path)
        seen.append(shape)
        per_folder[path.parent] = per_folder.get(path.parent, 0) + 1
        if len(chosen) == size:
            break
    return chosen


def build_setup(
    output_root: Path, setup_dir: Path, size: int = DEFAULT_POOL, from_folder: str = ""
) -> Path:
    """Copy the pool and write ``index.json`` and ``rating_set.json``; returns the latter.

    ``from_folder`` is a subfolder of ``output_root`` the pool is limited to.
    """

    if not movement_setup.MIN_SETUPS <= size <= MAX_POOL:
        raise sitting_mod.SittingRefused(
            f"--pool must be {movement_setup.MIN_SETUPS} to {MAX_POOL}"
        )
    if setup_dir.exists() and any(setup_dir.iterdir()):
        raise sitting_mod.SittingRefused(f"{setup_dir} is not empty; use a new --root")
    start = None
    if from_folder:
        # Keep ``start`` unresolved: the Output folder may be a junction, and every picture's path is taken
        # relative to ``output_root`` as given. Resolve only to refuse a folder outside it.
        start = output_root / from_folder
        if not start.is_dir() or not start.resolve().is_relative_to(output_root.resolve()):
            raise sitting_mod.SittingRefused(
                f"--from {from_folder} is not a folder under {output_root}"
            )
    pictures = _pool(output_root, size, start)
    if len(pictures) < movement_setup.MIN_SETUPS:
        raise sitting_mod.SittingRefused(f"only {len(pictures)} usable pictures in {output_root}")
    (setup_dir / "sources").mkdir(parents=True, exist_ok=True)
    index: dict[str, Any] = {}
    for number, source in enumerate(pictures, 1):
        item_id = f"p{number:02d}"
        copy = setup_dir / "sources" / f"{item_id}{source.suffix.lower()}"
        shutil.copy2(source, copy)
        index[item_id] = {
            "source": source.relative_to(output_root).as_posix(),
            "file": f"sources/{copy.name}",
            "sha256": hashlib.sha256(copy.read_bytes()).hexdigest(),
        }
    # A registered task id cannot change its content, so the id names the pool.
    digest = hashlib.sha256(json.dumps(index, sort_keys=True).encode()).hexdigest()
    task_id = f"movement-setup-{digest[:8]}"
    atomic_write_json(setup_dir / "index.json", {"task_id": task_id, "items": index}, indent=1)
    spec = {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": "Movement setup",
        "kind": "choice",
        "form": movement_setup.FORM,
        "instructions": INSTRUCTIONS,
        "created_at": datetime.now(UTC).isoformat(),
        "root": str(setup_dir.resolve()),
        "criteria": [
            {"criterion_id": "setup", "label": "Set up", "type": "setup", "required": True}
        ],
        "items": [
            {"item_id": item_id, "title": f"Picture {number}", "reference": entry["file"]}
            for number, (item_id, entry) in enumerate(index.items(), 1)
        ],
        "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
    }
    validate_spec(spec)
    atomic_write_json(setup_dir / "rating_set.json", spec, indent=1)
    return setup_dir / "rating_set.json"
