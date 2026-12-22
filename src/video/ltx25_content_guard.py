"""LTX-2.5 is for non-explicit clips only: refuse, at admission, a job whose positive side says otherwise.

It reads what the job asks FOR (positive prompts, chosen LoRA names and trigger words, the recipe's name) against
the shared explicit-word list. Negative text never counts, and nothing that is merely unknown refuses. Pictures are
not looked at.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from src.utils.explicit_terms import has_explicit_word
from src.video.licence_attestation import declared_attestation, workflow_ids_of

REFUSAL = (
    "LTX-2.5 is for non-explicit clips only, and this job's prompt, LoRA or recipe name has an explicit word: "
    "choose another engine."
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _items(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value or () if isinstance(item, Mapping)]


def _positive_texts(record: Any) -> Iterator[Any]:
    stage = _mapping(_mapping(getattr(record, "config", None)).get("video_workflow"))
    plan = _mapping(stage.get("sequence_metadata"))
    yield getattr(record, "positive_prompt", "")
    yield stage.get("prompt")
    yield plan.get("base_prompt")
    for segment in _items(plan.get("segments")):
        yield segment.get("prompt")
    for key, value in _mapping(stage.get("operator_controls")).items():
        if "prompt" in str(key) and "negative" not in str(key):
            yield value
    for block in (stage, *_items(plan.get("segments"))):
        for lora in _items(block.get("ltx_loras")):
            yield lora.get("name")
            words = lora.get("trigger_words")
            yield from words if isinstance(words, (list, tuple)) else (words,)
    metadata = _mapping(getattr(record, "extra_metadata", None))
    yield _mapping(_mapping(metadata.get("video_workflow")).get("recipe")).get("name")


def ltx25_content_problem(record: Any) -> str:
    """Why this LTX-2.5 job cannot be queued for what it asks for, or an empty string (every other job too)."""

    if declared_attestation(*workflow_ids_of(record)) is None:
        return ""
    return REFUSAL if any(has_explicit_word(text) for text in _positive_texts(record)) else ""


__all__ = ["REFUSAL", "ltx25_content_problem"]
