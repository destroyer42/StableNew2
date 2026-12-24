"""``model_policy``'s family evidence from the asset registry's persisted snapshot; re-exported there."""

from __future__ import annotations

import os
from collections.abc import (
    Callable,
)
from typing import (
    Any,
)

from src.assets.flux_variant import (
    variant_from_architecture,
)
from src.assets.presence import (
    records_with_present_file,
)
from src.image_backends.model_policy_types import (
    FAMILY_FLUX,
    FamilyLookup,
)


def _model_key(name: str) -> str:
    base = os.path.basename(str(name or "").strip().replace("\\", "/"))
    if base.endswith("]") and " [" in base:
        base = base[: base.rindex(" [")]
    lowered = base.strip().lower()
    for ext in (".safetensors", ".sft", ".ckpt", ".pt", ".pth", ".gguf"):
        if lowered.endswith(ext):
            return lowered[: -len(ext)]
    return lowered


class RegistryFamilyLookup:
    """Family evidence from ``AssetRegistry``'s persisted snapshot only (no scan, no hashing; safe on a UI thread).

    A checkpoint is matched by file name. Names that match records with different compatibility outcomes are
    reported as conflicting rather than resolved by picking one. Model Comparison
    readiness can instead bind runtime selections to exact served paths; that
    bounded lookup never falls back to another file with the same basename.
    """

    def __init__(
        self, registry: Any | None = None, *, model_paths: dict[str, Any] | None = None
    ) -> None:
        self._registry = registry
        self._model_paths = model_paths

    def _get_registry(self) -> Any:
        if self._registry is None:
            from src.assets import AssetRegistry

            self._registry = AssetRegistry()
        return self._registry

    def __call__(self, model_name: str) -> Any:
        from src.assets import AssetKind
        from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus

        registry = self._get_registry()
        if self._model_paths is None and getattr(registry, "webui_root", None) is None:
            return None
        from pathlib import Path

        exact = self._model_paths.get(model_name) if self._model_paths is not None else None
        if self._model_paths is not None and exact is None:
            return None
        key = _model_key(model_name)
        records = registry.cached_snapshot().records_for(AssetKind.CHECKPOINT)
        named = records_with_present_file(
            [record for record in records if record.compatibility is not None],
            AssetKind.CHECKPOINT,
            lambda path: path == Path(exact) if exact is not None else _model_key(path.name) == key,
        )
        found = [record.compatibility for record in named]
        if not found:
            return None
        outcomes = {
            (
                item.status,
                item.family,
                item.checkpoint_architecture in ("sdxl_refiner", "sdxl_inpaint"),
                bool(item.structural_error),
                # Two same-named files of different FLUX layouts are a conflict, never a pick.
                variant_from_architecture(item.checkpoint_architecture),
                item.checkpoint_architecture
                if item.family and item.family.value in ("qwen_image", "z_image")
                else None,
            )
            for item in found
        }
        if len(outcomes) > 1:
            return CompatibilityProfile(CompatibilityStatus.CONFLICTING, None, ())
        return found[0]

    def verified_sha256(self, model_name: str) -> str | None:
        """The digest the registry already holds for the one unchanged file this name means; never hashes."""

        from pathlib import Path

        from src.generation_profiles.identity import RegistryShaLookup

        registry = self._get_registry()
        if self._model_paths is None:
            return RegistryShaLookup(registry)(model_name)
        exact = self._model_paths.get(model_name)
        return None if exact is None else registry.verified_sha256(Path(exact))


def registry_variant_lookup(
    family_lookup: FamilyLookup,
) -> Callable[[str], tuple[str, bool] | None]:
    """Adapt a family lookup to the FLUX structural-variant seam ``forge_flux1_profile.install_variant_lookup`` takes.

    Only a resolved FLUX family with a recorded layout answers; conflicting or unknown evidence answers ``None``.
    """

    def lookup(model_name: str) -> tuple[str, bool] | None:
        compat = family_lookup(model_name)
        family = getattr(compat, "family", None)
        if compat is None or getattr(getattr(compat, "status", None), "value", "") != "resolved":
            return None
        if str(getattr(family, "value", family)) != FAMILY_FLUX:
            return None
        return variant_from_architecture(getattr(compat, "checkpoint_architecture", None))

    return lookup
