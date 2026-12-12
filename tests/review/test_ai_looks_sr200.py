"""SMART-REVIEW-200: the record of an automatic look, the held-back quarter, the read API, and every reader that must not
count the record as a rating."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from src.ai_assist.remote_preview import DEFAULT_MODEL, UNCENSORED_MODEL
from src.gui_v2.adapters.learning_adapter_v2 import list_recent_learning_records
from src.learning.clip_pair_links import read_links
from src.learning.decision_rates import read_current_decisions, read_rework_results
from src.learning.evidence_revision import evidence_revision
from src.learning.intelligence_sources import read_rating_log
from src.learning.learning_analytics import LearningAnalytics
from src.learning.learning_record import LearningRecordWriter
from src.learning.library_status import ratings_by_experiment
from src.learning.proposal_decisions import read_decisions
from src.learning.recommendation_engine import RecommendationEngine
from src.learning.sitting_outcomes import read_outcomes
from src.review import ai_looks, review_evidence
from src.review.ai_looks import (
    ARM_DEFAULT,
    ARM_UNCENSORED,
    AiLook,
    LookView,
    append_look,
    is_held_back,
    look_for,
    read_looks,
)
from src.review.clip_review import read_clip_reviews
from src.review.review_desk_lanes import usage_counts
from src.review.review_evidence import EvidenceIndex, save_disposition, save_inspection
from src.review.review_lanes import LaneIndex

MODEL_DIGEST = "c" * 64


def picture(folder: Path, held_back: bool) -> Path:
    """A small neutral picture whose digest is, or is not, in the held-back quarter."""

    for n in range(200):
        path = folder / f"shape_{int(held_back)}_{n}.png"
        Image.new("RGB", (16, 16), (n, 90, 120)).save(path)
        if is_held_back(sha(path)) is held_back:
            return path
        path.unlink()
    raise AssertionError("no such picture")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def look(digest: str, **more) -> AiLook:
    values = {
        "file_sha256": digest,
        "arm": ARM_DEFAULT,
        "model_name": DEFAULT_MODEL,
        "model_digest": MODEL_DIGEST,
        "outcome": "suggestion",
        "latency_ms": 5200,
        "looked_at": "2026-01-02T03:04:05.000006",
        "verdict": "defective",
        "findings": (("Hands", "bottom_right"),),
        "subject_count": "1",
        **more,
    }
    return AiLook(**values)


def no_answer(digest: str, outcome: str, **more) -> AiLook:
    return look(digest, outcome=outcome, verdict="", findings=(), subject_count="", **more)


@pytest.fixture
def records(tmp_path) -> Path:
    return tmp_path / "learning_records.jsonl"


# -------------------------------------------------------------------------------------------------- the hidden quarter


def test_the_hidden_quarter_is_decided_by_the_digest_alone_and_is_a_quarter() -> None:
    digests = [hashlib.sha256(str(n).encode()).hexdigest() for n in range(20_000)]
    share = sum(map(is_held_back, digests)) / len(digests)
    assert 0.24 < share < 0.26
    assert [is_held_back(d) for d in digests[:500]] == [is_held_back(d) for d in digests[:500]]
    assert is_held_back("00000018" + "f" * 56) and not is_held_back("00000019" + "0" * 56)
    with pytest.raises(ValueError):
        is_held_back("not a digest")


def test_a_held_back_answer_is_unreadable_until_the_owner_rates_the_picture(
    tmp_path, records
) -> None:
    path = picture(tmp_path, True)
    append_look(records, look(sha(path)))
    hidden = look_for(sha(path), records)
    assert hidden == LookView("held_back") and not hidden.clean
    assert "Hands" not in repr(hidden) and "defective" not in repr(hidden)

    writer = LearningRecordWriter(records)
    save_disposition(writer, image_path=path, disposition="hold")  # "Later" is not a rating
    assert look_for(sha(path), records).status == "held_back"
    save_disposition(writer, image_path=path, disposition="discard")
    shown = look_for(sha(path), records)
    assert (shown.status, shown.verdict) == ("suggestion", "defective")
    assert shown.findings == (("Hands", "bottom_right"),) and shown.arm == ARM_DEFAULT


def test_a_held_back_refusal_is_not_told_apart_from_a_held_back_answer(tmp_path, records) -> None:
    path = picture(tmp_path, True)
    append_look(records, no_answer(sha(path), "declined"))
    assert look_for(sha(path), records) == LookView("held_back")


def test_a_decision_about_other_bytes_at_the_same_path_reveals_nothing(tmp_path, records) -> None:
    path = picture(tmp_path, True)
    before = sha(path)
    append_look(records, look(before))
    Image.new("RGB", (8, 8), (1, 2, 3)).save(path)
    save_disposition(LearningRecordWriter(records), image_path=path, disposition="retain")
    assert look_for(before, records).status == "held_back"


# -------------------------------------------------------------------------------------------------------- the read API


def test_an_answer_that_is_not_held_back_is_readable_at_once(tmp_path, records) -> None:
    digest = sha(picture(tmp_path, False))
    assert look_for(digest, records) == LookView("not_looked")
    append_look(records, look(digest))
    assert look_for(digest, records).status == "suggestion"
    assert look_for(digest.upper(), records).status == "suggestion"
    assert look_for("", records).status == "not_looked"


@pytest.mark.parametrize(
    "outcome", ["declined", "image_unreadable", "malformed", "timeout", "failed"]
)
def test_no_answer_says_why_and_is_never_clean(tmp_path, records, outcome) -> None:
    digest = sha(picture(tmp_path, False))
    append_look(records, no_answer(digest, outcome))
    view = look_for(digest, records)
    assert (view.status, view.reason, view.verdict, view.clean) == (
        "no_suggestion",
        outcome,
        "",
        False,
    )


def test_the_uncensored_answer_is_the_one_shown_after_a_decline(tmp_path, records) -> None:
    digest = sha(picture(tmp_path, False))
    append_look(records, no_answer(digest, "declined"))
    second = look(
        digest,
        arm=ARM_UNCENSORED,
        model_name=UNCENSORED_MODEL,
        verdict="clean",
        findings=(),
    )
    append_look(records, second)
    view = look_for(digest, records)
    assert view.clean and view.arm == ARM_UNCENSORED
    assert len(read_looks(records)) == 2  # both answers are kept

    other = "00000063" + "a" * 56
    append_look(records, no_answer(other, "declined"))
    append_look(
        records, no_answer(other, "failed", arm=ARM_UNCENSORED, model_name=UNCENSORED_MODEL)
    )
    assert look_for(other, records).reason == "failed"


def test_a_record_file_that_cannot_be_read_is_an_error_and_not_an_answer(tmp_path) -> None:
    with pytest.raises(OSError):
        look_for("a" * 64, tmp_path)


# ---------------------------------------------------------------------------------------------------------- the record


def test_the_row_holds_digests_and_closed_values_and_no_text_or_path(tmp_path, records) -> None:
    path = picture(tmp_path, False)
    append_look(records, look(sha(path)))
    text = records.read_text(encoding="utf-8")
    assert path.name not in text and "shape_" not in text and str(tmp_path.name) not in text
    row = json.loads(text)
    assert set(row["metadata"]) == {"record_kind", "ai_look"}
    assert row["metadata"]["record_kind"] == "ai_look"
    assert set(row["metadata"]["ai_look"]) == {
        "v",
        "file_sha256",
        "arm",
        "model_name",
        "model_digest",
        "outcome",
        "latency_ms",
        "looked_at",
        "held_back",
        "verdict",
        "findings",
        "subject_count",
    }
    assert row["metadata"]["ai_look"]["held_back"] is False
    assert not row["base_config"] and not row["primary_model"]


@pytest.mark.parametrize(
    "change",
    [
        {"file_sha256": "picture.png"},
        {"arm": "local"},
        {"outcome": "fine"},
        {"model_name": "a model: with words"},
        {"model_digest": "latest"},
        {"latency_ms": -1},
        {"verdict": "great picture"},
        {"findings": (("Hands", "near the lamp"),)},
        {"findings": (("Prompt adherence", "top"),)},
        {"findings": ()},
        {"verdict": "clean"},
        {"outcome": "declined"},
        {"subject_count": "a crowd"},
    ],
)
def test_anything_but_closed_values_is_refused(change) -> None:
    with pytest.raises(ValueError):
        look("a" * 64, **change)


def test_the_first_answer_of_an_arm_stands_and_a_damaged_row_is_none(records) -> None:
    first = look("a" * 64)
    assert append_look(records, first) is True
    assert append_look(records, replace(first, verdict="clean", findings=())) is False
    assert records.read_text(encoding="utf-8").count("\n") == 1

    row = json.loads(records.read_text(encoding="utf-8"))
    for change in ({"held_back": True}, {"verdict": "fine"}, {"v": 2}, {"findings": [["Hands"]]}):
        damaged = json.loads(json.dumps(row))
        damaged["metadata"]["ai_look"].update(file_sha256="b" * 64, **change)
        with open(records, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(damaged) + "\n")
    with open(records, "a", encoding="utf-8") as stream:
        stream.write('{"ai_look" broken\n')
    assert read_looks(records) == {first.key: first}


# ---------------------------------------------------------------------------------------------------- the other readers


def _everything_read(records: Path, lanes: Path) -> dict[str, object]:
    """What each existing reader of the records file makes of it."""

    engine = RecommendationEngine(records)
    index = LaneIndex(lanes)
    try:
        index.catch_up(records)
        lane_tables = {
            name: [tuple(row) for row in index._read(f"SELECT * FROM {name} ORDER BY 1")]
            for (name,) in index._read(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%lane%'"
            )
            if "state" not in name and "meta" not in name
        }
    finally:
        index.close()
    log = read_rating_log(records)
    return {
        "recommendation": engine._score_records(engine._load_records()),
        "analytics": LearningAnalytics(LearningRecordWriter(records)).get_overall_summary(),
        "decisions": read_current_decisions(records),
        "reworks": read_rework_results(records),
        "usage": usage_counts(records),
        "recent": [row.run_id for row in list_recent_learning_records(records, 10)],
        "experiments": ratings_by_experiment(records),
        "rating_log": replace(log, revision=""),
        "proposals": read_decisions(records),
        "links": read_links(records),
        "outcomes": read_outcomes(records),
        "clips": read_clip_reviews(records),
        "lanes": lane_tables,
    }


def test_every_existing_reader_reports_the_same_with_look_rows_in_the_file(
    tmp_path, records
) -> None:
    writer = LearningRecordWriter(records)
    pictures = [picture(tmp_path, True), picture(tmp_path, False)]
    save_disposition(writer, image_path=pictures[0], disposition="retain")
    save_disposition(writer, image_path=pictures[1], disposition="discard")
    save_inspection(writer, image_path=pictures[0], verdict="no_defect_seen")
    rating = {
        "image_path": str(pictures[1]),
        "rating": 2,
        "base_prompt": "a lamp",
        "stage": "txt2img",
    }
    writer.append_record(review_evidence.build_review_rating_record(rating))
    before = _everything_read(records, tmp_path / "before.sqlite3")
    assert before["decisions"] and before["recent"]

    for n in range(30):
        digest = hashlib.sha256(str(n).encode()).hexdigest()
        append_look(records, look(digest) if n % 2 else no_answer(digest, "declined"))
    for path in pictures:
        append_look(records, look(sha(path)))
    assert _everything_read(records, tmp_path / "after.sqlite3") == before

    index = EvidenceIndex.read(records)
    only_looked = hashlib.sha256(b"1").hexdigest()
    assert (
        not ai_looks.is_rated(index, only_looked)
        and index.inspection("", only_looked).record is None
    )


def test_look_rows_alone_do_not_outdate_a_recommendation_and_any_other_row_does(
    tmp_path, records
) -> None:
    path = picture(tmp_path, False)
    writer = LearningRecordWriter(records)
    save_disposition(writer, image_path=path, disposition="retain")
    token = evidence_revision(records)
    append_look(records, look("a" * 64))
    append_look(records, look("b" * 64))
    assert evidence_revision(records) == token

    append_look(records, look("c" * 64))
    save_disposition(writer, image_path=path, disposition="discard")
    changed = evidence_revision(records)
    assert changed != token
    # A rewrite that does not only add rows is a change, whatever it holds.
    records.write_bytes(records.read_bytes()[:-40])
    assert evidence_revision(records) not in (token, changed)
