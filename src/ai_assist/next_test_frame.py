"""The parts of the next-test pick request (AUDIT-22D): its bounds, its words, its answer shape and their checks.

The request carries a token-only evidence summary and a closed list of candidate ids; the answer is one of those ids and
one short line saying why. Contracts, framing and validators call in here, so this module imports none of them.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

#: The most evidence text one request carries. The runtime has 4096 tokens and keeps 768 for the answer; hex ids and
#: code words run at no less than two characters a token, so this and the instructions stay inside the rest.
MAX_EVIDENCE_CHARS = 4800
MAX_PICK_IDS = 4
MAX_PICK_REASON_CHARS = 200

INSTRUCTION = (
    "The DATA is a summary of what one image model's saved tests show, and a list of candidates: things the operator "
    "could do next. Choose the one candidate to do first. Judge only from the DATA: eligibility, severity, relevance, "
    "the image counts and the reason codes. Do not invent results, and do not promise an improvement."
)
PAYLOAD = (
    "Set candidate to one id copied exactly from the Candidates list, and reason to one short plain sentence "
    f"(at most {MAX_PICK_REASON_CHARS} characters) saying why it should come first."
)

_ID = re.compile(r"^[a-z0-9][a-z0-9_.:\-]{0,63}$")


def check_request(request: Any, *, is_pick: bool) -> None:
    """Raise ``ValueError`` unless the pick fields fit the request's kind."""

    ids, evidence = request.pick_ids, request.evidence_text
    if not is_pick:
        if ids or evidence:
            raise ValueError("pick_ids and evidence_text belong to next-test picks only")
        return
    if (
        request.positive_text
        or request.negative_text
        or request.target_policy_id
        or request.allowed_targets
        or request.allowed_workflows
        or request.allowed_stages
        or request.goal_text
    ):
        raise ValueError("a next-test pick carries only the evidence and the candidate ids")
    if (
        not isinstance(ids, tuple)
        or not 1 <= len(ids) <= MAX_PICK_IDS
        or not all(isinstance(item, str) and _ID.match(item) for item in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError(f"a next-test pick offers 1 to {MAX_PICK_IDS} different candidate ids")
    if (
        not isinstance(evidence, str)
        or not evidence
        or len(evidence) > MAX_EVIDENCE_CHARS
        or not evidence.isascii()
        or not evidence.isprintable()
    ):
        raise ValueError(f"evidence_text is one line of at most {MAX_EVIDENCE_CHARS} characters")


def schema_properties(ids: tuple[str, ...]) -> dict[str, Any]:
    return {
        "candidate": {"enum": list(ids)},
        "reason": {"type": "string", "maxLength": MAX_PICK_REASON_CHARS},
    }


def check_answer(candidate: Any, reason: Any, ids: tuple[str, ...]) -> str:
    """Why the answer's two fields are unusable, or ``""``. Nothing is trimmed or repaired."""

    if not isinstance(candidate, str) or candidate not in ids:
        return "candidate_not_in_closed_list"
    if not isinstance(reason, str) or not reason.strip():
        return "reason_missing"
    if len(reason) > MAX_PICK_REASON_CHARS:
        return "reason_too_long"
    if any(unicodedata.category(c) in {"Cc", "Cs", "Co", "Cn", "Zl", "Zp"} for c in reason):
        return "reason_control_characters"
    return ""
