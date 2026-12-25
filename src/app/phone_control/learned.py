"""LEARN-LOOP LOOP-3: Learning's proposals on the phone - the ``learned`` control and section (design 6.2 and 6.3).

The phone side of what ``src/gui/views/learning_loop_panes.py`` does on the desktop, over the same
``LearningLoop``: nothing here derives evidence, ranks a card or writes a profile of its own.

* ``learned`` (target ``{proposal}``) with ``act`` ``accept``, ``not_now``, ``never`` or ``undo``. It queues no job.
  A card is named with its ``revision``; one whose claim or favourite has changed is refused and says why. Accept,
  Never and Undo are shown as the PC's summary and confirmed; Not now and Noted are one tap (the ``queue`` step).
  Every write is applied once per receipt id (the decision row carries it).
* **Test it** is not a second test path: the phone sends P6's own ``learning_experiment`` with ``card``
  (``src/app/phone_control/learning.py``), which asks :func:`test_card` and :func:`noted_test` here. P6 prepares,
  the owner confirms, Learning admits; the queued test is then recorded as the card's accepted decision.

Observational evidence can only offer a test or a note (OD-L1); that is the digest's rule, and ``accept`` refuses a
favourite change from anything but controlled evidence.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.app.phone_control import assist_kept, learning, learning_open
from src.app.phone_control import learning_start as start
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.phone_control.sections_learned import (
    ACT_ACCEPT,
    ACT_NEVER,
    ACT_NOT_NOW,
    ACT_RESTORE,
    ACT_UNDO,
    MAX_CARDS,
    card_revision,
    learned_section,
    model_label,
    words,
)
from src.app.phone_control.sitting_marks import SittingMarks
from src.app.review_gateway_protocol import ControlRequest
from src.gui.controllers.learning_loop_loader import LearningLoop
from src.learning import experiment_abandon as abandon
from src.learning import phone_open as work
from src.learning import proposal_decisions as acts
from src.learning.job_memo import JobMemo
from src.learning.learning_digest import (
    KIND_FINISH_OR_CLOSE,
    KIND_MAKE_DEFAULT,
    KIND_PROMPT_NOTE,
    KIND_TEST_THIS,
    MAX_TEST_IMAGES,
    Proposal,
)
from src.learning.learning_journal import local_date
from src.learning.learning_paths import get_learning_experiments_root
from src.learning.probe_verdict import VerdictStore
from src.queue.job_stamps import read_job_stamps
from src.utils import review_gateway_flags as gateway_flags
from src.utils.checkpoint_identity import checkpoint_key, same_checkpoint
from src.utils.part_times import part

log = logging.getLogger(__name__)

CONTROL = "learned"
#: The gateway feature the section and the control need (an older gateway's schema would refuse them).
FEATURE = gateway_flags.LEARNING_LOOP
#: LEARN-PHONE-OPEN: the gateway feature the finish-or-close card's open-experiment block and its acts need.
OPEN_FEATURE = learning_open.FEATURE
#: How often the section is looked at; it is derived again only when its sources changed.
BUILD_EVERY = 60.0

GONE = "This card is no longer offered: the evidence changed or it was already answered. Nothing was changed."
CHANGED = "The evidence or the favourite changed since this card was shown. Nothing was changed; look at the new card."
NOT_UNDOABLE = "That change cannot be undone: it was already undone, or a later one replaced it."


def _job_memo(repository: Any) -> JobMemo:
    """One for each History repository, shared by the section's builds and the card actions."""

    memo = getattr(repository, "_learned_job_memo", None)
    if memo is None:
        memo = repository._learned_job_memo = JobMemo()
    return memo


