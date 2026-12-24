"""The TRAIN-0 dataset contract: one folder of pictures with captions, a SHA-256 manifest, a held-out list."""

from __future__ import annotations

import json
import random
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.characters.dataset.faces import BUCKETS
from src.characters.dataset.plan import LEGACY_HELD_OUT, PlanRefused, caption_for, file_sha256
from src.utils.atomic_io import atomic_write_json, atomic_write_text

SCHEMA = "stablenew.lora_dataset.manifest/1"
DATASET_DIR = "dataset"
HELD_OUT_DIR = "held_out"


def held_out_ids(kept: list[dict[str, Any]], number: int, seed: int) -> list[str]:
    """``number`` kept pictures the trainer never sees, taken from each head angle in turn."""
    if not 0 <= number < len(kept):
        raise PlanRefused(f"cannot hold out {number} of {len(kept)} pictures")
    rng = random.Random(seed)
    pools = {b: sorted(row["id"] for row in kept if row["bucket"] == b) for b in BUCKETS}
    for pool in pools.values():
        rng.shuffle(pool)
    chosen: list[str] = []
    while len(chosen) < number:
        for pool in pools.values():
            if pool and len(chosen) < number:
                chosen.append(pool.pop())
    return sorted(chosen)


def export_dataset(
    plan: Mapping[str, Any],
    culled: Mapping[str, Any],
    pictures: Mapping[str, Path],
    out: Path,
    *,
    held_out: int | None = None,
    allow_unbalanced: bool = False,
    jobs: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Write ``out/dataset``, ``out/held_out`` and ``out/manifest.json``. ``out`` must be new or empty.

    ``held_out`` defaults to the plan's number. ``jobs`` names the job that made each picture.
    """
    if culled["balance_problems"] and not allow_unbalanced:
        raise PlanRefused(f"the kept set is not balanced: {'; '.join(culled['balance_problems'])}")
    if out.exists() and any(out.iterdir()):
        raise PlanRefused(f"output folder is not empty: {out}")
    scored = culled["picture_sha256"]
    items = {item["id"]: item for item in plan["items"]}
    number = plan.get("held_out", LEGACY_HELD_OUT) if held_out is None else held_out
    holding = held_out_ids(culled["kept"], number, plan["seed"])
    seen = {reference["sha256"] for reference in plan["references"]}
    entries: list[tuple[Path, dict[str, Any]]] = []
    for row in culled["kept"]:
        source = pictures.get(row["id"])
        if source is None or not source.is_file() or not source.stat().st_size:
            raise PlanRefused(f"picture {row['id']} is missing or empty")
        digest = file_sha256(source)
        if digest != scored[row["id"]]:
            raise PlanRefused(f"picture {row['id']} changed since it was scored")
        if digest in seen:
            raise PlanRefused(f"picture {row['id']} is a copy of a reference or of another picture")
        seen.add(digest)
        entry = {
            "id": row["id"],
            "framing": row["framing"],
            "bucket": row["bucket"],
            "score": row["score"],
            "sha256": digest,
            "caption": caption_for(plan, items[row["id"]], row["bucket"]),
        } | ({"unsorted": True} if row.get("unsorted") else {})
        folder = HELD_OUT_DIR if row["id"] in holding else DATASET_DIR
        entry["file"] = f"{folder}/{row['id']}{source.suffix.lower()}"
        entry["seed"] = items[row["id"]]["seed"]
        if jobs is not None:
            entry["job"] = jobs[row["id"]]
        entries.append((source, entry))
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "trigger": plan["trigger"],
        "class_word": plan["class_word"],
        "thresholds": culled["thresholds"],
        "references": plan["references"],
        "files": {},
        "held_out": holding,
        "pictures": [],
    }
    for source, entry in entries:
        target = out / entry["file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        caption = target.with_suffix(".txt")
        atomic_write_text(caption, entry["caption"] + "\n")
        for path in (target, caption):
            manifest["files"][path.relative_to(out).as_posix()] = file_sha256(path)
        manifest["pictures"].append(entry)
    atomic_write_json(out / "manifest.json", manifest)
    return manifest


def verify_dataset(out: Path) -> dict[str, Any]:
    """Refuse a dataset with a missing, empty, changed or unlisted file; the message names every one."""
    try:
        manifest: dict[str, Any] = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PlanRefused(f"no readable manifest in {out}") from exc
    problems = []
    for name, digest in manifest["files"].items():
        path = out / name
        if not path.is_file() or not path.stat().st_size or file_sha256(path) != digest:
            problems.append(f"{name} is missing, empty or changed")
    for folder in (DATASET_DIR, HELD_OUT_DIR):
        for path in (out / folder).glob("*"):
            if path.relative_to(out).as_posix() not in manifest["files"]:
                problems.append(f"{folder}/{path.name} is not in the manifest")
    if problems:
        raise PlanRefused("; ".join(problems))
    return manifest
