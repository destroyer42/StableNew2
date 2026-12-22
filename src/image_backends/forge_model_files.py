"""What the local model files say about a Forge selection, read from their headers (never hashed, never by name alone).

Two facts are certain before a job waits in the queue, whatever the asset registry's snapshot holds:

- a FLUX.1 family profile needs its text encoders and VAE as files in Forge's model folders;
- the pinned Forge cannot load the FLUX.3 family, and StableNew has no ComfyUI route for it.

The application entry point installs the reader (``install_forge_model_files``). Without one, as in a tool or a test,
nothing is known and nothing is refused.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.assets.component_evidence import ComponentEvidence, inspect_component_file
from src.assets.flux_variant import classify_flux_variant
from src.image_backends.forge_flux1_profile import Flux1Profile

#: The ``model`` value a FLUX.3 checkpoint declares in its own header (``component_evidence`` keeps only this one).
FLUX3_DECLARED = "f3-image-small"


class ForgeModelFileError(ValueError):
    """The selected model's files show that Forge cannot run it."""


def flux3_refusal(component: ComponentEvidence | None) -> str:
    """Why a FLUX.3 file cannot be used, or "" for every other file (which keeps "warn, don't block")."""

    if component is None or component.fact("declared_architecture") != FLUX3_DECLARED:
        return ""
    return (
        "This is a FLUX.3 model: Forge cannot load that family, and StableNew has no ComfyUI route for it yet. "
        "Choose another model."
    )


def missing_flux1_files(profile: Flux1Profile, webui_root: Path) -> str:
    """One sentence naming every text encoder or VAE file the profile needs and Forge's folders lack, or ""."""

    models = webui_root / "models"
    missing = [
        f"{asset.filename} (in {models / asset.models_subdir})"
        for asset in profile.modules
        if not (models / asset.models_subdir / asset.filename).is_file()
    ]
    if not missing:
        return ""
    return (
        f"{profile.display_name} needs {', '.join(missing)}. Put each file in that folder and "
        "refresh the model list; you can ask Claude to find and download them there."
    )


class ForgeModelFiles:
    """Header evidence of the checkpoints under one WebUI root, re-read only when a file changes."""

    def __init__(self, webui_root: Path, locate: Callable[[str], Path | None]) -> None:
        self.webui_root = Path(webui_root)
        self._locate = locate
        self._read: dict[str, tuple[Path, tuple[int, int], ComponentEvidence]] = {}

    def component(self, model_name: str | None) -> ComponentEvidence | None:
        """The selected file's evidence, or ``None`` when no single local file matches the name."""

        name = str(model_name or "").strip()
        if not name:
            return None
        try:
            known = self._read.get(name)
            if known is not None and known[0].is_file() and _stamp(known[0]) == known[1]:
                return known[2]
            path = self._locate(name)
            if path is None:
                return None
            stamp = _stamp(path)
            evidence = inspect_component_file(path)
        except (OSError, ValueError):
            return None
        self._read[name] = (path, stamp, evidence)
        return evidence

    def flux_variant(self, model_name: str | None) -> tuple[str, bool] | None:
        """The FLUX layout class and whether it is bundled, or ``None`` when the file is not a FLUX model."""

        found = classify_flux_variant(self.component(model_name))
        return None if found is None else (found.variant, found.bundled)


def _stamp(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


_files: ForgeModelFiles | None = None


def install_forge_model_files(files: ForgeModelFiles | None) -> ForgeModelFiles | None:
    """Install (or clear, with ``None``) the reader; returns the previous one."""

    global _files
    previous, _files = _files, files
    return previous


def require_forge_model_files(model_name: str | None, profile: Any) -> None:
    """Refuse a Forge job whose own model files already show that it cannot run."""

    if _files is None:
        return
    if isinstance(profile, Flux1Profile):
        reason = missing_flux1_files(profile, _files.webui_root)
    else:
        reason = flux3_refusal(_files.component(model_name))
    if reason:
        raise ForgeModelFileError(f"{reason} Nothing was queued.")


__all__ = [
    "FLUX3_DECLARED",
    "ForgeModelFileError",
    "ForgeModelFiles",
    "flux3_refusal",
    "install_forge_model_files",
    "missing_flux1_files",
    "require_forge_model_files",
]
