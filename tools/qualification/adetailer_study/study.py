"""The study folder: frozen settings, the source list and the fixed values of the design (sections 5.1 to 5.3)."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json

SCHEMA = "stablenew.adetailer-study.v1"
STUDY_ID = "ads1"

#: Stage A: face denoise at fixed steps. Stage B: other step counts at the best denoise (Stage A gives the 28).
STAGE_A_DENOISE = (0.2, 0.35, 0.5, 0.65)
STAGE_A_STEPS = 28
STAGE_B_STEPS = (20, 40)
PER_SEVERITY = 6
SEVERITIES = ("minor", "major")
#: Seed luck: this arm again with a second seed. Determinism: two arms run twice.
SEED_CHECK_DENOISE = 0.35
SEED_CHECK_SOURCES = 4
SECOND_SEED_OFFSET = 1_000_003
DETERMINISM_ARMS = (0.2, 0.65)
MAX_PER_SITTING = 16

#: Held fixed on every arm (design 5.1). Face pass only, one pass.
FACE_PASS: Mapping[str, Any] = {
    "enable_face_pass": True,
    "enable_hands_pass": False,
    "ad_hands_enabled": False,
    "adetailer_model": "face_yolov8n.pt",
    "adetailer_confidence": 0.3,
    "adetailer_padding": 32,
    "ad_dilate_erode": 4,
    "ad_mask_blur": 4,
    "ad_mask_merge_invert": "None",
    "ad_mask_filter_method": "Area",
    "ad_mask_k_largest": 3,
    # No minimum face size: the product default (1% of the picture) dropped every face of a full-body picture.
    "ad_mask_min_ratio": 0.0,
    "ad_mask_max_ratio": 1.0,
    "ad_inpaint_only_masked": True,
    "ad_use_inpaint_width_height": False,
}

#: The pilot checkpoint's usual recipe on this PC's jobs (2026-11-30); ``init`` can change any of it.
DEFAULT_RECIPE: Mapping[str, Any] = {
    "vae": "",
    "sampler": "DPM++ 2M",
    "scheduler": "Karras",
    "cfg_scale": 7.0,
    "clip_skip": 1,
    "base_steps": 30,
    "width": 832,
    "height": 1216,
}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_seed(digest: str) -> int:
    """One fixed seed per source, derived from its bytes."""

    return int(digest[:8], 16) % (2**31 - SECOND_SEED_OFFSET - 1)


@dataclass(frozen=True)
class Study:
    root: Path

    @property
    def settings(self) -> dict[str, Any]:
        value = read_json(self.root / "study.json")
        if value.get("schema") != SCHEMA:
            raise ValueError(f"{self.root} is not an {SCHEMA} study folder")
        return value

    @property
    def sources(self) -> list[dict[str, Any]]:
        path = self.root / "sources.json"
        return list(read_json(path)["sources"]) if path.is_file() else []

    def source_path(self, source: Mapping[str, Any]) -> Path:
        return self.root / str(source["file"])

    def add_source(self, picture: Path, *, origin: str, **facts: Any) -> bool:
        """Copy one picture in under an opaque name (the original is only read). ``False``: already there."""

        digest = file_sha256(picture)
        sources = self.sources
        source_id = f"s-{digest[:12]}"
        if any(source["source_id"] == source_id for source in sources):
            return False
        relative = f"sources/{source_id}{Path(picture).suffix.lower()}"
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(picture, target)
        sources.append(
            {
                "source_id": source_id,
                "origin": origin,
                "file": relative,
                "sha256": digest,
                "seed": source_seed(digest),
                **facts,
            }
        )
        atomic_write_json(self.root / "sources.json", {"sources": sources}, indent=1)
        return True


def init_study(root: Path, *, checkpoint: str, **recipe: Any) -> Study:
    """Create ``study.json``; a folder that already holds other settings is refused."""

    root = Path(root).resolve()
    if not checkpoint.strip():
        raise ValueError("a checkpoint is required")
    unknown = recipe.keys() - DEFAULT_RECIPE.keys()
    if unknown:
        raise ValueError(f"unknown setting(s): {sorted(unknown)}")
    chosen = {**DEFAULT_RECIPE, **{k: v for k, v in recipe.items() if v is not None}}
    document = {"schema": SCHEMA, "study_id": STUDY_ID, "checkpoint": checkpoint.strip(), **chosen}
    target = root / "study.json"
    if target.is_file():
        if read_json(target) != document:
            raise ValueError(f"{target} already holds other settings; use a new folder")
    else:
        root.mkdir(parents=True, exist_ok=True)
        atomic_write_json(target, document, indent=1)
    return Study(root)


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))
