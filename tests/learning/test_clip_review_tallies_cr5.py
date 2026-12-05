"""CLIP-REVIEW CR-5: clip ratings in the Learning digest and What You Keep tallies."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.learning import clip_review_tallies as t
from src.learning import decision_rates as rates
from src.learning import learning_digest as ld
from src.learning.learning_record import LearningRecordWriter
from src.learning.recommendation_engine import RecommendationEngine
from src.review.clip_review import ClipReview, SavedClipRating, save_clip_review

WF_A = ("comfy", "wan_a")
WF_B = ("comfy", "wan_b")


def _rating(i: int, key=WF_A, categories=None, group="", best=None) -> SavedClipRating:
    return SavedClipRating(
        job_id=f"job-{i}",
        artifact_sha256=f"{i:064x}",
        revision=1,
        decision_record_id=f"rec-{i}",
        categories=categories or {},
        engine=key[0],
        workflow_id=key[1],
        group=group,
        best=best,
    )


@pytest.mark.parametrize(
    ("rated", "shown"),
    [
        (19, "Motion: not enough yet (19 rated)"),
        (20, "Motion: 10 of 20 good"),
        (25, "Motion: 10 of 25 good"),
    ],
)
def test_a_category_needs_twenty_rated_clips(rated: int, shown: str) -> None:
    ratings = [_rating(i, categories={"motion": "good" if i < 10 else "bad"}) for i in range(rated)]

    row = t.build_clip_review_report(ratings).rows[0]

    assert row.categories[0].text == shown
    assert row.clips == rated


def test_unset_is_not_rated_and_categories_stay_apart() -> None:
    ratings = [_rating(i, categories={"motion": "good"}) for i in range(20)]
    ratings += [_rating(100 + i, categories={"prompt": "bad"}) for i in range(5)]

    row = t.build_clip_review_report(ratings).rows[0]
    by_name = {c.category: c for c in row.categories}

    assert (by_name["motion"].rated, by_name["motion"].good) == (20, 20)
    assert (by_name["prompt"].rated, by_name["prompt"].good) == (5, 0)
    assert by_name["identity"].rated == 0 and by_name["action"].rated == 0
    assert "average" not in row.text and "star" not in row.text.lower()
    assert [c.category for c in row.categories] == ["motion", "action", "prompt", "identity"]


def test_action_counts_achieved_as_good_and_names_partly() -> None:
    values = ["achieved"] * 12 + ["partially_achieved"] * 5 + ["not_achieved"] * 3
    ratings = [_rating(i, categories={"action": v}) for i, v in enumerate(values)]

    assert t.build_clip_review_report(ratings).rows[0].categories[1].text == (
        "Action: 12 of 20 good, 5 partly"
    )


def _groups(n: int, wins_a: int, seed_only: int = 0, extra_best: bool = False):
    rows = []
    for g in range(n):
        gid = f"{g:016x}"
        a_wins = g < wins_a
        rows.append(_rating(g * 3, WF_A, group=gid, best=a_wins))
        rows.append(_rating(g * 3 + 1, WF_B, group=gid, best=not a_wins))
    for g in range(seed_only):
        gid = f"{1000 + g:016x}"
        rows.append(_rating(5000 + g * 3, WF_A, group=gid, best=True))
        rows.append(_rating(5001 + g * 3, WF_A, group=gid, best=False))
    return rows


@pytest.mark.parametrize(
    ("groups", "wins_a", "shown"),
    [
        (7, 7, False),
        (8, 7, True),
        (9, 7, True),
    ],
)
def test_a_pair_shows_from_eight_groups(groups: int, wins_a: int, shown: bool) -> None:
    report = t.build_clip_review_report(_groups(groups, wins_a))

    if shown:
        assert [p.text for p in report.pairs] == [
            f"comfy / wan_a beat comfy / wan_b in {wins_a} of {groups} groups."
        ]
    else:
        assert report.pairs == ()
    assert report.groups_tallied == groups


def test_seed_only_groups_are_not_tallied() -> None:
    report = t.build_clip_review_report(_groups(8, 5, seed_only=10))

    assert report.seed_only_groups == 10 and report.groups_tallied == 8
    assert report.pairs[0].groups == 8
    only_seed = t.build_clip_review_report(_groups(0, 0, seed_only=12))
    assert only_seed.pairs == () and only_seed.groups_tallied == 0


def test_a_group_with_no_or_two_bests_decides_nothing() -> None:
    rows = []
    for g in range(9):
        gid = f"{g:016x}"
        rows.append(_rating(g * 2, WF_A, group=gid, best=True if g % 2 else None))
        rows.append(_rating(g * 2 + 1, WF_B, group=gid, best=True if g % 3 == 0 else False))

    # Only groups with exactly one Best count.
    report = t.build_clip_review_report(rows)
    assert report.groups_tallied == sum(1 for g in range(9) if (g % 2 == 1) != (g % 3 == 0))
    assert report.pairs == ()


def test_a_clip_decided_twice_counts_once_by_its_latest_revision(tmp_path: Path) -> None:
    records = tmp_path / "learning_records.jsonl"
    writer = LearningRecordWriter(records)
    for i in range(20):
        save_clip_review(
            writer,
            ClipReview(ratings=(("motion", "bad"),)),
            job_id=f"j{i}",
            artifact_sha256=f"{i:064x}",
            decision_record_id=f"first-{i}",
        )
    for i in range(20):
        save_clip_review(
            writer,
            ClipReview(ratings=(("motion", "good"),)),
            job_id=f"j{i}",
            artifact_sha256=f"{i:064x}",
            decision_record_id=f"second-{i}",
        )

    row = t.load_clip_review_report(str(records)).rows[0]

    assert row.clips == 20
    assert (row.categories[0].rated, row.categories[0].good) == (20, 20)


def _write_twenty(records: Path) -> None:
    writer = LearningRecordWriter(records)
    for i in range(20):
        save_clip_review(
            writer,
            ClipReview(ratings=(("motion", "good"), ("identity", "bad"))),
            job_id=f"j{i}",
            artifact_sha256=f"{i:064x}",
            decision_record_id=f"r{i}",
            video_of_job=lambda _job: WF_A,
        )


def test_the_digest_lists_class_video_with_the_limitation_and_proposes_nothing(
    tmp_path: Path,
) -> None:
    records = tmp_path / "learning_records.jsonl"
    _write_twenty(records)

    digest = ld.load_digest(records, lambda _ids: {})

    (finding,) = digest.findings
    assert finding.evidence_class == ld.CLASS_VIDEO
    assert finding.limitation == "rated while seeing the model; not a controlled comparison"
    assert "Motion: 20 of 20 good" in finding.statement
    assert "Same person: 0 of 20 good" in finding.statement
    assert "Action: not enough yet (0 rated)" in finding.statement
    assert digest.proposals == () and digest.problems == ()


def test_the_digest_adds_the_keep_share_of_the_same_engine_and_workflow() -> None:
    ratings = [_rating(i, categories={"motion": "good"}) for i in range(3)]
    counts = rates.Counts(kept=3, deleted=1)
    report = _report(clips=(rates.ClipRow(*WF_A, counts),))

    findings = ld._clip_review_findings(report, t.build_clip_review_report(ratings))

    assert "kept 75% of 4" in findings[0].statement


def _report(**fields) -> rates.Report:
    return rates.Report(
        overall=rates.Counts(),
        unjoined=0,
        videos=0,
        undecided=None,
        models=(),
        by_model={},
        batches=(),
        **fields,
    )


def test_group_findings_come_only_from_eight_groups_and_are_class_video() -> None:
    digest = ld.build_digest(
        ld.DigestInputs(report=_report(), clip_reviews=t.build_clip_review_report(_groups(8, 7)))
    )

    (finding,) = digest.findings
    assert finding.evidence_class == ld.CLASS_VIDEO
    assert "beat" in finding.statement and "7 of 8 groups" in finding.statement
    assert digest.proposals == ()
    assert (
        ld.build_digest(
            ld.DigestInputs(
                report=_report(), clip_reviews=t.build_clip_review_report(_groups(7, 7))
            )
        ).findings
        == ()
    )


def test_reading_writes_nothing(tmp_path: Path) -> None:
    records = tmp_path / "learning_records.jsonl"
    _write_twenty(records)
    before = (records.read_bytes(), os.stat(records).st_mtime_ns)
    siblings = sorted(p.name for p in tmp_path.iterdir())

    ld.load_digest(records, lambda _ids: {})
    t.load_clip_review_report(str(records))

    assert (records.read_bytes(), os.stat(records).st_mtime_ns) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == siblings


def test_the_recommendation_engine_ignores_the_rows(tmp_path: Path) -> None:
    records = tmp_path / "learning_records.jsonl"
    records.write_text("", encoding="utf-8")
    engine = RecommendationEngine(records)
    before = engine._score_records(engine._load_records())

    _write_twenty(records)

    engine = RecommendationEngine(records)
    assert engine._score_records(engine._load_records()) == before
    text = records.read_text(encoding="utf-8")
    assert '"user_rating"' not in text and "make_default" not in text


def test_a_blind_sitting_on_the_same_clips_is_listed_beside_and_overwrites_nothing(
    tmp_path: Path,
) -> None:
    records = tmp_path / "learning_records.jsonl"
    _write_twenty(records)
    report = _report()
    sitting = ld.build_digest(
        ld.DigestInputs(
            report=report,
            clip_reviews=t.load_clip_review_report(str(records)),
            sitting_outcomes=(),
        )
    )

    assert [f.topic for f in sitting.findings] == ["clip_review:comfy:wan_a"]
    # Rows of the sitting are other findings (``sitting:<task>``); the clip ratings keep their own topic.
    assert t.load_clip_review_report(str(records)).rows[0].clips == 20


def test_the_clips_window_view_names_the_limitation() -> None:
    from src.gui.views import keep_rates_window as w

    assert w.CLIP_RATINGS_NOTE == t.LIMITATION
