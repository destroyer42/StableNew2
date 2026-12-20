"""An Animate-2 drive engine that is still experimental, for tests of what the picker does with one."""

from __future__ import annotations

import pytest

from src.video import workflow_registry

#: The 0.38.0 rollback of the picker's drive: same graph and length, never owner-approved.
EXPERIMENTAL_DRIVE_VERSION = "1.4.0"


def offer_experimental_drive(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the picker offer the experimental drive version for this test."""

    monkeypatch.setitem(
        workflow_registry.OWNER_PICKER_VERSIONS,  # type: ignore[arg-type]
        "wan_animate2_drive_i2v_v1",
        EXPERIMENTAL_DRIVE_VERSION,
    )
