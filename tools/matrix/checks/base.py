"""Result type shared by every check."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

RAN_PASS = "ran_pass"
RAN_FAIL = "ran_fail"

#: Extra facts a later run may pass besides the intent: ``metadata`` (an already-read dict), ``lora_name``,
#: ``frames`` (expected frame count), ``expect_audio``; for edits ``source_png`` and ``mask_png`` (bytes), ``mask_blur``,
#: ``size`` and ``offset`` (outpaint), ``controlnet`` (``model``, ``weight``, ``map_sha256``).
Context = Mapping[str, Any]


@dataclass(frozen=True)
class CheckResult:
    check: str
    state: str  # RAN_PASS or RAN_FAIL, nothing else
    reason: str

    @property
    def passed(self) -> bool:
        return self.state == RAN_PASS

    def to_dict(self) -> dict[str, str]:
        return {"check": self.check, "state": self.state, "reason": self.reason}


def ok(check: str, reason: str) -> CheckResult:
    return CheckResult(check, RAN_PASS, reason)


def fail(check: str, reason: str) -> CheckResult:
    return CheckResult(check, RAN_FAIL, reason)
