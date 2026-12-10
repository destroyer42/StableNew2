"""IG-3: ``batch_inbox`` is a known warning surface, so a batch-accepted warning is frozen as accepted there."""

from __future__ import annotations

import pytest

from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.policy_warnings import (
    KNOWN_SURFACES,
    SURFACE_BATCH_INBOX,
    PolicyWarning,
    acceptance_record,
    accepted_warning_records,
    with_accepted_warnings,
)

WARNING = PolicyWarning(code="experimental_workflow", subject="wf", title="Experimental", why="new")


def test_batch_inbox_is_a_known_surface() -> None:
    assert SURFACE_BATCH_INBOX == "batch_inbox"
    assert SURFACE_BATCH_INBOX in KNOWN_SURFACES
    assert acceptance_record(WARNING, surface=SURFACE_BATCH_INBOX)["surface"] == "batch_inbox"


def test_an_unknown_surface_is_still_refused() -> None:
    with pytest.raises(ValueError):
        acceptance_record(WARNING, surface="email")


def test_a_record_accepts_a_warning_on_the_batch_surface() -> None:
    record = build_cli_njr(
        prompt="a lighthouse",
        config={"txt2img": {"model": "model-a.safetensors", "steps": 4, "seed": 1}},
        batch_size=1,
    )

    accepted = with_accepted_warnings(record, [WARNING], surface=SURFACE_BATCH_INBOX)

    ((item),) = accepted_warning_records(accepted.extra_metadata)
    assert (item["code"], item["surface"]) == ("experimental_workflow", "batch_inbox")
    assert accepted.job_id == record.job_id
