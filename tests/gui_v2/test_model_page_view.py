"""MODEL-PAGE part 2: the wording of one model's page. Every fact here is made up."""

from __future__ import annotations

import subprocess
import sys

from src.gui_v2.model_page_view import (
    BEST,
    FAILS,
    NEXT,
    SPEED,
    WORTH,
    NextTest,
    build_page,
    message_page,
    next_test_of,
    select_record,
)
from src.gui_v2.next_test_view import NextTestCard, NextTestView
from src.learning import model_facts as mf
from src.learning.model_run_history import FailureGroup


def fact(value, source="made-up source", date="2026-12-01", **extra) -> mf.Fact:
    return mf.Fact(value, source, date, **extra)


def record(**answers) -> mf.ModelRecord:
    return mf.ModelRecord(
        "alpha",
        "Alpha",
        sha256=answers.pop("sha256", ""),
        features=answers.pop("features", {}),
        **{name: mf.Answer(tuple(facts)) for name, facts in answers.items()},
    )


def block(page, key):
    return next(b for b in page.blocks if b.key == key)


def text(page, key):
    found = block(page, key)
    return "\n".join((*found.lines, *found.more))


def test_the_page_has_the_five_questions_in_order():
    page = build_page(record(), NextTest("Nothing yet."))
    assert [b.key for b in page.blocks] == [WORTH, BEST, SPEED, FAILS, NEXT]
    assert all(b.heading and b.lines for b in page.blocks)


def test_what_no_source_says_is_not_known_and_never_a_zero():
    page = build_page(record())
    for key in (WORTH, BEST, SPEED, FAILS):
        assert "not known" in text(page, key)
        assert "0" not in text(page, key)


def test_no_decisions_is_said_in_words():
    assert "Keep rate: not known (no keep or delete decision yet)" in text(
        build_page(record()), WORTH
    )


def test_known_facts_carry_their_source_and_date():
    page = build_page(
        record(
            keep_rate=[fact(mf.KeepRate(30, 10, 2, False, "better than the others"))],
            works=[fact("Works", mf.SOURCE_VERDICT, claims={"runs": "yes"})],
            best_settings=[fact({"steps": 20, "cfg_scale": 5.5, "sampler_name": "Euler"})],
            speed=[fact(mf.Speed(12.5, "txt2img", 10, 15, "warm", "32 GB"))],
            features={"lora": mf.Answer((fact("yes", claims={"lora": "yes"}),))},
            ratings=[fact({"measure": "faces", "result": "good", "score": 4})],
        )
    )
    assert "30 of 40 kept (75%)" in text(page, WORTH)
    assert "Works (your probe verdict, 2026-12-01)" in text(page, WORTH)
    assert "faces: good, score 4" in text(page, WORTH)
    assert "steps 20, CFG 5.5, sampler Euler (made-up source, 2026-12-01)" in text(page, BEST)
    assert "txt2img 12.5 s" in text(page, SPEED) and "32 GB" in text(page, SPEED)
    assert "LoRA: yes (made-up source, 2026-12-01)" in text(page, SPEED)


def test_a_block_stays_short_and_keeps_the_rest_for_more():
    speeds = [fact(mf.Speed(float(n), "txt2img", host=f"{n} GB")) for n in range(1, 8)]
    page = build_page(record(speed=speeds))
    found = block(page, SPEED)
    assert len(found.lines) <= 2 and len(found.more) >= 6
    assert all(f"{n} GB" in text(page, SPEED) for n in range(1, 8))  # never averaged or dropped


def test_a_clash_shows_both_sides_with_source_and_date():
    page = build_page(
        record(
            works=[
                fact("Does not work here", mf.SOURCE_VERDICT, "2026-12-03", claims={"runs": "no"}),
                fact("Works: 9 runs", mf.SOURCE_HISTORY, "2026-12-01", claims={"runs": "yes"}),
            ],
            best_settings=[
                fact({"steps": 4}, "app rules", claims={"steps": "4"}),
                fact({"steps": 20, "cfg_scale": 1}, "saved recipe", claims={"steps": "20"}),
            ],
        )
    )
    shown = "\n".join(block(page, WORTH).lines)
    assert "sources disagree" in shown
    assert "Does not work here (your probe verdict, 2026-12-03)" in shown
    assert "Works: 9 runs (job history, 2026-12-01)" in shown
    settings = "\n".join(block(page, BEST).lines)
    assert "sources disagree" in settings
    assert "steps 4 (app rules, 2026-12-01)" in settings
    assert "steps 20, CFG 1 (saved recipe, 2026-12-01)" in settings