def loop_for(context: ControlContext) -> LearningLoop:
    """The desktop's own loop over the running application, with the publication lists read on the GUI thread."""

    from src.app.phone_control.learning import on_ui

    app = context.app
    profiles = getattr(app, "generation_profiles", None) if app is not None else None
    tab = getattr(getattr(app, "main_window", None), "learning_tab", None)
    writer = getattr(tab, "learning_record_writer", None)
    records = getattr(writer, "records_path", None) or context.records_path
    database = getattr(context.repository, "path", None)
    if profiles is None or records is None or database is None:
        raise ActionRefused("control_unavailable")
    root = getattr(getattr(tab, "experiment_store", None), "root", None)
    controller = getattr(tab, "learning_controller", None)
    loop = LearningLoop(
        Path(records),
        Path(database),
        profiles=profiles.service,
        experiments_root=Path(root) if root else get_learning_experiments_root(create=False),
        snapshot_lookup=getattr(controller, "lookup_experiment_snapshot", None),
        catalogs=getattr(profiles, "catalogs", None),
        learning=controller,
        job_memo=_job_memo(context.repository),
    )
    on_ui(app, loop.capture)
    # LEARNED-3: a model-level test card is not offered while the PC has no proven start picture for its model.
    finder = getattr(app, "learned_starts", None)
    if finder is not None:
        loop.start_check = finder.starts_of
    return loop


def _refused(why: str, code: str = "choice_unavailable", **result: Any) -> ActionRefused:
    return ActionRefused(code, result={**result, "why": words(why, 300)})


def current_card(loop: LearningLoop, proposal_id: str, revision: str) -> Proposal:
    """The card as it is derived now, or a refusal saying why the shown one no longer stands."""

    found = next((p for p in loop.load().proposals if p.proposal_id == proposal_id), None)
    if found is None:
        raise _refused(GONE)
    if card_revision(found) != revision:
        raise _refused(CHANGED)
    return found


# -- Test it (P6's own control, naming a card) ------------------------------------------------------------------


def test_card(context: ControlContext, card: Any) -> tuple[LearningLoop, Proposal]:
    """The test card a ``learning_experiment`` names, checked before P6 freezes anything."""

    if not isinstance(card, Mapping) or set(card) != {"id", "revision"}:
        raise ActionRefused("setting_invalid")
    loop = loop_for(context)
    proposal = current_card(loop, str(card["id"]), str(card["revision"]))
    if proposal.kind != KIND_TEST_THIS:
        raise _refused("That card does not suggest a test.", "operation_unsupported")
    return loop, proposal


def check_test(proposal: Proposal, model: str, pictures: int) -> None:
    """A suggested test is on the card's model and at most ``MAX_TEST_IMAGES`` pictures (OD-3)."""

    if not same_checkpoint(model, proposal.model):
        raise _refused(
            f"That picture was not made with {model_label(proposal.model)}, the model this card is about.",
            "operation_unsupported",
        )
    if pictures > MAX_TEST_IMAGES:
        raise _refused(
            f"A suggested test is at most {MAX_TEST_IMAGES} pictures; this asks for {pictures}.",
            "setting_invalid",
        )


def noted_test(loop: LearningLoop, proposal: Proposal, compiled: CompiledAction) -> CompiledAction:
    """P6's compiled test, saying which card it is for and recording it once it is admitted."""

    experiment = str((compiled.result or {}).get("experiment") or "")

    def after(receipt_id: str, _job_ids: Sequence[str]) -> None:
        loop.record_test(proposal, experiment, receipt=receipt_id)
        HANDLER.written()

    return replace(
        compiled,
        lines=(f"For the Learned card: {words(proposal.title, 150)}", *compiled.lines),
        identity=(*compiled.identity, CONTROL, proposal.proposal_id, card_revision(proposal)),
        after_admit=after,
    )


# -- the control --------------------------------------------------------------------------------------------------


def _change_nothing(
    title: str,
    lines: Sequence[str],
    identity: Sequence[str],
    apply: Callable[[str], Mapping[str, Any]],
) -> CompiledAction:
    return CompiledAction(
        (),
        tuple(words(line, 200) for line in lines if line),
        (),
        (CONTROL, *identity),
        reprocess=False,
        kind="followup",
        title=title,
        apply=apply,
    )


