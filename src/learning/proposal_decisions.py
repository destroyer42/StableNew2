"""LEARN-LOOP LOOP-2: the owner's act on a digest proposal - record it, make the recipe, or undo.

Design: ``docs/work_packages/LEARN-LOOP_closing_the_loop_design.md`` section 6.2 (owner decision OD-L2, 2026-11-30).
These are the loop's only writes:

* one ``learning_proposal_decision`` row per act, appended through ``LearningRecordWriter.append_record``;
* for an accepted ``make_default``: ``publish_learning_profile`` (through ``ProfilePublicationService``, only when no
  published revision carries the findings yet) and ``set_favorite`` for that one model;
* for Undo: ``set_favorite`` back to the favourite the accepted row kept. No revision is deleted.

An act that cannot be recorded did not happen: the favourite is put back and :class:`DecisionNotRecorded` says so. Only
``make_default`` (controlled evidence) can change a favourite. Nothing here queues, compiles or runs a job, edits a
PromptPack, or rewrites earlier evidence.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.generation_profiles.contract import KIND_LEARNING, ProfileError, ProfileRef
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import ProfileStoreError
from src.learning.learning_digest import (
    CLASS_CONTROLLED,
    KIND_FINISH_OR_CLOSE,
    KIND_MAKE_DEFAULT,
    KIND_PROMPT_NOTE,
    KIND_TEST_THIS,
    Digest,
    Proposal,
)
from src.learning.learning_record import (
    PROPOSAL_DECISION_KIND,
    LearningRecord,
    LearningRecordWriter,
    evidence_file_lock,
)
from src.learning.profile_publication import ProfilePublicationService

log = logging.getLogger(__name__)

ACCEPTED = "accepted"
NOT_NOW = "not_now"
NEVER = "never"
UNDONE = "undone"
#: LEARNED-4: the owner took a hidden card back ("Restore"); it shows again whatever Not now or Never said before.
RESTORED = "restored"
DECISIONS = (ACCEPTED, NOT_NOW, NEVER, UNDONE, RESTORED)

CHANNEL_DESKTOP = "desktop"
CHANNEL_PHONE = "phone"

NEVER_FINISH = "Never is not offered for the finish-or-close card: it would hide every open experiment for good. Use Not now."
STALE = (
    "The evidence or the favourite changed since this card was shown. Nothing was changed; refresh."
)


class DecisionRefused(RuntimeError):
    """The act was not carried out; the message says why and what (if anything) was left behind."""


class DecisionNotRecorded(RuntimeError):
    """The decision row could not be appended; the message says what state the favourite is in."""


@dataclass(frozen=True)
class ProposalDecision:
    """One recorded act. ``profile`` and ``previous_favorite`` are set only when a favourite changed."""

    decision_id: str
    #: UTC, the evidence file's format.
    timestamp: str
    proposal_id: str
    evidence_fingerprint: str
    kind: str
    decision: str
    model: str = ""
    factor: str = ""
    title: str = ""
    identity_key: str = ""
    profile: ProfileRef | None = None
    previous_favorite: ProfileRef | None = None
    #: ``undone``: the ``decision_id`` of the accepted row it reverses.
    undoes: str = ""
    channel: str = CHANNEL_DESKTOP
    #: The gateway receipt of a phone act (LOOP-3).
    receipt: str = ""
    #: The test an accepted ``test_this`` prepared (LOOP-3).
    test_experiment_id: str = ""

    @property
    def changes_favorite(self) -> bool:
        return self.kind == KIND_MAKE_DEFAULT and self.decision in (ACCEPTED, UNDONE)


@dataclass(frozen=True)
class Outcome:
    decision: ProposalDecision
    message: str


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


# -- the rows -----------------------------------------------------------------------------------------------------


def _metadata(row: ProposalDecision) -> dict[str, Any]:
    return {
        "record_kind": PROPOSAL_DECISION_KIND,
        "proposal_id": row.proposal_id,
        "evidence_fingerprint": row.evidence_fingerprint,
        "kind": row.kind,
        "decision": row.decision,
        "model": row.model,
        "factor": row.factor,
        "title": row.title,
        "change": {
            "identity_key": row.identity_key,
            "profile": row.profile.to_dict() if row.profile else None,
            "previous_favorite": row.previous_favorite.to_dict() if row.previous_favorite else None,
            "test_experiment_id": row.test_experiment_id,
        },
        "undoes": row.undoes,
        "channel": row.channel,
        "gateway_receipt": row.receipt,
    }


def _append(writer: LearningRecordWriter, row: ProposalDecision) -> bool:
    # No primary model or settings: the row is not evidence about a picture, and no reader may count it as one.
    return writer.append_record(
        LearningRecord(
            run_id=row.decision_id,
            timestamp=row.timestamp,
            base_config={},
            variant_configs=[],
            randomizer_mode="",
            randomizer_plan_size=0,
            primary_model="",
            primary_sampler="",
            primary_scheduler="",
            primary_steps=0,
            primary_cfg_scale=0.0,
            metadata=_metadata(row),
        )
    )


def _ref(value: Any) -> ProfileRef | None:
    return None if value is None else ProfileRef.from_dict(value)


def _parse(row: Mapping[str, Any]) -> ProposalDecision | None:
    metadata = row.get("metadata")
    if not isinstance(metadata, Mapping) or metadata.get("record_kind") != PROPOSAL_DECISION_KIND:
        return None
    change = metadata.get("change")
    change = change if isinstance(change, Mapping) else {}
    decision = str(metadata.get("decision") or "")
    if decision not in DECISIONS or not metadata.get("proposal_id"):
        return None
    try:
        profile, previous = _ref(change.get("profile")), _ref(change.get("previous_favorite"))
    except ProfileError:
        return None
    return ProposalDecision(
        decision_id=str(row.get("run_id") or ""),
        timestamp=str(row.get("timestamp") or ""),
        proposal_id=str(metadata["proposal_id"]),
        evidence_fingerprint=str(metadata.get("evidence_fingerprint") or ""),
        kind=str(metadata.get("kind") or ""),
        decision=decision,
        model=str(metadata.get("model") or ""),
        factor=str(metadata.get("factor") or ""),
        title=str(metadata.get("title") or ""),
        identity_key=str(change.get("identity_key") or ""),
        profile=profile,
        previous_favorite=previous,
        undoes=str(metadata.get("undoes") or ""),
        channel=str(metadata.get("channel") or ""),
        receipt=str(metadata.get("gateway_receipt") or ""),
        test_experiment_id=str(change.get("test_experiment_id") or ""),
    )


def read_decisions(records_path: str | os.PathLike[str]) -> tuple[ProposalDecision, ...]:
    """Every recorded act, in append order (read-only; unreadable lines are skipped)."""

    path = Path(records_path)
    if not path.is_file():
        return ()
    found = []
    with evidence_file_lock(path), open(path, encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if PROPOSAL_DECISION_KIND not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, Mapping) and (parsed := _parse(row)) is not None:
                found.append(parsed)
    return tuple(found)


def _hidden_by_owner(proposal: Proposal, latest: Mapping[str, ProposalDecision]) -> bool:
    last = latest.get(proposal.proposal_id)
    if last is None:
        return False
    if last.decision == NEVER:
        return True
    if last.evidence_fingerprint != proposal.fingerprint:
        return False
    return last.decision == NOT_NOW or (last.decision == ACCEPTED and last.kind == KIND_PROMPT_NOTE)


def _testing(
    proposal: Proposal, decisions: Sequence[ProposalDecision], open_tests: Collection[str]
) -> bool:
    """A test card whose recorded test (the latest queued for it) is not closed yet: it is in To rate, not a suggestion."""

    if proposal.kind != KIND_TEST_THIS or not open_tests:
        return False
    queued = [
        row.test_experiment_id
        for row in decisions
        if row.proposal_id == proposal.proposal_id
        and row.decision == ACCEPTED
        and row.test_experiment_id
    ]
    return bool(queued) and queued[-1] in open_tests


def visible_proposals(
    proposals: Iterable[Proposal],
    decisions: Sequence[ProposalDecision],
    open_tests: Collection[str] = (),
) -> tuple[Proposal, ...]:
    """The proposals the owner has not put aside, in the digest's order.

    "Never" hides a proposal for its model and factor until Restore. "Not now", and a noted prompt note, hide it until
    its fingerprint changes (or Restore). A make-default is not hidden by having been accepted: the digest omits it
    while it is the recipe, and offers it again after an Undo or another favourite. A test card whose queued test is
    in ``open_tests`` (not closed yet) is left out: the test is rated under To rate, and a second one would repeat it.
    """

    latest = {row.proposal_id: row for row in decisions}
    return tuple(
        proposal
        for proposal in proposals
        if not _hidden_by_owner(proposal, latest) and not _testing(proposal, decisions, open_tests)
    )


def put_aside(
    proposals: Iterable[Proposal], decisions: Sequence[ProposalDecision]
) -> tuple[Proposal, ...]:
    """The proposals Not now or Never hides (what "Restore" brings back)."""

    latest = {row.proposal_id: row for row in decisions}
    return tuple(p for p in proposals if _hidden_by_owner(p, latest))


# -- acts ---------------------------------------------------------------------------------------------------------


def _row(proposal: Proposal, decision: str, **fields: Any) -> ProposalDecision:
    return ProposalDecision(
        decision_id=str(uuid.uuid4()),
        proposal_id=proposal.proposal_id,
        evidence_fingerprint=proposal.fingerprint,
        kind=proposal.kind,
        decision=decision,
        model=proposal.model,
        factor=proposal.factor,
        title=proposal.title,
        **fields,
    )


def dismiss(
    writer: LearningRecordWriter,
    proposal: Proposal,
    decision: str,
    *,
    channel: str = CHANNEL_DESKTOP,
    receipt: str = "",
    clock: Callable[[], str] = _now,
) -> Outcome:
    """Record "Not now" or "Never". Nothing but the row is written."""

    if decision not in (NOT_NOW, NEVER):
        raise DecisionRefused("Only Not now or Never can be recorded this way.")
    if decision == NEVER and proposal.kind == KIND_FINISH_OR_CLOSE:
        raise DecisionRefused(NEVER_FINISH)
    row = _row(proposal, decision, timestamp=clock(), channel=channel, receipt=receipt)
    if not _append(writer, row):
        raise DecisionNotRecorded("Not saved: the decision could not be written. See the log.")
    until = "until the evidence changes" if decision == NOT_NOW else "for this model and factor"
    return Outcome(row, f"Recorded. The card stays hidden {until}.")


def restore(
    writer: LearningRecordWriter,
    proposals: Sequence[Proposal],
    *,
    channel: str = CHANNEL_DESKTOP,
    receipt: str = "",
    clock: Callable[[], str] = _now,
) -> Outcome:
    """Show every card in ``proposals`` again (each gets one ``restored`` row; nothing else is written)."""

    if not proposals:
        raise DecisionRefused("Nothing is hidden now.")
    row = None
    for index, proposal in enumerate(proposals):
        row = _row(
            proposal,
            RESTORED,
            timestamp=clock(),
            channel=channel,
            receipt=receipt if index == 0 else "",
        )
        if not _append(writer, row):
            raise DecisionNotRecorded(
                "Not restored: the decision could not be written. See the log."
            )
    assert row is not None
    return Outcome(row, f"{len(proposals)} card(s) are shown again.")


def recorded_by(decisions: Sequence[ProposalDecision], receipt: str) -> ProposalDecision | None:
    """The row a phone act already wrote under ``receipt``, so a replayed receipt writes nothing more."""

    return next((row for row in decisions if receipt and row.receipt == receipt), None)


def record_test(
    writer: LearningRecordWriter,
    proposal: Proposal,
    experiment_id: str,
    *,
    channel: str = CHANNEL_PHONE,
    receipt: str = "",
    clock: Callable[[], str] = _now,
) -> Outcome:
    """Record that the test a ``test_this`` card suggested was queued. Queueing is the caller's, already done;
    nothing but the row is written, once per receipt."""

    if proposal.kind != KIND_TEST_THIS:
        raise DecisionRefused("Only a test card records a queued test.")
    with evidence_file_lock(writer.records_path):
        done = recorded_by(read_decisions(writer.records_path), receipt)
        if done is not None:
            return Outcome(done, "Already recorded.")
        row = _row(
            proposal,
            ACCEPTED,
            timestamp=clock(),
            channel=channel,
            receipt=receipt,
            test_experiment_id=experiment_id,
        )
        if not _append(writer, row):
            raise DecisionNotRecorded("The test is queued, but that could not be recorded.")
    return Outcome(row, "The test is queued.")


def accept(
    writer: LearningRecordWriter,
    shown: Proposal,
    *,
    load: Callable[[], Digest],
    profiles: GenerationProfileService,
    rating_rows: Callable[[], Sequence[Mapping[str, Any]]],
    confirmed: bool,
    catalogs: Mapping[str, Any] | None = None,
    channel: str = CHANNEL_DESKTOP,
    receipt: str = "",
    clock: Callable[[], str] = _now,
) -> Outcome:
    """Accept ``shown`` after deriving the digest again; a changed card is refused.

    ``load`` and ``rating_rows`` must read the same sources the card came from. ``confirmed`` is the owner's own yes.
    """

    if confirmed is not True:
        raise DecisionRefused("Explicit confirmation is required.")
    if shown.kind not in (KIND_MAKE_DEFAULT, KIND_PROMPT_NOTE):
        raise DecisionRefused("This card cannot be accepted here yet.")
    current = next((p for p in load().proposals if p.proposal_id == shown.proposal_id), None)
    if (
        current is None
        or current.fingerprint != shown.fingerprint
        or current.previous_favorite != shown.previous_favorite
    ):
        raise DecisionRefused(STALE)

    if current.kind == KIND_PROMPT_NOTE:
        row = _row(current, ACCEPTED, timestamp=clock(), channel=channel, receipt=receipt)
        if not _append(writer, row):
            raise DecisionNotRecorded("Not noted: the decision could not be written. See the log.")
        return Outcome(row, "Noted. No PromptPack or setting changed.")

    if current.evidence_class != CLASS_CONTROLLED:  # the digest never builds one (OD-L1)
        raise DecisionRefused("Only controlled evidence can make a recipe.")
    with evidence_file_lock(writer.records_path):
        try:
            return _make_default(
                writer,
                current,
                profiles,
                rating_rows,
                catalogs,
                clock=clock,
                channel=channel,
                receipt=receipt,
            )
        except (ProfileError, ProfileStoreError, OSError) as exc:
            raise DecisionRefused(f"The recipe was not changed. {exc}") from exc


def _make_default(
    writer: LearningRecordWriter,
    proposal: Proposal,
    profiles: GenerationProfileService,
    rating_rows: Callable[[], Sequence[Mapping[str, Any]]],
    catalogs: Mapping[str, Any] | None,
    *,
    clock: Callable[[], str],
    channel: str,
    receipt: str,
) -> Outcome:
    store = profiles.store
    model_name = proposal.model_name or proposal.model
    identity = profiles.resolve(model_name).identity
    if identity.key != proposal.identity_key:
        raise DecisionRefused(STALE)
    settings = dict(proposal.settings)
    shown = ", ".join(f"{name}={value}" for name, value in proposal.settings)

    ref = proposal.profile
    if ref is None:
        publisher = ProfilePublicationService(store, profiles)  # type: ignore[arg-type]
        rows = rating_rows()
        publication = publisher.evaluate(rows, model_name, catalogs=catalogs)
        if not publication.ready or publication.settings != settings:
            raise DecisionRefused(STALE)
        ref = publisher.publish(
            publication,
            rows,
            model_name,
            name=f"Learned {shown}",
            confirmed=True,
            catalogs=catalogs,
        ).ref

    profile = store.load(ref)
    # A Learning favourite follows the lineage's latest revision, so that revision is what would become the recipe.
    latest = store.load(ProfileRef(KIND_LEARNING, ref.profile_id))
    if profile is None or latest is None or dict(profile.settings) != settings:
        raise DecisionRefused(STALE)
    if dict(latest.settings) != settings:
        raise DecisionRefused(
            "The recipe was not changed: a newer revision of that Learning profile has other settings, and a "
            "favourite follows the newest one."
        )

    previous = store.favorite_for(identity.key)
    profiles.set_favorite(model_name, latest.ref)
    preferred, _missing = profiles.preferred_ref(identity)
    if preferred != latest.ref:
        if not _restore(profiles, identity.key, previous):
            raise DecisionRefused(
                f"The favourite for {proposal.model} was changed and could not be put back. Check it in the "
                "Pipeline tab."
            )
        raise DecisionRefused(
            "The recipe was not changed: that profile would not be applied to this model."
        )

    row = _row(
        proposal,
        ACCEPTED,
        timestamp=clock(),
        identity_key=identity.key,
        profile=latest.ref,
        previous_favorite=previous,
        channel=channel,
        receipt=receipt,
    )
    if not _append(writer, row):
        if _restore(profiles, identity.key, previous):
            raise DecisionNotRecorded(
                "Not accepted: the decision could not be written, so the previous favourite was put back. See the log."
            )
        raise DecisionNotRecorded(
            f"The favourite for {proposal.model} WAS changed to {latest.name}, but it could not be recorded or put "
            "back. Check this model's favourite in the Pipeline tab."
        )
    return Outcome(row, f"{latest.name} is now the recipe for {proposal.model}.")


def _restore(profiles: GenerationProfileService, identity_key: str, ref: ProfileRef | None) -> bool:
    try:
        profiles.store.set_favorite(identity_key, ref)
    except (ProfileStoreError, OSError):
        log.error("The previous favourite could not be put back", exc_info=True)
        return False
    return True


def undoable(decisions: Sequence[ProposalDecision]) -> dict[str, ProposalDecision]:
    """``decision_id`` -> the accepted change that can be undone: each model's latest one not already undone."""

    undone = {row.undoes for row in decisions if row.decision == UNDONE}
    latest: dict[str, ProposalDecision] = {}
    for row in decisions:
        if (
            row.kind == KIND_MAKE_DEFAULT
            and row.decision == ACCEPTED
            and row.profile is not None
            and row.decision_id not in undone
        ):
            latest[row.identity_key] = row
    return {row.decision_id: row for row in latest.values()}


