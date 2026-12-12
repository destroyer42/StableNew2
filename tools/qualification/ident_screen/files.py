"""Which of the plan's model files the managed ComfyUI can see, read from its ``extra_model_paths.yaml`` (read-only; no runtime).

ComfyUI lists a model by file name from the folders of its model-type: its own ``models/<type>`` and every folder an
``extra_model_paths.yaml`` names for that type. This module computes that search list from the YAML text and the install's
source folder, finds each pinned file in it and compares the size (and, on request, the SHA-256) with the plan. It never edits
the YAML (OD-ID2, the one entry the owner approved, was made by hand): a file the runtime cannot see makes its arm *not ready*, and the arm is skipped
with the reason written down instead of the YAML being changed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from tools.qualification.char_lib_cls1 import plan as cls1_plan
from tools.qualification.ident_screen import plan as plan_mod

#: ComfyUI folds these older folder names into the newer model types.
ALIASES = {"diffusion_models": ("unet",), "text_encoders": ("clip",)}


@dataclass
class FileStatus:
    key: str
    role: str
    filename: str
    size: int
    sha256: str
    path: Path | None = None
    size_ok: bool | None = None
    sha256_ok: bool | None = None
    detail: str = ""

    @property
    def visible(self) -> bool:
        return self.path is not None

    @property
    def ok(self) -> bool:
        return self.visible and self.size_ok is True and self.sha256_ok is not False

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "role": self.role,
            "filename": self.filename,
            "path": str(self.path) if self.path else None,
            "size_ok": self.size_ok,
            "sha256_ok": self.sha256_ok,
            "detail": self.detail,
        }


@dataclass
class ArmFiles:
    arm: str
    files: list[FileStatus] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return all(item.ok for item in self.files)

    @property
    def problems(self) -> list[str]:
        out = []
        for item in self.files:
            if not item.visible:
                out.append(f"{item.role}/{item.filename}: not visible to the managed ComfyUI")
            elif item.size_ok is False or item.sha256_ok is False:
                out.append(f"{item.role}/{item.filename}: {item.detail}")
        return out


def _lines(value: Any) -> list[str]:
    return [line.strip() for line in str(value).splitlines() if line.strip()]


def search_folders(
    extra_model_paths: Path | None, install_source: Path | None = None
) -> dict[str, list[Path]]:
    """``model type -> folders ComfyUI searches``: the install's ``models/<type>``, its own yaml, then the runtime's yaml.

    A missing yaml contributes nothing (the caller reports the files as not visible).
    """

    folders: dict[str, list[Path]] = {}

    def add(kind: str, folder: Path) -> None:
        kinds = {kind}
        for target, aliases in ALIASES.items():
            if kind in aliases:
                kinds.add(target)
        for name in kinds:
            if folder not in folders.setdefault(name, []):
                folders[name].append(folder)

    yaml_files: list[Path] = []
    if install_source is not None:
        for kind in ("diffusion_models", "unet", "loras", "text_encoders", "clip", "vae"):
            add(kind, install_source / "models" / kind)
        yaml_files.append(install_source / "extra_model_paths.yaml")
    if extra_model_paths is not None:
        yaml_files.append(extra_model_paths)
    for path in yaml_files:
        if not path.is_file():
            continue
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for section in document.values():
            if not isinstance(section, Mapping):
                continue
            base = Path(str(section.get("base_path", "."))).expanduser()
            if not base.is_absolute():
                base = path.parent / base
            for kind, value in section.items():
                if kind in ("base_path", "is_default"):
                    continue
                for line in _lines(value):
                    add(str(kind), base / line)
    return folders


def locate(filename: str, role: str, folders: Mapping[str, Iterable[Path]]) -> Path | None:
    for folder in folders.get(role, ()):
        candidate = folder / filename
        if candidate.is_file():
            return candidate
    return None


def check_arm(
    plan: Mapping[str, Any],
    arm: str,
    folders: Mapping[str, Iterable[Path]],
    *,
    hash_files: bool = False,
) -> ArmFiles:
    """Each model file of the arm: found by name in the runtime's folders, size equal to the plan's, SHA-256 equal when asked."""

    result = ArmFiles(arm)
    for pin in plan_mod.model_files(plan, arm):
        status = FileStatus(
            key=pin["key"],
            role=pin["role"],
            filename=pin["filename"],
            size=int(pin["size"]),
            sha256=str(pin["sha256"]),
        )
        status.path = locate(status.filename, status.role, folders)
        if status.path is not None:
            actual = status.path.stat().st_size
            status.size_ok = actual == status.size
            if not status.size_ok:
                status.detail = f"size {actual} differs from the plan's {status.size}"
            elif hash_files:
                digest = cls1_plan.file_sha256(status.path)
                status.sha256_ok = digest == status.sha256
                if not status.sha256_ok:
                    status.detail = f"SHA-256 {digest} differs from the plan's {status.sha256}"
        result.files.append(status)
    return result


def check_plan(
    plan: Mapping[str, Any],
    folders: Mapping[str, Iterable[Path]],
    *,
    hash_files: bool = False,
) -> dict[str, ArmFiles]:
    return {
        arm: check_arm(plan, arm, folders, hash_files=hash_files) for arm in plan_mod.arms_of(plan)
    }
