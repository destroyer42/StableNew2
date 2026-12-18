"""SMART-REVIEW-200 (SR200-5): the AI's answers joined with the owner's decisions and inspections, and the report."""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

import pytest

from src.ai_assist.events import EventLog
from src.ai_assist.image_review import CATEGORIES
from src.learning.learning_record import LearningRecordWriter
from src.review import review_evidence
from src.review.ai_look_join import (
    ANY_DEFECT,
    REASON_CATEGORY,
    build_reports,
    build_summary,
    word_of_decision,
)
from src.review.ai_looks import (
    ARM_UNCENSORED,
    OUTCOME_DECLINED,
    OUTCOME_TIMEOUT,
    append_look,
    is_held_back,
)
from src.review.assist.contracts import SourceIdentity
from src.review.findings import Category, Confirmation, Finding, FindingSource, Origin
from tests.review.test_ai_looks_sr200 import look, no_answer
from tools import ai_look_report

ALL = frozenset(CATEGORIES)


class Owner:
    """Writes the owner's rows through the product's own writer, for invented pictures."""

    def __init__(self, folder: Path) -> None:
        self.records = folder / "learning_records.jsonl"
        self._writer = LearningRecordWriter(self.records)
        self._n = 0

    def picture(self, held_back: bool) -> str:
        while True:
            self._n += 1
            digest = hashlib.sha256(f"picture {self._n}".encode()).hexdigest()
            if is_held_back(digest) is held_back:
                return digest

    def decide(self, digest: str, disposition: str, reasons=(), action: str = "", **more) -> None:
        metadata = {"review_reasons": list(reasons), **more}
        if action:
            metadata["review_lane"] = {"id": "rework", "action": action, "album": ""}
        review_evidence.save_disposition(
            self._writer,
            image_path="x.png",
            disposition=disposition,
            artifact_sha256=digest,
            metadata=metadata,
        )

    def stars(self, digest: str, rating: int) -> None:
        row = {"image_path": "x.png", "rating": rating, "artifact_sha256": digest}
        record = review_evidence.build_review_rating_record(row)
        assert record.metadata["artifact_sha256"] == digest
        self._writer.append_record(record)

    def inspect(self, digest: str, *categories: Category) -> None:
        source = FindingSource(Path("x.png"), SourceIdentity(digest, 1, 64, 64, 1, "PNG"), (1, 1))
        review_evidence.save_inspection(
            self._writer,
            image_path="x.png",
            artifact_sha256=digest,
            image_size=(64, 64),
            verdict="defects_confirmed" if categories else "no_defect_seen",
            findings=[
                Finding(
                    source,
                    None,
                    category,
                    Origin.OPERATOR,
                    "a neutral remark",
                    confirmation=Confirmation.CONFIRMED,
                )
                for category in categories
            ],
        )


@pytest.fixture
def owner(tmp_path) -> Owner:
    return Owner(tmp_path)


def hands(digest: str, **more):
    return look(digest, findings=(("Hands", "left"),), **more)


def clean(digest: str, **more):
    return look(digest, verdict="clean", findings=(), **more)


# ---------------------------------------------------------------------------------------------------- the owner's word


def decision(disposition: str, *reasons: str, **more) -> dict:
    return {"review_disposition": disposition, "review_reasons": list(reasons), **more}


def test_a_delete_names_only_the_defects_it_gives_as_reasons() -> None:
    word = word_of_decision(decision("discard", "eyes", "objects", "ugly"))
    assert word.defects == {"Face", "General / local issue"} and not word.absent
    assert word.has("Face") is True and word.has("Hands") is None and word.has(ANY_DEFECT) is True


@pytest.mark.parametrize("reasons", [(), ("ugly",), ("duplicate",), ("prompt",), ("my_own",)])
def test_a_delete_for_taste_says_nothing_about_defects(reasons) -> None:
    assert not word_of_decision(decision("discard", *reasons)).says_something


def test_a_keep_says_the_other_defects_are_absent_and_a_rework_only_what_to_fix() -> None:
    keep = word_of_decision(decision("retain", "great_face"))
    assert keep.absent == ALL and keep.has(ANY_DEFECT) is False
    rescued = word_of_decision(decision("retain", "hands"))
    assert rescued.defects == {"Hands"} and rescued.absent == ALL - {"Hands"}
    fix = word_of_decision(decision("retain", review_lane={"id": "rework", "action": "fix_both"}))
    assert fix.defects == {"Face", "Hands"} and not fix.absent
    other = word_of_decision(decision("rework", review_lane={"id": "rework", "action": "desk"}))
    assert not other.says_something
    assert not word_of_decision(decision("cleared")).says_something