def test_a_family_fact_says_it_is_about_the_family():
    page = build_page(
        record(
            best_settings=[fact({"steps": 30}, scope=mf.SCOPE_FAMILY)],
            features={"lora": mf.Answer((fact("yes", scope=mf.SCOPE_FAMILY),))},
        )
    )
    assert "about the model family, not this file" in text(page, BEST)
    assert "about the model family, not this file" in text(page, SPEED)


def test_a_shared_file_name_is_said():
    page = build_page(record(works=[fact("Works", scope=mf.SCOPE_SHARED_NAME)]))
    assert "two files here have this name" in text(page, WORTH)


def test_a_failure_followed_by_completed_runs_says_so_and_never_claims_a_fix():
    gone = FailureGroup("size refused", 3, "2026-11-01", "2026-11-03", 12)
    page = build_page(record(failures=[fact(gone, mf.SOURCE_HISTORY)]))
    shown = "\n".join(block(page, FAILS).lines)
    assert "Not seen lately" in shown
    assert "size refused: 3 times" in shown and "12 completed runs later" in shown
    assert "fixed" not in shown.casefold()


def test_an_open_failure_comes_before_one_not_seen_since():
    gone = FailureGroup("old fault", 9, "2026-11-01", "2026-11-03", 12)
    still = FailureGroup("new fault", 1, "2026-12-01", "2026-12-01", 0)
    page = build_page(record(failures=[fact(gone), fact(still)]))
    first = block(page, FAILS).lines[0]
    assert "Still open" in first and "new fault" in first
    assert "old fault" in text(page, FAILS)


def test_a_failure_with_unknown_follow_up_is_not_called_open_or_gone():
    unsure = FailureGroup("undated fault", 1)
    first = block(build_page(record(failures=[fact(unsure)])), FAILS).lines[0]
    assert "undated fault" in first
    assert "Still open" not in first and "Not seen lately" not in first


def test_a_refusal_by_the_app_is_the_first_reason():
    refusal = fact("This model is refused.", mf.SOURCE_POLICY, "", claims={"runs": "no"})
    page = build_page(
        record(works=[refusal], failures=[fact(FailureGroup("x", 1, last="2026-12-01"))])
    )
    assert "This model is refused" in block(page, FAILS).lines[0]


def test_settings_used_are_called_habit_and_not_advice():
    page = build_page(record(settings_used=[fact({"steps": (("20", 7), ("30", 1))})]))
    shown = text(page, BEST)
    assert "Best settings: not known" in shown
    assert "Most used: steps 20" in shown and "not advice" in shown


def card(**changes):
    values = {
        "action_id": "a",
        "title": "Compare steps",
        "purpose": "Find the best step count.",
        "readiness": "Ready",
        "workload": "",
        "addresses": "",
        "step": "",
        "reasons": (),
        "blockers": (),
        "button": "Open",
        "ready": True,
    }
    return NextTestCard(**{**values, **changes})


def view(primary, status="Ready."):
    return NextTestView("headline", status, primary, (), "", "")


def test_the_next_test_is_one_sentence_the_best_answer_or_its_reason():
    assert next_test_of(view(card())).sentence == "Compare steps: Find the best step count."
    blocked = card(ready=False, button="", blockers=("The settings are fixed.", "Other."))
    assert next_test_of(view(blocked)).sentence == "Nothing to start now: The settings are fixed."
    reason = card(ready=False, button="", reasons=("No baseline.",))
    assert next_test_of(view(reason)).sentence == "Nothing to start now: No baseline."
    assert next_test_of(view(None, "Nothing to suggest.")).sentence == "Nothing to suggest."
    yours = card(
        ready=False, button="Verify", title="Verify this file", purpose="Its hash is needed."
    )
    assert (
        next_test_of(view(yours)).sentence
        == "Your step first: Verify this file: Its hash is needed."
    )


def test_the_record_is_found_by_hash_first_and_never_from_other_bytes():
    one, two = record(sha256="a" * 64), record(sha256="b" * 64)
    report = mf.ModelFactsReport((one, two))
    assert select_record(report, "alpha.safetensors", "b" * 64) == (two, "")
    found, why = select_record(report, "alpha.safetensors", "")
    assert found is None and "Two files" in why
    found, why = select_record(report, "alpha.safetensors", "c" * 64)
    assert found is None and why
    assert select_record(mf.ModelFactsReport((one,)), "alpha.safetensors", "") == (one, "")


def test_a_message_page_keeps_the_next_test():
    page = message_page("Alpha", "Reading…", NextTest("Compare steps."))
    assert page.note == "Reading…"
    assert [b.key for b in page.blocks] == [NEXT]


def test_unreadable_sources_are_named():
    page = build_page(record(), problems=("The job history could not be read.",))
    assert "job history could not be read" in page.note


def test_the_wording_pulls_in_no_tk():
    code = "import sys, src.gui_v2.model_page_view; sys.exit('tkinter' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
