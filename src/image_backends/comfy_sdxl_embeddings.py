"""Which embeddings a job on ComfyUI applies: its words name them bare, as Forge reads them; ComfyUI needs a prefix.

Forge applies any installed embedding whose name is in the text, so ComfyUI does the same. That covers the job's own
names, the global words and work that starts from an existing picture, which carries no list of names.

An embedding the job names that is not installed is left out of the words and named in a notice. Forge has no such
step: it reads that name as ordinary words, and its request stays as it was.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from typing import Any

from src.image_backends.comfy_sdxl_assets import SdxlAssetResolver
from src.image_backends.comfy_sdxl_mapping import EmbeddingRef, embedding_name
from src.image_backends.image_backend_types import ImageExecutionRequest, ImageExecutionResult
from src.pipeline.njr_core_v26 import thaw_json

logger = logging.getLogger(__name__)

EMBEDDING_KEYS = ("positive_embeddings", "negative_embeddings")


def record_context(njr: Any) -> dict[str, Any]:
    """The part of a stage request's context that comes from the job record: its id and what it was made from.

    The record keeps its embedding names as fields of their own, beside that metadata.
    """

    provenance = thaw_json(getattr(njr, "extra_metadata", {}))
    names = {key: getattr(njr, key, None) for key in EMBEDDING_KEYS}
    stored = {
        key: list(value) for key, value in names.items() if value and isinstance(value, tuple)
    }
    if stored and isinstance(provenance, dict):
        provenance = {**provenance, **stored}
    return {"job_id": njr.job_id, "provenance": provenance}


def _references(
    declared: Iterable[Any], installed: Mapping[str, str]
) -> tuple[list[EmbeddingRef], list[str]]:
    """Every installed embedding plus the declared ones ComfyUI cannot load, and one notice for each of those."""

    names = {name.casefold(): name for name in map(embedding_name, declared) if name}
    # ComfyUI reads an embedding's name up to the first space.
    loadable = {key: stem for key, stem in installed.items() if len(stem.split()) == 1}
    absent = {key: name for key, name in names.items() if key not in loadable}
    notices = [
        f"The embedding {name} "
        + ("has a space in its file name" if key in installed else "is not installed")
        + ", so its name was left out of the words."
        for key, name in absent.items()
    ]
    present = [EmbeddingRef(stem) for stem in loadable.values()]
    return [*present, *(EmbeddingRef(name, installed=False) for name in absent.values())], notices


def with_installed_embeddings(
    request: ImageExecutionRequest, installed: Mapping[str, str] | None
) -> tuple[ImageExecutionRequest, list[str]]:
    """``request`` with what each prompt's names mean on ComfyUI. ``None``: the folders could not be read."""

    if installed is None:
        return request, []
    context = dict(request.context_metadata or {})
    found = context.get("provenance")
    provenance = dict(found) if isinstance(found, Mapping) else {}
    notices: list[str] = []
    for key in EMBEDDING_KEYS:
        provenance[key], said = _references(provenance.get(key) or (), installed)
        notices.extend(said)
    context["provenance"] = provenance
    return replace(request, context_metadata=context), list(dict.fromkeys(notices))


def run_with_embeddings(
    backend: Any,
    leg: Callable[[Any, ImageExecutionRequest], ImageExecutionResult | None],
    pipeline: Any,
    request: ImageExecutionRequest,
) -> ImageExecutionResult | None:
    """Run one SDXL stage with its embeddings; what was left out is on the status line, in the log and the result."""

    resolver = backend._sdxl_assets or SdxlAssetResolver()
    request, notices = with_installed_embeddings(request, resolver.installed_embeddings())
    for notice in notices:
        logger.warning("Job %s, %s: %s", request.job_id, request.stage_name, notice)
    backend._emit_memory_warning(pipeline, request, notices)
    result = leg(pipeline, request)
    if result is not None and notices:
        result.backend_metadata["notices"] = list(notices)
        result.diagnostic_payload["notices"] = list(notices)
    return result


__all__ = ["EMBEDDING_KEYS", "record_context", "run_with_embeddings", "with_installed_embeddings"]