def test_a_stage_version_set_aside_for_another_is_not_a_defect() -> None:
    row = decision("discard", "hands")
    assert word_of_decision(row).says_something
    assert not word_of_decision({**row, "review_pair": {"role": "superseded"}}).says_something


def test_every_reason_maps_to_a_category_the_model_can_name() -> None:
    assert set(REASON_CATEGORY.values()) == ALL


# ------------------------------------------------------------------------------------------------------------- accuracy


def test_accuracy_counts_held_back_pictures_only(owner) -> None:
    right, missed, false_alarm, kept, taste, unrated = (owner.picture(True) for _ in range(6))
    for digest in (right, false_alarm):
        append_look(owner.records, hands(digest))
    for digest in (missed, kept, taste, unrated):
        append_look(owner.records, clean(digest))
    owner.decide(right, "discard", ["hands"])
    owner.decide(missed, "discard", ["hands"])
    owner.decide(false_alarm, "retain", ["great_face"])
    owner.decide(kept, "retain", ["great_face"])
    owner.decide(taste, "discard", ["ugly"])
    # Shown pictures: every answer is wrong, and none of it may reach the accuracy figures.
    for _ in range(5):
        shown = owner.picture(False)
        append_look(owner.records, hands(shown))
        owner.decide(shown, "retain", ["great_face"])

    report, uncensored = build_reports(owner.records)
    assert (report.held_back, report.held_back_compared) == (6, 4)
    assert (report.held_back_taste, report.held_back_unrated) == (1, 1)
    score = report.accuracy["Hands"]
    assert (score.both_defect, score.only_owner, score.only_ai, score.both_clear) == (1, 1, 1, 1)
    assert report.accuracy[ANY_DEFECT].compared == 4 and report.accuracy["Face"].compared == 2
    assert report.shown_pictures == 5 and uncensored.asked == 0


def test_an_inspection_outranks_the_decision_and_an_undone_one_does_not_count(owner) -> None:
    digest = owner.picture(True)
    append_look(owner.records, hands(digest))
    owner.decide(digest, "discard", ["face"])
    owner.inspect(digest, Category.HANDS)
    report = build_reports(owner.records)[0]
    assert report.accuracy["Hands"].both_defect == 1 and report.accuracy["Face"].both_clear == 1
    assert report.held_back_inspected == 1

    review_evidence.clear_inspection(
        LearningRecordWriter(owner.records), image_path="x.png", artifact_sha256=digest
    )
    report = build_reports(owner.records)[0]
    assert report.accuracy["Hands"].compared == 0 and report.accuracy["Face"].only_owner == 1


def test_only_the_decision_made_before_the_answer_was_readable_measures_accuracy(owner) -> None:
    changed, starred = owner.picture(True), owner.picture(True)
    for digest in (changed, starred):
        append_look(owner.records, hands(digest))
    owner.decide(changed, "retain", ["great_face"])
    owner.decide(changed, "discard", ["hands"])  # after the first decision the answer was in view
    owner.stars(starred, 2)
    owner.decide(starred, "discard", ["hands"])
    report = build_reports(owner.records)[0]
    score = report.accuracy["Hands"]
    assert (score.only_ai, score.both_defect) == (1, 0)
    assert (report.held_back_compared, report.held_back_seen) == (1, 1)


# ----------------------------------------------------------------------------------------------------------- usefulness


def test_usefulness_counts_decisions_made_after_the_look(owner) -> None:
    followed, not_followed, earlier = (owner.picture(False) for _ in range(3))
    append_look(owner.records, hands(followed))
    append_look(owner.records, hands(not_followed))
    append_look(owner.records, hands(earlier, looked_at="2999-01-01T00:00:00.000000"))
    owner.decide(followed, "retain", action="fix_hands")
    owner.decide(not_followed, "retain", ["great_face"])
    owner.decide(earlier, "discard", ["hands"])
    report = build_reports(owner.records)[0]
    assert (report.shown_pictures, report.shown_pictures_followed) == (2, 1)
    assert report.shown_named == {"Hands": 2} and report.shown_followed == {"Hands": 1}
    assert report.held_back == 0 and not any(s.compared for s in report.accuracy.values())


# ----------------------------------------------------------------------------------------------------------- the report


