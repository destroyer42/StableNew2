"""The "what to test next" list of every model for the phone's model page: the PC's Model evidence list, as short lines.

The list and its words are ``next_test_pick``'s and ``next_test_view``'s. Read only: the phone starts a test where it
always did. Without the Learning tab, or while the window is too busy to answer, the pages go out without the lists.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Mapping
from typing import Any, Final

from src.app.phone_control.learning import on_ui
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections_models import said
from src.gui_v2.next_test_view import NextTestCard, build_view
from src.learning.intelligence_contracts import IntelligenceReport
from src.learning.next_test_all import derive_all, library_models, open_registry
from src.utils.checkpoint_identity import checkpoint_key

log = logging.getLogger(__name__)

#: The PC shows its first choice and the alternatives; a phone page holds this many of them.
MAX_CARDS: Final = 4


def _card(card: NextTestCard) -> dict[str, Any]:
    sent: dict[str, Any] = {
        "title": said(card.title, 100),
        "purpose": said(card.purpose, 200),
        "state": said(card.readiness, 80),
        "ready": card.ready,
    }
    if not card.ready:
        why = next(iter((*card.blockers, *card.reasons)), "")
        if why:
            sent["why"] = said(why, 200)
    return sent


def shown(report: IntelligenceReport) -> dict[str, Any]:
    """The PC window's cards for one report, in its order."""

    view = build_view(report)
    cards = (view.primary, *view.alternatives) if view.primary else ()
    sent: dict[str, Any] = {
        "status": said(view.status, 200),
        "cards": [_card(card) for card in cards[:MAX_CARDS]],
    }
    if len(cards) > MAX_CARDS:
        sent["more"] = len(cards) - MAX_CARDS
    return sent


def read_next_tests(
    context: ControlContext, cancel: threading.Event
) -> Mapping[str, dict[str, Any]]:
    """Model key -> what to test next on it. Worker thread; the Learning tab is read on the GUI thread."""

    tab = getattr(getattr(context.app, "main_window", None), "learning_tab", None)
    if getattr(tab, "learning_controller", None) is None:
        return {}
    from src.gui.controllers.model_evidence_next_test import capture_inputs

    try:
        baseline, resources, services = on_ui(context.app, lambda: capture_inputs(tab))
        registry = open_registry()
        found = derive_all(
            library_models(registry),
            baseline,
            resources,
            services,
            registry=registry,
            cancelled=cancel.is_set,
        )
        return {checkpoint_key(model.name): shown(report) for model, report in found}
    except InterruptedError:
        raise
    except (
        ActionRefused,
        OSError,
        sqlite3.Error,
        ValueError,
        TypeError,
        LookupError,
        AttributeError,
        RuntimeError,
    ) as error:
        log.warning("The next tests could not be read (%s)", type(error).__name__)
        return {}
