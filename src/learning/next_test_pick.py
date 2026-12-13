"""The one "What Should I Test Next?" list and the one AI pick, shared by the PC window and the phone (AUDIT-22D).

It derives a model's next actions, builds the trimmed request from the token-only evidence summary, checks the answer
against freshly derived evidence and keeps the accepted pick. No Tk and no screen: a caller captures the baseline and
resources, shows the result, and says how evidence is re-derived off its own UI thread.

The pick is advice. It marks one card: nothing is reordered, opened, queued, saved or made a default. It is kept in
memory for this run of the app, one per model, and only while that model's evidence fingerprint is unchanged.
"""

from __future__ import annotations

import copy
import json
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any

from src.ai_assist.contracts import AssistOutcome, AssistRequest, SuggestionKind
from src.ai_assist.next_test_frame import MAX_EVIDENCE_CHARS, MAX_PICK_IDS
from src.generation_profiles.evidence_catalog import load_operator_catalog
from src.generation_profiles.identity import ModelIdentityResolver
from src.gui_v2.ai_suggestion_view import provider_outcome_text, result_provider_label
from src.image_backends.image_backend_types import normalize_image_backend_options
from src.learning.ai_evidence_summary import (
    build_ai_summary,
    candidate_id,
    candidate_index,
    resolve_ai_candidate,
)
from src.learning.evidence_autopilot import ProposalPlanningContext
from src.learning.evidence_intelligence import assess, load_sources
from src.learning.experiment_store import LearningExperimentStore
from src.learning.intelligence_contracts import (
    ELIGIBILITY_READY,
    IntelligenceReport,
    NextAction,
    StaleActionError,
)
from src.learning.profile_publication import ProfilePublicationService
from src.utils.experiment_snapshot_ref import SnapshotLookup

UNAVAILABLE = "AI Assist is unavailable."
NOTHING_TO_CHOOSE = "No shown action is ready to run, so there is nothing for AI to choose between."
ASKING = "Asking AI Assist which to do first. Nothing is changed by asking."
PICKED = "AI marked one card. Its reason is the model's own words; the order and the buttons are unchanged."
NOT_USABLE = "AI's choice is no longer one you can do now. Nothing was marked; Refresh the list."
RECHECK_FAILED = "The evidence could not be read again, so AI's choice was not marked."
_MAX_REASON_CODES = 6


@dataclass(frozen=True)
class NextTestServices:
    records_path: Path | None
    store: LearningExperimentStore | None
    publication: ProfilePublicationService | None
    snapshot_lookup: SnapshotLookup | None = None


@dataclass(frozen=True)
class Pick:
    """The accepted answer. ``reason`` is the model's own words; ``provider_label`` is its Preview/remote labelling."""

    model_ref: str
    fingerprint: str
    action_id: str
    reason: str
    provider_label: str


@dataclass(frozen=True)
class PickAnswer:
    """What a reader is told: the pick (or none) and one plain message."""

    pick: Pick | None
    message: str


@dataclass(frozen=True)
class PreparedPick:
    request: AssistRequest
    #: candidate id -> action id, for the offered candidates only.
    issued: Mapping[str, str]


OnAnswer = Callable[[PickAnswer], None]
#: Re-derive the same model's evidence off the caller's UI thread and call back with the report, or ``None``.
Recheck = Callable[[Callable[[IntelligenceReport | None], None]], None]


def planning_context_for(
    model_name: str,
    baseline: Mapping[str, Any],
    resources: Mapping[str, Sequence[Any]],
    *,
    variant: str = "",
    catalog: Any = None,
    resolver: Any = None,
) -> ProposalPlanningContext:
    """The context a model's next-test list is derived in. ``variant`` is the checkpoint header's (e.g. turbo)."""

    name = PureWindowsPath(str(model_name or "")).name
    target = (resolver or ModelIdentityResolver()).resolve(name)
    fixed = copy.deepcopy(dict(baseline))
    fixed["backend_options"] = normalize_image_backend_options(
        fixed.get("backend_options"), model_name=target.identity.display_name
    )
    return ProposalPlanningContext(
        target,
        catalog if catalog is not None else load_operator_catalog(),
        fixed,
        {key: list(value) for key, value in resources.items()},
        variant=variant or "",
    )


def derive(context: ProposalPlanningContext, services: NextTestServices) -> IntelligenceReport:
    """The next-test list for one model, from saved evidence only. Reads files: call it off the UI thread."""

    return assess(
        load_sources(
            context,
            records_path=services.records_path,
            store=services.store,
            publication_service=services.publication,
            snapshot_lookup=services.snapshot_lookup,
        )
    )


def shown_actions(report: IntelligenceReport) -> tuple[NextAction, ...]:
    """The cards both screens show, in the app's order: its first choice, then the alternatives."""

    primary = report.actions.primary
    return (primary, *report.actions.alternatives) if primary else ()


def evidence_text(summary: Mapping[str, Any], ids: Sequence[str]) -> tuple[str, tuple[str, ...]]:
    """The summary trimmed to the offered candidates and to the request's budget, and the ids still in it.

    Deterministic. Context is dropped before any candidate: setting groups last-first, then coverage and counts.
    """

    candidates = [
        {**row, "reasons": list(row["reasons"])[:_MAX_REASON_CODES]}
        for row in summary["candidates"]
        if row["id"] in ids
    ][:MAX_PICK_IDS]
    model = summary["model"]
    body: dict[str, Any] = {
        "model": {key: model[key] for key in ("family", "identity_verified")},
        "degraded": summary["degraded"],
        "candidates": candidates,
        "coverage": summary["coverage"],
        "evidence": summary["evidence"],
        "setting_results": [
            {key: value for key, value in group.items() if key != "id"}
            for group in summary["preference"]["groups"]
        ],
    }

    def text() -> str:
        return json.dumps(body, separators=(",", ":"))

    while len(text()) > MAX_EVIDENCE_CHARS and body["setting_results"]:
        body["setting_results"].pop()
    for key in ("coverage", "evidence"):
        if len(text()) > MAX_EVIDENCE_CHARS:
            body.pop(key)
    while len(text()) > MAX_EVIDENCE_CHARS and candidates:
        candidates.pop()
    return text(), tuple(row["id"] for row in candidates)


