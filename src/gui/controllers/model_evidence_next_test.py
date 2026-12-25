"""Adapter between the Model Evidence window and the read-only Learning intelligence service.

The list itself is derived by ``src.learning.next_test_pick``, which the phone shares.
Capture runs on the UI thread (no I/O beyond attribute reads); ``assess_model`` and ``revalidate`` run on the
window's existing bounded worker. Nothing here submits jobs, writes ratings or profiles, or changes settings.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.gui.controllers.model_evidence_proposals import capture_baseline, capture_resources
from src.learning.evidence_autopilot import ProposalPlanningContext
from src.learning.intelligence_contracts import IntelligenceReport, NextAction, StaleActionError
from src.learning.next_test_pick import NextTestServices
from src.learning.next_test_pick import derive as assess_model
from src.learning.profile_publication import ProfilePublicationService

__all__ = ["assess_model", "capture_inputs", "capture_services", "revalidate"]


def capture_services(owner: Any) -> NextTestServices:
    controller = getattr(owner, "learning_controller", None)
    writer = getattr(controller, "_learning_record_writer", None)
    records = getattr(writer, "records_path", None)
    profiles = getattr(getattr(controller, "app_controller", None), "generation_profiles", None)
    service = getattr(profiles, "service", None)
    return NextTestServices(
        Path(records) if records else None,
        getattr(owner, "experiment_store", None),
        ProfilePublicationService(service.store, service) if service is not None else None,
        getattr(controller, "lookup_experiment_snapshot", None),
    )


def capture_inputs(
    owner: Any,
) -> tuple[dict[str, Any], dict[str, list[str]], NextTestServices]:
    """What every model's list is derived from: the Learning baseline, the resources and the services. UI thread."""

    controller = owner.learning_controller
    return capture_baseline(controller), capture_resources(controller), capture_services(owner)


def revalidate(
    action_id: str, context: ProposalPlanningContext, services: NextTestServices
) -> tuple[NextAction, IntelligenceReport] | None:
    """Re-derive current evidence; ``None`` means the chosen suggestion is no longer valid."""
    fresh = assess_model(context, services)
    try:
        return fresh.actions.revalidate(action_id), fresh
    except StaleActionError:
        return None
