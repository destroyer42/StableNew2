"""The study folder and the 22 jobs of the LIM-IMAGE plan, compiled before anything is admitted.

Every job is a normal re-work compiled by ``ReprocessJobBuilder`` (the builder Review and the phone use); admission
checks run on the compiled record. Nothing here contacts Forge or a GPU.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from src.image_backends.forge_zimage_profile import (
    ZIMAGE_BF16_PROFILE_V5,
    ZIMAGE_PROFILE_V6,
    ZIMAGE_SIZE_RANGE,
)
from src.utils.atomic_io import atomic_write_json

SCHEMA = "stablenew.lim-image-study.v1"
STUDY_ID = "limimg"
DENOISES = (0.30, 0.45, 0.60, 0.75, 0.90)
CHAIN_DENOISE = 0.60
SEED = 20261204
#: Fresh work freezes the latest versions (LIM-ZUP added the upscale mode to v6 / bf16 v4, Z9 the LoRA slot to bf16
#: v5; the img2img stage is the same as in v5 / bf16 v3, which the 2026-12-04 run used).
FILES = {"fp8": ZIMAGE_PROFILE_V6, "bf16": ZIMAGE_BF16_PROFILE_V5}
SOURCES = ("A", "B")
#: The owner's ADetailer strengths (the values ``tests/pipeline/test_zimage_adetailer_v2.py`` pins as the owner's).
OWNER_ADETAILER = {
    "adetailer_enabled": True,
    "enable_face_pass": True,
    "enable_hands_pass": True,
    "adetailer_model": "face_yolov8n.pt",
    "adetailer_steps": 28,
    "adetailer_cfg": 7.0,
    "adetailer_sampler": "DPM++ 2M Karras",
    "adetailer_denoise": 0.27,
    "adetailer_hands_denoise": 0.41,
    "adetailer_confidence": 0.44,
    "ad_mask_blur": 9,
}
MAX_PER_SITTING = 11


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Cell:
    """One job: a file, a source, a denoise and whether ADetailer follows."""

    file: str  # "fp8" or "bf16"
    source: str  # "A" or "B"
    denoise: float
    chain: bool = False

    @property
    def cell_id(self) -> str:
        suffix = "-ad" if self.chain else ""
        return f"{self.file}-{self.source}-d{round(self.denoise * 100)}{suffix}"

    @property
    def job_id(self) -> str:
        return f"{STUDY_ID}-{self.cell_id}"

    @property
    def stages(self) -> list[str]:
        return ["img2img", "adetailer"] if self.chain else ["img2img"]


def all_cells() -> list[Cell]:
    """The 22 cells in run order: FP8 then full precision; within a file, source A then B, then the chain job."""

    cells: list[Cell] = []
    for file in FILES:
        cells += [Cell(file, source, d) for source in SOURCES for d in DENOISES]
        cells.append(Cell(file, "A", CHAIN_DENOISE, chain=True))
    return cells


# -- the study folder -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Study:
    root: Path

    @property
    def settings(self) -> dict[str, Any]:
        value = read_json(self.root / "study.json")
        if value.get("schema") != SCHEMA:
            raise ValueError(f"{self.root} is not a {SCHEMA} study folder")
        return value

    def source_path(self, source: str) -> Path:
        return self.root / str(self.settings["sources"][source]["file"])

    def run_dir(self, file: str) -> Path:
        return self.root / "runs" / file


def init_study(
    root: Path, *, source_a: Path, source_b: Path, prompt_a: str, prompt_b: str
) -> Study:
    """Copy the two pictures in (originals are only read) and write ``study.json``.

    A must be an admitted size; B must have a side that is not a multiple of 16 so the size swap runs.
    """

    root = Path(root).resolve()
    sources: dict[str, Any] = {}
    for name, picture, prompt in (("A", source_a, prompt_a), ("B", source_b, prompt_b)):
        picture = Path(picture)
        if not picture.is_file():
            raise ValueError(f"source {name} does not exist: {picture}")
        if not prompt.strip():
            raise ValueError(f"source {name} needs its recorded prompt")
        with Image.open(picture) as image:
            width, height = image.size
        if name == "A" and not ZIMAGE_SIZE_RANGE.allows(width, height):
            raise ValueError(
                f"source A is {width}x{height}; it must be an admitted Z-Image size "
                f"({ZIMAGE_SIZE_RANGE.describe()})"
            )
        if name == "B" and (not width % 16 and not height % 16):
            raise ValueError(
                f"source B is {width}x{height}, already a multiple of 16; the size swap would not run"
            )
        digest = file_sha256(picture)
        sources[name] = {
            "file": f"sources/src-{digest[:12]}{picture.suffix.lower()}",
            "sha256": digest,
            "size": [width, height],
            "prompt": prompt.strip(),
            "original_name": picture.name,
        }
    document = {"schema": SCHEMA, "study_id": STUDY_ID, "seed": SEED, "sources": sources}
    target = root / "study.json"
    if target.is_file():
        if read_json(target) != document:
            raise ValueError(f"{target} already holds another study; use a new folder")
        return Study(root)
    for name, picture in (("A", source_a), ("B", source_b)):
        destination = root / sources[name]["file"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(picture, destination)
    atomic_write_json(target, document, indent=1)
    return Study(root)


def check_sources(study: Study) -> None:
    """Refuse when a source picture is missing or is no longer the bytes ``init`` recorded."""

    for name, source in study.settings["sources"].items():
        path = study.root / source["file"]
        if not path.is_file():
            raise ValueError(f"source {name} is missing from the study folder: {path}")
        if file_sha256(path) != source["sha256"]:
            raise ValueError(f"source {name} changed since init: {path}")


# -- compiling --------------------------------------------------------------------------------------------------------


def compile_cell(study: Study, cell: Cell) -> Any:
    """One re-work job through ``ReprocessJobBuilder``; the seed is frozen in ``txt2img.seed`` like the ADS-1 arms."""

    from src.pipeline.reprocess_builder import ReprocessJobBuilder

    settings = study.settings
    source = settings["sources"][cell.source]
    model = FILES[cell.file].transformer.filename
    width, height = source["size"]
    config: dict[str, Any] = {
        "model": model,
        "img2img": {"width": width, "height": height, "denoising_strength": cell.denoise},
        "txt2img": {"seed": settings["seed"]},
    }
    if cell.chain:
        config["adetailer"] = dict(OWNER_ADETAILER)
    return ReprocessJobBuilder(id_fn=lambda: cell.job_id).build_reprocess_job(
        input_image_paths=[study.source_path(cell.source)],
        stages=cell.stages,
        config=config,
        prompt=source["prompt"],
        model=model,
        output_dir=str(study.run_dir(cell.file) / "output"),
        pack_name="LimImage",
    )


def verify_record(cell: Cell, record: Any) -> None:
    """Refuse a record that does not carry the cell's file, chain, denoise, seed or profile, or that admission rejects."""

    from src.image_backends.exact_model_profile import resolve_model_profile
    from src.image_backends.forge_zimage_profile import validate_zimage_njr
    from src.image_backends.operation_compatibility import assess_njr, require_njr_operation
    from src.pipeline.image_admission import require_image_admission
    from tools.qualification.adetailer_study.jobs import requested_seed

    expected_profile = FILES[cell.file]
    if record.stage_chain_labels != cell.stages:
        raise ValueError(
            f"{cell.job_id}: stage chain {record.stage_chain_labels}, not {cell.stages}"
        )
    if resolve_model_profile(record.backend_options) is not expected_profile:
        raise ValueError(f"{cell.job_id}: not frozen on {expected_profile.reference()}")
    stage = record.stage_chain[0]
    if stage.denoising_strength != cell.denoise:
        raise ValueError(f"{cell.job_id}: denoise {stage.denoising_strength}, not {cell.denoise}")
    if (stage.steps, stage.cfg_scale, stage.sampler_name, stage.scheduler) != (
        9,
        1.0,
        "Euler",
        "Beta",
    ):
        raise ValueError(f"{cell.job_id}: the locked recipe is not on the img2img stage")
    if requested_seed(record) is None or requested_seed(record) != SEED:
        raise ValueError(f"{cell.job_id}: the frozen seed is not in the record")
    if not assess_njr(record).ready:
        raise ValueError(f"{cell.job_id}: operation compatibility refuses the record")
    require_njr_operation(record)
    validate_zimage_njr(record)
    require_image_admission(record)


