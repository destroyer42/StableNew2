"""Which of the plan's model files the trial's ComfyUI can see, and whether each is the pinned file (read-only; no runtime).

The search folders are computed from the runtime's yaml (the live one is copied, never edited: the trial's private copy gets one
extra section for the trial's own model folder). A file that is missing, a different size or a different SHA-256 refuses the run.
Hashes of 15 GB files are cached by (path, size, mtime) in the run folder so a resume does not read them again.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.bernini_trial.plan import SourceRefused, file_sha256
from tools.qualification.ident_screen.files import locate, search_folders

__all__ = ["check_models", "extra_section", "locate", "search_folders", "with_trial_models"]

SECTION = "bernini_trial_models"


def extra_section(models_root: Path) -> str:
    """The yaml section that lets ComfyUI see the trial's model folder (``diffusion_models`` and ``loras``)."""

    base = str(models_root).replace("\\", "/")
    return (
        f"\n# BERNINI-TRIAL: the trial's own model folder, referenced in place.\n"
        f"{SECTION}:\n"
        f"  base_path: {base}\n"
        f"  diffusion_models: diffusion_models\n"
        f"  loras: loras\n"
    )


def with_trial_models(live_yaml_text: str, models_root: Path) -> str:
    """The text of the private yaml: the live yaml unchanged, plus the trial's section."""

    return live_yaml_text.rstrip("\n") + "\n" + extra_section(models_root)


def _cached_sha256(
    path: Path, cache_file: Path | None, hasher: Callable[[Path], str] = file_sha256
) -> str:
    stat = path.stat()
    key = f"{path}|{stat.st_size}|{stat.st_mtime_ns}"
    cache: dict[str, str] = {}
    if cache_file is not None and cache_file.is_file():
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
    if key not in cache:
        cache[key] = hasher(path)
        if cache_file is not None:
            atomic_write_json(cache_file, cache, indent=1)
    return cache[key]


def check_models(
    plan: Mapping[str, Any],
    folders: Mapping[str, Any],
    *,
    cache_file: Path | None = None,
    hasher: Callable[[Path], str] = file_sha256,
) -> dict[str, Path]:
    """``key -> path`` of the plan's model files; raises ``SourceRefused`` listing each missing or different one."""

    found: dict[str, Path] = {}
    problems: list[str] = []
    for key, pin in plan["models"].items():
        path = locate(pin["filename"], pin["role"], folders)
        if path is None:
            problems.append(f"{key}: {pin['filename']} is not visible to the trial's ComfyUI")
            continue
        if path.stat().st_size != int(pin["size"]):
            problems.append(
                f"{key}: {path} has size {path.stat().st_size}, the plan says {pin['size']}"
            )
            continue
        if _cached_sha256(path, cache_file, hasher) != pin["sha256"]:
            problems.append(f"{key}: {path} has a different SHA-256 from the plan")
            continue
        found[key] = path
    if problems:
        raise SourceRefused(problems)
    return found