def test_the_report_prints_counts_and_no_picture_path_or_digest(owner, capsys) -> None:
    digest = owner.picture(True)
    append_look(owner.records, hands(digest, latency_ms=4000))
    owner.decide(digest, "discard", ["hands"])
    declined = owner.picture(False)
    append_look(owner.records, no_answer(declined, OUTCOME_DECLINED))
    append_look(owner.records, hands(declined, arm=ARM_UNCENSORED))
    append_look(owner.records, no_answer(owner.picture(False), OUTCOME_TIMEOUT))
    before = owner.records.read_bytes()

    assert ai_look_report.main(["--records", str(owner.records)]) == 0
    text = capsys.readouterr().out
    assert "Pictures asked about: 3" in text and "Declined: 1 of 3, 33%" in text
    assert "right when it named it: 1 of 1, 100%" in text
    assert "median 4.0 s" in text and "held-back answers only" in text
    assert digest not in text and "x.png" not in text and str(owner.records) not in text
    assert "No figure here marks a model as qualified" in text
    assert owner.records.read_bytes() == before


def test_the_report_of_an_absent_or_empty_file(tmp_path, capsys) -> None:
    assert ai_look_report.main(["--app-root", str(tmp_path)]) == 1
    assert "No evidence file" in capsys.readouterr().out
    empty = tmp_path / "records.jsonl"
    empty.touch()
    assert ai_look_report.main(["--records", str(empty)]) == 0
    assert capsys.readouterr().out.count("Pictures asked about: 0") == 2
    assert ai_look_report.share(0, 0) == "none yet"


# ------------------------------------------------------------------------------------------------- period and retention


def at(day: int) -> str:
    return f"2026-12-{day:02d}T23:30:00.000000"


def test_the_period_the_window_and_each_rated_picture_once(owner, capsys) -> None:
    early, both_arms, unrated, starred, shown = (
        owner.picture(True),
        owner.picture(True),
        owner.picture(True),
        owner.picture(True),
        owner.picture(False),
    )
    append_look(owner.records, hands(early, looked_at=at(12)))
    append_look(owner.records, hands(both_arms, looked_at=at(20)))
    append_look(owner.records, hands(both_arms, looked_at=at(20), arm=ARM_UNCENSORED))
    append_look(owner.records, hands(unrated, looked_at=at(20)))
    append_look(owner.records, hands(starred, looked_at=at(25)))
    append_look(owner.records, hands(shown, looked_at=at(25)))
    owner.stars(starred, 3)
    for digest in (early, both_arms, starred, shown):
        owner.decide(digest, "discard", ["hands"])

    whole = build_summary(owner.records)
    assert (whole.first, whole.last) == (date(2026, 12, 12), date(2026, 12, 25))
    assert (whole.days_covered, whole.days_with_looks) == (14, 3)
    assert (whole.held_back_rated, whole.held_back_compared) == (3, 2)
    window = build_summary(owner.records, date(2026, 12, 13), date(2026, 12, 20))
    assert (window.first, window.last, window.days_covered) == (
        date(2026, 12, 20),
        date(2026, 12, 20),
        1,
    )
    assert (window.held_back_rated, window.arms[0].asked, window.arms[1].asked) == (1, 2, 1)

    records = ["--records", str(owner.records)]
    assert ai_look_report.main([*records, "--since", "2027-01-01"]) == 0
    assert "Period: no looks" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        ai_look_report.main([*records, "--since", "2026-12-20", "--until", "2026-12-19"])


@pytest.mark.parametrize(("last", "verdict"), [(25, "yes"), (24, "no")])
def test_enough_needs_two_weeks_whatever_has_been_rated(owner, capsys, last, verdict) -> None:
    for day in (12, last):
        append_look(owner.records, hands(owner.picture(True), looked_at=at(day)))
    assert ai_look_report.main(["--records", str(owner.records)]) == 0
    assert capsys.readouterr().out.splitlines()[-1].startswith(f"Enough to decide: {verdict} ")


def test_a_rotating_event_log_takes_nothing_from_the_report(owner, tmp_path) -> None:
    digest = owner.picture(True)
    append_look(owner.records, hands(digest, looked_at=at(12)))
    owner.decide(digest, "discard", ["hands"])
    before = ai_look_report.render(build_summary(owner.records))
    events = EventLog(tmp_path / "events.jsonl", max_bytes=200)
    for number in range(20):
        assert events.append({"request_id": str(number), "outcome": "suggestion"})
    assert (tmp_path / "events.jsonl.1").exists() and len(events.tail(100)) < 20
    assert ai_look_report.render(build_summary(owner.records)) == before


