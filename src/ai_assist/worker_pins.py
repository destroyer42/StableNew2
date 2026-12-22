"""The AI worker's Ollama version and model names, written here and nowhere else. Reads no file.

The worker's limits and the models' manifest digests are in ``config/ai_worker_manifest.json``, by role.
"""

from __future__ import annotations

import re

RUNTIME_VERSION = "0.40.16"
#: Approved range (owner, 2026-12-20): the major.minor of ``RUNTIME_VERSION`` with any plain numeric patch.
_VERSION_RANGE = re.compile(
    re.escape(RUNTIME_VERSION.rpartition(".")[0]) + "[.](?:0|[1-9][0-9]{0,4})"
)


def version_in_range(version: object) -> bool:
    """Whether an approved or reported Ollama version is accepted. Missing or malformed is outside the range."""

    return isinstance(version, str) and _VERSION_RANGE.fullmatch(version) is not None


DEFAULT_MODEL = "qwen3.5:4b-q4_K_M"
COMPARISON_MODEL = "lfm3:1.7b"
#: A third-party build of the default model with its refusal behaviour removed. Never active unless the operator
#: approves it and picks it, or approved it and an image review was declined (SMART-REVIEW-200 OD-6).
UNCENSORED_MODEL = "huihui_ai/qwen3.5-abliterated:4B"
#: The roles the manifest records digests under.
MODELS_BY_ROLE = {
    "default": DEFAULT_MODEL,
    "comparison": COMPARISON_MODEL,
    "uncensored": UNCENSORED_MODEL,
}
#: In the order approvals are read in, the default first.
MODEL_LABELS = {
    DEFAULT_MODEL: "Qwen3.5-4B (default)",
    COMPARISON_MODEL: "LFM3-1.7B",
    UNCENSORED_MODEL: "Qwen3.5-4B uncensored",
}
