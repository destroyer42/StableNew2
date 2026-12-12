"""Prompt-tab AI coordination: snapshot, queued completion, read-only review and explicit stale-safe editing."""

from __future__ import annotations

import hashlib
import tkinter as tk
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace
from tkinter import ttk
from typing import Any
from uuid import uuid4

from src.ai_assist.contracts import (
    DEFAULT_VARIETY_PER_SLOT,
    MAX_VARIETY_NEW_VALUES,
    VARIETY_FOCUS_DIRECT,
    AssistOutcome,
    AssistRequest,
    OutcomeCode,
    SuggestionKind,
)
from src.ai_assist.service import Submission
from src.controller.content_visibility_resolver import ContentVisibilityResolver
from src.gui.ai_preview_dialog import AiPreviewDialog
from src.gui.ai_suggestion_dialog import AiSuggestionDialog
from src.gui.prompt_ai_plan_sources import PlanSnapshot
from src.gui.tooltip import attach_tooltip
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import pooled_spawn
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui_v2.ai_changes import (
    ApplyJournal,
    ApplyRecord,
    phrase_changes,
    proposal_changes,
    variety_changes,
)
from src.gui_v2.ai_matrix_check import (
    Finding,
    check_summary,
    finding_cards,
    run_checks,
    with_slot_values,
)
from src.gui_v2.ai_plan_advice import (
    PlanJudgement,
    build_plan_request,
    judge_plan,
    outcome_plan_text,
    plan_review,
    planning_for_text,
    unavailable_plan_review,
)
from src.gui_v2.ai_slot_phrase import (
    NO_PHRASE_TEXT,
    SELECTION_PREFIX,
    PhraseReview,
    PhraseSpan,
    build_phrase_request,
    judge_phrase_slots,
    marker_text,
    phrase_blocker,
    phrase_review,
    trim_selection,
    unavailable_phrase_review,
    with_phrase_applied,
)
from src.gui_v2.ai_slot_phrase import (
    STALE_TEXT as PHRASE_STALE_TEXT,
)
from src.gui_v2.ai_slot_phrase import (
    UNREADABLE_TEXT as PHRASE_UNREADABLE_TEXT,
)
from src.gui_v2.ai_slot_phrase import (
    detail_text as phrase_detail_text,
)
from src.gui_v2.ai_slot_proposal import (
    STALE_TEXT as PROPOSAL_STALE_TEXT,
)
from src.gui_v2.ai_slot_proposal import (
    UNREADABLE_TEXT as PROPOSAL_UNREADABLE_TEXT,
)
from src.gui_v2.ai_slot_proposal import (
    ProposalContext,
    ProposalReview,
    build_proposal_request,
    judge_proposals,
    marker_insertion,
    proposal_blocker,
    proposal_review,
    unavailable_proposal_review,
)
from src.gui_v2.ai_slot_proposal import (
    detail_text as proposal_detail_text,
)
from src.gui_v2.ai_slot_variety import (
    HIDDEN_TEXT,
    NO_SELECTION_TEXT,
    REASON_TEXT,
    SLOT_DISABLED_REASON,
    VARIETY_REFUSED_HINT,
    VarietyContext,
    VarietyReview,
    build_variety_request,
    check_variety_quantity,
    judge_variety,
    matrix_state,
    slots_line,
    unavailable_variety_review,
    variety_review,
)
from src.gui_v2.ai_suggestion_view import (
    KIND_LABELS,
    OUTCOME_TEXT,
    SuggestionReview,
    SuggestionSnapshot,
    checked_suggestion,
    outcome_review,
    provider_outcome_text,
    result_provider_label,
    runtime_detail_text,
)
from src.gui_v2.prompt_adaptation_preview import build_adaptation_preview
from src.prompting.prompt_adaptation import adapt_prompt_for_target


class ContextUnavailable(ValueError):
    """Contains only fixed operator-facing copy; never prompt content."""


UNDO_NOTHING_TEXT = "Nothing to undo."
UNDO_CHANGED_TEXT = (
    "The pack changed since that change was applied, so it cannot be undone automatically. "
    "Undo it by hand in the Matrix tab and the prompt editor."
)
UNDO_UNFINISHED_TEXT = (
    "The Matrix tab has an unfinished edit in that slot. Finish it, then undo again."
)
UNDO_UNEXPECTED_TEXT = (
    "The pack did not change as expected while undoing. Check the Matrix tab and the prompt."
)


_JOURNAL_KINDS = {
    "rewrite": SuggestionKind.PROMPT_REWRITE,
    "variety_value": SuggestionKind.SLOT_VARIETY,
    "new_slot": SuggestionKind.SLOT_PROPOSAL,
    "phrase_slot": SuggestionKind.PHRASE_SLOT,
}


