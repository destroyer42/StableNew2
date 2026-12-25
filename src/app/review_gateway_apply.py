"""Validate and apply review gateway outbox records on the PC (RG-120).

Every record is untrusted input, checked as strictly as ``_desktop_call`` in ``src/app/site_phone_connector.py``
(S3): a closed list of kinds and verdicts; the target resolved only by library id through this PC's own publish ledger
(never a path from the gateway), the file re-hashed and compared with the record's SHA-256; the device enrolled from an
offer this PC issued, not revoked, holding the scope the record needs. Decisions are applied through the native
services only:

* **Keep** appends a Retain disposition to the Learning evidence (``src/review/review_evidence.py``), with the phone's
  Favorite flag and reason tags as additive metadata. A Keep for an item a phone Delete archived first restores the
  file through ``src/review/archive.py`` (the phone's Undo).
* **Hold** (LANE-FREE) puts an item that is not decided into a lane: one row with disposition ``hold`` and its lane;
  no file is restored or moved and nothing is scored. An item with a Keep or a Delete is refused
  (``already_decided``): the phone moves it with a Keep.
* **Delete** is a phone Discard: a Discard disposition, then a move into ``<output root>/_archive/`` through
  ``src/review/archive.py`` (links refused, the digest re-checked immediately before the move, never a delete,
  undoable with Restore). A repeated Delete of archived bytes moves nothing; when its reasons, note or pair differ
  from the current row it appends a row carrying them (REVIEW-LANES).
* **Stage pairs** (REVIEW-LANES LANES-H): a decision on one of a job's stage versions is an ordinary Keep or Delete of
  that member; a set-aside one is a Delete with ``pair.role`` ``superseded`` (refused on a Keep). Its row's
  ``review_pair`` adds the member's stage and order from the publish ledger and, when one is kept already, the
  SHA-256 of the kept member (``chosen``), so Learning reads it as a stage pick, not a dislike.
* **Reasons, note and lane** (REVIEW-LANES) are checked against ``src/review/review_lists.py`` and written as additive
  metadata; an unknown or misplaced id is dropped and recorded, never refused. The lane index
  (``src/review/review_lanes.py``) is brought up to the evidence after each row; it is a projection only.
* **Clip ratings** (CLIP-REVIEW): a decision on a video that carries ``clip_review`` also appends a
  ``video_clip_review`` row (``src/review/clip_review.py``). A clip Delete that names no reason of its own takes
  the reasons its bad categories stand for.
* **Action requests** (RG-140) need the device's separate ``queue`` scope; the target is resolved and re-hashed
  exactly as for a decision, then handed to the injected ``GatewayActions`` (``src/app/review_gateway_actions.py``),
  which prepares a summary or admits through the phone admission service. Without one they are refused
  (``not_granted``). This module itself still has no reference to the queue, the runner or ``JobService`` (RG-100
  invariant 6).
* **Control requests** (PHONE-CONTROL) need the same ``queue`` scope; one about an item resolves and re-hashes it the
  same way, and ``GatewayActions`` takes them through the same steps.
* **Admin requests** (LAUNCH-UPDATE-2) need the device's ``admin`` scope, issued only by the desktop's dedicated
  remote-update pairing offer (D2). They name no item; the injected ``AdminRequests`` handler
  (``src/app/live_update_remote.py``) runs them through the LAUNCH-UPDATE-1 service, which also requires the
  PC-local "Allow remote update" switch. While an update is under way the record is left unanswered
  (``in_progress``) and asked again on later cycles, across the restart, until the update has a receipt.
* A **deferred action** (RG-160, step ``queue``), made while this PC was away, is compiled and admitted when it
  arrives. While the image backend's lists are not loaded, or the app is busy or closing, it is left unanswered
  the same way: only a certain failure refuses it.

Each outcome is written to the ledger before it is acknowledged, so a re-sent record gets the same answer and is never
applied twice.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

from src.app.review_gateway_protocol import (
    ALREADY_DECIDED,
    ARCHIVE_FAILED,
    DIGEST_MISMATCH,
    FAVORITE_WITH_DELETE,
    IN_PROGRESS,
    INVALID_RECORD,
    NOT_GRANTED,
    REVOKED_DEVICE,
    SUPERSEDED,
    UNKNOWN_ITEM,
    AdminRecord,
    ControlRecord,
    Decision,
    OutboxRecord,
    ProtocolError,
    parse_record,
    record_id_of,
    scrub_text,
    utc_now,
    utc_text,
)
from src.app.review_gateway_store import SyncLedger
from src.app.site_media_files import SiteOutputError, checked_digest, inside, open_scoped
from src.app.site_video_playback import VIDEO_LIMIT
from src.learning.learning_record import LearningRecordWriter
from src.review.archive import apply_archive, archived_location, plan_archive, restore_file
from src.review.clip_review import (
    ClipReview,
    VideoOfJob,
    save_clip_review,
    says_what_is_current,
)
from src.review.review_evidence import (
    DISPOSITION_HOLD,
    IDENTITY_DIGEST,
    REVIEW_ALBUM_DROPPED,
    REVIEW_BATCH,
    REVIEW_FAVORITE,
    REVIEW_GATEWAY_RECEIPT,
    REVIEW_LANE,
    REVIEW_LANE_DROPPED,
    REVIEW_LISTS_REVISION,
    REVIEW_PAIR,
    REVIEW_REASON_NOTE,
    REVIEW_REASONS,
    REVIEW_REASONS_DROPPED,
    REVIEW_TAGS,
    EvidenceIndex,
    build_disposition_with_prior_settings,
    image_source_job,
    stamp_review_batch,
)
from src.review.review_lanes import LaneIndex, media_of, note_decision
from src.review.review_lists import (
    CLIP,
    DELETE,
    HOLD,
    IMAGE,
    MAX_NOTE,
    TAG_REASONS,
    DecisionChoices,
    ReviewLists,
    load_review_lists,
)

if TYPE_CHECKING:
    from src.app.review_gateway_actions import GatewayActions

log = logging.getLogger(__name__)

_HASH_LIMIT = max(VIDEO_LIMIT, 64 * 1024 * 1024)
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
UPDATE_UNAVAILABLE = "update_unavailable"


#: A record about a library item: a decision, an action, or a control with an item target.
_Targeted = TypeVar("_Targeted", OutboxRecord, ControlRecord)


@dataclass(frozen=True)
class Applied:
    record_id: str
    outcome: str
    reason: str = ""
    receipt: Mapping[str, Any] = field(default_factory=dict)


class AdminRequests(Protocol):
    """Runs an ``admin_request``; ``None`` while it is still in progress (nothing is recorded or acknowledged)."""

    def handle(self, record: AdminRecord) -> Applied | None: ...


class ApplyDeferred(Exception):
    """The record could not be decided now (the evidence file is unavailable); it stays pending and is retried."""


class _Refused(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RecordApplier:
    def __init__(
        self,
        ledger: SyncLedger,
        output_root: Path,
        records_path: Path,
        *,
        active_inputs: Callable[[], Collection[str]] | None,
        actions: GatewayActions | None = None,
        admin: AdminRequests | None = None,
        batch_of_job: Callable[[str], Mapping[str, Any] | None] | None = None,
        lists: Callable[[], ReviewLists] = load_review_lists,
        lanes: LaneIndex | None = None,
        job_of_clip: Callable[[Path], str] | None = None,
        video_of_job: VideoOfJob | None = None,
        take_marker: Callable[[Path], Callable[[str], None] | None] | None = None,
    ) -> None:
        self._ledger = ledger
        self._root = output_root
        self._records_path = records_path
        self._active_inputs = active_inputs
        self._actions = actions
        self.admin = admin
        self._batch_of_job = batch_of_job
        self._lists = lists
        self.lanes = lanes if lanes is not None else LaneIndex(ledger.path)
        #: DATA-HOLES: the job that made a clip (``None``: only its run manifest is asked).
        self._job_of_clip = job_of_clip
        #: CLIP-REVIEW: the engine and workflow a rated clip's row records (``None``: unknown).
        self._video_of_job = video_of_job
        #: PHONE-AGAIN-TAKES-2: for a clip that is a Storyboard take, a setter of its mark (``None``: it is no take).
        #: Asked before the file moves, since a deleted clip is no longer found by its path.
        self._take_marker = take_marker

    def handle(self, raw: Any) -> Applied | None:
        """The outcome for one raw outbox record; ``None`` when it has no acknowledgeable record id.

        Raises ``ApplyDeferred`` (nothing recorded, nothing acknowledged) when the evidence cannot be written now.
        """

        record_id = record_id_of(raw)
        if record_id is None:
            return None
        prior = self._ledger.outcome(record_id)
        if prior is not None:
            return Applied(prior.record_id, prior.outcome, prior.reason, prior.receipt)
        key: str | None = None
        try:
            record = parse_record(raw)
            key = record.idempotency_key
            first = self._ledger.outcome_for_key(key)
            if first is not None:
                # A request's duplicate repeats the first receipt, so the phone still sees its job ids (S8).
                receipt = first.receipt if record.kind != "decision" else {}
                result = Applied(record_id, "duplicate", receipt=receipt)
                key = None  # the key already names the first record
            else:
                result = self._apply(record)
                if result.outcome == IN_PROGRESS:
                    return result  # not final: nothing recorded, nothing acknowledged
        except ProtocolError:
            result = Applied(record_id, "refused", INVALID_RECORD)
        except _Refused as refusal:
            result = Applied(record_id, "refused", refusal.reason)
        except (
            OSError
        ) as error:  # an I/O failure is not the record's fault: decide it on a later cycle
            raise ApplyDeferred("io_unavailable") from error
        self._ledger.record_outcome(
            record_id, key, result.outcome, result.reason, result.receipt, utc_text(utc_now())
        )
        return result

    # -- checks ----------------------------------------------------------------------------------------------------

    def _authorize(self, record: OutboxRecord | AdminRecord | ControlRecord, scope: str) -> None:
        device = self._ledger.device(record.device_id)
        if device is None or device.revoked:
            raise _Refused(REVOKED_DEVICE)
        if scope not in device.scopes:
            raise _Refused(NOT_GRANTED)

    def _resolve(self, record: _Targeted) -> tuple[_Targeted, Path, str]:
        """The file a record is about. The record returned names the PC file's own digest (a video is sent without its
        metadata, so the phone knows it by other bytes)."""

        assert record.target is not None
        published = self._ledger.published(record.target.library_id)
        if published is None or published["state"] != "published":
            raise _Refused(UNKNOWN_ITEM)
        if published["sha256"] != record.target.sha256:
            raise _Refused(DIGEST_MISMATCH)
        target = record.target
        assert target is not None
        file_sha = self._ledger.file_digest(target.library_id, target.sha256)
        if file_sha != target.sha256:
            record = replace(record, target=replace(target, sha256=file_sha))
        return record, self._root / str(published["rel_path"]), str(published["rel_path"])

    def _current_digest(self, path: Path) -> str | None:
        """SHA-256 of the file now at ``path`` (``None`` when absent); refuses links and paths outside the root."""

        try:
            path.lstat()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise _Refused(UNKNOWN_ITEM) from error
        try:
            inside(self._root, path)
            with open_scoped(self._root, path) as stream:
                return checked_digest(stream, size_limit=_HASH_LIMIT)
        except (SiteOutputError, OSError) as error:
            raise _Refused(UNKNOWN_ITEM) from error

    # -- apply -----------------------------------------------------------------------------------------------------

    def _apply(self, record: OutboxRecord | AdminRecord | ControlRecord) -> Applied:
        if isinstance(record, AdminRecord):
            return self._admin(record)
        if isinstance(record, ControlRecord):
            return self._control(record)
        if record.kind == "action_request":
            return self._action(record)
        decision = record.decision
        assert decision is not None
        self._authorize(record, "review")
        if decision.verdict == HOLD:
            return self._hold(record)
        if decision.verdict == "delete" and decision.favorite:
            raise _Refused(FAVORITE_WITH_DELETE)
        if decision.verdict == "delete" and "needs_fix" in decision.tags:
            raise _Refused(INVALID_RECORD)
        if decision.verdict == "delete" and decision.lane is not None:
            raise _Refused(INVALID_RECORD)
        if decision.verdict == "keep" and decision.pair and decision.pair.role == SUPERSEDED:
            raise _Refused(INVALID_RECORD)
        record, path, rel_path = self._resolve(record)
        mark = self._take_mark_setter(record, path)
        result = (
            self._keep(record, path)
            if decision.verdict == "keep"
            else self._discard(record, path, rel_path)
        )
        if mark is not None and result.outcome == "applied":
            try:
                mark("kept" if decision.verdict == "keep" else "dropped")
            except (
                OSError,
                ValueError,
                KeyError,
            ) as error:  # the decision stands; only the story's mark is missing
                log.warning("A take's mark was not saved (%s)", type(error).__name__)
        return result

    def _take_mark_setter(self, record: OutboxRecord, path: Path) -> Callable[[str], None] | None:
        """PHONE-AGAIN-TAKES-2: a remade take and the take it remakes carry the owner's choice into the story: Keep is
        ``kept`` and Delete is ``dropped``. Only the two takes of a pair; any other clip is decided as before."""

        target = record.target
        if self._take_marker is None or media_of(path.name) != CLIP or target is None:
            return None
        try:
            if not (
                self._ledger.rework_original_of(target.library_id)
                or self._ledger.rework_results(target.library_id)
            ):
                return None
            return self._take_marker(path)
        except (
            OSError,
            ValueError,
            KeyError,
            sqlite3.Error,
        ) as error:  # the story is extra; the decision never waits
            log.warning("A take could not be looked up (%s)", type(error).__name__)
            return None

    def _admin(self, record: AdminRecord) -> Applied:
        self._authorize(record, "admin")
        handler = self.admin
        if handler is None:
            raise _Refused(UPDATE_UNAVAILABLE)
        result = handler.handle(record)
        if result is None:
            return Applied(record.record_id, IN_PROGRESS)
        return Applied(record.record_id, result.outcome, result.reason, dict(result.receipt))

    def _action(self, record: OutboxRecord) -> Applied:
        request = record.action_request
        assert request is not None
        deferred = request.step == "queue"
        if deferred and self._actions is not None:
            # RG-160: a request admitted before this PC could answer is answered with its jobs, whatever has
            # happened to the phone or the file since; nothing is admitted here.
            done = self._actions.admitted_before(record)
            if done is not None:
                self._note_jobs(record, done.receipt)
                return Applied(record.record_id, done.outcome, done.reason, dict(done.receipt))
        self._authorize(record, "queue")
        if self._actions is None:
            raise _Refused(NOT_GRANTED)
        # Before the file is hashed, so a waiting request costs almost nothing each cycle.
        if deferred and not self._actions.ready(request.action, request):
            return Applied(record.record_id, IN_PROGRESS)
        record, path = self._checked(record)
        result = self._actions.handle(record, path)
        if result.outcome == "applied":
            self._note_jobs(record, result.receipt)
        return Applied(record.record_id, result.outcome, result.reason, dict(result.receipt))

    def _note_jobs(self, record: OutboxRecord, receipt: Mapping[str, Any]) -> None:
        """REVIEW-LANES: a lane item with an admitted job is "started"; its job's results say when it is done.

        Best effort: the jobs are already admitted, so nothing here may change the answer.
        """

        job_ids = receipt.get("job_ids")
        if not job_ids or record.target is None:
            return
        try:
            digest = self._ledger.file_digest(record.target.library_id, record.target.sha256)
            self.lanes.note_jobs(digest, list(job_ids), utc_now())
        except (OSError, sqlite3.Error) as error:
            log.warning("A phone action was not noted for its lane (%s)", type(error).__name__)

    def _control(self, record: ControlRecord) -> Applied:
        deferred = record.request.step == "queue"
        if deferred and self._actions is not None:
            done = self._actions.admitted_before(record)
            if done is not None:
                return Applied(record.record_id, done.outcome, done.reason, dict(done.receipt))
        self._authorize(record, "queue")
        if self._actions is None:
            raise _Refused(NOT_GRANTED)
        if deferred and not self._actions.ready_control(record.request):
            return Applied(record.record_id, IN_PROGRESS)
        path = None
        if record.target is not None:
            record, path = self._checked(record)
        result = self._actions.handle_control(record, path)
        return Applied(record.record_id, result.outcome, result.reason, dict(result.receipt))

    def _checked(self, record: _Targeted) -> tuple[_Targeted, Path]:
        """The record's item, resolved through the publish ledger and re-hashed now."""

        record, path, _rel_path = self._resolve(record)
        current = self._current_digest(path)
        if current is None:
            raise _Refused(UNKNOWN_ITEM)
        assert record.target is not None
        if current != record.target.sha256:
            raise _Refused(DIGEST_MISMATCH)
        return record, path

    def _hold(self, record: OutboxRecord) -> Applied:
        """LANE-FREE: the item waits in a lane and is still not decided."""

        decision = record.decision
        assert decision is not None
        said = (decision.favorite, decision.tags, decision.reasons, decision.note)
        if decision.lane is None or any(said) or decision.pair or decision.clip_review:
            raise _Refused(INVALID_RECORD)
        record, path = self._checked(record)
        found = EvidenceIndex.read(self._records_path, strict_io=True).disposition_evidence(
            path, record.target.sha256
        )
        if found.row is not None and found.identity == IDENTITY_DIGEST:
            if found.row["metadata"].get("review_disposition") in ("retain", "discard"):
                raise _Refused(ALREADY_DECIDED)
        evidence = self._write(record, path, DISPOSITION_HOLD)
        return Applied(record.record_id, "applied", receipt={"review_evidence_id": evidence})

    def _keep(self, record: OutboxRecord, path: Path) -> Applied:
        target = record.target
        current = self._current_digest(path)
        if current is None:
            if self._ledger.discarded_path(target.library_id, target.sha256) is None:
                raise _Refused(UNKNOWN_ITEM)
            outcome = restore_file(path, output_root=self._root, digest=target.sha256)
            if outcome.status not in ("moved", "noop", "duplicate"):
                raise _Refused(ARCHIVE_FAILED)
            current = self._current_digest(path)
            self._ledger.forget_discard(target.library_id, target.sha256)
        if current != target.sha256:
            raise _Refused(DIGEST_MISMATCH)
        evidence = self._write(record, path, "retain")
        return Applied(record.record_id, "applied", receipt={"review_evidence_id": evidence})

    def _discard(self, record: OutboxRecord, path: Path, rel_path: str) -> Applied:
        target = record.target
        current = self._current_digest(path)
        if current is None:
            archived = archived_location(path, output_root=self._root, digest=target.sha256)
            if archived is None:
                raise _Refused(UNKNOWN_ITEM)
            # Already in the archive (an earlier Delete of the same bytes): nothing to move.
            evidence = self._amend_discard(record, path, archived)
            added = {"review_evidence_id": evidence} if evidence else {}
            return Applied(record.record_id, "applied", receipt={**added, "archived": True})
        if current != target.sha256:
            raise _Refused(DIGEST_MISMATCH)
        if not plan_archive(path, output_root=self._root, active_inputs=self._active_inputs).ok:
            raise _Refused(ARCHIVE_FAILED)
        evidence = self._write(record, path, "discard")
        # Re-plan immediately before the move: the plan hashes the file again and re-checks links and the queue.
        plan = plan_archive(path, output_root=self._root, active_inputs=self._active_inputs)
        if not plan.ok or plan.duplicate or plan.digest != target.sha256:
            raise _Refused(ARCHIVE_FAILED)
        outcome = apply_archive(plan)
        if not outcome.moved:
            log.warning(
                "A phone Discard was recorded but the file was not moved (%s)", outcome.code
            )
            raise _Refused(ARCHIVE_FAILED)
        self._ledger.remember_discard(target.library_id, target.sha256, rel_path, record.record_id)
        return Applied(
            record.record_id,
            "applied",
            receipt={"review_evidence_id": evidence, "archived": True},
        )

    def _choices(self, record: OutboxRecord, path: Path) -> tuple[DecisionChoices, str]:
        """The decision's reasons and lane against the lists now, and its note without PC paths."""

        decision = record.decision
        assert decision is not None
        reasons = decision.reasons
        review = _clip_ratings(decision, path)
        # CLIP-REVIEW 5.3: a bad category stands for a reason only when the owner gave none.
        own = reasons or any(tag in TAG_REASONS for tag in decision.tags)
        if decision.verdict == DELETE and review is not None and not own:
            reasons = review.delete_reasons()
        choices = self._lists().choose(
            verdict=decision.verdict,
            media=media_of(path.name),
            reasons=reasons,
            note=decision.note,
            lane=decision.lane,
            tags=decision.tags,
        )
        return choices, scrub_text(choices.note, MAX_NOTE)

    def _amend_discard(self, record: OutboxRecord, path: Path, archived: Path) -> str:
        """E5: reasons tapped after a Delete was applied arrive as a second Delete. Returns the new row's id, or ""
        when the current row (and, for a rated clip, its current rating) already says the same."""

        decision = record.decision
        assert decision is not None and decision.verdict == DELETE
        found = EvidenceIndex.read(self._records_path, strict_io=True).disposition_evidence(
            path, record.target.sha256
        )
        metadata: Mapping[str, Any] = {}
        if found.row is not None and found.identity == IDENTITY_DIGEST:
            metadata = found.row["metadata"]
        choices, note = self._choices(record, path)
        # DELETE-OWN-LANE: a Delete that says nothing about the note keeps the saved one; an empty note clears it.
        if not decision.note_sent and metadata.get("review_disposition") == "discard":
            note = str(metadata.get(REVIEW_REASON_NOTE) or "")
        said = (sorted(choices.reasons), note, decision.pair.role if decision.pair else "")
        review = _clip_ratings(decision, path)
        rated = review is None or says_what_is_current(
            self._records_path, record.target.sha256, review
        )
        if metadata.get("review_disposition") == "discard" and said == _said(metadata) and rated:
            return ""
        job = str(metadata.get("source_job_id") or "")
        if not job and media_of(path.name) == IMAGE:
            job = image_source_job(archived)
        batch = metadata.get(REVIEW_BATCH)
        return self._write(record, path, "discard", source_job_id=job, batch=batch, note=note)

    def _write(
        self,
        record: OutboxRecord,
        path: Path,
        disposition: str,
        *,
        source_job_id: str | None = None,
        batch: Any = None,
        note: str | None = None,
    ) -> str:
        decision = record.decision
        assert decision is not None
        if source_job_id is None:
            source_job_id = image_source_job(path) if media_of(path.name) == IMAGE else ""
        choices, sent_note = self._choices(record, path)
        note = sent_note if note is None else note
        evidence = build_disposition_with_prior_settings(
            self._records_path,
            image_path=path,
            disposition=disposition,
            artifact_sha256=record.target.sha256,
            source_job_id=source_job_id,
            job_of_clip=self._job_of_clip,
        )
        if isinstance(batch, Mapping):
            evidence.metadata[REVIEW_BATCH] = dict(batch)
        stamp_review_batch(evidence, self._batch_of_job)
        if disposition == "retain" and decision.favorite:
            evidence.metadata[REVIEW_FAVORITE] = True
        if decision.tags:
            evidence.metadata[REVIEW_TAGS] = list(decision.tags)
        evidence.metadata.update(_choice_metadata(decision, choices, note))
        if pair := self._pair_metadata(record):
            evidence.metadata[REVIEW_PAIR] = pair
        evidence.metadata[REVIEW_GATEWAY_RECEIPT] = {
            "record_id": record.record_id,
            "idempotency_key": record.idempotency_key,
            "device_id": record.device_id,
            "library_id": record.target.library_id,
        }
        writer = LearningRecordWriter(self._records_path)
        if not writer.append_record(evidence):
            raise ApplyDeferred("evidence_unavailable")
        if (review := _clip_ratings(decision, path)) is not None:
            # An ``OSError`` here leaves the record pending, so the ratings are saved on a later cycle.
            save_clip_review(
                writer,
                review,
                job_id=str(evidence.metadata.get("source_job_id") or ""),
                artifact_sha256=record.target.sha256,
                decision_record_id=record.record_id,
                video_of_job=self._video_of_job,
                given_at=record.created_at,
            )
        note_decision(self._records_path, index=self.lanes)
        return evidence.run_id[:128]

    def _pair_metadata(self, record: OutboxRecord) -> dict[str, Any] | None:
        """LANES-H: ``review_pair``: the group and role the phone sent, the member's place in its group, and for a
        set-aside Delete the kept member's SHA-256 when there is one."""

        decision = record.decision
        pair = decision.pair if decision is not None else None
        if pair is None:
            return None
        found: dict[str, Any] = {"group": pair.group, "role": pair.role}
        member = self._ledger.stage_member(record.target.library_id)
        if member is not None and member.group == pair.group:
            found.update(
                stage=member.stage, order=member.order, of=member.of, stage_path=member.stage_path
            )
        if pair.role == SUPERSEDED and (chosen := self._kept_member(record, pair.group)):
            found["chosen"] = chosen
        return found

    def _kept_member(self, record: OutboxRecord, group: str) -> str:
        """The file SHA-256 of the member of ``group`` whose current decision is a Keep ("" when none is yet)."""

        others = [
            library_id
            for library_id, _member in self._ledger.stage_group_members(group)
            if library_id != record.target.library_id
        ]
        if not others:
            return ""
        index = EvidenceIndex.read(self._records_path, strict_io=True)
        for library_id in others:
            published = self._ledger.published(library_id)
            if published is None or not published["rel_path"]:
                continue
            digest = self._ledger.file_digest(library_id, str(published["sha256"]))
            found = index.disposition_evidence(self._root / str(published["rel_path"]), digest)
            if (
                found.row is not None
                and found.identity == IDENTITY_DIGEST
                and found.row["metadata"].get("review_disposition") == "retain"
            ):
                return digest
        return ""