class LearnedHandler(ControlHandler):
    """``loop`` gives the ``LearningLoop`` (the app's own unless a test names one)."""

    def __init__(self, loop: Callable[[ControlContext], LearningLoop] = loop_for) -> None:
        self._loop = loop
        #: Something was written: the section is derived again on the next sync cycle, so the phone sees it at once.
        self._written = False

    def written(self) -> None:
        self._written = True

    def done_before(self, context: ControlContext, receipt_id: str) -> Mapping[str, Any] | None:
        row = acts.recorded_by(self._loop(context).decisions(), receipt_id)
        if row is None or row.kind == KIND_TEST_THIS and row.decision == acts.ACCEPTED:
            return None
        act = {acts.ACCEPTED: ACT_ACCEPT, acts.UNDONE: ACT_UNDO, acts.RESTORED: ACT_RESTORE}.get(
            row.decision, row.decision
        )
        return {"act": act, "message": "Already done: it was recorded the first time."}

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if request.settings or request.recipe is not None or request.suggestion:
            raise ActionRefused("setting_unknown")
        act = request.params.get("act")
        proposal_id = str(request.target.get("proposal") or "")
        if act in learning_open.OPEN_ACTS:
            return self._open(context, request)
        loop = self._loop(context)
        try:
            if act == ACT_UNDO:
                return self._undo(context, loop, proposal_id, str(request.params.get("decision")))
            if act == ACT_RESTORE:
                return self._restore(context, loop)
            if act not in (ACT_ACCEPT, ACT_NOT_NOW, ACT_NEVER):
                raise ActionRefused("setting_invalid")
            proposal = current_card(loop, proposal_id, str(request.params.get("revision")))
        except ActionRefused:
            self.written()  # the phone's card is out of date: send what is true now
            raise
        return self._decide(context, loop, proposal, str(act))

    def _open(self, context: ControlContext, request: ControlRequest) -> CompiledAction:
        """LEARN-PHONE-OPEN: rate, close or reopen the open experiments of the finish-or-close card."""

        found = learning_open.plan(context, request, self.written)
        return _change_nothing(found.title, found.lines, found.identity, found.apply)

    def _apply(
        self,
        context: ControlContext,
        loop: LearningLoop,
        act: str,
        write: Callable[[str], str],
        *,
        favourite: bool,
    ) -> Callable[[str], Mapping[str, Any]]:
        def apply(receipt_id: str) -> Mapping[str, Any]:
            done = self.done_before(context, receipt_id)
            if done is not None:
                return done
            try:
                message = write(receipt_id)
            except acts.DecisionRefused as error:
                self.written()
                raise _refused(str(error), act=act) from error
            except acts.DecisionNotRecorded as error:
                self.written()
                raise _refused(str(error), "compile_failed", act=act) from error
            self.written()
            if favourite:
                _tell_desktop(context)
            return {"act": act, "message": words(message, 300)}

        return apply

    def _decide(
        self, context: ControlContext, loop: LearningLoop, proposal: Proposal, act: str
    ) -> CompiledAction:
        title = words(proposal.title, 120)
        identity = (act, proposal.proposal_id, card_revision(proposal))
        if act == ACT_ACCEPT:
            if proposal.kind not in (KIND_MAKE_DEFAULT, KIND_PROMPT_NOTE):
                raise _refused("This card cannot be accepted from here.", "operation_unsupported")
            default = proposal.kind == KIND_MAKE_DEFAULT

            def write(receipt_id: str) -> str:
                return loop.accept(proposal, channel=acts.CHANNEL_PHONE, receipt=receipt_id)

            lines = [
                title,
                proposal.changes,
                f"Because of {proposal.evidence} ({proposal.evidence_class} evidence).",
                "Undo is under What changed." if default else "",
                "Used when this model is picked in the Pipeline tab and in model batches with recipes on."
                if default
                else "",
                "A PromptPack's own settings still win; phone pack runs do not read it."
                if default
                else "",
            ]
            return _change_nothing(
                "Make it the default" if default else "Got it",
                lines,
                identity,
                self._apply(context, loop, act, write, favourite=default),
            )
        if act == ACT_NEVER and proposal.kind == KIND_FINISH_OR_CLOSE:
            raise _refused(acts.NEVER_FINISH, "operation_unsupported")
        decision = acts.NOT_NOW if act == ACT_NOT_NOW else acts.NEVER

        def dismiss(receipt_id: str) -> str:
            return loop.dismiss(proposal, decision, channel=acts.CHANNEL_PHONE, receipt=receipt_id)

        lines = [
            title,
            "Hides this card until its evidence changes. Restore, under the cards, shows it again."
            if act == ACT_NOT_NOW
            else "This card is not offered again for this model and factor, unless you Restore it.",
            "No setting changes.",
        ]
        return _change_nothing(
            "Not now" if act == ACT_NOT_NOW else "Never suggest this",
            lines,
            identity,
            self._apply(context, loop, act, dismiss, favourite=False),
        )

    def _restore(self, context: ControlContext, loop: LearningLoop) -> CompiledAction:
        """LEARNED-4: show every card Not now or Never put aside again."""

        def write(receipt_id: str) -> str:
            return loop.restore_hidden(channel=acts.CHANNEL_PHONE, receipt=receipt_id)

        return _change_nothing(
            "Show the hidden cards",
            ["Shows every card you put aside with Not now or Never again.", "No setting changes."],
            (ACT_RESTORE,),
            self._apply(context, loop, ACT_RESTORE, write, favourite=False),
        )

    def _undo(
        self, context: ControlContext, loop: LearningLoop, proposal_id: str, decision_id: str
    ) -> CompiledAction:
        accepted = acts.undoable(loop.decisions()).get(decision_id)
        if accepted is None or accepted.proposal_id != proposal_id:
            raise _refused(NOT_UNDOABLE)

        def write(receipt_id: str) -> str:
            return loop.undo(decision_id, channel=acts.CHANNEL_PHONE, receipt=receipt_id)

        previous = accepted.previous_favorite
        lines = [
            f"Puts back the favourite {accepted.model} had before the change of "
            f"{local_date(accepted.timestamp)}.",
            "It had no favourite before." if previous is None else "",
            "No profile is deleted.",
        ]
        return _change_nothing(
            "Undo the change",
            lines,
            (ACT_UNDO, decision_id, json.dumps(previous.to_dict() if previous else None)),
            self._apply(context, loop, ACT_UNDO, write, favourite=True),
        )

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        if context.app is None:
            return ()
        # One ``learned`` section for each gateway: with the open-experiment block for one that lists
        # ``learning_open``, else as LOOP-3 sent it.
        plain = LearnedSectionSource(context, self)
        opened = LearnedSectionSource(context, self, open_work=True)
        return (
            SectionSource(
                plain,
                BUILD_EVERY,
                due=lambda: self._written,
                feature=FEATURE,
                without=OPEN_FEATURE,
            ),
            SectionSource(opened, BUILD_EVERY, due=lambda: self._written, feature=OPEN_FEATURE),
        )