def undo(
    writer: LearningRecordWriter,
    decision_id: str,
    *,
    profiles: GenerationProfileService,
    confirmed: bool,
    channel: str = CHANNEL_DESKTOP,
    receipt: str = "",
    clock: Callable[[], str] = _now,
) -> Outcome:
    """Put back the favourite one accepted change replaced, and record that. No profile revision is deleted."""

    if confirmed is not True:
        raise DecisionRefused("Explicit confirmation is required.")
    with evidence_file_lock(writer.records_path):
        try:
            accepted = undoable(read_decisions(writer.records_path)).get(decision_id)
            if accepted is None or accepted.profile is None:
                raise DecisionRefused(
                    "That change cannot be undone: it was already undone, or a later one replaced it."
                )
            store = profiles.store
            current = store.favorite_for(accepted.identity_key)
            if current is None or (current.kind, current.profile_id) != (
                accepted.profile.kind,
                accepted.profile.profile_id,
            ):
                raise DecisionRefused(
                    "Nothing was changed: this model's favourite is no longer the one that change set."
                )
            previous = accepted.previous_favorite
            store.set_favorite(accepted.identity_key, previous)
        except (ProfileStoreError, OSError) as exc:
            raise DecisionRefused(f"The favourite was not changed. {exc}") from exc

        row = ProposalDecision(
            decision_id=str(uuid.uuid4()),
            timestamp=clock(),
            proposal_id=accepted.proposal_id,
            evidence_fingerprint=accepted.evidence_fingerprint,
            kind=accepted.kind,
            decision=UNDONE,
            model=accepted.model,
            factor=accepted.factor,
            title=accepted.title,
            identity_key=accepted.identity_key,
            profile=accepted.profile,
            previous_favorite=previous,
            undoes=accepted.decision_id,
            channel=channel,
            receipt=receipt,
        )
        if not _append(writer, row):
            if _restore(profiles, accepted.identity_key, current):
                raise DecisionNotRecorded(
                    "Not undone: the Undo could not be written, so the favourite is unchanged. See the log."
                )
            raise DecisionNotRecorded(
                "The previous favourite WAS restored, but the Undo could not be recorded. See the log."
            )

    if previous is None:
        message = f"Undone: {accepted.model} has no favourite again."
    elif profiles.get(previous) is None:
        message = f"Undone: {accepted.model}'s previous favourite is back, but that profile can no longer be read."
    else:
        message = f"Undone: {accepted.model}'s previous favourite is back."
    return Outcome(row, message)
