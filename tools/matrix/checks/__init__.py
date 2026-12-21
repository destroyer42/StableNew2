"""The shared check library: a finished output plus the intent it was made from -> ``ran_pass`` or ``ran_fail``.

A check never says "validated" (that word belongs to the ledger USABLE bar) and never raises for a bad output:
a missing, empty or unreadable file or metadata is a ``ran_fail`` with its reason.
"""

from __future__ import annotations

from tools.matrix.checks.base import (
    RAN_FAIL,
    RAN_PASS,
    CheckResult,
    Context,
    fail,
    ok,
)
from tools.matrix.checks.registry import CHECKS, run_check, run_checks, unimplemented

__all__ = [
    "CHECKS",
    "RAN_FAIL",
    "RAN_PASS",
    "CheckResult",
    "Context",
    "fail",
    "ok",
    "run_check",
    "run_checks",
    "unimplemented",
]
