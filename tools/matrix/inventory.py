"""What is installed, as plain data.  Tests build it directly; the default loader reads only the asset registry's persisted
cache (no scan, no hashing) and filenames under optional extra model roots (no hashing)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path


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


def load_inventory(
    *,
    webui_root: Path | None = None,
    asset_cache: Path | None = None,
    model_roots: Iterable[Path] = (),
) -> Inventory:
    """Read-only: the registry's cached snapshot (never ``refresh``) plus bare file names under ``model_roots``."""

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
    files = scan_filenames(Path(r) for r in model_roots)
    if not files:
        notes.append("no model roots scanned: video model files count as absent")
    return Inventory(tuple(assets), files, tuple(notes))