def build_pick_request(report: IntelligenceReport) -> PreparedPick | None:
    """The one request for this evidence, or ``None`` when no shown action may be picked."""

    summary = build_ai_summary(report)
    pickable = {
        row["id"]
        for row in summary["candidates"]
        if row["eligibility"] == ELIGIBILITY_READY and not row["blocked"]
    }
    ids = [candidate_id(a) for a in shown_actions(report) if candidate_id(a) in pickable]
    if not ids:
        return None
    text, offered = evidence_text(summary, ids)
    if not offered:
        return None
    index = candidate_index(report.actions)
    request = AssistRequest(
        f"next-test-{uuid.uuid4().hex}",
        SuggestionKind.NEXT_TEST_PICK,
        content_class="sensitive",
        pick_ids=offered,
        evidence_text=text,
    )
    return PreparedPick(request, {item: index[item] for item in offered})


class NextTestPicks:
    """The kept picks and the requests still open. Safe to read from the GUI and the phone server's threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._picks: dict[str, Pick] = {}
        self._waiting: dict[tuple[str, str], list[OnAnswer]] = {}

    def pick_for(self, report: IntelligenceReport) -> Pick | None:
        """The kept pick for this evidence. Changed evidence drops it. Sends nothing."""

        with self._lock:
            pick = self._picks.get(report.model_ref)
            if pick is None:
                return None
            if pick.fingerprint != report.fingerprint or not any(
                a.action_id == pick.action_id and a.executable for a in shown_actions(report)
            ):
                del self._picks[report.model_ref]
                return None
            return pick

    def asking(self, report: IntelligenceReport) -> bool:
        with self._lock:
            return (report.model_ref, report.fingerprint) in self._waiting

    def ask(
        self,
        ai: Any,
        report: IntelligenceReport,
        *,
        recheck: Recheck,
        on_answer: OnAnswer,
    ) -> None:
        """Answer from the kept pick, join the open request, or send exactly one. ``on_answer`` is always called.

        Call it on the UI thread. ``ai`` is the app's AI Assist integration; ``on_answer`` runs at once (a kept
        pick or a refusal) or later on the thread ``recheck`` calls back on.
        """

        kept = self.pick_for(report)
        if kept is not None:
            on_answer(PickAnswer(kept, PICKED))
            return
        key = (report.model_ref, report.fingerprint)
        with self._lock:
            if key in self._waiting:
                self._waiting[key].append(on_answer)
                return
        if ai is None:
            on_answer(PickAnswer(None, UNAVAILABLE))
            return
        code, message = ai.availability()
        if code is not None:
            on_answer(PickAnswer(None, message))
            return
        prepared = build_pick_request(report)
        if prepared is None:
            on_answer(PickAnswer(None, NOTHING_TO_CHOOSE))
            return
        with self._lock:
            self._waiting[key] = [on_answer]
        submission = ai.submit(
            prepared.request,
            lambda outcome: self._answered(key, prepared, outcome, recheck),
        )
        if not submission.accepted:
            self._finish(key, PickAnswer(None, provider_outcome_text(submission.outcome)))

    def _answered(
        self,
        key: tuple[str, str],
        prepared: PreparedPick,
        outcome: AssistOutcome,
        recheck: Recheck,
    ) -> None:
        suggestion = outcome.suggestion
        if suggestion is None or suggestion.candidate is None:
            self._finish(key, PickAnswer(None, provider_outcome_text(outcome)))
            return
        try:
            recheck(lambda fresh: self._accept(key, prepared, outcome, fresh))
        except (AttributeError, KeyError, OSError, RuntimeError, ValueError):
            self._finish(key, PickAnswer(None, RECHECK_FAILED))

    def _accept(
        self,
        key: tuple[str, str],
        prepared: PreparedPick,
        outcome: AssistOutcome,
        fresh: IntelligenceReport | None,
    ) -> None:
        suggestion = outcome.suggestion
        assert suggestion is not None and suggestion.candidate is not None
        if fresh is None:
            self._finish(key, PickAnswer(None, RECHECK_FAILED))
            return
        if (fresh.model_ref, fresh.fingerprint) != key:
            # AI answered about other evidence, even if the action it named is still offered.
            self._finish(key, PickAnswer(None, NOT_USABLE))
            return
        try:
            action = resolve_ai_candidate(suggestion.candidate, prepared.issued, fresh.actions)
        except StaleActionError:
            self._finish(key, PickAnswer(None, NOT_USABLE))
            return
        pick = Pick(
            fresh.model_ref,
            fresh.fingerprint,
            action.action_id,
            suggestion.candidate_reason or "",
            result_provider_label(outcome),
        )
        with self._lock:
            self._picks[pick.model_ref] = pick
        self._finish(key, PickAnswer(pick, PICKED))

    def _finish(self, key: tuple[str, str], answer: PickAnswer) -> None:
        with self._lock:
            waiting = self._waiting.pop(key, [])
        for on_answer in waiting:
            on_answer(answer)


#: The one store of this run of the app: the PC dialog and the phone both read it.
PICKS = NextTestPicks()