class LearnedSectionSource:
    """Builds the ``learned`` section, deriving the digest again only when a source of it changed."""

    def __init__(
        self, context: ControlContext, handler: LearnedHandler, *, open_work: bool = False
    ) -> None:
        self._context = context
        self._handler = handler
        #: LEARN-PHONE-OPEN: also publish the finish-or-close card's experiments and the closes to undo.
        self._open = open_work
        self._built: tuple[Any, Section | None] = (None, None)
        #: The evidence view, derived again only when a file or captured setting behind it changed (PC-LEARNED-SLOW).
        self._view: tuple[str | None, Any] = (None, None)
        self._sittings = SittingMarks()
        self._starts_mark: str | None = None
        self._starts_by_model: dict[str, list[Any] | None] = {}

    def _stamp(self, loop: LearningLoop, service: Any) -> str:
        """Everything the evidence view is derived from. A finished job is not in it: the view reads History only for
        jobs that are already rated, whose snapshots never change. Nor are the sittings: only the open block reads them."""

        favourites = service.store.favorites()
        profiles = getattr(service.store, "root", None)
        paths = [loop.records_path]
        root = loop.experiments_root
        if root is not None and root.is_dir():
            paths.extend(sorted(root.rglob("*.json")))
        paths.extend(sorted(VerdictStore().root.glob("*.json")))  # a probe's rating
        if profiles is not None and profiles.is_dir():
            paths.extend(sorted(profiles.rglob("*.json")))  # the profiles and the selected evidence
        found = []
        for path in paths:
            try:
                stat = path.stat()
            except OSError:
                continue
            found.append((str(path), stat.st_size, stat.st_mtime_ns))
        return json.dumps([found, repr(favourites), loop.captured_inputs()])

    def _section(self, loop: LearningLoop, view: Any) -> Section:
        decisions = loop.decisions()
        with part("starts"):
            starts = self._starts(view)
        if not self._open:
            return learned_section(view, decisions, starts=starts)
        try:
            found = learning_open.parts(self._context)
        except ActionRefused:
            return learned_section(view, decisions, starts=starts)
        with part("open_experiments"):
            survey = work.survey(found.store, loop.records_path, abandon.default_lookup())
        return learned_section(
            view,
            decisions,
            open_block=learning_open.card_block(survey, found),
            closed=learning_open.closed_block(survey),
            starts=starts,
        )

    def _history_mark(self) -> str:
        """Changes when History gets a newer finished job, so the proven start pictures are looked for again."""

        from src.queue.job_model import JobStatus

        repository = self._context.repository
        try:
            newest = read_job_stamps(repository, {JobStatus.COMPLETED}, 1) if repository else []
        except (sqlite3.Error, OSError, ValueError):  # no History: no start pictures are offered
            return ""
        return newest[0][0] if newest else ""

    def _starts(self, view: Any) -> dict[str, list[Any]] | None:
        """LEARNED-2: each test card's proven start pictures (``None``: this PC cannot look, the phone keeps what it
        did before). Found once per model until History has a newer finished job."""

        mark = self._history_mark()
        if self._context.repository is None:
            return None
        if self._starts_mark != mark:
            self._starts_mark, self._starts_by_model = mark, {}
        found: dict[str, list[Any]] = {}
        for proposal in view.proposals[:MAX_CARDS]:
            if proposal.kind != KIND_TEST_THIS:
                continue
            key = checkpoint_key(proposal.model)
            if key not in self._starts_by_model:
                self._starts_by_model[key] = start.find_starts(
                    self._context, proposal.model, card=proposal.proposal_id
                )
            looked = self._starts_by_model[key]
            if looked is None:
                return None
            found[proposal.proposal_id] = looked
        return found

    def __call__(self) -> tuple[Section, ...]:
        self._handler._written = False
        try:
            loop = self._handler._loop(self._context)
        except ActionRefused:
            return ()
        service = self._context.app.generation_profiles.service
        inputs = self._stamp(loop, service)
        folder = learning.rating_folder(self._context) if self._open else None
        stamp = (inputs, self._sittings.read(folder), self._history_mark())
        if self._built[0] != stamp or self._built[1] is None:
            if self._view[0] != inputs:
                view = loop.load(check_starts=False)
                assist_kept.hold(loop.records_path, view.findings)  # for What next?
                self._view = (inputs, view)
            # A newer finished job only changes which cards have a start picture, and the pictures.
            self._built = (stamp, self._section(loop, loop.without_start(self._view[1])))
        assert self._built[1] is not None
        return (self._built[1],)


def _tell_desktop(context: ControlContext) -> None:
    """The model picker shows a favourite the phone changed, as it does after the desktop's own Accept."""

    app = context.app
    changed = getattr(getattr(app, "generation_profiles", None), "notify_changed", None)
    if not callable(changed):
        return
    dispatch = getattr(app, "_ui_dispatch", None)
    try:
        if callable(dispatch):
            dispatch(changed)
        else:
            changed()
    except Exception as error:  # noqa: BLE001 - the change is made; only the open picker is out of date
        log.debug("The model picker was not told of a phone change (%s)", type(error).__name__)


HANDLER = LearnedHandler()

__all__ = [
    "BUILD_EVERY",
    "CONTROL",
    "FEATURE",
    "HANDLER",
    "LearnedHandler",
    "LearnedSectionSource",
    "check_test",
    "current_card",
    "loop_for",
    "noted_test",
    "test_card",
]
