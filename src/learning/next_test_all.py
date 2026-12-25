"""The next tests of every model at once, for the Analytics page and the phone's model page.

Each model's list is the one ``next_test_pick`` gives: the same planning context, the same ``assess`` and the same
cards. The rating log and the saved experiments are read once for all models. No Tk: call it off the UI thread.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from src.assets import AssetKind, AssetRegistry
from src.assets.checkpoint_structure import checkpoint_variant_from_metadata
from src.generation_profiles.evidence_catalog import load_operator_catalog
from src.generation_profiles.identity import ModelIdentityResolver, RegistryShaLookup
from src.image_backends.model_policy import RegistryFamilyLookup
from src.learning.evidence_intelligence import assess, load_sources
from src.learning.intelligence_contracts import IntelligenceReport
from src.learning.next_test_pick import NextTestServices, planning_context_for


@dataclass(frozen=True)
class ModelFile:
    #: The checkpoint's file name, as the pickers list it.
    name: str
    #: "turbo" or "" from the file's own header.
    variant: str = ""


def library_models(registry: Any) -> list[ModelFile]:
    """The checkpoints of the registry's last scan, by name. Nothing is scanned or hashed."""

    found: dict[str, ModelFile] = {}
    for record in registry.cached_snapshot().records_for(AssetKind.CHECKPOINT):
        variant = checkpoint_variant_from_metadata(record.embedded_metadata) or ""
        for place in record.locations:
            if place.kind is AssetKind.CHECKPOINT:
                found.setdefault(place.path.name.lower(), ModelFile(place.path.name, variant))
    return [found[name] for name in sorted(found)]


def derive_all(
    models: Sequence[ModelFile],
    baseline: Mapping[str, Any],
    resources: Mapping[str, Sequence[Any]],
    services: NextTestServices,
    *,
    registry: Any,
    cancelled: Callable[[], bool] = lambda: False,
) -> list[tuple[ModelFile, IntelligenceReport]]:
    """One report per model. A model whose list cannot be worked out is left out."""

    resolver = ModelIdentityResolver(
        family_lookup=RegistryFamilyLookup(registry), sha_lookup=RegistryShaLookup(registry)
    )
    catalog = load_operator_catalog()
    shared = None
    found = []
    for model in models:
        if cancelled():
            raise InterruptedError("Next tests cancelled")
        try:
            context = planning_context_for(
                model.name,
                baseline,
                resources,
                variant=model.variant,
                catalog=catalog,
                resolver=resolver,
            )
            if shared is None:
                shared = load_sources(
                    context,
                    records_path=services.records_path,
                    store=services.store,
                    publication_service=services.publication,
                    snapshot_lookup=services.snapshot_lookup,
                )
            found.append((model, assess(replace(shared, context=context))))
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return found


def open_registry(path: Path | None = None) -> Any:
    """A registry opened for one reading: an instance keeps the library as it was when first read."""

    return AssetRegistry() if path is None else AssetRegistry(path)


__all__ = ["ModelFile", "derive_all", "library_models", "open_registry"]