def _clip_ratings(decision: Decision, path: Path) -> ClipReview | None:
    """The decision's ratings, when it is about a clip. With nothing set they take the clip's ratings away."""

    review = decision.clip_review
    if review is None or media_of(path.name) != CLIP:
        return None
    return review


def _choice_metadata(decision: Decision, choices: DecisionChoices, note: str) -> dict[str, Any]:
    """The REVIEW-LANES members of a row; only what there is to say."""

    pair = decision.pair
    found = {
        REVIEW_REASONS: list(choices.reasons),
        REVIEW_REASON_NOTE: note,
        REVIEW_LANE: dict(choices.lane) if choices.lane else None,
        REVIEW_LISTS_REVISION: decision.lists_revision,
        REVIEW_REASONS_DROPPED: list(choices.reasons_dropped),
        REVIEW_LANE_DROPPED: choices.lane_dropped,
        REVIEW_ALBUM_DROPPED: choices.album_dropped,
        REVIEW_PAIR: {"group": pair.group, "role": pair.role} if pair else None,
    }
    return {key: value for key, value in found.items() if value}


def _said(metadata: Mapping[str, Any]) -> tuple[list[str], str, str]:
    """What a stored Delete row already says: its reasons (an older row has only tags), note and pair role."""

    reasons = metadata.get(REVIEW_REASONS)
    if not isinstance(reasons, list):
        tags = metadata.get(REVIEW_TAGS)
        tags = tags if isinstance(tags, list) else []
        reasons = [TAG_REASONS[str(tag)] for tag in tags if str(tag) in TAG_REASONS]
    pair = metadata.get(REVIEW_PAIR)
    role = str(pair.get("role") or "") if isinstance(pair, Mapping) else ""
    return sorted(map(str, reasons)), str(metadata.get(REVIEW_REASON_NOTE) or ""), role
