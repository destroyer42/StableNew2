"""LEARN-LOOP LOOP-2: the sources behind the Suggestions and What changed panes, and the owner's acts on them.

Beside ``keep_rates_loader``. Tk-free. ``load``, ``accept``, ``dismiss`` and ``undo`` block and belong on a worker;
``capture`` reads the Pipeline tab's resource lists and the Learning baseline and belongs on the GUI thread. Loading
writes nothing; the acts write only what ``src/learning/proposal_decisions.py`` says.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any

from src.assets.checkpoint_structure import checkpoint_variant_from_metadata
from src.assets.registry import AssetKind, AssetRegistry
from src.generation_profiles.evidence_catalog import load_operator_catalog
from src.generation_profiles.service import GenerationProfileService
from src.gui.controllers.clip_pairs_loader import load_clip_pair_report
from src.learning import decision_rates as rates
from src.learning import proposal_decisions as acts
from src.learning.baseline_authoring import without_hash
from src.learning.clip_pair_tables import ClipPairReport
from src.learning.decision_rates import JobFacts
from src.learning.evidence_intelligence import IntelligenceSources, assess, load_sources
from src.learning.experiment_store import LearningExperimentStore
from src.learning.intelligence_contracts import NextActionSet
from src.learning.intelligence_sources import read_rating_log
from src.learning.job_memo import JobMemo
from src.learning.learning_digest import (
    KIND_TEST_THIS,
    Digest,
    DigestFinding,
    Proposal,
    load_digest,
)
from src.learning.learning_journal import JobRecipe, JournalEntry, load_journal
from src.learning.learning_record import LearningRecordWriter
from src.learning.phone_experiment import planning_context
from src.learning.profile_publication import ProfilePublicationService
from src.queue.job_repository import JobRepository
from src.utils.checkpoint_identity import same_checkpoint
from src.utils.experiment_snapshot_ref import SnapshotLookup
from src.utils.part_times import part

logger = logging.getLogger(__name__)


def _checkpoint_variants() -> Mapping[str, str]:
    """Checkpoint hash to the variant (turbo) its own metadata declares, from the saved registry. Never hashes."""

    records = AssetRegistry().cached_snapshot().records_for(AssetKind.CHECKPOINT)
    return {
        record.sha256: variant
        for record in records
        if (variant := checkpoint_variant_from_metadata(record.embedded_metadata))
    }


def _listed_name(model_name: str, resources: Mapping[str, Sequence[Any]]) -> str:
    """The model list's own name for a card's model, which the keep rates give without its extension; the planner
    finds a model only by that name. Unlisted or ambiguous names stay as they are and get no suggested test."""

    listed = {
        without_hash(entry)
        for entry in resources.get("models") or ()
        if same_checkpoint(entry, model_name)
    }
    return listed.pop() if len(listed) == 1 else model_name


@dataclass(frozen=True)
class LoopView:
    #: The proposals the owner has not put aside, ranked.
    proposals: tuple[Proposal, ...] = ()
    hidden: int = 0
    journal: tuple[JournalEntry, ...] = ()
    problems: tuple[str, ...] = ()
    #: Every finding of the digest this view was built from (What next? on the phone reads them).
    findings: tuple[DigestFinding, ...] = ()
    #: LEARNED-4: test cards left out because their queued test is not closed yet (it is rated under To rate).
    testing: int = 0
    #: LEARNED-3: model-level test cards left out because the PC has no proven start picture for the model.
    no_start: int = 0


class LearningLoop:
    def __init__(
        self,
        records_path: Path,
        repository_path: Path | None,
        *,
        profiles: GenerationProfileService,
        experiments_root: Path | None = None,
        snapshot_lookup: SnapshotLookup | None = None,
        catalogs: Callable[[], Mapping[str, Any]] | None = None,
        app_root: Path | None = None,
        learning: Any = None,
        job_memo: JobMemo | None = None,
    ) -> None:
        #: PC-LEARNED-SLOW-LEFT: what earlier loads derived from the rated jobs' snapshots (``None``: read them all).
        self._memo = job_memo
        self._records = Path(records_path)
        self._repository = repository_path
        self._profiles = profiles
        self._experiments_root = experiments_root
        self._snapshot_lookup = snapshot_lookup
        self._catalogs = catalogs
        #: LEARN-PAIR P1c: with the app's folder the digest also lists clip-pair findings (read-only).
        self._app_root = app_root
        self._captured: Mapping[str, Any] = {}
        #: The Learning controller: its baseline and resources are what a suggested test is planned with.
        self._learning = learning
        self._planning: tuple[Mapping[str, Any], Mapping[str, Sequence[Any]]] | None = None

    #: LEARNED-3: ``check(proposal) -> proven start pictures | None`` (``None``: this PC cannot look, keep the card).
    #: A model-level test card with an empty answer is not offered: Test it would fail.
    start_check: Callable[[Proposal], Sequence[Any] | None] | None = None

    @property
    def planning_resources(self) -> Mapping[str, Sequence[Any]] | None:
        """The resource lists ``capture`` read on the GUI thread (``None``: not read)."""

        return None if self._planning is None else self._planning[1]

    def capture(self) -> None:
        """GUI thread: the sampler, scheduler and VAE lists publication checks values against, and the baseline
        and resources suggested tests are planned with."""

        self._captured = dict(self._catalogs()) if self._catalogs else {}
        self._planning = None
        if self._learning is None:
            return
        from src.gui.controllers.model_evidence_proposals import capture_baseline, capture_resources

        try:
            self._planning = (capture_baseline(self._learning), capture_resources(self._learning))
        # What the Pipeline read and the saved settings can raise; the cards stay, without a suggested test.
        except (AttributeError, KeyError, TypeError, ValueError, RuntimeError, OSError):
            logger.warning("Suggested tests are unavailable: no planning baseline", exc_info=True)

    # -- sources ------------------------------------------------------------------------------------------------

    def _has_repository(self) -> bool:
        return self._repository is not None and self._repository.is_file()

    def _snapshots(self, job_ids: Sequence[str]) -> Mapping[str, Mapping[str, Any]]:
        if not self._has_repository():
            return {}
        seen = self._seen
        if seen is None:
            return JobRepository.read_snapshots_for_jobs(self._repository, job_ids)  # type: ignore[arg-type]
        missing = [job for job in job_ids if job not in seen]
        if missing:
            seen.update(JobRepository.read_snapshots_for_jobs(self._repository, missing))  # type: ignore[arg-type]
        return {job: seen[job] for job in job_ids if job in seen}

    def _created(self, job_ids: Sequence[str]) -> Mapping[str, str]:
        if not self._has_repository():
            return {}
        return JobRepository.read_created_at_for_jobs(self._repository, job_ids)  # type: ignore[arg-type]

    def _next_actions(
        self, publication: ProfilePublicationService
    ) -> Callable[[str], NextActionSet] | None:
        """One digest's reader of the planner's ranked actions; the shared sources are read once for all models."""

        if self._planning is None:
            return None
        baseline, resources = self._planning
        catalog = cache(load_operator_catalog)
        variants = cache(_checkpoint_variants)
        shared: IntelligenceSources | None = None

        def actions_for(model_name: str) -> NextActionSet:
            nonlocal shared
            context = planning_context(
                _listed_name(model_name, resources),
                baseline,
                resources,
                catalog=catalog(),
                resolver=self._profiles,
            )
            # Without the variant the planner would suggest a test it blocks for a turbo checkpoint.
            variant = variants().get(context.target.identity.sha256 or "", "")
            context = replace(context, variant=variant)
            if shared is None:
                root = self._experiments_root
                shared = load_sources(
                    context,
                    records_path=self._records,
                    # Opening a store creates its folder, and loading writes nothing.
                    store=LearningExperimentStore(root) if root and root.is_dir() else None,
                    publication_service=publication,
                    snapshot_lookup=self._snapshot_lookup,
                )
            return assess(replace(shared, context=context)).actions

        return actions_for

    def _digest(self) -> Digest:
        publication = ProfilePublicationService(
            self._profiles.store,
            self._profiles,  # type: ignore[arg-type]  # it resolves names, as the evidence views use it
        )
        return load_digest(
            self._records,
            self._snapshots,
            experiments_root=self._experiments_root,
            publication_service=publication,
            next_actions_for=self._next_actions(publication),
            catalogs=self._captured,
            snapshot_lookup=self._snapshot_lookup,
            clip_pair_report=self._clip_pairs if self._app_root is not None else None,
            read_facts=self._facts if self._memo else None,
            read_profiles=self._stage_profiles if self._memo else None,
        )

    def _facts(self, job_ids: Sequence[str]) -> Mapping[str, JobFacts]:
        assert self._memo is not None
        return self._memo.facts(job_ids, self._snapshots)

    def _stage_profiles(self, job_ids: Sequence[str]) -> Mapping[str, str]:
        assert self._memo is not None
        return self._memo.profiles(job_ids, self._snapshots)

    def _recipes(self, job_ids: Sequence[str]) -> Mapping[str, JobRecipe]:
        assert self._memo is not None
        return self._memo.recipes(job_ids, self._snapshots, self._created)

    def _clip_pairs(self) -> ClipPairReport:
        return load_clip_pair_report(self._records, self._repository, self._app_root)  # type: ignore[arg-type]

    def _rating_rows(self) -> Sequence[Mapping[str, Any]]:
        return read_rating_log(self._records, self._snapshot_lookup).rows

    def _writer(self) -> LearningRecordWriter:
        return LearningRecordWriter(self._records)

    @property
    def records_path(self) -> Path:
        return self._records

    @property
    def experiments_root(self) -> Path | None:
        return self._experiments_root

    # -- reading ------------------------------------------------------------------------------------------------

    def decisions(self) -> tuple[acts.ProposalDecision, ...]:
        return acts.read_decisions(self._records)

    #: LEARNED-1: the History lookup (``None``: the app's own, read-only); a test sets its own.
    history_lookup: Any = None

    def _store(self) -> Any:
        from src.learning.experiment_store import LearningExperimentStore

        root = self._experiments_root
        if root is None or not Path(root).is_dir():
            return None
        return LearningExperimentStore(root)

    def _history(self) -> Any:
        from src.learning.experiment_abandon import default_lookup

        return self.history_lookup or default_lookup()

    def stuck_experiments(self, proposal: Any) -> list[tuple[str, str]]:
        """``(id, name)`` of the card's experiments that never finished and have no live job."""

        from src.learning import phone_open

        store = self._store()
        if store is None:
            return []
        found = phone_open.stuck_items(
            store, self._records, list(proposal.targets), self._history()
        )
        return [(item.experiment_id, item.name) for item in found]

    def abandon_stuck(self, proposal: Any) -> str:
        """Close those as abandoned (the phone's act); returns the words to show."""

        from src.learning import phone_open

        store = self._store()
        if store is None:
            return "There is no Experiment Library to close from."
        result = phone_open.abandon_stuck(
            store, self._records, list(proposal.targets), self._history()
        )
        text = f"Closed {len(result.closed) + len(result.already)} never-finished experiment(s) as abandoned."
        if result.skipped:
            text += f" {len(result.skipped)} could not be closed: {result.skipped[0][1]}"
        return text

    def _open_tests(self, decisions: Sequence[acts.ProposalDecision]) -> frozenset[str]:
        """Ids of the tests queued for a card whose saved session exists and is not closed (LEARNED-4)."""

        from src.learning.experiment_outcome import closure_of

        store = self._store()
        queued = {row.test_experiment_id for row in decisions if row.test_experiment_id}
        if store is None or not queued:
            return frozenset()
        found = set()
        for identity in queued:
            payload = store.load_session(identity)
            if isinstance(payload, dict) and closure_of(payload) is None:
                found.add(identity)
        return frozenset(found)

    def _without_start(self, proposals: Sequence[Proposal]) -> tuple[Proposal, ...]:
        check = self.start_check
        if check is None:
            return tuple(proposals)
        kept = []
        for proposal in proposals:
            modelwide = proposal.kind == KIND_TEST_THIS and proposal.factor == rates.FACTOR_MODEL
            if modelwide and check(proposal) == []:
                continue
            kept.append(proposal)
        return tuple(kept)

    def _finished_items(self, proposal: Any) -> list[Any]:
        from src.learning import phone_open

        store = self._store()
        if store is None:
            return []
        found = phone_open.survey(store, self._records, self._history())
        wanted = set(proposal.targets)
        return [
            item
            for item in found.items
            if item.experiment_id in wanted
            and item.state == phone_open.STATE_FINISHED
            and not item.abandon
        ]

    def finished_experiments(self, proposal: Any) -> list[tuple[str, str]]:
        """LEARNED-3: ``(id, name)`` of the card's finished experiments the PC can close as they stand."""

        return [(item.experiment_id, item.name) for item in self._finished_items(proposal)]

    def close_finished(self, proposal: Any) -> str:
        """LEARNED-3: close those (the phone's act, same rules); returns the words to show."""

        from src.learning import phone_open

        store = self._store()
        if store is None:
            return "There is no Experiment Library to close from."
        items = self._finished_items(proposal)
        try:
            result = phone_open.close_finished(
                store, self._records, items, phone_open.plan_revision(items)
            )
        except phone_open.OpenRefused as error:
            return str(error)
        text = f"Closed {len(result.closed) + len(result.already)} finished experiment(s)."
        if result.skipped:
            text += f" {len(result.skipped)} could not be closed: {result.skipped[0][1]}"
        return text

    #: The snapshots already read during one ``load`` (the digest, the stage picks and the journal ask again).
    _seen: dict[str, Mapping[str, Any]] | None = None

    def load(self, *, check_starts: bool = True) -> LoopView:
        """``check_starts=False``: the model-level test cards are left in, for a caller that keeps this view and
        applies ``without_start`` to it, because the start pictures change far more often than the evidence."""

        self._seen = {}
        try:
            view = self._load()
        finally:
            self._seen = None
        return self.without_start(view) if check_starts else view

    def without_start(self, view: LoopView) -> LoopView:
        """LEARNED-3: ``view`` without the model-level test cards the PC has no proven start picture for."""

        offered = self._without_start(view.proposals)
        return replace(view, proposals=offered, no_start=len(view.proposals) - len(offered))

    def captured_inputs(self) -> str:
        """What ``capture`` read from the GUI, as text: it changes when the next ``load`` could differ."""

        return repr((getattr(self, "_captured", None), getattr(self, "_planning", None)))

    def _load(self) -> LoopView:
        with part("digest"):
            digest = self._digest()
        decisions = acts.read_decisions(self._records)
        shown = acts.visible_proposals(digest.proposals, decisions, self._open_tests(decisions))
        with part("journal"):
            journal = load_journal(
                decisions,
                load_profile=self._profiles.store.load,
                read_images=lambda: rates.read_current_decisions(self._records),
                read_snapshots=self._snapshots,
                read_created=self._created,
                read_recipes=self._recipes if self._memo else None,
            )
        aside = acts.put_aside(digest.proposals, decisions)
        return LoopView(
            shown,
            len(aside),
            journal,
            digest.problems,
            digest.findings,
            testing=len(acts.visible_proposals(digest.proposals, decisions)) - len(shown),
        )

    def restore_hidden(self, *, channel: str = acts.CHANNEL_DESKTOP, receipt: str = "") -> str:
        """LEARNED-4: show every card Not now or Never put aside again (the caller has the owner's yes)."""

        digest = self._digest()
        decisions = acts.read_decisions(self._records)
        return acts.restore(
            self._writer(),
            acts.put_aside(digest.proposals, decisions),
            channel=channel,
            receipt=receipt,
        ).message

    # -- the owner's acts ---------------------------------------------------------------------------------------

    def accept(
        self, proposal: Proposal, *, channel: str = acts.CHANNEL_DESKTOP, receipt: str = ""
    ) -> str:
        """The caller has the owner's confirmation."""

        return acts.accept(
            self._writer(),
            proposal,
            load=self._digest,
            profiles=self._profiles,
            rating_rows=self._rating_rows,
            confirmed=True,
            catalogs=self._captured,
            channel=channel,
            receipt=receipt,
        ).message

    def dismiss(
        self,
        proposal: Proposal,
        decision: str,
        *,
        channel: str = acts.CHANNEL_DESKTOP,
        receipt: str = "",
    ) -> str:
        return acts.dismiss(
            self._writer(), proposal, decision, channel=channel, receipt=receipt
        ).message

    def undo(
        self, decision_id: str, *, channel: str = acts.CHANNEL_DESKTOP, receipt: str = ""
    ) -> str:
        """The caller has the owner's confirmation."""

        return acts.undo(
            self._writer(),
            decision_id,
            profiles=self._profiles,
            confirmed=True,
            channel=channel,
            receipt=receipt,
        ).message

    def record_test(
        self,
        proposal: Proposal,
        experiment_id: str,
        *,
        receipt: str,
        channel: str = acts.CHANNEL_PHONE,
    ) -> str:
        """A test the owner confirmed was queued for this card (from the phone, or the PC's Test it)."""

        return acts.record_test(
            self._writer(), proposal, experiment_id, receipt=receipt, channel=channel
        ).message
