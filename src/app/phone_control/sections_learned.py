"""The ``learned`` catalog section (LEARN-LOOP LOOP-3, design 6.3): the proposal cards and "What changed", for the
phone.

Pure. It words what ``LearningLoop.load`` derived (the digest's cards the owner has not put aside, and the journal) and
adds no rule of its own: what a card may do follows its kind, so observational evidence only ever offers a test or a
note (OD-L1). Each card says what would change, why, and on how much evidence. No path crosses.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any

from src.app.phone_control.plan import Section
from src.app.review_gateway_protocol import encode_json
from src.gui.controllers.learning_loop_loader import LoopView
from src.learning import decision_rates as rates
from src.learning import proposal_decisions as acts
from src.learning.intelligence_contracts import digest
from src.learning.learning_digest import (
    KIND_FINISH_OR_CLOSE,
    KIND_MAKE_DEFAULT,
    KIND_PROMPT_NOTE,
    KIND_TEST_THIS,
    MAX_TEST_IMAGES,
    Proposal,
)
from src.learning.learning_journal import SCOPE_TEXT, JournalEntry, local_date
from src.utils.checkpoint_identity import checkpoint_key

#: Transport bounds. The phone shows the first three cards; the rest are behind "More".
MAX_CARDS = 12
MAX_CHANGES = 5
MAX_WHY = 3
MAX_SECTION_BYTES = 60 * 1024 - 512

ACT_ACCEPT = "accept"
ACT_TEST = "test"
ACT_NOT_NOW = "not_now"
ACT_NEVER = "never"
ACT_UNDO = "undo"
ACT_RESTORE = "restore"  # LEARNED-4: show the cards Not now and Never put aside again

#: What each kind of card offers beside Not now and Never.
_FIRST_ACT = {
    KIND_MAKE_DEFAULT: (ACT_ACCEPT,),
    KIND_PROMPT_NOTE: (ACT_ACCEPT,),
    KIND_TEST_THIS: (ACT_TEST,),
    KIND_FINISH_OR_CLOSE: (),
}
#: The recipe factors a phone test can vary, by their P6 names. A model-level card leaves the choice to the owner.
TEST_VARIABLES = {
    rates.FACTOR_CFG: "cfg_scale",
    rates.FACTOR_STEPS: "steps",
    rates.FACTOR_SAMPLER: "sampler",
}
_SETTING_WORDS = {
    "cfg_scale": "CFG",
    "steps": "Steps",
    "sampler_name": "Sampler",
    "scheduler": "Scheduler",
    "vae": "VAE",
    "width": "Width",
    "height": "Height",
}
_SETTING = re.compile(rf"\b({'|'.join(_SETTING_WORDS)})=")
_OUT_OF_FIVE = re.compile(r"(?<=\d)/5\b")
_SLASHES = re.compile(r"[\\/]+")


def words(text: Any, limit: int) -> str:
    """One plain line for the phone: settings by their names, "4.50 out of 5", and no slashes (they read as paths)."""

    found = _SETTING.sub(lambda match: _SETTING_WORDS[match[1]] + " ", str(text or ""))
    found = _OUT_OF_FIVE.sub(" out of 5", found)
    found = " ".join(_SLASHES.sub("-", found).split())
    return found if len(found) <= limit else found[: limit - 1].rstrip() + "…"


def card_revision(proposal: Proposal) -> str:
    """What the phone's act names: the card's claim and the favourite it would replace. Either changing makes the
    shown card stale."""

    previous = proposal.previous_favorite
    return digest([proposal.fingerprint, previous.to_dict() if previous else None])[:24]


def model_label(model: str) -> str:
    return words(PureWindowsPath(model).name, 120)


#: LEARN-PHONE-OPEN: what the finish-or-close card says the phone can do, for a gateway that takes the open block.
OPEN_WILL = (
    "From here you can send an experiment that awaits ratings to To rate and rate it blind, or close a finished one. "
    "Every close is confirmed and nothing is deleted; Undo is under Closed from the phone."
)


def _will(proposal: Proposal, *, phone_open: bool = False) -> str:
    if proposal.kind == KIND_TEST_THIS:
        return (
            f"Test it prepares at most {MAX_TEST_IMAGES} pictures from one picture made with this model; queueing "
            "them is a separate confirm. No setting changes unless your ratings later earn a make-default card."
        )
    if proposal.kind == KIND_FINISH_OR_CLOSE:
        if phone_open:
            return OPEN_WILL
        return (
            "Nothing changes from here: rate or close these on the PC, in the Learning tab. A phone test is rated "
            "under More, To rate."
        )
    if proposal.kind == KIND_MAKE_DEFAULT:
        return words(f"{proposal.changes} You can undo it under What changed.", 300)
    return words(proposal.changes, 300)


def _why(proposal: Proposal) -> list[str]:
    reasons = [words(reason, 300) for reason in proposal.reasons]
    if len(reasons) <= MAX_WHY:
        return reasons
    return [*reasons[: MAX_WHY - 1], f"And {len(reasons) - MAX_WHY + 1} more on the PC."]


def _card(
    proposal: Proposal,
    tested: str,
    open_block: Mapping[str, Any] | None = None,
    starts: Sequence[Any] | None = None,
) -> dict[str, Any]:
    card: dict[str, Any] = {
        "id": proposal.proposal_id,
        "revision": card_revision(proposal),
        "kind": proposal.kind,
        "title": words(proposal.title, 160),
        "will": _will(proposal, phone_open=open_block is not None),
        "why": _why(proposal),
        "evidence": words(proposal.evidence, 120),
        "evidence_class": proposal.evidence_class,
        "limitation": words(proposal.limitation, 300),
        "acts": [
            *_FIRST_ACT.get(proposal.kind, ()),
            ACT_NOT_NOW,
            # LEARNED-4: Never would hide every open experiment for good (the card has no model or factor).
            *(() if proposal.kind == KIND_FINISH_OR_CLOSE else (ACT_NEVER,)),
        ],
    }
    if proposal.kind == KIND_TEST_THIS:
        card["test"] = {
            "model": model_label(proposal.model),
            "model_key": words(checkpoint_key(proposal.model), 120),
            "variable": TEST_VARIABLES.get(proposal.factor, ""),
        }
        if starts is not None:
            # LEARNED-2: the PC's proven start pictures, newest first; none means the card cannot be tested yet.
            card["test"]["starts"] = [found.wire() for found in starts]
    if tested:
        card["tested"] = tested
    if open_block is not None and proposal.kind == KIND_FINISH_OR_CLOSE:
        card["open"] = dict(open_block)
    return card


def _tested(decisions: Sequence[acts.ProposalDecision]) -> dict[str, str]:
    """``proposal id -> date`` of the latest test queued for it."""

    return {
        row.proposal_id: local_date(row.timestamp)
        for row in decisions
        if row.decision == acts.ACCEPTED and row.kind == KIND_TEST_THIS and row.test_experiment_id
    }


def _change(entry: JournalEntry, proposal_id: str) -> dict[str, Any]:
    return {
        "id": entry.decision_id,
        "proposal": proposal_id,
        "headline": words(entry.headline, 240),
        "because": words(entry.because, 400),
        "keep": words(entry.keep.text, 400) if entry.keep else "",
        "undo": entry.undoable,
    }


def learned_section(
    view: LoopView,
    decisions: Sequence[acts.ProposalDecision],
    *,
    open_block: Mapping[str, Any] | None = None,
    closed: Sequence[Mapping[str, Any]] | None = None,
    starts: Mapping[str, Sequence[Any]] | None = None,
) -> Section:
    """``starts`` (proposal id -> proven start pictures, LEARNED-2) is given when the PC could look; ``open_block`` (the finish-or-close card's experiments) and ``closed`` (closes made from the phone, to undo)
    are given only for a gateway that lists ``learning_open``; without them the section is as LOOP-3 sent it."""

    tested = _tested(decisions)
    proposals = {row.decision_id: row.proposal_id for row in decisions}
    cards = [
        _card(
            found,
            tested.get(found.proposal_id, ""),
            open_block,
            None if starts is None else starts.get(found.proposal_id),
        )
        for found in view.proposals[:MAX_CARDS]
    ]
    body: dict[str, Any] = {
        "scope": words(SCOPE_TEXT, 400),
        "cards": cards,
        "more": len(view.proposals) - len(cards),
        "hidden": view.hidden,
        "changes": [
            _change(entry, proposals[entry.decision_id])
            for entry in view.journal[:MAX_CHANGES]
            if entry.decision_id in proposals
        ],
        "problems": [words(problem, 200) for problem in view.problems[:2]],
    }
    if closed is not None:
        body["closed"] = [dict(item) for item in closed]
    while body["cards"] and len(encode_json(body)) > MAX_SECTION_BYTES:
        body["cards"].pop()
        body["more"] += 1
    return Section("learned", body, truncated=body["more"] > 0)


__all__ = [
    "ACT_ACCEPT",
    "ACT_NEVER",
    "ACT_NOT_NOW",
    "ACT_RESTORE",
    "ACT_TEST",
    "ACT_UNDO",
    "MAX_CARDS",
    "MAX_CHANGES",
    "TEST_VARIABLES",
    "card_revision",
    "learned_section",
    "model_label",
    "words",
]
