"""A fake AI Assist integration for the next-test pick: the real validator, no model, worker or network."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from src.ai_assist.contracts import (
    SUGGESTION_SCHEMA_ID,
    AssistOutcome,
    AssistRequest,
    OutcomeCode,
)
from src.ai_assist.validators import validate_output

REASON = "REASON-CANARY it closes the open question first."


def answer_json(candidate: str, reason: str = REASON, **extra: Any) -> str:
    return json.dumps(
        {
            "schema": SUGGESTION_SCHEMA_ID,
            "status": "ok",
            "kind": "next_test_pick",
            "candidate": candidate,
            "reason": reason,
            **extra,
        }
    )


class FakeAi:
    def __init__(self, *, unavailable: str = "", accept: bool = True) -> None:
        self.unavailable, self.accept = unavailable, accept
        self.sent: list[tuple[AssistRequest, Any]] = []

    def availability(self) -> tuple[OutcomeCode | None, str]:
        if self.unavailable:
            return OutcomeCode.GENERATION_ACTIVE, self.unavailable
        return None, ""

    def submit(self, request: AssistRequest, on_done: Any) -> Any:
        if not self.accept:
            outcome = AssistOutcome(OutcomeCode.BUSY, request.request_id, "another_request_active")
            return SimpleNamespace(accepted=False, outcome=outcome)
        self.sent.append((request, on_done))
        return SimpleNamespace(accepted=True, outcome=None)

    def reply(self, raw: str | None = None, *, index: int = -1) -> None:
        """Answer an open request; by default with its first offered candidate."""
        request, on_done = self.sent[index]
        result = validate_output(raw or answer_json(request.pick_ids[0]), request)
        on_done(
            AssistOutcome(
                result.code,
                request.request_id,
                result.reason,
                result.suggestion,
                details={"provider": "remote", "trust_tier": "preview", "model_name": "fake"},
            )
        )