class PromptAiSuggestions:
    def __init__(self, tab: Any, header: Any) -> None:
        self.tab = tab
        self.owner: Any = None
        self._targets: Callable[[], tuple[tuple[str, str], ...]] = lambda: ()
        # The Prompt editor has no source-qualified video workflow context. Never invent catalog eligibility here.
        self._workflows: Callable[[], tuple[tuple[str, str], ...]] = lambda: ()
        self.dialog: AiSuggestionDialog | None = None
        self.snapshot: SuggestionSnapshot | None = None
        self._plan_source: Callable[[], PlanSnapshot] | None = None
        self._plan: PlanSnapshot | None = None
        self._plan_request: AssistRequest | None = None
        # Slot variety (AI-212): the request, the matrix state it was built from (plus values added since) and the
        # validated suggestion. All in memory only; cleared on close, a new request and any stale context.
        self._variety: VarietyContext | None = None
        self._variety_request: AssistRequest | None = None
        self._variety_suggestion: Any = None
        self._variety_added: set[int] = set()
        # New-slot proposals (AI-213): same lifetime rules; the request, the context (sentence, matrix and marker offsets it
        # was built from, plus proposals added since) and the validated suggestion. Memory only.
        self._proposal: ProposalContext | None = None
        self._proposal_request: AssistRequest | None = None
        self._proposal_suggestion: Any = None
        self._proposal_added: set[int] = set()
        # Phrase to slot (AI-230g): the context (sentence and matrix) and the operator's selected span the request was built
        # from, the request and the validated suggestion. Memory only; same lifetime rules. The remembered selection is the
        # last non-empty editor selection while the window is open and is re-checked against the sentence before every use.
        self._phrase: ProposalContext | None = None
        self._phrase_span: PhraseSpan | None = None
        self._phrase_request: AssistRequest | None = None
        self._phrase_suggestion: Any = None
        self._phrase_added: set[int] = set()
        self._selection: PhraseSpan | None = None
        self._selection_bound = False
        # AI-230: what this window applied and how to take it back. Memory only; cleared on close and on any pack change.
        self._journal = ApplyJournal()
        #: Suggestions on show that have not been applied yet: request id to kind (AUDIT-09).
        self._offered: dict[str, str] = {}
        # Check tab (AI-230e): the matrix state the last run read, and its findings. Memory only.
        self._check_context: VarietyContext | None = None
        self._check_findings: tuple[Finding, ...] = ()
        self.outcome: AssistOutcome | None = None
        self._active_id: str | None = None
        # Retry with the uncensored model: how to repeat the last action, the exact request it sent, the model offered
        # after a refusal, and (only while a retry press is being handled) the model to send to. Memory only.
        self._last_action: Callable[[], None] | None = None
        self._last_request: AssistRequest | None = None
        self._retry_model: Any = None
        self._one_off: Any = None
        self._closed = False
        self._accepted = False
        self._review_cancelled = False
        self._poll_id: str | None = None
        self.button = ttk.Button(header, text="Suggest…", command=self.open, state="disabled")
        header.add(self.button)
        self.preview_button = ttk.Button(
            header, text="AI Preview…", command=self.open_preview, state="disabled"
        )
        header.add(self.preview_button)
        self.preview_dialog: AiPreviewDialog | None = None
        attach_tooltip(
            self.preview_button,
            "Enable or revoke AI Assist Preview, which runs an unqualified local model for suggestions only.",
        )
        attach_tooltip(
            self.button,
            "Request an AI suggestion, then review and explicitly accept into the editing buffer.",
        )
        self.explanation = ttk.Label(
            tab.center_frame,
            text=OUTCOME_TEXT[OutcomeCode.NOT_INSTALLED],
            wraplength=640,
            justify="left",
        )
        self.explanation.pack(fill="x", pady=(0, 4))
        self._status_reading = False
        self._status_generation = 0
        self._status_runner: BackgroundWorkRunner | None = None
        self._poll_id = tab.after(1000, self._poll)

    def _poll(self) -> None:
        self._poll_id = None
        if not self._closed:
            self._refresh_in_background()
            self._poll_id = self.tab.after(1000, self._poll)

    def _refresh_in_background(self) -> None:
        """The periodic refresh: owner status is read on a worker (it opens the AI settings file), shown on Tk.

        STARTUP-STALL-2. One read runs at a time. A direct :meth:`refresh` (an operator action) is newer than a poll
        still reading, so that poll's result is dropped.
        """
        owner = self.owner
        if owner is None:
            self.refresh()
            return
        if self._status_reading:
            return
        generation = self._status_generation

        def read() -> WorkOutcome:
            return WorkOutcome(value=(owner.availability(), str(owner.trust_label())))

        def publish(outcome: WorkOutcome) -> None:
            self._status_reading = False
            if self._closed or generation != self._status_generation or outcome.error:
                return
            try:
                if self.tab.winfo_exists():
                    self.refresh(status=outcome.value)
            except tk.TclError:
                return

        try:
            if self._status_runner is None:
                self._status_runner = BackgroundWorkRunner(
                    spawn=pooled_spawn("Read AI Assist status without blocking Tk"),
                    dispatch=tk_dispatcher_for(self.tab).invoke,
                )
            self._status_reading = True
            self._status_runner.start("AiAssist-Status", read, publish)
        except RuntimeError:  # the app is closing
            self._status_reading = False

    def _mode(self) -> str:
        return str(
            self.tab._read_content_visibility_mode()
            if self.tab.app_state is not None
            else self.tab._content_visibility_mode
        )

    def bind(
        self,
        owner: Any,
        *,
        targets: Callable[[], tuple[tuple[str, str], ...]],
        plan: Callable[[], PlanSnapshot] | None = None,
    ) -> None:
        self.owner, self._targets, self._plan_source = owner, targets, plan
        self.refresh()

    def _context(self, kind: SuggestionKind, request_id: str) -> SuggestionSnapshot:
        tab = self.tab
        if self._closed or self.owner is None or self.owner.closed:
            raise ContextUnavailable("AI Assist is unavailable during shutdown.")
        pack = tab.workspace_state.current_pack
        slot = tab.workspace_state.get_current_slot()
        if pack is None or slot is None:
            raise ContextUnavailable("Select a PromptPack slot first.")
        resolver = ContentVisibilityResolver(self._mode())
        subject = tab._current_slot_visibility_subject()
        if not resolver.is_visible(subject):
            raise ContextUnavailable(
                "This authored content is hidden by the current visibility mode."
            )
        if not slot.text.strip():
            raise ContextUnavailable("Enter an authored positive prompt first.")
        # Snapshot the actual authored fields, never rendered templates or redacted widgets.
        if (tab.editor.get("1.0", "end-1c"), tab.negative_editor.get("1.0", "end-1c")) != (
            slot.text,
            slot.negative,
        ):
            raise ContextUnavailable(
                "The editor has pending changes. Finish editing, then request again."
            )
        projection, target = tab._model_projection, tab._prompt_target
        if projection is None or target is None or not target.adaptation_available:
            raise ContextUnavailable("Select a target with verified prompt compatibility first.")
        if not resolver.is_visible({"name": target.label}):
            raise ContextUnavailable(
                "The selected target is hidden by the current visibility mode."
            )
        if kind is SuggestionKind.PROMPT_REWRITE and (slot.template_id or slot.template_variables):
            raise ContextUnavailable(
                "Rewrite is unavailable for structured templates; their authored fields cannot be replaced safely."
            )
        targets = tuple(self._targets())
        workflows = tuple(self._workflows())
        if kind is SuggestionKind.TARGET_FIT_ADVICE and not targets:
            raise ContextUnavailable(
                "No policy-valid targets are available from the current model picker."
            )
        if kind is SuggestionKind.WORKFLOW_CHOICE and not workflows:
            raise ContextUnavailable(
                "Workflow Choice needs an eligibility-checked workflow/source context; none is available in this editor."
            )
        # Include the whole pack (matrix, template, assets, native document), slot identity, current policy/projection,
        # closed lists, visibility and deterministic adapter evidence. Hash only; never log or persist the material.
        material = (
            id(pack),
            id(slot),
            tab.workspace_state.get_current_slot_index(),
            asdict(pack),
            asdict(projection),
            asdict(target),
            asdict(tab._adaptation_input(tab._snapshot_prompt_state())),
            getattr(tab.app_state, "global_negative_prompt", ""),
            self._mode(),
            targets,
            workflows,
        )
        fingerprint = hashlib.sha256(repr(material).encode("utf-8")).hexdigest()
        request = AssistRequest(
            request_id,
            kind,
            slot.text,
            slot.negative,
            projection.policy.policy_id,
            content_class="sensitive"
            if resolver.classify_item(subject).rating == "nsfw"
            else "standard",
            allowed_targets=tuple(key for key, _label in targets),
            allowed_workflows=tuple(key for key, _label in workflows),
        )
        return SuggestionSnapshot(request, fingerprint, targets, workflows)

    def _problem(self, kind: SuggestionKind) -> str:
        try:
            self._context(kind, "eligibility")
            return ""
        except ContextUnavailable as exc:
            return str(exc)
        except ValueError:
            return "The authored input or closed choices do not meet the request limits."
        except Exception:  # noqa: BLE001 - private context must not enter diagnostics
            return "The authored context could not be read safely."

    def refresh(self, *, status: tuple[tuple[OutcomeCode | None, str], str] | None = None) -> None:
        """Project AI Assist state. ``status`` is what the poll's worker read; without it, it is read now."""
        if self._closed:
            return
        if status is None:
            self._status_generation += 1
            code, explanation = (
                self.owner.availability()
                if self.owner is not None
                else (OutcomeCode.NOT_INSTALLED, OUTCOME_TEXT[OutcomeCode.NOT_INSTALLED])
            )
            label = self._trust_label()
        else:
            (code, explanation), label = status
        if code is None:
            problem = self._problem(SuggestionKind.TARGET_FIT_ADVICE)
            rewrite_problem = self._problem(SuggestionKind.PROMPT_REWRITE)
            if problem and rewrite_problem:
                explanation = rewrite_problem
                code = OutcomeCode.INVALID_REQUEST
        if label and label not in explanation:
            explanation = f"{label}. {explanation}"
        self.explanation.configure(text=explanation)
        self.button.configure(text="Suggest… (Preview)" if "Preview" in label else "Suggest…")
        if self.preview_dialog is not None and self.preview_dialog.winfo_exists():
            self.preview_dialog.refresh_remote(request_pending=self._active_id is not None)
        self.preview_button.state(["!disabled"] if self.owner is not None else ["disabled"])
        if self.dialog is not None:
            self._sync_undo()
        self.button.state(
            ["!disabled"] if code is None and self._active_id is None else ["disabled"]
        )

    def _trust_label(self) -> str:
        try:
            return str(self.owner.trust_label()) if self.owner is not None else ""
        except Exception:  # noqa: BLE001 - a label failure must never enable or block anything
            return ""

    def open_preview(self) -> AiPreviewDialog | None:
        if self._closed or self.owner is None or self.owner.closed:
            return None
        if self.preview_dialog is not None and self.preview_dialog.winfo_exists():
            self.preview_dialog.lift()
            return self.preview_dialog
        self.preview_dialog = AiPreviewDialog(self.tab, owner=self.owner, on_change=self.refresh)
        return self.preview_dialog

    def open(self) -> AiSuggestionDialog | None:
        self.refresh()
        if self.button.instate(["disabled"]):
            return None
        if self.dialog is not None:
            self.dialog.lift()
            return self.dialog
        self.dialog = AiSuggestionDialog(
            self.tab,
            on_request=self.request,
            on_accept=self.accept,
            on_cancel=self.cancel,
            on_retry=self.retry_uncensored,
            on_close=self.close,
            explanations={kind: self._problem(kind) for kind in KIND_LABELS},
            trust_label=self._trust_label(),
            on_advise=self.advise if self._plan_source is not None else None,
            advise_problem=self._advise_problem(),
            on_variety=self.suggest_variety,
            on_add_value=self.add_variety_value,
            variety_problem=self._variety_problem(),
            variety_slots=self._variety_slots_text(),
            variety_slot_options=self._variety_slot_options(),
            on_propose=self.suggest_slot,
            on_add_proposal=self.add_slot_proposal,
            proposal_problem=self._proposal_problem(),
            on_apply=self.apply_changes,
            on_undo=self.undo_last,
            on_check=self.run_matrix_checks,
            on_check_apply=self.apply_check_fixes,
            on_phrase=self.suggest_phrase,
            phrase_problem=self._phrase_availability_problem(),
            context_text=self._context_text(),
        )
        self._watch_selection()
        self._selection = self._read_selection()
        self._sync_phrase_text()
        self._sync_undo()
        return self.dialog

    def _context_text(self) -> str:
        """The header line naming what this window points at (pack and slot number only; never authored content)."""

        try:
            state = self.tab.workspace_state
            if state.current_pack is None:
                return "No prompt pack is open."
            return f"Pack: {state.get_current_pack_name()}  -  Slot {state.get_current_slot_index() + 1}"
        except Exception:  # noqa: BLE001 - fixed copy only
            return ""

    # -- retry with the uncensored model: one explicit press after a refusal, never automatic --------------------------

    def _send(self, request: AssistRequest, submit: Callable[..., Any], *args: Any) -> Any:
        """The one place a request leaves this window. A retry goes only if it is exactly the refused request."""

        one_off, refused = self._one_off, self._last_request
        if one_off is None:
            self._last_request = request
            return submit(request, *args)
        if refused is None or replace(request, request_id=refused.request_id) != refused:
            return Submission(
                False,
                AssistOutcome(
                    OutcomeCode.UNAVAILABLE,
                    request.request_id,
                    "retry_source_changed",
                    details={"provider": "remote"},
                ),
            )
        return submit(request, *args, one_off=one_off)

    def _offer_retry(self, outcome: AssistOutcome) -> None:
        offer = getattr(self.owner, "refusal_retry_model", None)
        self._retry_model = offer(outcome) if callable(offer) else None
        if self.dialog is not None:
            self.dialog.offer_retry(self._retry_model is not None)

    def retry_uncensored(self) -> None:
        model, action = self._retry_model, self._last_action
        if model is None or action is None or self._active_id is not None:
            return
        self._retry_model = None
        if self.dialog is not None:
            self.dialog.offer_retry(False)
        self._one_off = model
        try:
            action()
        finally:
            self._one_off = None

    def request(self, kind: SuggestionKind) -> None:
        if self.dialog is None or self._active_id is not None:
            return
        code, explanation = self.owner.availability()
        if code is not None:
            self.dialog.show_review(SuggestionReview(explanation, KIND_LABELS[kind]))
            return
        try:
            snapshot = self._context(kind, uuid4().hex)
        except ContextUnavailable as exc:
            self.dialog.show_review(SuggestionReview(str(exc), KIND_LABELS[kind]))
            return
        except Exception:  # noqa: BLE001 - no raw context in UI errors
            self.dialog.show_review(
                SuggestionReview(
                    "The authored context could not be read safely.", KIND_LABELS[kind]
                )
            )
            return
        self.snapshot, self.outcome, self._accepted = snapshot, None, False
        self._drop_variety()
        self._review_cancelled = False
        self._active_id = snapshot.request.request_id
        self.dialog.running(kind)
        self.refresh()
        self._last_action = lambda: self.request(kind)
        result = self._send(snapshot.request, self.owner.submit, self._completed)
        if not result.accepted:
            self._completed(
                result.outcome
                or AssistOutcome(OutcomeCode.UNAVAILABLE, snapshot.request.request_id)
            )

    # -- advisory planning (AI-210): advice only, read-only, no path to Intent, a form, the compiler or the queue ----------

    def _advise_problem(self) -> str:
        if self._plan_source is None:
            return "Planning advice is unavailable."
        try:
            snapshot = self._plan_source()
        except Exception:  # noqa: BLE001 - fixed copy only
            return "The model and workflow lists could not be read."
        if not snapshot.stages:
            return "No policy-valid models or approved workflows are available to plan with."
        return ""

    def advise(self, goal: str) -> None:
        dialog = self.dialog
        if dialog is None or self._active_id is not None or self._plan_source is None:
            return
        code, explanation = self.owner.availability()
        if code is not None:
            dialog.show_plan(unavailable_plan_review(explanation, trust_label=self._trust_label()))
            return
        text = goal.strip()
        if not text:
            dialog.show_plan(unavailable_plan_review("Type a goal in your own words first."))
            return
        try:
            plan = self._plan_source()
            request = build_plan_request(
                uuid4().hex,
                text,
                targets=plan.targets,
                workflows=plan.workflows,
                stages=plan.stages,
                target_policy_id=plan.target_policy_id,
                current_target=plan.current_target,
                current_target_label=plan.current_target_label,
                current_target_stages=plan.current_target_stages,
            )
        except ValueError:
            dialog.show_plan(
                unavailable_plan_review(
                    "The goal or the model and workflow lists do not meet the request limits."
                )
            )
            return
        except Exception:  # noqa: BLE001 - no raw context in UI errors
            dialog.show_plan(
                unavailable_plan_review("The planning context could not be read safely.")
            )
            return
        self._plan, self._plan_request, self.snapshot, self.outcome = plan, request, None, None
        self._drop_variety()
        self._review_cancelled = False
        self._active_id = request.request_id
        dialog.running_plan(planning_for_text(request))
        self.refresh()

        def judge(outcome: AssistOutcome) -> PlanJudgement | None:
            # Worker thread: the model's text is never the verdict; every step is judged from the facts captured above.
            suggestion = checked_suggestion(outcome, request)
            return None if suggestion is None else judge_plan(suggestion, plan.facts)

        self._last_action = lambda: self.advise(goal)
        result = self._send(request, self.owner.submit_plan, judge, self._plan_completed)
        if not result.accepted:
            self._plan_completed(
                result.outcome or AssistOutcome(OutcomeCode.UNAVAILABLE, request.request_id),
                None,
            )

    @staticmethod
    def _plan_outcome_text(outcome: AssistOutcome) -> str:
        if outcome.details.get("provider") == "remote" or outcome.details.get("fallback") is True:
            return provider_outcome_text(outcome)
        return outcome_plan_text(outcome, OUTCOME_TEXT)

    def _plan_completed(self, outcome: AssistOutcome, judgement: PlanJudgement | None) -> None:
        # Queued GUI delivery (or a synchronous admission refusal). Same lifetime and identity checks as ``_completed``.
        plan, request, dialog = self._plan, self._plan_request, self.dialog
        if (
            self._closed
            or self.owner.closed
            or plan is None
            or request is None
            or dialog is None
            or self._active_id != outcome.request_id
            or request.request_id != outcome.request_id
        ):
            return
        self._active_id = None
        self._offer_retry(outcome)
        trust = result_provider_label(outcome) or self._trust_label()
        # What was sent with the request, shown above every result (AI-211).
        sent = planning_for_text(request)
        if trust:
            dialog.set_trust_label(trust)
        if self._review_cancelled:
            dialog.show_plan(
                unavailable_plan_review(
                    "Request cancelled. Nothing was planned.", trust_label=trust, planning_for=sent
                )
            )
            self.refresh()
            return
        if outcome.code is not OutcomeCode.SUGGESTION:
            dialog.show_plan(
                unavailable_plan_review(
                    self._plan_outcome_text(outcome), trust_label=trust, planning_for=sent
                )
            )
            dialog.set_runtime_detail(runtime_detail_text(outcome.runtime_detail))
            self.refresh()
            return
        suggestion = checked_suggestion(outcome, request)
        if suggestion is None:
            review = unavailable_plan_review(
                OUTCOME_TEXT[OutcomeCode.MALFORMED], trust_label=trust, planning_for=sent
            )
        elif judgement is None:
            review = unavailable_plan_review(
                "The plan could not be judged, so no steps are shown.",
                trust_label=trust,
                planning_for=sent,
            )
        elif not ContentVisibilityResolver(self._mode()).is_visible(
            {"positive_prompt": " ".join(step.rationale for step in suggestion.steps)}
        ):
            review = unavailable_plan_review(
                "The advice is hidden by the current visibility mode.",
                trust_label=trust,
                planning_for=sent,
            )
        else:
            review = plan_review(
                judgement,
                targets=plan.targets,
                workflows=plan.workflows,
                trust_label=trust,
                planning_for=sent,
            )
        dialog.show_plan(review)
        dialog.set_runtime_detail(runtime_detail_text(outcome.runtime_detail))
        self.refresh()

    # -- slot variety (AI-212): proposals for existing matrix slots, each added only by an explicit per-value press ------
    # The only mutation is ``MatrixTabPanel.append_slot_value``, the Matrix editor's own edit path. Nothing here saves,
    # previews, compiles or queues, creates a slot, or touches an existing value or the prompt sentence.

    def _capture_matrix(self) -> VarietyContext:
        tab = self.tab
        if self._closed or self.owner is None or self.owner.closed:
            raise ContextUnavailable("AI Assist is unavailable during shutdown.")
        pack = tab.workspace_state.current_pack
        if pack is None:
            raise ContextUnavailable("Select a PromptPack first.")
        matrix = tab.workspace_state.get_matrix_config()
        return VarietyContext(id(pack), id(matrix), matrix_state(matrix.slots), self._mode())

    def _current_variety(self) -> VarietyContext | None:
        try:
            return self._capture_matrix()
        except Exception:  # noqa: BLE001 - an unreadable source invalidates acceptance
            return None

    def _variety_context(self) -> VarietyContext:
        context = self._capture_matrix()
        if not context.slots:
            raise ContextUnavailable(
                "This pack has no matrix slots. Add slots in the Matrix tab first."
            )
        if not any(slot.editable for slot in context.slots):
            raise ContextUnavailable(
                "No matrix slot can take a new value: each needs a unique name and text values without commas."
            )
        return context

    def _variety_problem(self) -> str:
        try:
            self._variety_context()
            return ""
        except ContextUnavailable as exc:
            return str(exc)
        except Exception:  # noqa: BLE001 - fixed copy only
            return "The matrix slots could not be read safely."

    def _variety_slots_text(self) -> str:
        """The read-only line naming the slots a variety request can use; fixed copy when the matrix is unreadable."""

        try:
            return slots_line(self._capture_matrix().slots, is_visible=self._variety_visible())
        except Exception:  # noqa: BLE001 - fixed copy only, no raw context
            return ""

    def _variety_slot_options(self) -> tuple[tuple[str, bool, str], ...]:
        """``(slot name, selectable, label)`` for every matrix slot. A slot that cannot take a value, or whose name the
        current visibility mode hides, is listed disabled with its reason; a hidden name is never shown."""

        try:
            slots = self._capture_matrix().slots
            visible = self._variety_visible()
        except Exception:  # noqa: BLE001 - fixed copy only, no raw context
            return ()
        options: list[tuple[str, bool, str]] = []
        for slot in slots:
            if not slot.editable:
                options.append((slot.name, False, f"{slot.name} ({SLOT_DISABLED_REASON})"))
            elif not visible(slot.name):
                # Keyed by a placeholder: the real name stays out of the widget.
                options.append((f"\x00hidden{len(options)}", False, f"{HIDDEN_TEXT}"))
            else:
                options.append((slot.name, True, slot.name))
        return tuple(options)

    def _variety_visible(self) -> Any:
        resolver = ContentVisibilityResolver(self._mode())
        return lambda text: resolver.is_visible({"positive_prompt": text})

    # -- what happened to a suggestion (AUDIT-09): codes only ----------------------------------------------------------

    def _note(self, request_id: str, kind: str, user_action: str) -> None:
        record = getattr(self.owner, "record_user_action", None)
        if callable(record):
            record(request_id, kind, user_action)

    def _offer(self, request: AssistRequest) -> None:
        self._offered[request.request_id] = request.kind.value

    def _applied(self, request: AssistRequest | None) -> str:
        """Record an apply press; returns the id the undo journal keeps."""

        if request is None:
            return ""
        self._offered.pop(request.request_id, None)
        self._note(request.request_id, request.kind.value, "applied")
        return request.request_id

    def _leave(self, user_action: str = "dismissed") -> None:
        """Every suggestion still unapplied is gone: dismissed, or expired because its source changed."""

        while self._offered:
            self._note(*self._offered.popitem(), user_action)

    def _drop_variety(self) -> None:
        self._leave()
        self._variety = self._variety_request = self._variety_suggestion = None
        self._variety_added = set()
        self._proposal = self._proposal_request = self._proposal_suggestion = None
        self._proposal_added = set()
        self._phrase = self._phrase_span = self._phrase_request = self._phrase_suggestion = None
        self._phrase_added = set()

    def suggest_variety(
        self,
        goal: str,
        selected: tuple[str, ...] = (),
        count: str = str(DEFAULT_VARIETY_PER_SLOT),
        focus: str = VARIETY_FOCUS_DIRECT,
    ) -> None:
        dialog = self.dialog
        if dialog is None or self._active_id is not None or self.owner is None:
            return
        code, explanation = self.owner.availability()
        if code is not None:
            dialog.show_variety(
                unavailable_variety_review(explanation, trust_label=self._trust_label())
            )
            return
        text = goal.strip()
        if not text:
            dialog.show_variety(unavailable_variety_review("Type a goal in your own words first."))
            return
        per_slot_text = str(count).strip()
        try:
            if not selected:
                raise ContextUnavailable(NO_SELECTION_TEXT)
            if not (per_slot_text.isascii() and per_slot_text.isdigit()):
                raise ContextUnavailable(
                    f"Suggestions per slot must be a whole number from 1 to {MAX_VARIETY_NEW_VALUES}."
                )
            check_variety_quantity(int(per_slot_text), len(selected))
        except (ContextUnavailable, ValueError) as exc:
            dialog.show_variety(unavailable_variety_review(str(exc)))
            return
        try:
            context = self._variety_context()
            resolver = ContentVisibilityResolver(self._mode())
            # Authorization covers the whole workspace's editable slots, not only the selection (AI-214).
            offered = [slot for slot in context.slots if slot.editable]
            subject = {
                "name": self.tab.workspace_state.get_current_pack_name(),
                "positive_prompt": "\n".join(
                    [text, *(f"{s.name}: {', '.join(map(str, s.values))}" for s in offered)]
                ),
            }
            if not resolver.is_visible(subject):
                raise ContextUnavailable(
                    "This authored content is hidden by the current visibility mode."
                )
            request = build_variety_request(
                uuid4().hex,
                text,
                context.slots,
                content_class="sensitive"
                if resolver.classify_item(subject).rating == "nsfw"
                else "standard",
                selected=selected,
                per_slot=int(per_slot_text),
                focus=focus,
            )
        except ContextUnavailable as exc:
            dialog.show_variety(unavailable_variety_review(str(exc)))
            return
        except ValueError as exc:
            # Selection and quantity messages are fixed copy from the builder; anything else is the generic limit text.
            known = (
                NO_SELECTION_TEXT,
                "A selected slot",
                "A slot was",
                "Select at most",
                "Unsupported",
            )
            dialog.show_variety(
                unavailable_variety_review(
                    str(exc)
                    if str(exc).startswith(known)
                    else "The goal or the matrix slots do not meet the request limits."
                )
            )
            return
        except Exception:  # noqa: BLE001 - no raw context in UI errors
            dialog.show_variety(
                unavailable_variety_review("The matrix slots could not be read safely.")
            )
            return
        self._drop_variety()
        self._variety, self._variety_request = context, request
        self.snapshot = self.outcome = None
        self._review_cancelled = False
        self._active_id = request.request_id
        dialog.running_variety()
        self.refresh()
        self._last_action = lambda: self.suggest_variety(goal, selected, count, focus)
        result = self._send(request, self.owner.submit, self._variety_completed)
        if not result.accepted:
            self._variety_completed(
                result.outcome or AssistOutcome(OutcomeCode.UNAVAILABLE, request.request_id)
            )

    def _variety_review(self, context: VarietyContext, trust: str) -> VarietyReview:
        visible = self._variety_visible()
        rows = judge_variety(self._variety_suggestion, context.slots, is_visible=visible)
        review = variety_review(
            rows,
            self._variety_suggestion,
            is_visible=visible,
            trust_label=trust,
            added=frozenset(self._variety_added),
            excluded_count=context.excluded_count,
            request=self._variety_request,
        )
        return replace(review, cards=variety_changes(review, context.slots, is_visible=visible))

    def _variety_trust(self) -> str:
        return self.dialog.trust_label if self.dialog is not None else self._trust_label()

    def _variety_completed(self, outcome: AssistOutcome) -> None:
        # Queued GUI delivery (or a synchronous admission refusal). Same lifetime and identity checks as ``_completed``.
        context, request, dialog = self._variety, self._variety_request, self.dialog
        if (
            self._closed
            or self.owner is None
            or self.owner.closed
            or context is None
            or request is None
            or dialog is None
            or self._active_id != outcome.request_id
            or request.request_id != outcome.request_id
        ):
            return
        self._active_id = None
        self._offer_retry(outcome)
        trust = result_provider_label(outcome) or self._trust_label()
        if trust:
            dialog.set_trust_label(trust)
        if self._review_cancelled:
            self._drop_variety()
            dialog.show_variety(
                unavailable_variety_review(
                    "Request cancelled. Nothing was added.", trust_label=trust
                )
            )
            self.refresh()
            return
        suggestion = checked_suggestion(outcome, request) if outcome.ok else None
        if suggestion is None:
            self._drop_variety()
            code = outcome.code if not outcome.ok else OutcomeCode.MALFORMED
            text = provider_outcome_text(outcome) if code is outcome.code else OUTCOME_TEXT[code]
            if code is OutcomeCode.REFUSED_BY_MODEL:
                text += VARIETY_REFUSED_HINT
            dialog.show_variety(unavailable_variety_review(text, trust_label=trust))
            dialog.set_runtime_detail(runtime_detail_text(outcome.runtime_detail))
            self.refresh()
            return
        if self._current_variety() != context:
            # The pack or its slots changed while the model ran: never offer values judged against another state.
            self._drop_variety()
            dialog.clear_sensitive()
            self.refresh()
            return
        self._variety_suggestion = suggestion
        review = self._variety_review(context, trust)
        dialog.show_variety(review)
        if any(row.offered for row in review.rows):
            self._offer(request)
        dialog.set_runtime_detail(runtime_detail_text(outcome.runtime_detail))
        self.refresh()

    def add_variety_value(self, row_index: int) -> bool:
        """Add one offered value to its slot through the Matrix editor's own edit path, after a full stale check.
        Returns whether the value was added."""

        context, suggestion, dialog = self._variety, self._variety_suggestion, self.dialog
        if (
            context is None
            or suggestion is None
            or dialog is None
            or self._active_id is not None
            or row_index in self._variety_added
        ):
            return False
        current = self._current_variety()
        if current is None or current != context:
            self._leave("expired")
            self._drop_variety()
            dialog.clear_sensitive()
            dialog.status(
                "The pack or its matrix slots changed since the request. Nothing was added; request again."
            )
            return False
        rows = judge_variety(suggestion, current.slots, is_visible=self._variety_visible())
        row = rows[row_index] if 0 <= row_index < len(rows) else None
        trust = self._variety_trust()
        if row is None or not row.offered:
            dialog.show_variety(self._variety_review(current, trust))
            if row is not None:
                dialog.status(f"That value cannot be added. {REASON_TEXT[row.reason]}")
            return False
        index = next(i for i, slot in enumerate(current.slots) if slot.name == row.slot)
        expected = current.with_value_added(index, row.value)
        if not self.tab.matrix_tab_panel.append_slot_value(index, row.value):
            dialog.status(
                "The Matrix tab has an unfinished edit in that slot. Finish it, then add the value again."
            )
            return False
        after = self._current_variety()
        if after is None or after != expected:
            # Fail closed: the edit did not produce exactly the one appended value. Offer nothing further.
            self._leave("expired")
            self._drop_variety()
            dialog.clear_sensitive()
            dialog.status(
                "The matrix did not change as expected. Check the Matrix tab, then request again."
            )
            return False
        self._variety = after
        self._variety_added.add(row_index)
        self._journal.push(
            ApplyRecord(
                "variety_value",
                f"value in {row.slot}",
                after.pack_identity,
                self.tab.workspace_state.get_current_slot_index(),
                lambda: self._undo_variety(current, after, index, row_index),
                self._applied(self._variety_request),
            )
        )
        dialog.show_variety(self._variety_review(after, trust))
        dialog.status(
            f"Added to slot {row.slot}. The pack is modified and unsaved; save it through the ordinary workflow."
        )
        self._sync_undo()
        return True

    def _undo_variety(
        self, before: VarietyContext, after: VarietyContext, index: int, row_index: int
    ) -> str:
        """Take back one appended value if, and only if, the matrix still equals what that apply produced."""

        if self._current_variety() != after:
            return UNDO_CHANGED_TEXT
        panel = self.tab.matrix_tab_panel
        if not panel.replace_slot_values(
            index, list(after.slots[index].values), list(before.slots[index].values)
        ):
            return UNDO_UNFINISHED_TEXT
        if self._current_variety() != before:
            return UNDO_UNEXPECTED_TEXT
        if self._variety == after:
            self._variety = before
            self._variety_added.discard(row_index)
            if self.dialog is not None and self._variety_suggestion is not None:
                self.dialog.show_variety(self._variety_review(before, self._variety_trust()))
        return ""

    # -- new-slot proposals (AI-213): a new matrix slot and one [[marker]], added only by an explicit per-proposal press -----
    # The mutations are ``MatrixTabPanel.append_slot`` and ``PromptTabFrame.insert_slot_marker``, the Matrix tab's and the
    # editor's own edit paths, done all-or-nothing after a full stale check. Nothing here saves, previews, compiles or
    # queues, edits an existing slot or value, or rewords the sentence.

    def _capture_proposal(self, offsets: tuple[int, ...] = ()) -> ProposalContext:
        tab = self.tab
        if self._closed or self.owner is None or self.owner.closed:
            raise ContextUnavailable("AI Assist is unavailable during shutdown.")
        pack = tab.workspace_state.current_pack
        slot = tab.workspace_state.get_current_slot()
        if pack is None or slot is None:
            raise ContextUnavailable("Select a PromptPack slot first.")
        if slot.template_id or slot.template_variables:
            raise ContextUnavailable(
                "New slots are unavailable for structured templates; their authored fields cannot take a marker safely."
            )
        sentence = slot.text
        if tab.editor.get("1.0", "end-1c") != sentence:
            raise ContextUnavailable(
                "The editor has pending changes. Finish editing, then request again."
            )
        if sentence != sentence.rstrip("\n"):
            raise ContextUnavailable(
                "The positive prompt ends with a line break. Remove it first, then request again."
            )
        matrix = tab.workspace_state.get_matrix_config()
        return ProposalContext(
            id(pack),
            id(matrix),
            tab.workspace_state.get_current_slot_index(),
            sentence,
            matrix_state(matrix.slots),
            offsets,
            self._mode(),
        )

    def _current_proposal(self, offsets: tuple[int, ...]) -> ProposalContext | None:
        try:
            return self._capture_proposal(offsets)
        except Exception:  # noqa: BLE001 - an unreadable source invalidates acceptance
            return None

    def _proposal_problem(self) -> str:
        try:
            context = self._capture_proposal()
            resolver = ContentVisibilityResolver(self._mode())
            if not resolver.is_visible(self.tab._current_slot_visibility_subject()):
                return "This authored content is hidden by the current visibility mode."
            return proposal_blocker(context.sentence, context.slots)
        except ContextUnavailable as exc:
            return str(exc)
        except Exception:  # noqa: BLE001 - fixed copy only
            return PROPOSAL_UNREADABLE_TEXT

    def suggest_slot(self, goal: str) -> None:
        dialog = self.dialog
        if dialog is None or self._active_id is not None or self.owner is None:
            return
        code, explanation = self.owner.availability()
        if code is not None:
            dialog.show_proposal(
                unavailable_proposal_review(explanation, trust_label=self._trust_label())
            )
            return
        text = goal.strip()
        if not text:
            dialog.show_proposal(
                unavailable_proposal_review("Type a goal in your own words first.")
            )
            return
        try:
            problem = self._proposal_problem()
            if problem:
                raise ContextUnavailable(problem)
            context = self._capture_proposal()
            resolver = ContentVisibilityResolver(self._mode())
            subject = {
                **self.tab._current_slot_visibility_subject(),
                "positive_prompt": "\n".join([text, context.sentence]),
            }
            if not resolver.is_visible(subject):
                raise ContextUnavailable(
                    "This authored content is hidden by the current visibility mode."
                )
            request, points = build_proposal_request(
                uuid4().hex,
                text,
                context.sentence,
                context.slots,
                content_class="sensitive"
                if resolver.classify_item(subject).rating == "nsfw"
                else "standard",
            )
            context = replace(context, offsets=tuple(p.offset for p in points))
        except ContextUnavailable as exc:
            dialog.show_proposal(unavailable_proposal_review(str(exc)))
            return
        except ValueError as exc:
            known = ("Enter an authored", "The positive prompt", "The pack has")
            dialog.show_proposal(
                unavailable_proposal_review(
                    str(exc)
                    if str(exc).startswith(known)
                    else "The goal or the prompt do not meet the request limits."
                )
            )
            return
        except Exception:  # noqa: BLE001 - no raw context in UI errors
            dialog.show_proposal(unavailable_proposal_review(PROPOSAL_UNREADABLE_TEXT))
            return
        self._drop_variety()
        self._proposal, self._proposal_request = context, request
        self.snapshot = self.outcome = None
        self._review_cancelled = False
        self._active_id = request.request_id
        dialog.running_proposal()
        self.refresh()
        self._last_action = lambda: self.suggest_slot(goal)
        result = self._send(request, self.owner.submit, self._proposal_completed)
        if not result.accepted:
            self._proposal_completed(
                result.outcome or AssistOutcome(OutcomeCode.UNAVAILABLE, request.request_id)
            )

    def _proposal_review(self, context: ProposalContext, trust: str) -> ProposalReview:
        request = self._proposal_request
        if request is None:
            return unavailable_proposal_review(PROPOSAL_STALE_TEXT, trust_label=trust)
        rows = judge_proposals(
            self._proposal_suggestion,
            request,
            context,
            matrix_mapping=self.tab.workspace_state.get_matrix_config().to_mapping(),
            is_visible=self._variety_visible(),
        )
        review = proposal_review(rows, trust_label=trust, added=frozenset(self._proposal_added))
        return replace(
            review,
            cards=proposal_changes(review, context, is_visible=self._variety_visible()),
        )

    def _proposal_completed(self, outcome: AssistOutcome) -> None:
        context, request, dialog = self._proposal, self._proposal_request, self.dialog
        if (
            self._closed
            or self.owner is None
            or self.owner.closed
            or context is None
            or request is None
            or dialog is None
            or self._active_id != outcome.request_id
            or request.request_id != outcome.request_id
        ):
            return
        self._active_id = None
        self._offer_retry(outcome)
        trust = result_provider_label(outcome) or self._trust_label()
        if trust:
            dialog.set_trust_label(trust)
        if self._review_cancelled:
            self._drop_variety()
            dialog.show_proposal(
                unavailable_proposal_review(
                    "Request cancelled. Nothing was added.", trust_label=trust
                )
            )
            self.refresh()
            return
        suggestion = checked_suggestion(outcome, request) if outcome.ok else None
        if suggestion is None:
            self._drop_variety()
            code = outcome.code if not outcome.ok else OutcomeCode.MALFORMED
            text = provider_outcome_text(outcome) if code is outcome.code else OUTCOME_TEXT[code]
            dialog.show_proposal(unavailable_proposal_review(text, trust_label=trust))
            dialog.set_runtime_detail(runtime_detail_text(outcome.runtime_detail))
            self.refresh()
            return
        if self._current_proposal(context.offsets) != context:
            # The pack, matrix or sentence changed while the model ran: never offer proposals judged against another state.
            self._drop_variety()
            dialog.clear_sensitive()
            self.refresh()
            return
        self._proposal_suggestion = suggestion
        review = self._proposal_review(context, trust)
        dialog.show_proposal(review)
        if any(row.offered for row in review.rows):
            self._offer(request)
        dialog.set_runtime_detail(runtime_detail_text(outcome.runtime_detail))
        self.refresh()

    def _roll_back_proposal(self, sentence: str) -> None:
        self.tab.restore_inserted_text(sentence)
        self.tab.matrix_tab_panel.remove_last_slot()

    def add_slot_proposal(self, row_index: int) -> bool:
        """Add one offered proposal: the slot and its single marker, all-or-nothing, after a full stale check. Returns
        whether it was added."""

        context, suggestion, dialog = self._proposal, self._proposal_suggestion, self.dialog
        if (
            context is None
            or suggestion is None
            or dialog is None
            or self._active_id is not None
            or row_index in self._proposal_added
        ):
            return False
        current = self._current_proposal(context.offsets)
        if current is None or current != context:
            self._leave("expired")
            self._drop_variety()
            dialog.clear_sensitive()
            dialog.status(PROPOSAL_STALE_TEXT)
            return False
        trust = self._variety_trust()
        review = self._proposal_review(current, trust)
        row = next((r for r in review.rows if r.index == row_index), None)
        if row is None or not row.offered:
            dialog.show_proposal(review)
            if row is not None:
                dialog.status(f"That proposal cannot be added. {proposal_detail_text(row)}")
            return False
        offset = context.offsets[row.point]
        inserted = marker_insertion(context.sentence, offset, row.slot_name)
        expected = context.with_proposal_added(row.point, row.slot_name, row.values)
        if not self.tab.matrix_tab_panel.append_slot(row.slot_name, list(row.values)):
            dialog.status(
                "The Matrix tab has an unfinished edit. Finish it, then add the proposal again."
            )
            return False
        placed = False
        try:
            placed = bool(self.tab.insert_slot_marker(offset, inserted))
        except Exception:  # noqa: BLE001 - fall through to the rollback below
            placed = False
        after = self._current_proposal(expected.offsets)
        if not placed or after is None or after != expected:
            # All or nothing: take back whatever was done, then check the original state is restored.
            self._roll_back_proposal(context.sentence)
            restored = self._current_proposal(context.offsets) == context
            self._leave("expired")
            self._drop_variety()
            dialog.clear_sensitive()
            dialog.status(
                "The pack did not change as expected, so the addition was taken back. Request again."
                if restored
                else "The pack did not change as expected. Check the Matrix tab and the prompt, then request again."
            )
            return False
        self._proposal = after
        self._proposal_added.add(row_index)
        self._journal.push(
            ApplyRecord(
                "new_slot",
                f"slot {row.slot_name}",
                after.pack_identity,
                after.slot_index,
                lambda: self._undo_proposal(context, after, row_index),
                self._applied(self._proposal_request),
            )
        )
        dialog.show_proposal(self._proposal_review(after, trust))
        dialog.status(
            f"Added slot {row.slot_name} and its marker. The pack is modified and unsaved; save it through the ordinary "
            "workflow."
        )
        self._sync_undo()
        return True

    def _undo_proposal(
        self, before: ProposalContext, after: ProposalContext, row_index: int
    ) -> str:
        """Take back one added slot and its marker if, and only if, the workspace still equals what that apply produced."""

        if self._current_proposal(after.offsets) != after:
            return UNDO_CHANGED_TEXT
        self._roll_back_proposal(before.sentence)
        if self._current_proposal(before.offsets) != before:
            return UNDO_UNEXPECTED_TEXT
        if self._proposal == after:
            self._proposal = before
            self._proposal_added.discard(row_index)
            if self.dialog is not None and self._proposal_suggestion is not None:
                self.dialog.show_proposal(self._proposal_review(before, self._variety_trust()))
        return ""

    # -- phrase to slot (AI-230g) -------------------------------------------------------------------------------------------

    def _watch_selection(self) -> None:
        """Remember the operator's last selection in the positive editor while this window is open (the selection can be
        cleared when focus moves, so the last non-empty one is kept and always re-checked against the sentence)."""

        editor = getattr(self.tab, "editor", None)
        if editor is None or self._selection_bound:
            return
        editor.bind("<<Selection>>", self._selection_changed, add="+")
        self._selection_bound = True

    def _selection_changed(self, _event: Any = None) -> None:
        if self._closed or self.dialog is None:
            return
        span = self._read_selection()
        if span is not None:
            self._selection = span
        self._sync_phrase_text()

    def _read_selection(self) -> PhraseSpan | None:
        """The editor's current selection as a trimmed span of its text, or ``None``."""

        try:
            editor = self.tab.editor
            ranges = editor.tag_ranges("sel")
            if len(ranges) != 2:
                return None
            text = editor.get("1.0", "end-1c")
            return trim_selection(
                text, len(editor.get("1.0", ranges[0])), len(editor.get("1.0", ranges[1]))
            )
        except Exception:  # noqa: BLE001 - an unreadable selection is no selection
            return None

    def _selected_span(self, sentence: str) -> PhraseSpan | None:
        """The live selection, else the remembered one, if it still names exactly those characters of ``sentence``."""

        for span in (self._read_selection(), self._selection):
            if span is not None and sentence[span.start : span.end] == span.text:
                return span
        return None

    def _sync_phrase_text(self) -> None:
        dialog = self.dialog
        if dialog is None:
            return
        try:
            current = self.tab.editor.get("1.0", "end-1c")
            span = self._selected_span(current)
            if span is None:
                dialog.set_phrase_text(NO_PHRASE_TEXT)
            elif self._variety_visible()(span.text):
                dialog.set_phrase_text(f"{SELECTION_PREFIX}{span.text}")
            else:
                dialog.set_phrase_text(f"{SELECTION_PREFIX}{HIDDEN_TEXT}")
        except Exception:  # noqa: BLE001 - fixed copy only
            dialog.set_phrase_text(NO_PHRASE_TEXT)

    def _phrase_availability_problem(self) -> str:
        try:
            context = self._capture_proposal()
            if not context.sentence.strip():
                return "Enter an authored positive prompt first."
            resolver = ContentVisibilityResolver(self._mode())
            if not resolver.is_visible(self.tab._current_slot_visibility_subject()):
                return "This authored content is hidden by the current visibility mode."
            return ""
        except ContextUnavailable as exc:
            return str(exc)
        except Exception:  # noqa: BLE001 - fixed copy only
            return PHRASE_UNREADABLE_TEXT

    def suggest_phrase(self, goal: str) -> None:
        """Ask for a slot built around the phrase selected in the positive prompt. The goal is optional."""

        dialog = self.dialog
        if dialog is None or self._active_id is not None or self.owner is None:
            return
        code, explanation = self.owner.availability()
        if code is not None:
            dialog.show_phrase(
                unavailable_phrase_review(explanation, trust_label=self._trust_label())
            )
            return
        text = goal.strip()
        try:
            problem = self._phrase_availability_problem()
            if problem:
                raise ContextUnavailable(problem)
            context = self._capture_proposal()
            span = self._selected_span(context.sentence)
            problem = phrase_blocker(context.sentence, context.slots, span)
            if problem or span is None:
                raise ContextUnavailable(problem or NO_PHRASE_TEXT)
            resolver = ContentVisibilityResolver(self._mode())
            subject = {
                **self.tab._current_slot_visibility_subject(),
                "positive_prompt": "\n".join([text, context.sentence]),
            }
            if not resolver.is_visible(subject):
                raise ContextUnavailable(
                    "This authored content is hidden by the current visibility mode."
                )
            request = build_phrase_request(
                uuid4().hex,
                text,
                context.sentence,
                span,
                context.slots,
                content_class="sensitive"
                if resolver.classify_item(subject).rating == "nsfw"
                else "standard",
            )
        except ContextUnavailable as exc:
            dialog.show_phrase(unavailable_phrase_review(str(exc)))
            return
        except ValueError:
            dialog.show_phrase(
                unavailable_phrase_review("The goal or the prompt do not meet the request limits.")
            )
            return
        except Exception:  # noqa: BLE001 - no raw context in UI errors
            dialog.show_phrase(unavailable_phrase_review(PHRASE_UNREADABLE_TEXT))
            return
        self._drop_variety()
        self._phrase, self._phrase_span, self._phrase_request = context, span, request
        self.snapshot = self.outcome = None
        self._review_cancelled = False
        self._active_id = request.request_id
        dialog.running_phrase()
        self.refresh()
        self._last_action = lambda: self.suggest_phrase(goal)
        result = self._send(request, self.owner.submit, self._phrase_completed)
        if not result.accepted:
            self._phrase_completed(
                result.outcome or AssistOutcome(OutcomeCode.UNAVAILABLE, request.request_id)
            )

    def _phrase_review(self, context: ProposalContext, trust: str) -> PhraseReview:
        span, suggestion = self._phrase_span, self._phrase_suggestion
        if self._phrase_request is None or span is None or suggestion is None:
            return unavailable_phrase_review(PHRASE_STALE_TEXT, trust_label=trust)
        rows = judge_phrase_slots(
            suggestion,
            context,
            span,
            matrix_mapping=self.tab.workspace_state.get_matrix_config().to_mapping(),
            is_visible=self._variety_visible(),
            phrase_taken=bool(self._phrase_added),
        )
        review = phrase_review(rows, trust_label=trust, added=frozenset(self._phrase_added))
        return replace(
            review,
            cards=phrase_changes(review, context, span, is_visible=self._variety_visible()),
        )

    def _phrase_completed(self, outcome: AssistOutcome) -> None:
        context, request, dialog = self._phrase, self._phrase_request, self.dialog
        if (
            self._closed
            or self.owner is None
            or self.owner.closed
            or context is None
            or request is None
            or dialog is None
            or self._active_id != outcome.request_id
            or request.request_id != outcome.request_id
        ):
            return
        self._active_id = None
        self._offer_retry(outcome)
        trust = result_provider_label(outcome) or self._trust_label()
        if trust:
            dialog.set_trust_label(trust)
        if self._review_cancelled:
            self._drop_variety()
            dialog.show_phrase(
                unavailable_phrase_review(
                    "Request cancelled. Nothing was changed.", trust_label=trust
                )
            )
            self.refresh()
            return
        suggestion = checked_suggestion(outcome, request) if outcome.ok else None
        if suggestion is None:
            self._drop_variety()
            code = outcome.code if not outcome.ok else OutcomeCode.MALFORMED
            text = provider_outcome_text(outcome) if code is outcome.code else OUTCOME_TEXT[code]
            dialog.show_phrase(unavailable_phrase_review(text, trust_label=trust))
            dialog.set_runtime_detail(runtime_detail_text(outcome.runtime_detail))
            self.refresh()
            return
        if self._current_proposal(()) != context:
            # The pack, matrix or sentence changed while the model ran: never offer proposals judged against another state.
            self._drop_variety()
            dialog.clear_sensitive()
            self.refresh()
            return
        self._phrase_suggestion = suggestion
        review = self._phrase_review(context, trust)
        dialog.show_phrase(review)
        if any(row.offered for row in review.rows):
            self._offer(request)
        dialog.set_runtime_detail(runtime_detail_text(outcome.runtime_detail))
        self.refresh()

    def _roll_back_phrase(self, span: PhraseSpan, slot_name: str) -> None:
        marker = marker_text(slot_name)
        self.tab.replace_text_span(span.start, span.start + len(marker), marker, span.text)
        self.tab.matrix_tab_panel.remove_last_slot()

    def add_phrase_slot(self, row_index: int) -> bool:
        """Apply one offered proposal: the slot (your phrase first) and the marker in place of exactly the selected words,
        all-or-nothing, after a full stale check. Only one proposal can be applied for a selection. Returns whether it was."""

        context, span = self._phrase, self._phrase_span
        suggestion, dialog = self._phrase_suggestion, self.dialog
        if (
            context is None
            or span is None
            or suggestion is None
            or dialog is None
            or self._active_id is not None
            or self._phrase_added
        ):
            return False
        current = self._current_proposal(())
        if current is None or current != context:
            self._leave("expired")
            self._drop_variety()
            dialog.clear_sensitive()
            dialog.status(PHRASE_STALE_TEXT)
            return False
        trust = self._variety_trust()
        review = self._phrase_review(current, trust)
        row = next((r for r in review.rows if r.index == row_index), None)
        if row is None or not row.offered:
            dialog.show_phrase(review)
            if row is not None:
                dialog.status(f"That proposal cannot be applied. {phrase_detail_text(row)}")
            return False
        expected = with_phrase_applied(context, span, row.slot_name, row.values)
        if not self.tab.matrix_tab_panel.append_slot(row.slot_name, list(row.values)):
            dialog.status(
                "The Matrix tab has an unfinished edit. Finish it, then apply the proposal again."
            )
            return False
        replaced = False
        try:
            replaced = bool(
                self.tab.replace_text_span(
                    span.start, span.end, span.text, marker_text(row.slot_name)
                )
            )
        except Exception:  # noqa: BLE001 - fall through to the rollback below
            replaced = False
        after = self._current_proposal(())
        if not replaced or after is None or after != expected:
            # All or nothing: take back whatever was done, then check the original state is restored.
            if replaced:
                self._roll_back_phrase(span, row.slot_name)
            else:
                self.tab.matrix_tab_panel.remove_last_slot()
            restored = self._current_proposal(()) == context
            self._leave("expired")
            self._drop_variety()
            dialog.clear_sensitive()
            dialog.status(
                "The pack did not change as expected, so the change was taken back. Request again."
                if restored
                else "The pack did not change as expected. Check the Matrix tab and the prompt, then request again."
            )
            return False
        self._phrase = after
        self._phrase_added.add(row_index)
        name = row.slot_name
        self._journal.push(
            ApplyRecord(
                "phrase_slot",
                f"slot {name}",
                after.pack_identity,
                after.slot_index,
                lambda: self._undo_phrase(context, after, span, name, row_index),
                self._applied(self._phrase_request),
            )
        )
        dialog.show_phrase(self._phrase_review(after, trust))
        dialog.status(
            f"Added slot {name} and replaced the selected words with its marker. The pack is modified and unsaved; save it "
            "through the ordinary workflow."
        )
        self._sync_undo()
        return True

    def _undo_phrase(
        self,
        before: ProposalContext,
        after: ProposalContext,
        span: PhraseSpan,
        slot_name: str,
        row_index: int,
    ) -> str:
        """Take back one applied phrase slot if, and only if, the workspace still equals what that apply produced."""

        if self._current_proposal(()) != after:
            return UNDO_CHANGED_TEXT
        marker = marker_text(slot_name)
        if not self.tab.replace_text_span(span.start, span.start + len(marker), marker, span.text):
            return UNDO_UNEXPECTED_TEXT
        self.tab.matrix_tab_panel.remove_last_slot()
        if self._current_proposal(()) != before:
            return UNDO_UNEXPECTED_TEXT
        if self._phrase == after:
            self._phrase = before
            self._phrase_added.discard(row_index)
            if self.dialog is not None and self._phrase_suggestion is not None:
                self.dialog.show_phrase(self._phrase_review(before, self._variety_trust()))
        return ""

    def _current(self, snapshot: SuggestionSnapshot) -> bool:
        try:
            return self._context(snapshot.request.kind, snapshot.request.request_id) == snapshot
        except Exception:  # noqa: BLE001 - source read failure invalidates acceptance
            return False

    def _completed(self, outcome: AssistOutcome) -> None:
        # Called only by the application's queued GUI delivery, or synchronously for an immediate admission refusal.
        snapshot, dialog = self.snapshot, self.dialog
        if (
            self._closed
            or self.owner.closed
            or snapshot is None
            or dialog is None
            or self._active_id != outcome.request_id
            or snapshot.request.request_id != outcome.request_id
        ):
            return
        self._active_id = None
        self._offer_retry(outcome)
        if self._review_cancelled:
            self.outcome = None
            dialog.show_review(
                SuggestionReview(
                    "Request cancelled for review. Authored work is unchanged.",
                    KIND_LABELS[snapshot.request.kind],
                )
            )
            self.refresh()
            return
        if not self._current(snapshot):
            self.outcome = None
            self._leave("expired")
            dialog.clear_sensitive()
            self.refresh()
            return
        self.outcome = outcome
        dialog.set_trust_label(result_provider_label(outcome) or self._trust_label())
        review = outcome_review(outcome, snapshot.request.kind)
        if outcome.code is OutcomeCode.SUGGESTION:
            suggestion = checked_suggestion(outcome, snapshot.request)
            if suggestion is None:
                self.outcome = None
                review = SuggestionReview(OUTCOME_TEXT[OutcomeCode.MALFORMED], review.kind)
            else:
                try:
                    review = self._review(snapshot, suggestion)
                except Exception:  # noqa: BLE001 - compatibility failures never expose authored material
                    self.outcome = None
                    review = SuggestionReview(OUTCOME_TEXT[OutcomeCode.UNAVAILABLE], review.kind)
        dialog.show_review(review)
        if review.can_accept:
            self._offer(snapshot.request)
        dialog.set_runtime_detail(runtime_detail_text(outcome.runtime_detail))
        self.refresh()

    def _review(self, snapshot: SuggestionSnapshot, suggestion: Any) -> SuggestionReview:
        kind = snapshot.request.kind
        if kind is not SuggestionKind.PROMPT_REWRITE:
            choices = dict(
                snapshot.targets if kind is SuggestionKind.TARGET_FIT_ADVICE else snapshot.workflows
            )
            choice = (
                suggestion.target
                if kind is SuggestionKind.TARGET_FIT_ADVICE
                else suggestion.workflow
            )
            if choice not in choices:
                return SuggestionReview(OUTCOME_TEXT[OutcomeCode.MALFORMED], KIND_LABELS[kind])
            # No validated Prompt-tab selector accepts workflow advice; acknowledging it must not mutate selectors.
            return SuggestionReview(
                "Advice only. Use the existing selector and its eligibility checks to change a choice.",
                KIND_LABELS[kind],
                original=self.tab._prompt_target.label,
                proposed=f"{choice}: {choices[choice]}",
                changes=suggestion.changes,
            )
        subject = {
            "positive_prompt": suggestion.positive_text,
            "negative_prompt": suggestion.negative_text,
        }
        if not ContentVisibilityResolver(self._mode()).is_visible(subject):
            return SuggestionReview(
                "The suggestion is hidden by the current visibility mode.", KIND_LABELS[kind]
            )
        state = self.tab._snapshot_prompt_state()
        source = replace(
            self.tab._adaptation_input(state),
            positive_text=suggestion.positive_text,
            negative_text=suggestion.negative_text,
        )
        plan = adapt_prompt_for_target(
            self.tab._model_projection.policy, source, lora_resolver=self.tab._target_resolver()
        )
        compatibility = build_adaptation_preview(
            plan, source, target_label=self.tab._prompt_target.label
        )
        return SuggestionReview(
            OUTCOME_TEXT[OutcomeCode.SUGGESTION],
            KIND_LABELS[kind],
            original=f"Positive:\n{snapshot.request.positive_text}\n\nNegative:\n{snapshot.request.negative_text}",
            proposed=f"Positive:\n{suggestion.positive_text}\n\nNegative:\n{suggestion.negative_text}",
            changes=suggestion.changes,
            compatibility=compatibility,
            can_accept=plan.adaptable,
        )

    def accept(self) -> None:
        snapshot, outcome, dialog = self.snapshot, self.outcome, self.dialog
        if (
            self._accepted
            or snapshot is None
            or outcome is None
            or dialog is None
            or self._active_id is not None
        ):
            return
        if not self._current(snapshot):
            self.outcome = None
            self._leave("expired")
            dialog.clear_sensitive()
            return
        suggestion = checked_suggestion(outcome, snapshot.request)
        if suggestion is None or snapshot.request.kind is not SuggestionKind.PROMPT_REWRITE:
            return
        # Recompute compatibility/visibility at the point of mutation; never apply a repaired or stale response.
        try:
            permitted = self._review(snapshot, suggestion).can_accept
        except Exception:  # noqa: BLE001 - fail closed before any authoring mutation
            permitted = False
        if not permitted:
            self._leave("expired")
            dialog.clear_sensitive()
            return
        self._accepted = True
        state = self.tab.workspace_state
        index = state.get_current_slot_index()
        slot = state.get_current_slot()
        before = (slot.text or "", slot.negative or "")
        after = (suggestion.positive_text or "", suggestion.negative_text or "")
        pack_identity = id(state.current_pack)
        self._write_rewrite(index, *after)
        self._journal.push(
            ApplyRecord(
                "rewrite",
                "rewrite",
                pack_identity,
                index,
                lambda: self._undo_rewrite(pack_identity, index, before, after),
                self._applied(snapshot.request),
            )
        )
        dialog.clear_sensitive()
        dialog.status(
            "Rewrite accepted into the editing buffer. Save and Preview through the ordinary workflow."
        )
        self.snapshot = self.outcome = None
        self._sync_undo()

    def _write_rewrite(self, index: int, positive: str, negative: str) -> None:
        """Write both authored texts of slot ``index`` through the workspace setters and the editor's refreshes."""

        state = self.tab.workspace_state
        state.set_slot_text(index, positive)
        state.set_slot_negative(index, negative)
        self.tab._mark_pack_modified()
        self.tab._refresh_editor()
        self.tab._refresh_template_preview()
        self.tab._refresh_metadata(scan_style=False)
        if self.tab.app_state is not None:
            self.tab.app_state.invalidate_preview()

    def _undo_rewrite(
        self, pack_identity: int, index: int, before: tuple[str, str], after: tuple[str, str]
    ) -> str:
        """Restore the two texts a rewrite replaced, if the slot, the editor and the pack are still exactly as it left them."""

        state = self.tab.workspace_state
        slot = state.get_current_slot()
        if (
            state.current_pack is None
            or id(state.current_pack) != pack_identity
            or state.get_current_slot_index() != index
            or slot is None
            or (slot.text or "", slot.negative or "") != after
            or (
                self.tab.editor.get("1.0", "end-1c"),
                self.tab.negative_editor.get("1.0", "end-1c"),
            )
            != after
        ):
            return UNDO_CHANGED_TEXT
        self._write_rewrite(index, *before)
        return ""

    # -- Check tab (AI-230e): deterministic, no model; the only fix is removing exact duplicate values ----------------------

    def _pack_prompts(self) -> list[tuple[str, str]]:
        pack = self.tab.workspace_state.current_pack
        if pack is None:
            raise ContextUnavailable("Select a PromptPack first.")
        return [(str(slot.text), str(slot.negative)) for slot in pack.slots]

    def run_matrix_checks(self) -> None:
        """Run the deterministic checks against the pack as it is now and show the findings."""

        dialog = self.dialog
        if dialog is None or self._closed:
            return
        try:
            context = self._capture_matrix()
            prompts = self._pack_prompts()
        except ContextUnavailable as exc:
            self._check_context, self._check_findings = None, ()
            dialog.show_checks((), str(exc))
            return
        except Exception:  # noqa: BLE001 - fixed copy only
            self._check_context, self._check_findings = None, ()
            dialog.show_checks((), "The matrix and prompts could not be read safely.")
            return
        visible = self._variety_visible()
        findings = run_checks(context.slots, prompts, is_visible=visible)
        self._check_context, self._check_findings = context, findings
        dialog.show_checks(finding_cards(findings, is_visible=visible), check_summary(findings))

    def apply_check_fixes(self, keys: Sequence[str]) -> int:
        """Apply the named fixable findings in order, each after a full stale check. Returns how many were applied."""

        dialog = self.dialog
        if dialog is None or self._active_id is not None:
            return 0
        applied = 0
        for key in keys:
            finding = next((f for f in self._check_findings if f.key == key), None)
            if finding is None or finding.fix != "dedupe" or not self._apply_dedupe(finding):
                break
            applied += 1
        if applied:
            self.run_matrix_checks()
            dialog.status(
                f"Removed duplicate values in {applied} slot(s). The pack is modified and unsaved; save it through the "
                "ordinary workflow."
            )
            self._sync_undo()
        return applied

    def _apply_dedupe(self, finding: Finding) -> bool:
        dialog, context = self.dialog, self._check_context
        if dialog is None or context is None:
            return False
        current = self._current_variety()
        index = finding.slot_index
        if (
            current is None
            or current != context
            or not 0 <= index < len(current.slots)
            or not current.slots[index].editable
            or [str(v) for v in current.slots[index].values] != list(finding.before)
        ):
            dialog.status(
                "The matrix changed since the checks ran, so nothing was changed. The findings were refreshed."
            )
            self.run_matrix_checks()
            return False
        expected = with_slot_values(current, index, finding.after)
        panel = self.tab.matrix_tab_panel
        if not panel.replace_slot_values(index, list(finding.before), list(finding.after)):
            dialog.status(
                "The Matrix tab has an unfinished edit in that slot. Finish it, then apply again."
            )
            return False
        after = self._current_variety()
        if after != expected:
            panel.replace_slot_values(index, list(finding.after), list(finding.before))
            dialog.status(
                "The matrix did not change as expected, so the change was taken back. Check the Matrix tab."
            )
            self.run_matrix_checks()
            return False
        self._check_context = after
        slot_index = self.tab.workspace_state.get_current_slot_index()
        name = current.slots[index].name
        self._journal.push(
            ApplyRecord(
                "remove_duplicate",
                f"duplicates in {name}",
                after.pack_identity,
                slot_index,
                lambda: self._undo_dedupe(current, after, index),
            )
        )
        return True

    def _undo_dedupe(self, before: VarietyContext, after: VarietyContext, index: int) -> str:
        if self._current_variety() != after:
            return UNDO_CHANGED_TEXT
        if not self.tab.matrix_tab_panel.replace_slot_values(
            index, list(after.slots[index].values), list(before.slots[index].values)
        ):
            return UNDO_UNFINISHED_TEXT
        if self._current_variety() != before:
            return UNDO_UNEXPECTED_TEXT
        self._check_context = before
        self.run_matrix_checks()
        return ""

    # -- apply journal and Undo (AI-230) --------------------------------------------------------------------------------------

    def _sync_undo(self) -> None:
        """Keep the dialog's Undo control in step with the journal; a record for another pack or slot is dropped."""

        record = self._journal.last
        state = self.tab.workspace_state
        if record is not None and (
            state.current_pack is None
            or id(state.current_pack) != record.pack_identity
            or state.get_current_slot_index() != record.slot_index
        ):
            self._journal.clear()
            record = None
        if self.dialog is not None:
            self.dialog.set_undo(record.label if record is not None else "", len(self._journal))

    def undo_last(self) -> bool:
        """Take back the most recent applied change, if the workspace still equals the state it produced."""

        dialog = self.dialog
        if dialog is None or self._active_id is not None:
            return False
        self._sync_undo()
        record = self._journal.last
        if record is None:
            dialog.status(UNDO_NOTHING_TEXT)
            return False
        try:
            problem = record.undo()
        except Exception:  # noqa: BLE001 - never leave a half-undone state unreported
            problem = UNDO_UNEXPECTED_TEXT
        if problem:
            if problem == UNDO_CHANGED_TEXT:
                self._journal.clear()
            dialog.status(problem)
            self._sync_undo()
            return False
        self._journal.pop()
        if record.source:
            self._note(record.source, _JOURNAL_KINDS[record.kind].value, "undone")
        dialog.status(
            f"Undone: {record.label}. The pack is modified and unsaved; save it through the ordinary workflow."
        )
        self._sync_undo()
        return True

    def apply_changes(self, keys: Sequence[str]) -> int:
        """Apply the cards named by ``keys`` in order, each through its own stale-checked path. Stops at the first card that
        cannot be applied. Returns how many were applied."""

        dialog = self.dialog
        if dialog is None or self._active_id is not None:
            return 0
        applied = 0
        for key in keys:
            kind, _, number = key.partition(":")
            if not number.isdigit():
                break
            if kind == "variety":
                done = self.add_variety_value(int(number))
            elif kind == "slot":
                done = self.add_slot_proposal(int(number))
            elif kind == "phrase":
                done = self.add_phrase_slot(int(number))
            else:
                done = False
            if not done:
                break
            applied += 1
        if len(keys) > 1:
            tail = (
                " Stopped at the first change that could not be applied."
                if applied < len(keys)
                else ""
            )
            dialog.status(
                f"Applied {applied} of {len(keys)}. The pack is modified and unsaved; save it through the "
                f"ordinary workflow.{tail}"
            )
        return applied

    def cancel(self) -> None:
        if self._active_id is not None and self.owner is not None:
            self._review_cancelled = True
            self.owner.cancel(self._active_id)
            if self.dialog is not None:
                self.dialog.status_var.set("Cancelling AI request…")

    def visibility_changed(self) -> None:
        # Close and scrub synchronously even when the Prompt tab is unmapped; no hidden Tk text remains accessible.
        dialog = self.dialog
        if dialog is not None:
            dialog.close()
        self.refresh()

    def close(self) -> None:
        self.cancel()
        self.dialog = None
        self._journal.clear()
        self._selection = None
        self._check_context, self._check_findings = None, ()
        self.snapshot = self.outcome = None
        self._plan = self._plan_request = None
        self._drop_variety()
        self._active_id = None
        self._last_action = self._last_request = self._retry_model = None

    def destroy(self) -> None:
        if self.preview_dialog is not None and self.preview_dialog.winfo_exists():
            self.preview_dialog.destroy()
        if self.dialog is not None:
            self.dialog.close()
        self._closed = True
        self._journal.clear()
        if self._poll_id is not None:
            self.tab.after_cancel(self._poll_id)
            self._poll_id = None
        self.snapshot = self.outcome = None
        self._plan = self._plan_request = None
        self._drop_variety()
