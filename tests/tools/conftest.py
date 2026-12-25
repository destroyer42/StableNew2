"""Set-maker tests make sets, not experiments: give their registrations a pass rule and a pilot note."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from src.video import rating_set_rules

_RULE = "win: the changed one is picked; need: most; tie: it counts for neither"
_NOTE = "opened: one, two; seen: both are fine"


@pytest.fixture(autouse=True)
def _written_rules(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fill what a test's maker was not given. ``test_rating_set_rules`` tests the refusals themselves."""

    if request.module.__name__.endswith("test_rating_set_rules"):
        return
    real = rating_set_rules.require_written

    def filled(data: Mapping[str, Any], pass_rule: str, pilot_note: str) -> dict[str, str]:
        return real(data, pass_rule or _RULE, pilot_note or _NOTE)

    monkeypatch.setattr(rating_set_rules, "require_written", filled)
