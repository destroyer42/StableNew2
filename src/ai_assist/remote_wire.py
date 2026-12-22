"""Shared Ollama wire format, metadata limits and exact local model checks for Remote Preview."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Any

from src.ai_assist.argv import RunLimits, Sampling
from src.ai_assist.contracts import AssistRequest, SuggestionKind
from src.ai_assist.framing import render_prompt
from src.ai_assist.image_review import IMAGE_REVIEW_PROMPT
from src.ai_assist.remote_preview import reject_duplicate_json_keys
from src.ai_assist.remote_transport import TransportFailure

HEALTH_SECONDS = 1.5
HEALTH_LIMIT = 128 * 1024
MAX_OUTPUT_BYTES = 256 * 1024


def read_object(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=reject_duplicate_json_keys)
    except (RecursionError, ValueError):
        raise TransportFailure("invalid_json") from None
    if not isinstance(value, dict):
        raise TransportFailure("invalid_json")
    return value


def check_catalog(
    model_name: str,
    digest: str,
    accepts_version: Callable[[object], bool],
    get: Callable[[str], dict[str, Any]],
) -> str:
    """Return the exact version the worker reported, once it and the model's digest are accepted."""

    version = get("/api/version").get("version")
    if not isinstance(version, str) or not accepts_version(version):
        raise TransportFailure("identity_mismatch")
    catalog = get("/api/tags").get("models")
    if not isinstance(catalog, list):
        raise TransportFailure("identity_mismatch")
    matches = [
        model.get("digest")
        for model in catalog
        if isinstance(model, dict)
        and isinstance(name := model.get("name"), str)
        and name.casefold() == model_name.casefold()
    ]
    if matches != [digest] and matches != [f"sha256:{digest}"]:
        raise TransportFailure("identity_mismatch")
    return version


def generation_body(
    reference: str,
    request: AssistRequest,
    schema: dict[str, Any],
    limits: RunLimits,
    sampling: Sampling,
    *,
    retry_reason: str = "",
    keep_alive: int = 0,
) -> bytes:
    review = request.kind is SuggestionKind.IMAGE_REVIEW
    pictures = (
        {"images": [base64.b64encode(request.image_jpeg).decode("ascii")]}
        if request.image_jpeg
        else {}
    )
    return json.dumps(
        {
            "model": reference,
            "prompt": IMAGE_REVIEW_PROMPT
            if review
            else render_prompt(request, retry_reason=retry_reason),
            **pictures,
            "format": schema,
            "stream": False,
            "think": False,
            # A touch-up shares the worker's GPU (RG-145): drop the model from VRAM as soon as this answer is
            # out, or after a short idle when the caller has another picture ready for the same model.
            **({"keep_alive": keep_alive} if review else {}),
            "options": {
                "num_ctx": limits.context_tokens,
                "num_predict": limits.max_new_tokens,
                "temperature": sampling.temperature,
                "top_p": sampling.top_p,
                "top_k": sampling.top_k,
                "presence_penalty": sampling.presence_penalty,
                "seed": sampling.seed,
            },
        },
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")
