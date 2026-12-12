"""LEARN-LOOP LOOP-2: the sources behind the Suggestions and What changed panes, and the owner's acts on them.

Beside ``keep_rates_loader``. Tk-free. ``load``, ``accept``, ``dismiss`` and ``undo`` block and belong on a worker;
``capture`` reads the Pipeline tab's resource lists and belongs on the GUI thread. Loading writes nothing; the acts
write only what ``src/learning/proposal_decisions.py`` says.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.generation_profiles.service import GenerationProfileService
from src.gui.controllers.clip_pairs_loader import load_clip_pair_report
from src.learning import decision_rates as rates
from src.learning import proposal_decisions as acts
from src.learning.clip_pair_tables import ClipPairReport
from src.learning.intelligence_sources import read_rating_log
from src.learning.learning_digest import Digest, DigestFinding, Proposal, load_digest
from src.learning.learning_journal import JournalEntry, load_journal
from src.learning.learning_record import LearningRecordWriter
from src.learning.profile_publication import ProfilePublicationService
from src.queue.job_repository import JobRepository
from src.utils.experiment_snapshot_ref import SnapshotLookup


@dataclass(frozen=True)
class LoopView:
    #: The proposals the owner has not put aside, ranked.
    proposals: tuple[Proposal, ...] = ()
    hidden: int = 0
    journal: tuple[JournalEntry, ...] = ()
    problems: tuple[str, ...] = ()
    #: Every finding of the digest this view was built from (What next? on the phone reads them).
    findings: tuple[DigestFinding, ...] = ()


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
    ) -> None:
        self._records = Path(records_path)
        self._repository = repository_path
        self._profiles = profiles
        self._experiments_root = experiments_root
        self._snapshot_lookup = snapshot_lookup
        self._catalogs = catalogs
        #: LEARN-PAIR P1c: with the app's folder the digest also lists clip-pair findings (read-only).
        self._app_root = app_root
        self._captured: Mapping[str, Any] = {}

    def capture(self) -> None:
        """GUI thread: the sampler, scheduler and VAE lists publication checks values against."""

        self._captured = dict(self._catalogs()) if self._catalogs else {}

    # -- sources ------------------------------------------------------------------------------------------------

    def _has_repository(self) -> bool:
        return self._repository is not None and self._repository.is_file()

    def _snapshots(self, job_ids: Sequence[str]) -> Mapping[str, Mapping[str, Any]]:
        if not self._has_repository():
            return {}
        return JobRepository.read_snapshots_for_jobs(self._repository, job_ids)  # type: ignore[arg-type]

    def _created(self, job_ids: Sequence[str]) -> Mapping[str, str]:
        if not self._has_repository():
            return {}
        return JobRepository.read_created_at_for_jobs(self._repository, job_ids)  # type: ignore[arg-type]

    def _digest(self) -> Digest:
        return load_digest(
            self._records,
            self._snapshots,
            experiments_root=self._experiments_root,
            publication_service=ProfilePublicationService(
                self._profiles.store,
                self._profiles,  # type: ignore[arg-type]  # it resolves names, as the evidence views use it
            ),
            catalogs=self._captured,
            snapshot_lookup=self._snapshot_lookup,
            clip_pair_report=self._clip_pairs if self._app_root is not None else None,
        )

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

    def load(self) -> LoopView:
        digest = self._digest()
        decisions = acts.read_decisions(self._records)
        shown = acts.visible_proposals(digest.proposals, decisions)
        journal = load_journal(
            decisions,
            load_profile=self._profiles.store.load,
            read_images=lambda: rates.read_current_decisions(self._records),
            read_snapshots=self._snapshots,
            read_created=self._created,
        )
        return LoopView(
            shown, len(digest.proposals) - len(shown), journal, digest.problems, digest.findings
        )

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

    def record_test(self, proposal: Proposal, experiment_id: str, *, receipt: str) -> str:
        """A phone test the owner confirmed was queued for this card."""

        return acts.record_test(self._writer(), proposal, experiment_id, receipt=receipt).message