def compile_all(study: Study) -> list[tuple[Cell, Any]]:
    """The 22 records, checked. A missing or changed source refuses the whole plan."""

    check_sources(study)
    pairs = [(cell, compile_cell(study, cell)) for cell in all_cells()]
    for cell, record in pairs:
        verify_record(cell, record)
    return pairs


def plan_digest(records: Sequence[Any]) -> str:
    """What the operator approves: every job's id and full intent, output location included."""

    body = [record.to_dict() for record in records]
    return sha256_text(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str))


def describe(study: Study, pairs: Sequence[tuple[Cell, Any]]) -> list[dict[str, Any]]:
    """The printable plan: cell, denoise, file, source hash, the size the job runs at and the warnings it carries."""

    from src.pipeline.policy_warnings import pending_warnings
    from src.pipeline.reprocess_config import rework_notice_lines

    sources = study.settings["sources"]
    rows = []
    for cell, record in pairs:
        stage = record.stage_chain[0]
        rows.append(
            {
                "cell": cell.cell_id,
                "job_id": cell.job_id,
                "file": cell.file,
                "model": FILES[cell.file].transformer.filename,
                "source": cell.source,
                "source_sha256": sources[cell.source]["sha256"],
                "source_size": sources[cell.source]["size"],
                "run_size": [stage.extra.get("width"), stage.extra.get("height")],
                "denoise": cell.denoise,
                "stages": cell.stages,
                "seed": study.settings["seed"],
                "expected_warnings": [w.code for w in pending_warnings(record)],
                "expected_notices": rework_notice_lines(record.extra_metadata),
            }
        )
    return rows
