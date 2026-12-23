"""Workflow facts the journeys read from the catalogue instead of typing them."""

from __future__ import annotations


def picker_version(workflow_id: str) -> str:
    """The version of ``workflow_id`` the Video tab's engine picker offers, read from the workflow catalogue."""

    from src.video.workflow_registry import (
        build_default_workflow_registry,
        latest_spec_per_workflow,
    )

    specs = build_default_workflow_registry().list_specs_for_backend("comfy")
    for spec in latest_spec_per_workflow(specs):
        if spec.workflow_id == workflow_id:
            return str(spec.workflow_version)
    raise LookupError(f"the workflow catalogue offers no {workflow_id}")
