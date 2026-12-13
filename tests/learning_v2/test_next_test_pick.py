"""AUDIT-22D: the shared next-test list and AI pick (no Tk, no model)."""

from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from src.ai_assist import framing
from src.ai_assist.contracts import AssistRequest, SuggestionKind
from src.ai_assist.next_test_frame import MAX_EVIDENCE_CHARS
from src.learning import next_test_pick as pick_module
from src.learning.ai_evidence_summary import build_ai_summary, candidate_id
from src.learning.next_test_pick import (
    NextTestPicks,
    build_pick_request,
    evidence_text,
    planning_context_for,
    shown_actions,
)
from tests.learning_v2.intelligence_fixtures_830 import (
    BASELINE,
    MODEL,
    NOTE,
    PROMPT,
    RESOURCES,
    make_context,
    rating_rows,
    resolver,
    run,
)
from tests.learning_v2.next_test_pick_fakes import REASON, FakeAi, answer_json


def reader(tmp_path, **kwargs):
    """One screen's own derivation of the same saved evidence."""
    return run(tmp_path, **kwargs)[0]


def ask(picks, ai, report, fresh=None):
    answers = []
    picks.ask(ai, report, recheck=lambda then: then(fresh or report), on_answer=answers.append)
    return answers


def test_request_offers_only_shown_ready_actions_and_no_authored_text(tmp_path):
    report = reader(tmp_path, rows=rating_rows("orphan"))
    prepared = build_pick_request(report)

    ready = [candidate_id(a) for a in shown_actions(report) if a.executable]
    assert list(prepared.request.pick_ids) == ready and ready
    assert prepared.request.content_class == "sensitive"
    prompt = framing.render_prompt(prepared.request)
    for private in (PROMPT, NOTE, "lighthouse", MODEL):
        assert private not in prompt
    assert build_pick_request(report).request.evidence_text == prepared.request.evidence_text


def test_nothing_is_offered_when_no_shown_action_is_ready(tmp_path):
    report = reader(tmp_path, context=make_context(sha=None))
    ai = FakeAi()

    assert build_pick_request(report) is None
    [answer] = ask(NextTestPicks(), ai, report)
    assert answer.message == pick_module.NOTHING_TO_CHOOSE and not ai.sent


def test_largest_summary_still_fits_and_keeps_every_offered_id(tmp_path):
    token = "t" * 64
    summary = build_ai_summary(reader(tmp_path))
    row = dict(summary["candidates"][0], reasons=[token] * 40, addresses=token)
    summary["candidates"] = [dict(row, id=f"cand-{index:016x}") for index in range(12)]
    group = {
        "id": token,
        "setting": token,
        "category": token,
        "verdict": token,
        "experiments": 10**6,
        "ratings": 10**6,
        "values": 10**6,
        "margin": 12345.67,
    }
    summary["preference"]["groups"] = [group] * 8
    summary["coverage"] = {f"{index:064d}": token for index in range(40)}
    ids = [f"cand-{index:016x}" for index in range(4)]

    text, offered = evidence_text(summary, ids)

    assert len(text) <= MAX_EVIDENCE_CHARS and list(offered) == ids
    assert all(item in text for item in ids)
    assert evidence_text(summary, ids) == (text, offered)
    request = AssistRequest(
        "big", SuggestionKind.NEXT_TEST_PICK, pick_ids=offered, evidence_text=text
    )
    # 4096 tokens of context, 768 kept for the answer, at no less than two characters a token.
    assert len(framing.render_prompt(request)) <= (4096 - 768) * 2


def test_two_readers_of_the_same_evidence_send_one_request_and_see_one_pick(tmp_path):
    picks, ai = NextTestPicks(), FakeAi()
    first, second = reader(tmp_path), reader(tmp_path)
    one, two = ask(picks, ai, first), ask(picks, ai, second)  # the second joins the open one

    assert len(ai.sent) == 1 and picks.asking(second) and not one and not two
    ai.reply()

    assert one[0].pick == two[0].pick == picks.pick_for(reader(tmp_path))
    assert one[0].pick.action_id == first.actions.primary.action_id
    assert one[0].pick.reason == REASON and "Preview" in one[0].pick.provider_label
    third = ask(picks, ai, reader(tmp_path))
    assert len(ai.sent) == 1 and third[0].pick == one[0].pick and not picks.asking(first)


