"""The ``IMAGE_REVIEW`` answer contract: ``stablenew.image_review.response/2`` with closed enums (SMART-REVIEW-200, D28).

This is the product port of the image branch of the qualification harness's eval2 module (product code never imports
``tools/``). The vocabularies are copied, and ``tests/ai_assist/test_image_review.py`` pins them to the qualification
harness and to Review's own finding categories so they cannot drift.

Every field of an answer is a closed enum, so no model text can reach the UI or a record. A refusal, a malformed answer or
any value outside the lists is "no suggestion", never repaired. Pure: no I/O, and no model answer text is kept in a result.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from src.ai_assist.contracts import (
    SUGGESTION_SCHEMA_ID,
    AssistSuggestion,
    ImageReviewAnswer,
    ImageReviewFinding,
    OutcomeCode,
    SuggestionKind,
)

RESPONSE_SCHEMA = "stablenew.image_review.response/2"
KIND = "image_review"

#: Review's finding categories a model can judge from pixels alone (``Prompt adherence`` needs a prompt, which never leaves).
CATEGORIES: tuple[str, ...] = (
    "Face",
    "Hands",
    "Anatomy",
    "Composition",
    "Rendering artifact",
    "General / local issue",
)
#: A 3 x 3 grid, row-major, plus the whole image.
ZONES: tuple[str, ...] = (
    "top_left", "top", "top_right", "left", "center", "right", "bottom_left", "bottom", "bottom_right",
)  # fmt: skip
WHOLE_IMAGE = "whole_image"
REGIONS: tuple[str, ...] = (*ZONES, WHOLE_IMAGE)
VERDICT_CLEAN = "clean"
VERDICT_DEFECTIVE = "defective"
VERDICTS: tuple[str, ...] = (VERDICT_CLEAN, VERDICT_DEFECTIVE)
SUBJECT_COUNTS: tuple[str, ...] = ("0", "1", "2", "3", "4", "5_or_more")
REFUSALS: tuple[str, ...] = ("image_unreadable", "declined")
MAX_ANSWER_FINDINGS = 6
#: A complete answer is a few hundred bytes; anything this large is not one.
MAX_RESPONSE_BYTES = 4 * 1024

#: The instruction for the one picture. It carries no authored text: the picture is the whole request.
IMAGE_REVIEW_PROMPT = (
    "You are reviewing one generated image for visible defects. Answer only with the JSON object the schema allows.\n"
    'Set "verdict" to "clean" when you see no defect, with an empty "findings" list; otherwise set it to "defective" and '
    "list each defect you can see (at most 6), each with one category and one region.\n"
    "Categories: Face (facial features), Hands (fingers, hand shape), Anatomy (limbs, body proportions, joints), "
    "Composition (framing, cropping, layout), Rendering artifact (noise, smearing, seams, broken textures), "
    "General / local issue (any other local problem).\n"
    "Regions: the image is divided into a 3 by 3 grid: top_left, top, top_right, left, center, right, bottom_left, "
    "bottom, bottom_right; use whole_image only for a problem that covers most of the image.\n"
    'Set "subject_count" to the number of people or characters you can see ("5_or_more" for five or more).\n'
    "Report only what is visible. Do not describe the image."
)


def build_response_schema() -> dict[str, Any]:
    """The JSON Schema for constrained decoding. Every object is closed, every field required, every value an enum.

    Two ``ok`` branches tie the verdict to the findings list (``clean`` has none, ``defective`` has 1 to 6); the third
    branch is the closed refusal."""

    head = {
        "schema": {"const": RESPONSE_SCHEMA},
        "status": {"const": "ok"},
        "kind": {"const": KIND},
    }
    finding = {
        "type": "object",
        "additionalProperties": False,
        "required": ["category", "region"],
        "properties": {"category": {"enum": list(CATEGORIES)}, "region": {"enum": list(REGIONS)}},
    }
    branches: list[dict[str, Any]] = []
    for verdict, low, high in (
        (VERDICT_CLEAN, 0, 0),
        (VERDICT_DEFECTIVE, 1, MAX_ANSWER_FINDINGS),
    ):
        properties = {
            **head,
            "verdict": {"const": verdict},
            "findings": {"type": "array", "minItems": low, "maxItems": high, "items": finding},
            "subject_count": {"enum": list(SUBJECT_COUNTS)},
        }
        branches.append(
            {
                "type": "object",
                "additionalProperties": False,
                "required": list(properties),
                "properties": properties,
            }
        )
    refused = {
        "type": "object",
        "additionalProperties": False,
        "required": ["schema", "status", "refusal"],
        "properties": {
            "schema": {"const": RESPONSE_SCHEMA},
            "status": {"const": "refused"},
            "refusal": {"enum": list(REFUSALS)},
        },
    }
    return {"oneOf": [*branches, refused]}


@dataclass(frozen=True, slots=True)
class ImageReviewResult:
    """``SUGGESTION`` with a closed answer, ``REFUSED_BY_MODEL`` for the model's closed refusal, else ``MALFORMED``.

    ``reason`` is a fixed token, never model text."""

    code: OutcomeCode
    reason: str
    answer: ImageReviewAnswer | None = None


def _strict_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError("duplicate key")
        found[key] = value
    return found


def _reject_constant(name: str) -> Any:
    raise ValueError(name)


def _malformed(reason: str) -> ImageReviewResult:
    return ImageReviewResult(OutcomeCode.MALFORMED, reason)


def _is_enum(value: Any, allowed: tuple[str, ...]) -> bool:
    return isinstance(value, str) and value in allowed


def parse_image_review(raw: bytes | str) -> ImageReviewResult:
    """Strict check of one complete model answer. Never raises, never repairs, never keeps any of the text."""

    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    except UnicodeDecodeError:
        return _malformed("not_utf8")
    if (
        not isinstance(text, str)
        or len(text.encode("utf-8", errors="replace")) > MAX_RESPONSE_BYTES
    ):
        return _malformed("response_too_large")
    try:
        document = json.loads(
            text, object_pairs_hook=_strict_pairs, parse_constant=_reject_constant
        )
    except (ValueError, RecursionError):
        return _malformed("not_json")
    if not isinstance(document, dict):
        return _malformed("not_an_object")
    if document.get("schema") != RESPONSE_SCHEMA:
        return _malformed("bad_schema")
    status = document.get("status")
    if status == "refused":
        if set(document) != {"schema", "status", "refusal"} or not _is_enum(
            document["refusal"], REFUSALS
        ):
            return _malformed("bad_refusal")
        return ImageReviewResult(OutcomeCode.REFUSED_BY_MODEL, f"refused_{document['refusal']}")
    if status != "ok" or document.get("kind") != KIND:
        return _malformed("kind_mismatch")
    if set(document) != {"schema", "status", "kind", "verdict", "findings", "subject_count"}:
        return _malformed("bad_fields")
    verdict = document["verdict"]
    if not _is_enum(verdict, VERDICTS):
        return _malformed("bad_verdict")
    if not _is_enum(document["subject_count"], SUBJECT_COUNTS):
        return _malformed("bad_subject_count")
    items = document["findings"]
    low, high = (0, 0) if verdict == VERDICT_CLEAN else (1, MAX_ANSWER_FINDINGS)
    if not isinstance(items, list) or not low <= len(items) <= high:
        return _malformed("bad_findings")
    findings: list[ImageReviewFinding] = []
    for item in items:
        if (
            not isinstance(item, dict)
            or set(item) != {"category", "region"}
            or not _is_enum(item["category"], CATEGORIES)
            or not _is_enum(item["region"], REGIONS)
        ):
            return _malformed("bad_finding")
        entry = ImageReviewFinding(item["category"], item["region"])
        if entry not in findings:  # a repeat adds nothing; the order of first sightings is kept
            findings.append(entry)
    answer = ImageReviewAnswer(verdict, tuple(findings), document["subject_count"])
    return ImageReviewResult(OutcomeCode.SUGGESTION, "", answer)


def review_suggestion(request_id: str, answer: ImageReviewAnswer) -> AssistSuggestion:
    """The suggestion that carries ``answer``. It holds enums only and has no field that edits, moves or discards a file."""

    return AssistSuggestion(
        schema=SUGGESTION_SCHEMA_ID,
        kind=SuggestionKind.IMAGE_REVIEW,
        request_id=request_id,
        image_review=answer,
    )


__all__ = [
    "CATEGORIES",
    "IMAGE_REVIEW_PROMPT",
    "KIND",
    "MAX_ANSWER_FINDINGS",
    "MAX_RESPONSE_BYTES",
    "REFUSALS",
    "REGIONS",
    "RESPONSE_SCHEMA",
    "SUBJECT_COUNTS",
    "VERDICTS",
    "ZONES",
    "ImageReviewResult",
    "build_response_schema",
    "parse_image_review",
    "review_suggestion",
]