@pytest.mark.parametrize("disposition", ["retain", "discard"])
@pytest.mark.parametrize("reasons", [(), ("other",)])
def test_reasonless_and_typed_other_are_unknown_for_accuracy(owner, disposition, reasons) -> None:
    digest = owner.picture(True)
    append_look(owner.records, hands(digest))
    owner.decide(digest, disposition, reasons, review_note="a typed opinion")
    word = word_of_decision(decision(disposition, *reasons, review_note="a typed opinion"))
    assert not word.says_something
    report = build_reports(owner.records)[0]
    assert (report.held_back_compared, report.held_back_taste) == (0, 1)
    assert all(score.compared == 0 for score in report.accuracy.values())
    assert report.flag_rates["all"][disposition].pictures == 1
    assert report.flag_rates["all"][disposition].flagged == 1
    owner.inspect(digest)  # Explicit inspection still settles every category.
    assert build_reports(owner.records)[0].accuracy[ANY_DEFECT].only_ai == 1


def test_other_does_not_add_a_general_defect_beside_a_named_reason() -> None:
    word = word_of_decision(decision("discard", "hands", "other"))
    assert word.defects == {"Hands"}
    assert word.has("General / local issue") is None


@pytest.mark.parametrize("final", ["cleared", "hold", "rework", "set_aside", "rework_lane"])
def test_flag_rates_exclude_current_non_final_decisions(owner, final) -> None:
    digest = owner.picture(False)
    append_look(owner.records, hands(digest))
    owner.decide(digest, "discard")
    if final == "set_aside":
        owner.decide(digest, "discard", review_pair={"role": "superseded"})
    elif final == "rework_lane":
        owner.decide(digest, "retain", action="fix_hands")
    else:
        owner.decide(digest, final)
    report = build_reports(owner.records)[0]
    assert all(
        rate.pictures == 0 for rates in report.flag_rates.values() for rate in rates.values()
    )


def test_flag_rates_use_latest_decision_and_keep_arms_and_visibility_separate(owner) -> None:
    held, shown, declined, early = (
        owner.picture(True),
        owner.picture(False),
        owner.picture(False),
        owner.picture(False),
    )
    append_look(owner.records, hands(held))
    owner.decide(held, "discard", ["hands"])
    owner.decide(held, "retain")
    append_look(owner.records, clean(shown))
    owner.decide(shown, "discard", ["other"])
    append_look(owner.records, hands(shown, arm=ARM_UNCENSORED))
    append_look(owner.records, no_answer(declined, OUTCOME_DECLINED))
    owner.decide(declined, "discard")
    owner.decide(early, "retain")
    append_look(owner.records, clean(early, looked_at="2999-01-01T00:00:00"))
    before = owner.records.read_bytes()
    default, uncensored = build_reports(owner.records)
    assert (
        default.flag_rates["all"]["retain"].flagged,
        default.flag_rates["all"]["retain"].pictures,
    ) == (1, 2)
    assert default.flag_rates["all"]["discard"].pictures == 1
    assert default.flag_rates["all"]["discard"].flagged == 0
    assert default.flag_rates["held_back"]["retain"].pictures == 1
    assert default.flag_rates["shown"]["retain"].pictures == 1
    assert uncensored.flag_rates["shown"]["discard"].flagged == 1
    assert owner.records.read_bytes() == before


def test_synthetic_flag_rate_report_is_reproducible(capsys) -> None:
    records = Path(__file__).parent / "fixtures" / "ai_look_scoring.jsonl"
    before = records.read_bytes()
    assert (
        ai_look_report.main(
            ["--records", str(records), "--since", "2026-12-17", "--until", "2026-12-17"]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert "All: kept 1 of 3, 33%" in text
    assert "deleted 2 of 5, 40%" in text
    assert "Held back: kept 1 of 2, 50%" in text
    assert "Shown: kept 0 of 1, 0%" in text
    assert "not accuracy" in text
    assert records.read_bytes() == before


@pytest.mark.parametrize("disposition", ["retain", "discard"])
@pytest.mark.parametrize("reasons", [(), ("other",)])
def test_unknown_shown_decisions_do_not_dilute_usefulness(owner, disposition, reasons) -> None:
    digest = owner.picture(False)
    append_look(owner.records, hands(digest))
    owner.decide(digest, disposition, reasons)
    report = build_reports(owner.records)[0]
    assert report.shown_pictures == report.shown_pictures_followed == 0
    assert not report.shown_named and not report.shown_followed
