"""LEARNED-3+4: which cards are hidden (open test, Not now, Never), Restore, and no Never on finish-or-close.

Hermetic: temp records only; no backend, model, GPU or network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.learning import learning_digest as ld
from src.learning import proposal_decisions as acts
from src.learning.learning_record import LearningRecordWriter


def _card(kind: str, name: str, fingerprint: str = "f1") -> ld.Proposal:
    return ld.Proposal(
        proposal_id=name,
        kind=kind,
        title=name,
        reasons=(),
        changes="",
        fingerprint=fingerprint,
        evidence_class="controlled",
        limitation="",
        model="m",
        factor="cfg_scale",
    )


def _row(card: ld.Proposal, decision: str, **fields) -> acts.ProposalDecision:
    return acts.ProposalDecision(
        decision_id=f"{card.proposal_id}-{decision}",
        proposal_id=card.proposal_id,
        kind=card.kind,
        decision=decision,
        evidence_fingerprint=card.fingerprint,
        timestamp="2026-12-19T10:00:00Z",
        **fields,
    )


def test_a_test_card_with_a_queued_open_test_is_hidden_until_the_test_closes() -> None:
    card = _card(ld.KIND_TEST_THIS, "t1")
    other = _card(ld.KIND_TEST_THIS, "t2")
    rows = (_row(card, acts.ACCEPTED, test_experiment_id="exp-9"),)

    assert acts.visible_proposals([card, other], rows) == (card, other)
    assert acts.visible_proposals([card, other], rows, open_tests={"exp-9"}) == (other,)
    assert acts.visible_proposals([card, other], rows, open_tests={"exp-1"}) == (card, other)


def test_not_now_and_never_hide_and_put_aside_counts_them() -> None:
    a, b, c = (_card(ld.KIND_MAKE_DEFAULT, n) for n in "abc")
    rows = (_row(a, acts.NOT_NOW), _row(b, acts.NEVER))

    assert acts.visible_proposals([a, b, c], rows) == (c,)
    assert acts.put_aside([a, b, c], rows) == (a, b)


def test_not_now_returns_when_the_evidence_changes_but_never_does_not() -> None:
    a = _card(ld.KIND_MAKE_DEFAULT, "a")
    b = _card(ld.KIND_MAKE_DEFAULT, "b")
    rows = (_row(a, acts.NOT_NOW), _row(b, acts.NEVER))
    changed = [_card(ld.KIND_MAKE_DEFAULT, "a", "f2"), _card(ld.KIND_MAKE_DEFAULT, "b", "f2")]

    assert [p.proposal_id for p in acts.visible_proposals(changed, rows)] == ["a"]


def test_restore_shows_every_hidden_card_again_and_says_when_nothing_is_hidden(
    tmp_path: Path,
) -> None:
    writer = LearningRecordWriter(tmp_path / "learning_records.jsonl")
    a = _card(ld.KIND_MAKE_DEFAULT, "a")
    b = _card(ld.KIND_PROMPT_NOTE, "b")
    acts.dismiss(writer, a, acts.NOT_NOW)
    acts.dismiss(writer, b, acts.NEVER)
    decisions = acts.read_decisions(tmp_path / "learning_records.jsonl")
    hidden = acts.put_aside([a, b], decisions)
    assert hidden == (a, b)

    acts.restore(writer, hidden, channel="phone")
    decisions = acts.read_decisions(tmp_path / "learning_records.jsonl")

    assert acts.visible_proposals([a, b], decisions) == (a, b)
    assert acts.put_aside([a, b], decisions) == ()
    assert [r.decision for r in decisions].count(acts.RESTORED) == 2
    with pytest.raises(acts.DecisionRefused, match="Nothing is hidden"):
        acts.restore(writer, (), channel="phone")


def test_never_is_refused_on_a_finish_or_close_card_but_not_now_is_allowed(
    tmp_path: Path,
) -> None:
    writer = LearningRecordWriter(tmp_path / "learning_records.jsonl")
    card = _card(ld.KIND_FINISH_OR_CLOSE, "fin")

    with pytest.raises(acts.DecisionRefused):
        acts.dismiss(writer, card, acts.NEVER)
    assert acts.read_decisions(tmp_path / "learning_records.jsonl") == ()
    acts.dismiss(writer, card, acts.NOT_NOW)
    assert len(acts.read_decisions(tmp_path / "learning_records.jsonl")) == 1