def test_changed_evidence_drops_the_pick_for_both_readers(tmp_path):
    picks, ai = NextTestPicks(), FakeAi()
    old = reader(tmp_path)
    ask(picks, ai, old)
    ai.reply()
    changed = reader(tmp_path, rows=rating_rows("orphan"))
    assert changed.fingerprint != old.fingerprint

    assert picks.pick_for(changed) is None
    assert picks.pick_for(old) is None  # dropped, not only hidden
    ask(picks, ai, changed)
    assert len(ai.sent) == 2


@pytest.mark.parametrize("became", ["changed", "ineligible", "unreadable"])
def test_an_answer_that_is_no_longer_true_marks_nothing(tmp_path, became):
    picks, ai = NextTestPicks(), FakeAi()
    report = reader(tmp_path)
    if became == "changed":
        fresh = reader(tmp_path, rows=rating_rows("orphan"))
    elif became == "ineligible":
        fresh = reader(tmp_path, context=make_context(sha=None))
    else:
        fresh = None
    answers = []
    picks.ask(ai, report, recheck=lambda then: then(fresh), on_answer=answers.append)
    ai.reply()

    assert answers[0].pick is None and picks.pick_for(report) is None
    expected = "RECHECK_FAILED" if became == "unreadable" else "NOT_USABLE"
    assert answers[0].message == getattr(pick_module, expected)


def test_a_failing_recheck_still_answers_every_reader(tmp_path):
    picks, ai = NextTestPicks(), FakeAi()
    report = reader(tmp_path)
    answers = []

    def broken(_then):
        raise ValueError("catalog changed")

    picks.ask(ai, report, recheck=broken, on_answer=answers.append)
    ai.reply()

    assert answers[0].message == pick_module.RECHECK_FAILED and not picks.asking(report)


@pytest.mark.parametrize(
    "raw",
    [answer_json("cand-0000000000000000"), '{"candidate": 1}', "do the first one"],
)
def test_an_id_that_was_not_offered_or_a_wrong_shape_marks_nothing(tmp_path, raw):
    picks, ai = NextTestPicks(), FakeAi()
    report = reader(tmp_path)
    answers = ask(picks, ai, report)
    ai.reply(raw)

    assert answers[0].pick is None and "failed validation" in answers[0].message
    assert picks.pick_for(report) is None and not picks.asking(report)


def test_refusals_are_said_in_the_apps_words_and_send_nothing(tmp_path):
    report = reader(tmp_path)
    busy = FakeAi(unavailable="Generation is running.")

    assert ask(NextTestPicks(), busy, report)[0].message == "Generation is running."
    assert ask(NextTestPicks(), None, report)[0].message == pick_module.UNAVAILABLE
    refused = ask(NextTestPicks(), FakeAi(accept=False), report)[0]
    assert "Another AI request" in refused.message and refused.pick is None
    assert not busy.sent


def test_neither_the_summary_nor_the_answer_is_logged(tmp_path, caplog):
    report = reader(tmp_path)
    picks, ai = NextTestPicks(), FakeAi()
    with caplog.at_level(logging.DEBUG):
        ask(picks, ai, report)
        ai.reply()

    request = ai.sent[0][0]
    for private in (REASON, request.evidence_text, *request.pick_ids, PROMPT):
        assert private not in caplog.text


def test_the_shared_context_carries_the_checkpoint_variant():
    context = planning_context_for(
        f"folder/{MODEL}",
        BASELINE,
        RESOURCES,
        variant="turbo",
        catalog=make_context().catalog,
        resolver=resolver(),
    )

    assert context.variant == "turbo" and context.target.identity.sha256


def test_evidence_that_changed_while_ai_answered_marks_nothing_even_if_the_action_survives(
    tmp_path,
):
    picks, ai = NextTestPicks(), FakeAi()
    report = reader(tmp_path)
    fresh = replace(report, fingerprint="other-evidence")
    answers = []
    picks.ask(ai, report, recheck=lambda then: then(fresh), on_answer=answers.append)
    ai.reply()

    assert answers[0].pick is None and answers[0].message == pick_module.NOT_USABLE
    assert picks.pick_for(fresh) is None and picks.pick_for(report) is None
