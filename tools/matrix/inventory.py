"""What is installed, as plain data.  Tests build it directly; the default loader reads only the asset registry's persisted
cache (no scan, no hashing) and file names: under the managed ComfyUI's own model folders and under optional extra model
roots (no hashing)."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

#: The harness's own folder for its generated pictures, inside the output folder: the batch inbox takes sources only there.
SOURCE_FOLDER_NAME = "_matrix_sources"


@dataclass(frozen=True)
class InstalledAsset:
    kind: str  # asset-registry kind value: checkpoint, lora, controlnet, adetailer, upscaler, ...
    name: str
    family: str | None = None  # asset-registry family value (sdxl, flux, z_image, ...), when known


@dataclass(frozen=True)
class Inventory:
    assets: tuple[InstalledAsset, ...] = ()
    #: Lower-case file names found under extra model roots (video/Comfy models are not in the asset registry).
    files: frozenset[str] = field(default_factory=frozenset)
    #: Why nothing was found, when a source could not be read (shown in the probe output).
    notes: tuple[str, ...] = ()
    #: ``(folder kind, lower-case relative path)`` of every file in the managed ComfyUI's model folders; ``None`` = not read.
    comfy: frozenset[tuple[str, str]] | None = None

    def has_comfy_file(self, folder: str, name: str) -> bool:
        """Can ComfyUI load ``name`` as a ``folder`` model?  By name alone when its folders were not read."""

        if self.comfy is None:
            return self.has_file(name)
        return (folder, Path(name).as_posix().lower()) in self.comfy

    def has_file(self, name: str) -> bool:
        base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
        return base in self.files or any(a.name.lower() == base for a in self.assets)

    def of_kind(self, kind: str, family: str | None = None) -> list[InstalledAsset]:
        return [a for a in self.assets if a.kind == kind and (family is None or a.family == family)]


def scan_filenames(roots: Iterable[Path]) -> frozenset[str]:
    names: set[str] = set()
    for root in roots:
        if Path(root).is_dir():
            names.update(p.name.lower() for p in Path(root).rglob("*") if p.is_file())
    return frozenset(names)


def default_source_dir() -> Path:
    """``<output folder>/_matrix_sources``, by the same saved setting the app reads (nothing is created)."""

    from src.review.archive import configured_output_root

    return configured_output_root() / SOURCE_FOLDER_NAME


#: The hub repository ADetailer downloads its detectors into (they are not in the web UI's model folders).
_ADETAILER_HUB_REPO = "models--Bingsu--adetailer"


def face_model_folders(webui_root: Path | None) -> tuple[Path, ...]:
    """The folders the ADetailer extension loads detectors from: the web UI's own and its Hugging Face download cache."""

    from src.config.webui_root import resolve_webui_root

    home = os.environ.get("HF_HOME") or str(Path.home() / ".cache" / "huggingface")
    hub = Path(os.environ.get("HF_HUB_CACHE") or Path(home) / "hub")
    folders = [hub / _ADETAILER_HUB_REPO / "snapshots"]
    root = resolve_webui_root(webui_root)
    if root is not None:
        folders.append(Path(root) / "models" / "adetailer")
    return tuple(folders)


def scan_face_models(folders: Iterable[Path]) -> list[InstalledAsset]:
    """Face detector files (``*face*.pt``) as ``adetailer`` assets: the registry's cache does not hold them."""

    names = sorted(
        {
            path.name
            for folder in folders
            if Path(folder).is_dir()
            for path in Path(folder).rglob("*.pt")
            if "face" in path.name.lower() and path.is_file()
        }
    )
    return [InstalledAsset("adetailer", name) for name in names]


def controlnet_folder(webui_root: Path | None) -> Path | None:
    """The web UI's own ControlNet folder, where the app looks for a unit's model."""

    from src.config.webui_root import resolve_webui_root

    root = resolve_webui_root(webui_root)
    return None if root is None else Path(root) / "models" / "ControlNet"


def scan_controlnet_models(folder: Path | None, modality: str = "canny") -> list[InstalledAsset]:
    """The ControlNet files the app would admit for ``modality``: a documented model whose header proves SDXL and whose
    name fits one file.  Headers only; the registry's cache does not hold this proof."""

    from src.assets.controlnet_identity import model_problem
    from src.assets.controlnet_structure import list_controlnet_models, name_key

    models = list_controlnet_models(folder)
    keys = [name_key(m.name) for m in models]
    return [
        InstalledAsset(f"controlnet_{modality}", m.name, "sdxl")
        for m, key in zip(models, keys, strict=True)
        if keys.count(key) == 1 and not model_problem(modality, m.name, m.evidence.status)
    ]


def scan_comfy_folders(folders: Mapping[str, Sequence[Path]]) -> frozenset[tuple[str, str]]:
    return frozenset(
        (kind, path.relative_to(root).as_posix().lower())
        for kind, roots in folders.items()
        for root in {Path(r) for r in roots}
        if root.is_dir()
        for path in root.rglob("*")
        if path.is_file()
    )


def comfy_folders(kinds: Sequence[str]) -> Mapping[str, Sequence[Path]]:
    """The model folders the app starts its ComfyUI with (the app's saved settings; ComfyUI is not contacted)."""

    from src.image_backends.comfy_image_readiness import comfy_model_folders

    return comfy_model_folders(kinds, use_registered_launcher=False)


def load_inventory(
    *,
    webui_root: Path | None = None,
    asset_cache: Path | None = None,
    model_roots: Iterable[Path] = (),
    comfy_kinds: Sequence[str] | None = None,
    face_folders: Iterable[Path] = (),
    controlnet_root: Path | None = None,
) -> Inventory:
    """Read-only: the registry's cached snapshot (never ``refresh``) plus bare file names under ``model_roots`` and, when
    ``comfy_kinds`` names folder kinds, in the managed ComfyUI's model folders.  ``face_folders`` are searched for
    ADetailer face models, ``controlnet_root`` for SDXL Canny ControlNet models."""

    notes: list[str] = []
    assets: list[InstalledAsset] = []
    if webui_root is not None or asset_cache is not None:
        try:
            from src.assets.registry import AssetRegistry

            registry = AssetRegistry(webui_root, cache_path=asset_cache)
            for record in registry.cached_snapshot().records:
                family = (
                    record.compatibility.family.value
                    if record.compatibility is not None and record.compatibility.family is not None
                    else None
                )
                for location in record.locations:
                    assets.append(InstalledAsset(location.kind.value, location.path.name, family))
        except Exception as exc:  # an unreadable cache means "nothing known", never a crash
            notes.append(f"asset registry cache unreadable: {type(exc).__name__}")
    else:
        notes.append("no asset registry cache given: image checkpoints and LoRAs count as absent")
    assets += scan_face_models(face_folders)
    assets += scan_controlnet_models(controlnet_root)
    files = scan_filenames(Path(r) for r in model_roots)
    comfy: frozenset[tuple[str, str]] | None = None
    if comfy_kinds is not None:
        try:
            comfy = scan_comfy_folders(comfy_folders(comfy_kinds))
        except (OSError, ValueError) as exc:
            notes.append(f"ComfyUI's model folders cannot be read: {exc}")
        else:
            files |= {name.rsplit("/", 1)[-1] for _, name in comfy}
    if not files:
        notes.append("no model roots scanned: video model files count as absent")
    return Inventory(tuple(assets), files, tuple(notes), comfy)
